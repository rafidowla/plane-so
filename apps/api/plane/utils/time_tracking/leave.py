# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: leave rules shared by direct recording and leave requests.

Every write runs inside one transaction and locks the person's membership row FIRST
(``lock_membership``), then the leave row. Timesheet review takes the same membership lock,
so a week cannot be approved and have its leave changed at the same moment.

``leave_type``, ``note`` and ``review_note`` are private to the person and workspace admins.
``serialize`` is only ever called for rows such a viewer may read, and notifications never
carry the type or the note.
"""

# Python imports
from datetime import date

# Django imports
from django.db import transaction
from django.db.models import Q

# Module imports
from plane.app.permissions import ROLE
from plane.db.models import (
    LeavePortion,
    LeaveStatus,
    MemberLeave,
    Notification,
    Timesheet,
    TimesheetStatus,
    User,
    WorkspaceMember,
)
from plane.utils.time_tracking import approvers
from plane.utils.time_tracking.entries import refuse
from plane.utils.time_tracking.limits import read_settings
from plane.utils.time_tracking.reporting import day_capacity
from plane.utils.time_tracking.tz import local_today, workspace_tz

MAX_NOTE = 500
HOURS_STEP = 30
# Checked whenever dates are set or changed; older rows outside them stay readable and deletable.
FIRST_DATE, LAST_DATE = date(2000, 1, 1), date(2100, 12, 31)
MAX_DAYS = 366
# Only these rows take up a date; rejected and withdrawn ones never conflict.
LIVE_STATUSES = (LeaveStatus.PENDING, LeaveStatus.APPROVED)
NOTIFICATION_ENTITY = "leave_request"


def lock_membership(workspace_id, user_id):
    """Lock the person's membership row, whatever their role is now."""
    list(
        WorkspaceMember.all_objects.select_for_update()
        .filter(workspace_id=workspace_id, member_id=user_id)
        .order_by("id")
        .values_list("id", flat=True)
    )


# ---------------------------------------------------------------------------
# Locked weeks
# ---------------------------------------------------------------------------


def approved_weeks(workspace_id, user_id):
    """``[(period_start, period_end)]`` the person's leave is frozen in (none if approval is off)."""
    if not read_settings(workspace_id).weekly_approval_enabled:
        return []
    return list(
        Timesheet.objects.filter(
            workspace_id=workspace_id, user_id=user_id, status=TimesheetStatus.APPROVED
        ).values_list("period_start", "period_end")
    )


def in_weeks(weeks, start, end):
    return any(first <= end and last >= start for first, last in weeks)


def check_week_open(workspace_id, user_id, start, end):
    if in_weeks(approved_weeks(workspace_id, user_id), start, end):
        refuse(
            "week_locked",
            "The timesheet for that week is already approved, so this leave cannot change.",
            409,
        )


# ---------------------------------------------------------------------------
# Shape, overlap and capacity
# ---------------------------------------------------------------------------


def check_shape(start, end, portion, minutes):
    if not (FIRST_DATE <= start <= LAST_DATE and FIRST_DATE <= end <= LAST_DATE):
        refuse("invalid_date", "Leave dates must be between the years 2000 and 2100.")
    if end < start:
        refuse("invalid_range", "end_date can't be before start_date.")
    if (end - start).days + 1 > MAX_DAYS:
        refuse("range_too_long", "One leave can cover at most 366 days. Split it into shorter ones.")
    if portion == LeavePortion.HALF.value and start != end:
        refuse("half_day_range", "A half day of leave must start and end on the same date.")
    if portion != LeavePortion.HOURS.value:
        if minutes is not None:
            refuse("invalid_minutes", "Only send minutes for leave in hours.")
        return
    if start != end:
        refuse("hours_range", "Leave in hours must start and end on the same date.")
    # bool is an int in Python, so rule it out first.
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0 or minutes % HOURS_STEP:
        refuse("invalid_minutes", "Leave in hours must be in steps of 30 minutes, and more than zero.")


def _live_rows(workspace_id, user_id, start, end, exclude_id):
    rows = MemberLeave.objects.filter(
        workspace_id=workspace_id,
        user_id=user_id,
        status__in=LIVE_STATUSES,
        start_date__lte=end,
        end_date__gte=start,
    )
    return rows.exclude(pk=exclude_id) if exclude_id else rows


def check_overlap(workspace_id, user_id, start, end, portion, exclude_id=None):
    """A full day conflicts with everything; half conflicts with full and half; hours with full."""
    rows = _live_rows(workspace_id, user_id, start, end, exclude_id)
    if portion == LeavePortion.HOURS.value:
        rows = rows.filter(portion=LeavePortion.FULL)
    elif portion == LeavePortion.HALF.value:
        rows = rows.exclude(portion=LeavePortion.HOURS)
    if rows.exists():
        refuse("overlap", "There is already leave on some of those dates.")


def check_capacity(workspace_id, user_id, day, portion, minutes, exclude_id=None):
    """Hours (plus a half day) on one date cannot exceed what that day expects."""
    if portion == LeavePortion.FULL.value:
        return
    rows = list(_live_rows(workspace_id, user_id, day, day, exclude_id).values_list("portion", "minutes"))
    taken = sum(m for p, m in rows if p == LeavePortion.HOURS.value)
    halves = sum(1 for p, _ in rows if p == LeavePortion.HALF.value)
    if portion == LeavePortion.HALF.value:
        if not taken:
            return  # a half day without any hours keeps its old behaviour
        halves += 1
        minutes = 0
    per_day, available = day_capacity(workspace_id, read_settings(workspace_id), user_id, day)
    if portion == LeavePortion.HOURS.value and available <= 0:
        refuse("no_expected_time", "No work time is expected on that day.")
    if taken + minutes + per_day / 2 * halves > available:
        refuse("exceeds_day", "That is more leave than the work time on that day.")


def check_leave(workspace_id, user_id, start, end, portion, minutes, exclude_id=None):
    check_shape(start, end, portion, minutes)
    check_overlap(workspace_id, user_id, start, end, portion, exclude_id)
    check_capacity(workspace_id, user_id, start, portion, minutes, exclude_id)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def leave_state(leave):
    """The audit snapshot."""
    return {
        "user_id": str(leave.user_id),
        "start_date": leave.start_date.isoformat(),
        "end_date": leave.end_date.isoformat(),
        "portion": leave.portion,
        "minutes": leave.minutes,
        "leave_type": leave.leave_type,
        "status": leave.status,
        "note": leave.note,
        "review_note": leave.review_note,
    }


def _id(value):
    return str(value) if value else None


def serialize(leaves, workspace_id, viewer_id):
    """API rows. Callers pass only rows the viewer may read in full (own, or workspace admin)."""
    leaves = list(leaves)
    is_admin = approvers.is_workspace_admin(workspace_id, viewer_id)
    today = local_today(workspace_tz(workspace_id))
    weeks = approved_weeks(workspace_id, viewer_id)
    user_ids = {i for leave in leaves for i in (leave.user_id, leave.reviewed_by_id) if i}
    names = dict(User.objects.filter(pk__in=user_ids).values_list("id", "display_name"))
    result = []
    for leave in leaves:
        own = leave.user_id == viewer_id
        pending = leave.status == LeaveStatus.PENDING
        upcoming = leave.status == LeaveStatus.APPROVED and leave.start_date > today
        locked = upcoming and in_weeks(weeks, leave.start_date, leave.end_date)
        withdrawable = pending or (upcoming and not locked)
        row_extra = {"withdraw_locked": locked} if own else {}
        result.append(
            {
                "id": str(leave.id),
                "user_id": str(leave.user_id),
                "display_name": names.get(leave.user_id) or "",
                "start_date": leave.start_date,
                "end_date": leave.end_date,
                "portion": leave.portion,
                "minutes": leave.minutes,
                "leave_type": leave.leave_type,
                "note": leave.note,
                "status": leave.status,
                "requested_by": _id(leave.requested_by_id),
                "reviewed_by": _id(leave.reviewed_by_id),
                "reviewed_by_name": (names.get(leave.reviewed_by_id) or "") if leave.reviewed_by_id else None,
                "reviewed_at": leave.reviewed_at,
                "review_note": leave.review_note,
                "created_by": _id(leave.created_by_id),
                "created_at": leave.created_at,
                "can_review": pending and is_admin and not own,
                "can_withdraw": own and withdrawable,
                **row_extra,
            }
        )
    return result


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def _notify(leave, receiver_ids, kind, title, actor_id, include_review_note=False):
    """In-app notifications, sent after commit. Never carries the leave type or the note."""
    receiver_ids = [r for r in receiver_ids if r]
    if not receiver_ids:
        return
    person_name = User.objects.filter(pk=leave.user_id).values_list("display_name", flat=True).first() or ""
    payload = {
        "kind": kind,
        "id": str(leave.id),
        "start_date": leave.start_date.isoformat(),
        "end_date": leave.end_date.isoformat(),
        "portion": leave.portion,
        "minutes": leave.minutes,
        "status": str(leave.status),
        "person_name": person_name,
    }
    if include_review_note:
        payload["review_note"] = leave.review_note
    # Web tabs from before this release read ``data.issue_activity.field`` without a check.
    issue_activity = dict.fromkeys(
        ("id", "verb", "field", "actor", "new_value", "old_value", "old_identifier", "new_identifier")
    )
    workspace_id, leave_id = leave.workspace_id, leave.id

    def send():
        Notification.objects.bulk_create(
            [
                Notification(
                    workspace_id=workspace_id,
                    project=None,
                    receiver_id=receiver_id,
                    triggered_by_id=actor_id,
                    entity_identifier=leave_id,
                    entity_name=NOTIFICATION_ENTITY,
                    sender=f"in_app:time_tracking:{kind}",
                    title=title.format(name=person_name),
                    data={"leave_request": payload, "issue_activity": issue_activity, "actor": str(actor_id)},
                )
                for receiver_id in receiver_ids
            ]
        )

    transaction.on_commit(send)


def notify_submitted(leave, actor_id):
    admins = (
        WorkspaceMember.objects.filter(
            workspace_id=leave.workspace_id, role=ROLE.ADMIN.value, is_active=True, member__is_bot=False
        )
        .exclude(Q(member_id=leave.user_id) | Q(member_id=actor_id))
        .values_list("member_id", flat=True)
    )
    _notify(leave, list(admins), "leave_submitted", "{name} asked for leave", actor_id)


def notify_reviewed(leave, actor_id):
    approved = leave.status == LeaveStatus.APPROVED
    _notify(
        leave,
        [leave.user_id],
        "leave_approved" if approved else "leave_rejected",
        "Your leave request was approved" if approved else "Your leave request was rejected",
        actor_id,
        include_review_note=True,
    )
