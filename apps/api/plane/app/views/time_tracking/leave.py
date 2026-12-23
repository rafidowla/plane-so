# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: time-tracking-v2 holidays/leave (PSR-122) — per-person leave, recorded directly.

* ``GET  time/leave/?user_id=&from=&to=&status=a,b`` — admins: everyone (filters optional);
  members: only their own (another ``user_id`` is a 403). Rows overlapping [from, to], newest
  first. ``status`` defaults to ``approved``.
* ``POST time/leave/`` ``{user_id, start_date, end_date, portion="full", minutes, leave_type,
  note=""}`` (Super Admins). The row is created ``approved``.
* ``PATCH`` / ``DELETE time/leave/<id>/`` (Super Admins), approved rows only, so nobody can
  approve a request through this route.

Requests and their review are in ``leave_requests``; the rules in
``plane.utils.time_tracking.leave``. Every write is audited; errors are ``{"error", "code"}``.
"""

# Python imports
import uuid

# Django imports
from django.db import transaction

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from plane.app.permissions import ROLE, allow_permission, allow_workspace_super_admin  # FORK: PSR-125
from plane.app.views.base import BaseAPIView
from plane.app.views.time_tracking.holidays import (
    parse_date,
    refuse,
    soft_delete,
)
from plane.db.models import (
    LeavePortion,
    LeaveStatus,
    LeaveType,
    MemberLeave,
    TimeTrackingAuditAction,
    TimeTrackingAuditTarget,
    Workspace,
    WorkspaceMember,
)
from plane.utils.time_tracking import audit
from plane.utils.time_tracking.leave import (
    MAX_NOTE,
    check_leave,
    check_week_open,
    leave_state,
    lock_membership,
    serialize,
)
from plane.utils.time_tracking.timer import TimeTrackingError

# One page is plenty for a workspace's leave; narrow with from/to/user_id beyond it.
MAX_LEAVE_ROWS = 5000


def parse_note(value, field="note"):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value.strip()) > MAX_NOTE or "\x00" in value:
        raise refuse("invalid_note", f"{field} must be text of at most {MAX_NOTE} characters.")
    return value.strip()


def parse_leave_portion(value):
    if value not in LeavePortion.values:
        raise refuse("invalid_portion", "portion must be full, half or hours.")
    return value


def parse_leave_type(value):
    if value not in LeaveType.values:
        raise refuse("invalid_leave_type", "Choose a leave type: vacation, sick, personal or other.")
    return value


def parse_statuses(raw, default):
    """``?status=a,b`` as a list, else ``default``."""
    if not raw:
        return default
    values = [v.strip() for v in raw.split(",") if v.strip()]
    if not values or any(v not in LeaveStatus.values for v in values):
        raise refuse("invalid_filter", "status must be pending, approved, rejected or withdrawn.")
    return values


def locked_leave(workspace_id, leave_id, owner_id=None):
    """Lock the person's membership row, then the leave row; 404 if there is no such leave.

    With ``owner_id``, another person's leave is the same 404.
    """
    rows = MemberLeave.objects.filter(workspace_id=workspace_id, pk=leave_id)
    if owner_id is not None:
        rows = rows.filter(user_id=owner_id)
    user_id = rows.values_list("user_id", flat=True).first()
    leave = None
    if user_id is not None:
        lock_membership(workspace_id, user_id)
        leave = rows.select_for_update().first()
    if leave is None:
        raise refuse("not_found", "Leave not found.", status.HTTP_404_NOT_FOUND)
    return leave


def lock_member(workspace_id, user_id):
    """Lock the person's membership row (serializes their leave writes); None if not internal."""
    return (
        WorkspaceMember.objects.select_for_update()
        .filter(workspace_id=workspace_id, member_id=user_id, is_active=True, role__gte=ROLE.MEMBER.value)
        .first()
    )


class MemberLeaveEndpoint(BaseAPIView):
    """``GET`` / ``POST time/leave/``."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.only("id").get(slug=slug)
        is_admin = WorkspaceMember.objects.filter(
            workspace_id=workspace.id, member=request.user, role=ROLE.ADMIN.value, is_active=True
        ).exists()
        params = request.query_params
        rows = MemberLeave.objects.filter(workspace_id=workspace.id)
        try:
            rows = rows.filter(status__in=parse_statuses(params.get("status"), [LeaveStatus.APPROVED]))
            raw_user = params.get("user_id")
            if raw_user:
                if not is_admin and str(raw_user).lower() != str(request.user.id):
                    raise refuse("forbidden_user", "You can only see your own leave.", status.HTTP_403_FORBIDDEN)
                try:
                    rows = rows.filter(user_id=uuid.UUID(str(raw_user)))
                except ValueError:
                    raise refuse("invalid_user", "user_id must be a user id.")
            elif not is_admin:
                rows = rows.filter(user_id=request.user.id)
            if params.get("from"):
                rows = rows.filter(end_date__gte=parse_date(params.get("from"), "from"))
            if params.get("to"):
                rows = rows.filter(start_date__lte=parse_date(params.get("to"), "to"))
        except TimeTrackingError as exc:
            return Response(exc.payload, status=exc.status_code)
        rows = rows.order_by("-start_date", "-created_at", "id")[:MAX_LEAVE_ROWS]
        return Response(serialize(rows, workspace.id, request.user.id), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    @allow_workspace_super_admin  # FORK: PSR-125
    def post(self, request, slug):
        workspace = Workspace.objects.only("id").get(slug=slug)
        data = request.data
        try:
            start = parse_date(data.get("start_date"), "start_date")
            end = parse_date(data.get("end_date"), "end_date")
            portion = parse_leave_portion(data.get("portion", LeavePortion.FULL.value))
            minutes = data.get("minutes")
            leave_type = parse_leave_type(data.get("leave_type", LeaveType.OTHER.value))
            note = parse_note(data.get("note", ""))
            try:
                user_id = uuid.UUID(str(data.get("user_id")))
            except ValueError:
                user_id = None
            with transaction.atomic():
                if user_id is None or lock_member(workspace.id, user_id) is None:
                    raise refuse("not_a_member", "Leave applies to active workspace members and admins only.")
                check_week_open(workspace.id, user_id, start, end)
                check_leave(workspace.id, user_id, start, end, portion, minutes)
                leave = MemberLeave(
                    workspace_id=workspace.id,
                    user_id=user_id,
                    start_date=start,
                    end_date=end,
                    portion=portion,
                    minutes=minutes,
                    leave_type=leave_type,
                    note=note,
                    status=LeaveStatus.APPROVED,
                    requested_by=request.user,
                )
                leave.save(created_by_id=request.user.id)
                audit.record(
                    workspace.id,
                    request.user,
                    TimeTrackingAuditTarget.LEAVE,
                    leave.id,
                    TimeTrackingAuditAction.CREATE,
                    after=leave_state(leave),
                )
        except TimeTrackingError as exc:
            return Response(exc.payload, status=exc.status_code)
        return Response(serialize([leave], workspace.id, request.user.id)[0], status=status.HTTP_201_CREATED)


class MemberLeaveDetailEndpoint(BaseAPIView):
    """``PATCH`` / ``DELETE time/leave/<id>/``."""

    @staticmethod
    def _leave(workspace_id, leave_id):
        """The row, locked (member first, then leave) and still editable here."""
        leave = locked_leave(workspace_id, leave_id)
        if leave.status != LeaveStatus.APPROVED:
            raise refuse("not_editable", "Only approved leave can be changed here.", status.HTTP_409_CONFLICT)
        check_week_open(workspace_id, leave.user_id, leave.start_date, leave.end_date)
        return leave

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    @allow_workspace_super_admin  # FORK: PSR-125
    def patch(self, request, slug, leave_id):
        workspace = Workspace.objects.only("id").get(slug=slug)
        data = request.data
        try:
            with transaction.atomic():
                leave = self._leave(workspace.id, leave_id)
                before = leave_state(leave)
                shape = (leave.start_date, leave.end_date, leave.portion, leave.minutes)
                if "start_date" in data:
                    leave.start_date = parse_date(data.get("start_date"), "start_date")
                if "end_date" in data:
                    leave.end_date = parse_date(data.get("end_date"), "end_date")
                if "portion" in data:
                    leave.portion = parse_leave_portion(data.get("portion"))
                    if leave.portion != LeavePortion.HOURS:
                        leave.minutes = None
                if "minutes" in data:
                    leave.minutes = data.get("minutes")
                if "leave_type" in data:
                    leave.leave_type = parse_leave_type(data.get("leave_type"))
                if "note" in data:
                    leave.note = parse_note(data.get("note"))
                # A type or note edit is not re-judged against today's calendar.
                if (leave.start_date, leave.end_date, leave.portion, leave.minutes) != shape:
                    check_week_open(workspace.id, leave.user_id, leave.start_date, leave.end_date)
                    check_leave(
                        workspace.id,
                        leave.user_id,
                        leave.start_date,
                        leave.end_date,
                        leave.portion,
                        leave.minutes,
                        exclude_id=leave.pk,
                    )
                after = leave_state(leave)
                if after != before:
                    leave.save()
                    audit.record(
                        workspace.id,
                        request.user,
                        TimeTrackingAuditTarget.LEAVE,
                        leave.id,
                        TimeTrackingAuditAction.UPDATE,
                        before=before,
                        after=after,
                    )
        except TimeTrackingError as exc:
            return Response(exc.payload, status=exc.status_code)
        return Response(serialize([leave], workspace.id, request.user.id)[0], status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    @allow_workspace_super_admin  # FORK: PSR-125
    def delete(self, request, slug, leave_id):
        workspace = Workspace.objects.only("id").get(slug=slug)
        try:
            with transaction.atomic():
                leave = self._leave(workspace.id, leave_id)
                before = leave_state(leave)
                soft_delete(MemberLeave.objects.filter(pk=leave.pk))
                audit.record(
                    workspace.id,
                    request.user,
                    TimeTrackingAuditTarget.LEAVE,
                    leave.id,
                    TimeTrackingAuditAction.DELETE,
                    before=before,
                )
        except TimeTrackingError as exc:
            return Response(exc.payload, status=exc.status_code)
        return Response(status=status.HTTP_204_NO_CONTENT)
