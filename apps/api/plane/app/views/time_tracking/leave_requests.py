# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: leave requests — ask, approve or reject, withdraw.

* ``GET  time/leave-requests/?scope=mine|review&status=a,b&limit&offset`` — mine: all my leave,
  newest first. review: workspace admins only, other people's rows, pending by default, oldest
  first. ``{count, pending_count, results}``.
* ``POST time/leave-requests/`` ``{start_date, end_date, portion, minutes, leave_type, note}`` —
  members and admins, for themselves only. Limited per person (429 ``rate_limited``).
* ``POST time/leave-requests/<id>/review/`` ``{action: approve|reject, note}`` — any workspace
  admin except the person whose leave it is.
* ``POST time/leave-requests/<id>/withdraw/`` — the person only; anyone else gets a 404.

The rules live in ``plane.utils.time_tracking.leave``. Guests are refused by the permission.
"""

# Django imports
from django.db import transaction
from django.utils import timezone

# Third party imports
from rest_framework import status
from rest_framework.exceptions import Throttled
from rest_framework.response import Response

# Module imports
from plane.app.permissions import ROLE, allow_permission
from plane.app.views.base import BaseAPIView
from plane.app.views.time_tracking.holidays import parse_date, refuse
from plane.app.views.time_tracking.leave import (
    lock_member,
    locked_leave,
    parse_leave_portion,
    parse_leave_type,
    parse_note,
    parse_statuses,
)
from plane.app.views.time_tracking.requests import _page
from plane.db.models import (
    LeavePortion,
    LeaveStatus,
    MemberLeave,
    Notification,
    TimeTrackingAuditAction,
    TimeTrackingAuditTarget,
    Workspace,
)
from plane.throttles.leave import LeaveRequestThrottle
from plane.utils.time_tracking import approvers, audit
from plane.utils.time_tracking.leave import (
    NOTIFICATION_ENTITY,
    check_leave,
    check_week_open,
    leave_state,
    notify_reviewed,
    notify_submitted,
    serialize,
)
from plane.utils.time_tracking.timer import TimeTrackingError
from plane.utils.time_tracking.tz import local_today, workspace_tz


def _workspace_id(slug):
    return Workspace.objects.only("id").get(slug=slug).id


def _refused(exc):
    return Response(exc.payload, status=exc.status_code)


def _audit(leave, actor, action, before=None):
    audit.record(
        leave.workspace_id,
        actor,
        TimeTrackingAuditTarget.LEAVE,
        leave.id,
        action,
        before=before,
        after=leave_state(leave),
    )


class LeaveRequestEndpoint(BaseAPIView):
    """``GET`` / ``POST time/leave-requests/``."""

    def get_throttles(self):
        # Only asking is limited; reading the lists is not.
        if self.request.method == "POST":
            return [LeaveRequestThrottle()]
        return super().get_throttles()

    def handle_exception(self, exc):
        if isinstance(exc, Throttled):
            response = Response(
                {"error": "Too many leave requests. Please try again later.", "code": "rate_limited"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            if exc.wait:
                response["Retry-After"] = str(int(exc.wait) + 1)
            return response
        return super().handle_exception(exc)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace_id = _workspace_id(slug)
        scope = request.query_params.get("scope") or "mine"
        try:
            if scope not in ("mine", "review"):
                raise refuse("invalid_filter", "scope must be mine or review.")
            rows = MemberLeave.objects.filter(workspace_id=workspace_id)
            if scope == "mine":
                rows = rows.filter(user_id=request.user.id)
                statuses = parse_statuses(request.query_params.get("status"), None)
                order = ("-created_at", "-id")
            else:
                if not approvers.is_workspace_admin(workspace_id, request.user.id):
                    raise refuse("forbidden", "Only workspace admins can review leave.", status.HTTP_403_FORBIDDEN)
                rows = rows.exclude(user_id=request.user.id)
                statuses = parse_statuses(request.query_params.get("status"), [LeaveStatus.PENDING])
                order = ("created_at", "id")
        except TimeTrackingError as exc:
            return _refused(exc)
        limit, offset, err = _page(request)
        if err:
            return err
        pending_count = rows.filter(status=LeaveStatus.PENDING).count()
        if statuses:
            rows = rows.filter(status__in=statuses)
        return Response(
            {
                "count": rows.count(),
                "pending_count": pending_count,
                "results": serialize(rows.order_by(*order)[offset : offset + limit], workspace_id, request.user.id),
            },
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        workspace_id = _workspace_id(slug)
        data = request.data
        user_id = request.user.id
        try:
            if data.get("user_id") not in (None, "") and str(data.get("user_id")).lower() != str(user_id):
                raise refuse("forbidden_user", "You can only ask for your own leave.", status.HTTP_403_FORBIDDEN)
            start = parse_date(data.get("start_date"), "start_date")
            end = parse_date(data.get("end_date"), "end_date")
            portion = parse_leave_portion(data.get("portion", LeavePortion.FULL.value))
            minutes = data.get("minutes")
            leave_type = parse_leave_type(data.get("leave_type"))
            note = parse_note(data.get("note", ""))
            with transaction.atomic():
                if lock_member(workspace_id, user_id) is None:
                    raise refuse("not_a_member", "Leave applies to active workspace members and admins only.")
                check_week_open(workspace_id, user_id, start, end)
                check_leave(workspace_id, user_id, start, end, portion, minutes)
                leave = MemberLeave(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    start_date=start,
                    end_date=end,
                    portion=portion,
                    minutes=minutes,
                    leave_type=leave_type,
                    note=note,
                    status=LeaveStatus.PENDING,
                    requested_by=request.user,
                )
                leave.save(created_by_id=user_id)
                _audit(leave, request.user, TimeTrackingAuditAction.CREATE)
                notify_submitted(leave, user_id)
        except TimeTrackingError as exc:
            return _refused(exc)
        return Response(serialize([leave], workspace_id, user_id)[0], status=status.HTTP_201_CREATED)


class LeaveRequestReviewEndpoint(BaseAPIView):
    """``POST time/leave-requests/<id>/review/``."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, leave_id):
        workspace_id = _workspace_id(slug)
        try:
            # Before any lookup, so a non-admin learns nothing about the id.
            if not approvers.is_workspace_admin(workspace_id, request.user.id):
                raise refuse("forbidden", "Only workspace admins can review leave.", status.HTTP_403_FORBIDDEN)
            action = request.data.get("action")
            if action not in ("approve", "reject"):
                raise refuse("invalid_action", "action must be approve or reject.")
            review_note = parse_note(request.data.get("note", ""))
            with transaction.atomic():
                leave = locked_leave(workspace_id, leave_id)
                if leave.user_id == request.user.id:
                    raise refuse(
                        "cannot_review_own",
                        "Another workspace admin has to review your leave.",
                        status.HTTP_403_FORBIDDEN,
                    )
                if leave.status != LeaveStatus.PENDING:
                    raise refuse(
                        "already_reviewed", "This request is no longer waiting for review.", status.HTTP_409_CONFLICT
                    )
                before = leave_state(leave)
                if action == "approve":
                    if lock_member(workspace_id, leave.user_id) is None:
                        raise refuse(
                            "not_a_member",
                            "This person is no longer a member of the workspace. You can reject the request.",
                            status.HTTP_409_CONFLICT,
                        )
                    check_week_open(workspace_id, leave.user_id, leave.start_date, leave.end_date)
                    check_leave(
                        workspace_id,
                        leave.user_id,
                        leave.start_date,
                        leave.end_date,
                        leave.portion,
                        leave.minutes,
                        exclude_id=leave.pk,
                    )
                    leave.status = LeaveStatus.APPROVED
                else:
                    leave.status = LeaveStatus.REJECTED
                leave.reviewed_by = request.user
                leave.reviewed_at = timezone.now()
                leave.review_note = review_note
                leave.save()
                _audit(leave, request.user, TimeTrackingAuditAction.UPDATE, before=before)
                notify_reviewed(leave, request.user.id)
        except TimeTrackingError as exc:
            return _refused(exc)
        return Response(serialize([leave], workspace_id, request.user.id)[0], status=status.HTTP_200_OK)


class LeaveRequestWithdrawEndpoint(BaseAPIView):
    """``POST time/leave-requests/<id>/withdraw/``."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, leave_id):
        workspace_id = _workspace_id(slug)
        try:
            with transaction.atomic():
                # Someone else's leave is "not found", so the id tells nothing.
                leave = locked_leave(workspace_id, leave_id, owner_id=request.user.id)
                future = leave.start_date > local_today(workspace_tz(workspace_id))
                if not (leave.status == LeaveStatus.PENDING or (leave.status == LeaveStatus.APPROVED and future)):
                    raise refuse("not_withdrawable", "This leave can no longer be withdrawn.", status.HTTP_409_CONFLICT)
                if leave.status == LeaveStatus.APPROVED:
                    check_week_open(workspace_id, leave.user_id, leave.start_date, leave.end_date)
                before = leave_state(leave)
                if leave.status == LeaveStatus.PENDING:
                    # Nothing left to review: take back the notices no admin has opened yet.
                    Notification.objects.filter(
                        workspace_id=workspace_id,
                        entity_name=NOTIFICATION_ENTITY,
                        entity_identifier=leave.id,
                        sender="in_app:time_tracking:leave_submitted",
                        read_at__isnull=True,
                    ).delete()
                leave.status = LeaveStatus.WITHDRAWN
                leave.save()
                _audit(leave, request.user, TimeTrackingAuditAction.UPDATE, before=before)
        except TimeTrackingError as exc:
            return _refused(exc)
        return Response(serialize([leave], workspace_id, request.user.id)[0], status=status.HTTP_200_OK)
