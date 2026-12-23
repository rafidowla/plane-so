# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: leave types, part-day hours, leave requests, their notifications and migration 0141."""

import importlib
import threading
import time
import uuid
from datetime import date

import pytest
from django.apps import apps
from django.db import connection, models, transaction
from django.db.migrations.state import ProjectState
from freezegun import freeze_time

from plane.db.models import (
    MemberLeave,
    Notification,
    TimeTrackingSetting,
    Timesheet,
    TimesheetStatus,
    Workspace,
    WorkspaceMember,
)
from plane.utils.time_tracking.days_off import days_off_many
from plane.utils.time_tracking.leave import lock_membership

from .test_time_tracking_holidays_leave import (
    add_holiday,
    add_leave,
    audits,
    call,
    code,
    make_calendar,
    one_person_expected,
)
from .time_tracking_s2_support import _load_urlconf, client_for, join, make_user, utc, ws_url  # noqa: F401
from .time_tracking_s5_support import AFTER_RANGE, H, OCT, report, set_capacity, set_tracking

pytestmark = [pytest.mark.contract, pytest.mark.django_db]

DAY = 8 * H
FULL_RANGE = 5 * DAY  # 1-7 Oct 2026 has five working days
NOTE = "Private medical note"
REVIEW_NOTE = "Secret review words"
BEFORE_LEAVE = utc(2026, 10, 1, 6, 0)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def people(s):
    """One of each role; ``admin`` is a plain workspace admin, ``s["user"]`` the Super Admin."""
    w = s["workspace"]
    out = {
        "super": s["user"],
        "admin": make_user(w, 20, "Admin"),
        "member": make_user(w, 15, "Mem"),
        "lead": make_user(w, 15, "Lead"),
        "guest": make_user(w, 5, "Guest"),
        "outsider": make_user(w, None, "Out"),
    }
    other = Workspace.objects.create(name="Other", slug=f"other-{uuid.uuid4().hex[:8]}", owner=out["outsider"])
    WorkspaceMember.objects.create(workspace=other, member=out["outsider"], role=20, is_active=True)
    out["other_slug"] = other.slug
    join(s["project"], out["lead"], 20)
    join(s["project"], out["member"], 15)
    return out


def ask(user, s, start=None, end=None, portion="full", minutes=None, leave_type="vacation", expect=201, **extra):
    start = start or OCT[5]
    body = {
        "start_date": str(start),
        "end_date": str(end or start),
        "portion": portion,
        "leave_type": leave_type,
        **extra,
    }
    if minutes is not None:
        body["minutes"] = minutes
    return call(user, "post", s, "time/leave-requests/", body, expect)


def review(user, s, leave_id, action="approve", expect=200, **extra):
    return call(user, "post", s, f"time/leave-requests/{leave_id}/review/", {"action": action, **extra}, expect)


def withdraw(user, s, leave_id, expect=200):
    return call(user, "post", s, f"time/leave-requests/{leave_id}/withdraw/", {}, expect)


def hours(s, user, day, minutes, expect=201):
    """Direct (approved) hours leave."""
    body = {
        "user_id": str(user.id),
        "start_date": str(day),
        "end_date": str(day),
        "portion": "hours",
        "minutes": minutes,
    }
    return call(s["user"], "post", s, "time/leave/", body, expect)


def expected(s, user):
    return one_person_expected(s, user)["tiles"]["expected_minutes"]


def weekly_approval(s, on=True):
    TimeTrackingSetting.objects.update_or_create(workspace=s["workspace"], defaults={"weekly_approval_enabled": on})


def timesheet(s, user, start=OCT[5], end=OCT[11], status=TimesheetStatus.APPROVED):
    return Timesheet.objects.create(
        workspace=s["workspace"], user=user, period_start=start, period_end=end, status=status
    )


# ---------------------------------------------------------------------------
# migration
# ---------------------------------------------------------------------------


def test_migration_0141_keeps_old_leave_approved_and_reverses_safely(s2):
    migration = importlib.import_module("plane.db.migrations.0141_time_leave_requests").Migration(
        "0141_time_leave_requests", "db"
    )
    user = make_user(s2["workspace"], 15, "Old")
    base = {"workspace": s2["workspace"], "user": user}
    rows = {
        "approved": MemberLeave.objects.create(**base, start_date=OCT[5], end_date=OCT[6], status="approved"),
        "pending": MemberLeave.objects.create(**base, start_date=OCT[7], end_date=OCT[7]),
        "hours": MemberLeave.objects.create(
            **base, start_date=OCT[8], end_date=OCT[8], portion="hours", minutes=60, status="approved"
        ),
    }
    assert rows["pending"].status == "pending"  # the default can never approve by accident

    before = ProjectState.from_apps(apps)
    before.remove_constraint("db", "memberleave", "member_leave_hours_shape")
    before.alter_field(
        "db",
        "memberleave",
        "portion",
        models.CharField(max_length=4, choices=[("full", "Full"), ("half", "Half")], default="full"),
        True,
    )
    for name in ("leave_type", "minutes", "requested_by", "review_note", "reviewed_at", "reviewed_by", "status"):
        before.remove_field("db", "memberleave", name)

    def raw(sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            return cursor.fetchall() if cursor.description else None

    raw("SET CONSTRAINTS ALL IMMEDIATE")
    with connection.schema_editor() as editor:
        migration.unapply(before.clone(), editor)
    old = {str(r[0]): r[1:] for r in raw("SELECT id, portion, deleted_at FROM member_leaves")}
    assert old[str(rows["approved"].id)] == ("full", None)
    # an old app must not count a request or an hours row as a whole day off
    assert old[str(rows["pending"].id)][1] is not None
    assert old[str(rows["hours"].id)][0] == "full" and old[str(rows["hours"].id)][1] is not None

    raw("SET CONSTRAINTS ALL IMMEDIATE")
    with connection.schema_editor() as editor:
        migration.apply(before.clone(), editor)
    new = raw("SELECT status, leave_type, minutes, review_note, requested_by_id FROM member_leaves")
    assert new == [("approved", "other", None, "", None)] * 3


# ---------------------------------------------------------------------------
# asking
# ---------------------------------------------------------------------------


class TestRequest:
    def test_who_can_ask(self, s2):
        p = people(s2)
        for name in ("super", "admin", "member", "lead"):
            r = ask(p[name], s2)
            assert r.data["user_id"] == str(p[name].id) and r.data["status"] == "pending"
            assert r.data["requested_by"] == str(p[name].id) and r.data["reviewed_by"] is None
        ask(p["guest"], s2, expect=403)
        ask(p["outsider"], s2, expect=403)

    def test_only_for_yourself(self, s2):
        p = people(s2)
        for name in ("super", "admin", "member"):
            r = ask(p[name], s2, expect=403, user_id=str(p["lead"].id))
            assert code(r) == "forbidden_user"
        ask(p["member"], s2, user_id=str(p["member"].id))

    def test_shape(self, s2):
        p = people(s2)
        r = ask(p["member"], s2, portion="hours", minutes=90, leave_type="sick", note="  Flu  ")
        assert (r.data["portion"], r.data["minutes"], r.data["leave_type"], r.data["note"]) == (
            "hours",
            90,
            "sick",
            "Flu",
        )
        assert r.data["can_review"] is False and r.data["can_withdraw"] is True
        assert r.data["review_note"] == "" and r.data["reviewed_by_name"] is None
        row = audits(s2, "leave")[0]
        assert row.action == "create" and row.after["status"] == "pending" and row.after["minutes"] == 90

    @pytest.mark.parametrize(
        "body, error",
        [
            ({"leave_type": None}, "invalid_leave_type"),
            ({"leave_type": "holiday"}, "invalid_leave_type"),
            ({"portion": "quarter"}, "invalid_portion"),
            ({"end_date": "2026-10-02"}, "invalid_range"),
            ({"portion": "half", "end_date": "2026-10-06"}, "half_day_range"),
            ({"portion": "hours", "minutes": 60, "end_date": "2026-10-06"}, "hours_range"),
            ({"portion": "hours"}, "invalid_minutes"),
            ({"portion": "hours", "minutes": 0}, "invalid_minutes"),
            ({"portion": "hours", "minutes": -30}, "invalid_minutes"),
            ({"portion": "hours", "minutes": 45}, "invalid_minutes"),
            ({"portion": "hours", "minutes": "60"}, "invalid_minutes"),
            ({"portion": "hours", "minutes": True}, "invalid_minutes"),
            ({"portion": "full", "minutes": 60}, "invalid_minutes"),
            ({"note": "x" * 501}, "invalid_note"),
            ({"start_date": "soon"}, "invalid_date"),
        ],
    )
    def test_bad_input(self, s2, body, error):
        m = make_user(s2["workspace"], 15, "M")
        data = {"start_date": "2026-10-05", "end_date": "2026-10-05", "leave_type": "sick", **body}
        r = call(m, "post", s2, "time/leave-requests/", data, 400)
        assert code(r) == error
        assert not MemberLeave.objects.exists()

    def test_past_dates_are_allowed(self, s2):
        ask(make_user(s2["workspace"], 15, "M"), s2, date(2020, 1, 6), leave_type="sick")


# ---------------------------------------------------------------------------
# conflicts and capacity
# ---------------------------------------------------------------------------


class TestConflictsAndCapacity:
    def test_hours_share_a_date_up_to_the_day(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        ask(m, s2, portion="hours", minutes=300)
        ask(m, s2, portion="hours", minutes=180)
        assert code(ask(m, s2, portion="hours", minutes=30, expect=400)) == "exceeds_day"

    def test_hours_and_one_half_day(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        ask(m, s2, portion="hours", minutes=270)
        assert code(ask(m, s2, portion="half", expect=400)) == "exceeds_day"
        ask(m, s2, OCT[6], portion="half")
        assert code(ask(m, s2, OCT[6], portion="hours", minutes=270, expect=400)) == "exceeds_day"
        ask(m, s2, OCT[6], portion="hours", minutes=240)

    def test_full_and_half_conflicts(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        ask(m, s2)
        for portion, minutes in (("full", None), ("half", None), ("hours", 60)):
            assert code(ask(m, s2, portion=portion, minutes=minutes, expect=400)) == "overlap"
        ask(m, s2, OCT[6], portion="half")
        assert code(ask(m, s2, OCT[6], portion="half", expect=400)) == "overlap"
        assert code(ask(m, s2, OCT[6], expect=400)) == "overlap"
        ask(m, s2, OCT[7], portion="hours", minutes=60)
        assert code(ask(m, s2, OCT[7], OCT[8], expect=400)) == "overlap"

    def test_rejected_and_withdrawn_never_conflict(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        review(s2["user"], s2, ask(m, s2).data["id"], "reject")
        withdraw(m, s2, ask(m, s2, OCT[5]).data["id"])
        ask(m, s2)

    def test_days_with_no_expected_time(self, s2):
        cal = make_calendar(s2)
        add_holiday(s2, cal, OCT[6])
        m = make_user(s2["workspace"], 15, "M")
        for day in (OCT[3], OCT[6]):  # a Saturday and a holiday
            assert code(ask(m, s2, day, portion="hours", minutes=60, expect=400)) == "no_expected_time"
        set_tracking(s2, m, False, OCT[7])
        assert code(ask(m, s2, OCT[7], portion="hours", minutes=60, expect=400)) == "no_expected_time"

    def test_half_holiday_and_personal_hours(self, s2):
        cal = make_calendar(s2)
        add_holiday(s2, cal, OCT[5], "Half", "half")
        m = make_user(s2["workspace"], 15, "M")
        assert code(ask(m, s2, portion="hours", minutes=270, expect=400)) == "exceeds_day"
        ask(m, s2, portion="hours", minutes=240)
        part_time = make_user(s2["workspace"], 15, "P")
        set_capacity(s2, part_time, 1200)  # 4h a day
        assert code(ask(part_time, s2, OCT[6], portion="hours", minutes=270, expect=400)) == "exceeds_day"
        ask(part_time, s2, OCT[6], portion="hours", minutes=240)


# ---------------------------------------------------------------------------
# maths
# ---------------------------------------------------------------------------


class TestExpected:
    def test_only_approved_leave_counts(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        full = ask(m, s2).data
        part = ask(m, s2, OCT[6], portion="hours", minutes=90).data
        assert expected(s2, m) == FULL_RANGE
        review(s2["user"], s2, full["id"])
        review(s2["user"], s2, part["id"], "reject")
        assert expected(s2, m) == FULL_RANGE - DAY
        withdraw_at = utc(2026, 10, 1, 6, 0)
        with freeze_time(withdraw_at):
            withdraw(m, s2, full["id"])
        assert expected(s2, m) == FULL_RANGE

    def test_hours(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        hours(s2, m, OCT[5], 90)
        hours(s2, m, OCT[5], 30)
        data = one_person_expected(s2, m)
        assert data["tiles"]["expected_minutes"] == FULL_RANGE - 120
        assert data["tiles"]["off_minutes"] == 120
        assert data["user"]["days_off"] == [
            {"date": OCT[5], "kind": "leave", "portion": "hours", "label": "Leave", "minutes": 120}
        ]
        with freeze_time(AFTER_RANGE):
            r = client_for(m).get(ws_url(s2, "time/timesheet/?week_start=2026-10-05"))
        day = next(d for d in r.data["days"] if str(d["date"]) == "2026-10-05")
        assert day["expected_minutes"] == DAY - 120 and day["off"]["minutes"] == 120

    def test_half_day_plus_hours(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        add_leave(s2, m, OCT[5], portion="half")
        hours(s2, m, OCT[5], 120)
        data = one_person_expected(s2, m)
        assert data["tiles"]["expected_minutes"] == FULL_RANGE - DAY // 2 - 120
        assert data["user"]["days_off"][0]["portion"] == "half" and data["user"]["days_off"][0]["minutes"] == 120

    def test_a_later_holiday_never_takes_a_day_below_zero(self, s2):
        cal = make_calendar(s2)
        m = make_user(s2["workspace"], 15, "M")
        hours(s2, m, OCT[5], 360)
        add_holiday(s2, cal, OCT[5], "Half", "half")
        data = one_person_expected(s2, m)
        assert data["tiles"]["expected_minutes"] == FULL_RANGE - DAY
        assert data["tiles"]["off_minutes"] == DAY

    def test_hours_use_personal_hours(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        set_capacity(s2, m, 1200)
        hours(s2, m, OCT[5], 60)
        assert expected(s2, m) == 5 * 240 - 60


# ---------------------------------------------------------------------------
# review and withdraw
# ---------------------------------------------------------------------------


class TestReview:
    def test_who_can_review(self, s2):
        p = people(s2)
        leave = ask(p["member"], s2).data
        for name in ("member", "lead", "guest", "outsider"):
            review(p[name], s2, leave["id"], expect=403)
        r = review(p["admin"], s2, leave["id"], note=" Fine ")
        assert r.data["status"] == "approved" and r.data["review_note"] == "Fine"
        assert r.data["reviewed_by"] == str(p["admin"].id)
        assert r.data["reviewed_by_name"] == p["admin"].display_name and r.data["reviewed_at"]
        assert r.data["can_review"] is False
        rows = audits(s2, "leave")
        assert rows[-1].action == "update" and rows[-1].actor_id == p["admin"].id
        assert rows[-1].before["status"] == "pending" and rows[-1].after["status"] == "approved"

    @pytest.mark.parametrize("who", ["super", "admin"])
    def test_never_your_own(self, s2, who):
        p = people(s2)
        leave = ask(p[who], s2).data
        assert code(review(p[who], s2, leave["id"], expect=403)) == "cannot_review_own"
        # also when somebody else filed it
        MemberLeave.objects.filter(pk=leave["id"]).update(requested_by=p["lead"])
        assert code(review(p[who], s2, leave["id"], "reject", expect=403)) == "cannot_review_own"

    def test_bad_action_unknown_and_other_workspace(self, s2):
        p = people(s2)
        leave = ask(p["member"], s2).data
        assert code(review(p["admin"], s2, leave["id"], "cancel", expect=400)) == "invalid_action"
        assert code(review(p["admin"], s2, uuid.uuid4(), expect=404)) == "not_found"
        elsewhere = client_for(p["outsider"]).post(
            f"/api/workspaces/{p['other_slug']}/time/leave-requests/{leave['id']}/review/",
            {"action": "approve"},
            format="json",
        )
        assert elsewhere.status_code == 404
        assert MemberLeave.objects.get(pk=leave["id"]).status == "pending"

    def test_only_pending(self, s2):
        p = people(s2)
        leave = ask(p["member"], s2).data
        review(p["admin"], s2, leave["id"], "reject")
        assert code(review(p["super"], s2, leave["id"], expect=409)) == "already_reviewed"

    def test_approval_checks_capacity_again(self, s2):
        cal = make_calendar(s2)
        m = make_user(s2["workspace"], 15, "M")
        leave = ask(m, s2, portion="hours", minutes=300).data
        add_holiday(s2, cal, OCT[5], "Half", "half")
        assert code(review(s2["user"], s2, leave["id"], expect=400)) == "exceeds_day"
        review(s2["user"], s2, leave["id"], "reject")

    def test_approval_checks_overlap_again(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        leave = ask(m, s2).data
        MemberLeave.objects.create(
            workspace=s2["workspace"], user=m, start_date=OCT[5], end_date=OCT[5], status="approved"
        )
        assert code(review(s2["user"], s2, leave["id"], expect=400)) == "overlap"


class TestWithdraw:
    def test_only_the_person(self, s2):
        p = people(s2)
        leave = ask(p["member"], s2).data
        unknown = withdraw(p["member"], s2, uuid.uuid4(), expect=404).json()
        for name in ("super", "admin", "lead"):
            # someone else's id looks exactly like an unknown one
            assert withdraw(p[name], s2, leave["id"], expect=404).json() == unknown
        withdraw(p["guest"], s2, leave["id"], expect=403)
        withdraw(p["outsider"], s2, leave["id"], expect=403)
        r = withdraw(p["member"], s2, leave["id"])
        assert r.data["status"] == "withdrawn" and r.data["can_withdraw"] is False
        assert audits(s2, "leave")[-1].after["status"] == "withdrawn"
        assert code(withdraw(p["member"], s2, leave["id"], expect=409)) == "not_withdrawable"

    def test_pending_any_time(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        withdraw(m, s2, ask(m, s2, date(2020, 1, 6)).data["id"])

    def test_rejected(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        leave = ask(m, s2).data
        review(s2["user"], s2, leave["id"], "reject")
        assert code(withdraw(m, s2, leave["id"], expect=409)) == "not_withdrawable"

    def test_approved_only_before_it_starts_in_the_workspace_zone(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        leave = ask(m, s2).data  # 5 Oct
        review(s2["user"], s2, leave["id"])
        # 4 Oct 19:00 UTC is already 5 Oct in Dhaka.
        for now in (utc(2026, 10, 4, 19, 0), utc(2026, 10, 9, 6, 0)):
            with freeze_time(now):
                assert code(withdraw(m, s2, leave["id"], expect=409)) == "not_withdrawable"
                mine = call(m, "get", s2, "time/leave-requests/", None, 200).data["results"]
                assert mine[0]["can_withdraw"] is False
        with freeze_time(utc(2026, 10, 4, 17, 0)):
            mine = call(m, "get", s2, "time/leave-requests/", None, 200).data["results"]
            assert mine[0]["can_withdraw"] is True
            withdraw(m, s2, leave["id"])


# ---------------------------------------------------------------------------
# locked weeks
# ---------------------------------------------------------------------------


class TestLockedWeek:
    def _locked(self, s2):
        """Weekly approval on, the week of 5 Oct approved for the member."""
        m = make_user(s2["workspace"], 15, "M")
        weekly_approval(s2)
        timesheet(s2, m)
        return m

    def test_nothing_new_in_an_approved_week(self, s2):
        m = self._locked(s2)
        assert code(ask(m, s2, expect=409)) == "week_locked"
        assert code(ask(m, s2, OCT[2], OCT[5], expect=409)) == "week_locked"
        assert code(hours(s2, m, OCT[6], 60, expect=409)) == "week_locked"
        assert code(add_leave(s2, m, OCT[11], expect=409)) == "week_locked"
        ask(m, s2, OCT[2])
        ask(m, s2, OCT[12])

    def test_super_admin_cannot_edit_or_delete(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        inside = add_leave(s2, m, OCT[5], note="a").data
        outside = add_leave(s2, m, OCT[2]).data
        weekly_approval(s2)
        timesheet(s2, m)
        url = f"time/leave/{inside['id']}/"
        assert code(call(s2["user"], "patch", s2, url, {"note": "b"}, 409)) == "week_locked"
        moved = {"start_date": str(OCT[1]), "end_date": str(OCT[1])}
        assert code(call(s2["user"], "patch", s2, url, moved, 409)) == "week_locked"  # old dates
        assert code(call(s2["user"], "delete", s2, url, None, 409)) == "week_locked"
        into = {"start_date": str(OCT[6]), "end_date": str(OCT[6])}
        url = f"time/leave/{outside['id']}/"
        assert code(call(s2["user"], "patch", s2, url, into, 409)) == "week_locked"  # new dates
        assert str(MemberLeave.objects.get(pk=outside["id"]).start_date) == "2026-10-02"

    def test_pending_can_still_be_rejected_or_withdrawn_but_not_approved(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        first, second = ask(m, s2).data, ask(m, s2, OCT[6]).data
        weekly_approval(s2)
        timesheet(s2, m)
        assert code(review(s2["user"], s2, first["id"], expect=409)) == "week_locked"
        review(s2["user"], s2, first["id"], "reject")
        withdraw(m, s2, second["id"])

    def test_approved_future_leave_cannot_be_withdrawn(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        leave = add_leave(s2, m, OCT[5]).data
        weekly_approval(s2)
        timesheet(s2, m)
        with freeze_time(BEFORE_LEAVE):
            mine = call(m, "get", s2, "time/leave-requests/", None, 200).data["results"]
            assert mine[0]["can_withdraw"] is False
            assert mine[0]["withdraw_locked"] is True
            assert code(withdraw(m, s2, leave["id"], expect=409)) == "week_locked"

    def test_withdraw_locked_only_for_own_upcoming_approved_leave(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        add_leave(s2, m, OCT[5])
        add_leave(s2, m, OCT[12])
        ask(m, s2, OCT[6])  # still pending
        weekly_approval(s2)
        timesheet(s2, m)
        with freeze_time(BEFORE_LEAVE):
            mine = call(m, "get", s2, "time/leave-requests/", None, 200).data["results"]
            locked = {str(r["start_date"]): r["withdraw_locked"] for r in mine}
            assert locked == {str(OCT[5]): True, str(OCT[6]): False, str(OCT[12]): False}
            others = call(s2["user"], "get", s2, "time/leave/", None, 200).data
            assert others and all("withdraw_locked" not in r for r in others)
        # once it has started there is nothing to explain
        with freeze_time(utc(2026, 10, 9, 6, 0)):
            mine = call(m, "get", s2, "time/leave-requests/", None, 200).data["results"]
            assert not any(r["withdraw_locked"] for r in mine)

    def test_no_lock_when_weekly_approval_is_off_or_not_approved(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        timesheet(s2, m)
        weekly_approval(s2, False)
        ask(m, s2)
        weekly_approval(s2)
        timesheet(s2, m, OCT[12], date(2026, 10, 18), TimesheetStatus.SUBMITTED)
        ask(m, s2, OCT[12])

    def test_the_review_route_still_locks_the_week(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        weekly_approval(s2)
        sheet = timesheet(s2, m, status=TimesheetStatus.SUBMITTED)
        r = call(s2["user"], "post", s2, f"timesheets/{sheet.id}/review/", {"action": "approve"}, 200)
        assert r.data["status"] == "approved"
        assert code(ask(m, s2, expect=409)) == "week_locked"


# ---------------------------------------------------------------------------
# direct recording and lists
# ---------------------------------------------------------------------------


class TestDirectRecording:
    def test_creates_approved_rows(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        r = add_leave(s2, m, OCT[5])
        assert r.data["status"] == "approved" and r.data["leave_type"] == "other"
        assert r.data["requested_by"] == str(s2["user"].id) and r.data["minutes"] is None
        assert r.data["can_review"] is False and r.data["can_withdraw"] is False

    def test_patch_hours_and_type(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        leave = hours(s2, m, OCT[5], 120).data
        url = f"time/leave/{leave['id']}/"
        r = call(s2["user"], "patch", s2, url, {"minutes": 480, "leave_type": "sick"}, 200)
        assert r.data["minutes"] == 480 and r.data["leave_type"] == "sick"
        assert code(call(s2["user"], "patch", s2, url, {"minutes": 510}, 400)) == "exceeds_day"
        r = call(s2["user"], "patch", s2, url, {"portion": "full"}, 200)
        assert r.data["portion"] == "full" and r.data["minutes"] is None
        assert code(call(s2["user"], "patch", s2, url, {"leave_type": "x"}, 400)) == "invalid_leave_type"

    def test_note_edit_is_not_refused_by_a_later_holiday(self, s2):
        cal = make_calendar(s2)
        m = make_user(s2["workspace"], 15, "M")
        leave = hours(s2, m, OCT[5], 480).data
        add_holiday(s2, cal, OCT[5])
        call(s2["user"], "patch", s2, f"time/leave/{leave['id']}/", {"note": "ok"}, 200)

    @pytest.mark.parametrize("state", ["pending", "rejected", "withdrawn"])
    def test_rows_that_are_not_approved_cannot_be_edited(self, s2, state):
        m = make_user(s2["workspace"], 15, "M")
        leave = ask(m, s2).data
        MemberLeave.objects.filter(pk=leave["id"]).update(status=state)
        url = f"time/leave/{leave['id']}/"
        assert code(call(s2["user"], "patch", s2, url, {"note": "x"}, 409)) == "not_editable"
        assert code(call(s2["user"], "delete", s2, url, None, 409)) == "not_editable"
        assert MemberLeave.objects.get(pk=leave["id"]).status == state

    def test_only_super_admins(self, s2):
        p = people(s2)
        leave = add_leave(s2, p["member"], OCT[5]).data
        body = {"user_id": str(p["member"].id), "start_date": str(OCT[6]), "end_date": str(OCT[6])}
        for name in ("admin", "member", "lead", "guest", "outsider"):
            call(p[name], "post", s2, "time/leave/", body, 403)
            call(p[name], "patch", s2, f"time/leave/{leave['id']}/", {"note": "x"}, 403)
            call(p[name], "delete", s2, f"time/leave/{leave['id']}/", None, 403)

    def test_status_filter(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        add_leave(s2, m, OCT[5])
        ask(m, s2, OCT[6])
        review(s2["user"], s2, ask(m, s2, OCT[7]).data["id"], "reject")

        def statuses(query):
            return sorted(r["status"] for r in call(m, "get", s2, f"time/leave/{query}", None, 200).data)

        assert statuses("") == ["approved"]
        assert statuses("?status=pending,rejected") == ["pending", "rejected"]
        assert code(call(m, "get", s2, "time/leave/?status=all", None, 400)) == "invalid_filter"


class TestRequestLists:
    def test_mine(self, s2):
        p = people(s2)
        first = ask(p["member"], s2).data
        with freeze_time(utc(2030, 1, 1, 6, 0)):
            second = ask(p["member"], s2, OCT[1]).data
        ask(p["lead"], s2)
        review(p["admin"], s2, first["id"])
        data = call(p["member"], "get", s2, "time/leave-requests/", None, 200).data
        assert [r["id"] for r in data["results"]] == [second["id"], first["id"]]
        assert data["count"] == 2 and data["pending_count"] == 1
        data = call(p["member"], "get", s2, "time/leave-requests/?scope=mine&status=approved", None, 200).data
        assert [r["id"] for r in data["results"]] == [first["id"]] and data["pending_count"] == 1
        call(p["guest"], "get", s2, "time/leave-requests/", None, 403)
        call(p["outsider"], "get", s2, "time/leave-requests/", None, 403)

    def test_review_queue(self, s2):
        p = people(s2)
        first = ask(p["member"], s2).data
        with freeze_time(utc(2030, 1, 1, 6, 0)):
            second = ask(p["lead"], s2).data
        ask(p["admin"], s2)
        for name in ("member", "lead", "guest", "outsider"):
            call(p[name], "get", s2, "time/leave-requests/?scope=review", None, 403)
        data = call(p["admin"], "get", s2, "time/leave-requests/?scope=review", None, 200).data
        assert [r["id"] for r in data["results"]] == [first["id"], second["id"]]
        assert data["count"] == 2 and data["pending_count"] == 2
        assert all(r["can_review"] and not r["can_withdraw"] for r in data["results"])
        page = call(p["admin"], "get", s2, "time/leave-requests/?scope=review&limit=1&offset=1", None, 200).data
        assert [r["id"] for r in page["results"]] == [second["id"]] and page["count"] == 2
        call(p["admin"], "get", s2, "time/leave-requests/?scope=review&limit=x", None, 400)
        call(p["admin"], "get", s2, "time/leave-requests/?scope=all", None, 400)


# ---------------------------------------------------------------------------
# privacy
# ---------------------------------------------------------------------------


class TestPrivacy:
    def _world(self, s2):
        p = people(s2)
        leave = ask(p["member"], s2, leave_type="sick", note=NOTE).data
        review(p["admin"], s2, leave["id"], note=REVIEW_NOTE)
        return p, leave

    @staticmethod
    def _clean(response):
        text = str(response.data)
        assert NOTE not in text and REVIEW_NOTE not in text and "sick" not in text and "leave_type" not in text

    def test_project_admin_sees_only_leave(self, s2):
        p, _ = self._world(s2)
        with freeze_time(AFTER_RANGE):
            team = report(p["lead"], s2)
            one = report(p["lead"], s2, user=p["member"].id)
            week = client_for(p["lead"]).get(
                ws_url(s2, f"time/timesheet/?week_start=2026-10-05&user_id={p['member'].id}")
            )
            csv = client_for(p["lead"]).get(ws_url(s2, "time/report.csv?from=2026-10-01&to=2026-10-07"))
        assert week.status_code == 200 and csv.status_code == 200
        assert [d["label"] for d in one["user"]["days_off"]] == ["Leave"]
        for text in (str(team), str(one), str(week.data), csv.getvalue().decode()):
            assert NOTE not in text and REVIEW_NOTE not in text and "sick" not in text

    def test_other_people_cannot_read_the_rows(self, s2):
        p, leave = self._world(s2)
        for name in ("lead", "guest", "outsider"):
            r = client_for(p[name]).get(ws_url(s2, f"time/leave/?user_id={p['member'].id}"))
            assert r.status_code == 403
            review(p[name], s2, leave["id"], expect=403)
        assert call(p["lead"], "get", s2, "time/leave/", None, 200).data == []
        self._clean(call(p["lead"], "get", s2, "time/leave-requests/", None, 200))
        for name in ("member", "admin", "super"):
            rows = call(p[name], "get", s2, f"time/leave/?user_id={p['member'].id}", None, 200).data
            assert (rows[0]["leave_type"], rows[0]["note"], rows[0]["review_note"]) == ("sick", NOTE, REVIEW_NOTE)

    def test_audit_log_is_super_admin_only(self, s2):
        p, _ = self._world(s2)
        for name in ("admin", "member", "lead", "guest", "outsider"):
            r = client_for(p[name]).get(ws_url(s2, "audit-log/"))
            assert r.status_code in (403, 404)

    def test_a_former_admin_loses_access(self, s2):
        p, _ = self._world(s2)
        WorkspaceMember.objects.filter(workspace=s2["workspace"], member=p["admin"]).update(role=15)
        call(p["admin"], "get", s2, f"time/leave/?user_id={p['member'].id}", None, 403)
        call(p["admin"], "get", s2, "time/leave-requests/?scope=review", None, 403)


# ---------------------------------------------------------------------------
# notifications
# ---------------------------------------------------------------------------


def inbox(user, s, query=""):
    return call(user, "get", s, f"users/notifications/{query}", None, 200).json()


def unread(user, s):
    return call(user, "get", s, "users/notifications/unread/", None, 200).data


class TestNotifications:
    def test_who_is_told_what(self, s2, django_capture_on_commit_callbacks):
        p = people(s2)
        with django_capture_on_commit_callbacks(execute=True):
            leave = ask(p["admin"], s2, leave_type="sick", note=NOTE).data
        sent = Notification.objects.filter(entity_name="leave_request")
        assert [n.receiver_id for n in sent] == [p["super"].id]  # every OTHER active admin
        n = sent.get()
        assert n.project_id is None and str(n.entity_identifier) == leave["id"]
        assert n.sender == "in_app:time_tracking:leave_submitted"
        assert n.data["leave_request"] == {
            "kind": "leave_submitted",
            "id": leave["id"],
            "start_date": "2026-10-05",
            "end_date": "2026-10-05",
            "portion": "full",
            "minutes": None,
            "status": "pending",
            "person_name": p["admin"].display_name,
        }
        with django_capture_on_commit_callbacks(execute=True):
            review(p["super"], s2, leave["id"], "reject", note=REVIEW_NOTE)
        n = sent.get(receiver_id=p["admin"].id)
        assert n.sender == "in_app:time_tracking:leave_rejected"
        assert n.data["leave_request"]["review_note"] == REVIEW_NOTE
        assert n.data["leave_request"]["status"] == "rejected"
        for row in sent:
            text = f"{row.title} {row.data}"
            assert NOTE not in text and "sick" not in text

    def test_approval_tells_the_person(self, s2, django_capture_on_commit_callbacks):
        p = people(s2)
        leave = ask(p["member"], s2).data
        with django_capture_on_commit_callbacks(execute=True):
            review(p["admin"], s2, leave["id"])
        n = Notification.objects.get(entity_name="leave_request")
        assert n.receiver_id == p["member"].id and n.sender.endswith(":leave_approved")

    def _inbox_world(self, s2, capture):
        m = make_user(s2["workspace"], 15, "M")
        issue = Notification.objects.create(
            workspace=s2["workspace"],
            receiver=s2["user"],
            entity_name="issue",
            entity_identifier=s2["issue"].id,
            sender="in_app:issue_activities:created",
            title="Issue",
        )
        with capture(execute=True):
            leave = ask(m, s2).data
        return issue, Notification.objects.get(entity_name="leave_request", entity_identifier=leave["id"])

    def test_list_types(self, s2, django_capture_on_commit_callbacks):
        issue, leave = self._inbox_world(s2, django_capture_on_commit_callbacks)
        both = {str(issue.id), str(leave.id)}
        assert {r["id"] for r in inbox(s2["user"], s2)} == both
        # the test user is the issue's assignee and creator
        assert {r["id"] for r in inbox(s2["user"], s2, "?type=assigned")} == both
        assert {r["id"] for r in inbox(s2["user"], s2, "?type=created")} == both
        assert {r["id"] for r in inbox(s2["user"], s2, "?type=subscribed")} == {str(leave.id)}
        assert {r["id"] for r in inbox(s2["user"], s2, "?type=subscribed,assigned,created")} == both
        assert inbox(s2["user"], s2, "?mentioned=true") == []
        paged = inbox(s2["user"], s2, "?per_page=10&cursor=10:0:0")
        assert paged["total_count"] == 2

    def test_unread_read_snooze_archive(self, s2, django_capture_on_commit_callbacks):
        issue, leave = self._inbox_world(s2, django_capture_on_commit_callbacks)
        admin = s2["user"]
        assert unread(admin, s2)["total_unread_notifications_count"] == 2
        assert unread(admin, s2)["mention_unread_notifications_count"] == 0
        url = f"users/notifications/{leave.id}/"
        call(admin, "get", s2, url, None, 200)
        call(admin, "post", s2, url + "read/", {}, 200)
        assert unread(admin, s2)["total_unread_notifications_count"] == 1
        assert [r["id"] for r in inbox(admin, s2, "?read=false")] == [str(issue.id)]
        call(admin, "delete", s2, url + "read/", None, 200)
        call(admin, "post", s2, url + "archive/", {}, 200)
        assert [r["id"] for r in inbox(admin, s2)] == [str(issue.id)]
        assert [r["id"] for r in inbox(admin, s2, "?archived=true")] == [str(leave.id)]
        call(admin, "delete", s2, url + "archive/", None, 200)
        call(admin, "patch", s2, url, {"snoozed_till": "2099-01-01T00:00:00Z"}, 200)
        assert str(leave.id) in [r["id"] for r in inbox(admin, s2, "?snoozed=true")]

    @pytest.mark.parametrize(
        "kind, marks_issue", [("all", True), ("assigned", True), ("created", True), ("watching", False)]
    )
    def test_mark_all_read(self, s2, django_capture_on_commit_callbacks, kind, marks_issue):
        issue, leave = self._inbox_world(s2, django_capture_on_commit_callbacks)
        call(s2["user"], "post", s2, "users/notifications/mark-all-read/", {"type": kind}, 200)
        issue.refresh_from_db()
        leave.refresh_from_db()
        assert leave.read_at is not None
        assert (issue.read_at is not None) is marks_issue

    def test_a_guest_keeps_old_leave_rows_under_created(self, s2, django_capture_on_commit_callbacks):
        issue, leave = self._inbox_world(s2, django_capture_on_commit_callbacks)
        WorkspaceMember.objects.filter(workspace=s2["workspace"], member=s2["user"]).update(
            role=5, is_super_admin=False
        )
        assert [r["id"] for r in inbox(s2["user"], s2, "?type=created")] == [str(leave.id)]
        call(s2["user"], "post", s2, "users/notifications/mark-all-read/", {"type": "created"}, 200)
        issue.refresh_from_db()
        leave.refresh_from_db()
        assert leave.read_at is not None and issue.read_at is None


# ---------------------------------------------------------------------------
# two connections at once
# ---------------------------------------------------------------------------


def in_threads(calls, hold=None):
    """Run ``calls`` on their own connections while this one holds ``hold``'s membership lock.

    Every call must still be waiting while the lock is held, so the race is real.
    """
    results = [None] * len(calls)

    def run(i):
        try:
            results[i] = calls[i]()
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
    workspace_id, user_id, while_locked = hold
    with transaction.atomic():
        lock_membership(workspace_id, user_id)
        for thread in threads:
            thread.start()
        time.sleep(1.5)
        assert all(thread.is_alive() for thread in threads), results
        while_locked()
    for thread in threads:
        thread.join(timeout=30)
    return results


@pytest.mark.django_db(transaction=True)
class TestConcurrency:
    def test_two_admins_review_at_once(self, s2):
        p = people(s2)
        leave = ask(p["member"], s2).data
        results = in_threads(
            [
                lambda: review(p["admin"], s2, leave["id"], "approve", expect=None),
                lambda: review(p["super"], s2, leave["id"], "reject", expect=None),
            ],
            hold=(s2["workspace"].id, p["member"].id, lambda: None),
        )
        assert sorted(r.status_code for r in results) == [200, 409]
        assert next(r for r in results if r.status_code == 409).json()["code"] == "already_reviewed"
        assert len([a for a in audits(s2, "leave") if a.action == "update"]) == 1

    def test_a_week_approved_meanwhile_stops_the_leave(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        weekly_approval(s2)
        sheet = timesheet(s2, m, status=TimesheetStatus.SUBMITTED)
        results = in_threads(
            [lambda: ask(m, s2, expect=None)],
            hold=(
                s2["workspace"].id,
                m.id,
                lambda: Timesheet.objects.filter(pk=sheet.pk).update(status=TimesheetStatus.APPROVED),
            ),
        )
        assert results[0].status_code == 409 and results[0].json()["code"] == "week_locked"

    def test_timesheet_review_waits_for_a_leave_write(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        weekly_approval(s2)
        sheet = timesheet(s2, m, status=TimesheetStatus.SUBMITTED)
        results = in_threads(
            [lambda: call(s2["user"], "post", s2, f"timesheets/{sheet.id}/review/", {"action": "approve"})],
            hold=(s2["workspace"].id, m.id, lambda: None),
        )
        assert results[0].status_code == 200


# ---------------------------------------------------------------------------
# review fixes, round 1
# ---------------------------------------------------------------------------


def submit_week(user, s, expect=200):
    body = {"period_start": str(OCT[5]), "period_end": str(OCT[11])}
    return call(user, "post", s, "timesheets/submit/", body, expect)


@pytest.mark.parametrize("role", [20, 15, 5])
def test_every_role_can_still_submit_a_week(s2, role):
    user = make_user(s2["workspace"], role, "Sub")
    weekly_approval(s2)
    assert submit_week(user, s2).data["status"] == "submitted"


@pytest.mark.django_db(transaction=True)
class TestSubmitRaces:
    def test_submit_never_reopens_a_week_approved_meanwhile(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        weekly_approval(s2)
        sheet = timesheet(s2, m, status=TimesheetStatus.SUBMITTED)
        results = in_threads(
            [lambda: submit_week(m, s2, expect=None)],
            hold=(
                s2["workspace"].id,
                m.id,
                lambda: Timesheet.objects.filter(pk=sheet.pk).update(status=TimesheetStatus.APPROVED),
            ),
        )
        assert results[0].status_code == 400, results[0].content
        sheet.refresh_from_db()
        assert sheet.status == TimesheetStatus.APPROVED

    def test_submit_and_approve_through_the_real_views(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        weekly_approval(s2)
        sheet = timesheet(s2, m, status=TimesheetStatus.SUBMITTED)
        results = in_threads(
            [
                lambda: call(s2["user"], "post", s2, f"timesheets/{sheet.id}/review/", {"action": "approve"}),
                lambda: submit_week(m, s2, expect=None),
            ],
            hold=(s2["workspace"].id, m.id, lambda: None),
        )
        assert results[0].status_code == 200 and results[1].status_code in (200, 400)
        sheet.refresh_from_db()
        assert sheet.status == TimesheetStatus.APPROVED

    def test_approving_leave_and_the_week_at_once(self, s2):
        p = people(s2)
        weekly_approval(s2)
        sheet = timesheet(s2, p["member"], status=TimesheetStatus.SUBMITTED)
        leave = ask(p["member"], s2).data
        results = in_threads(
            [
                lambda: review(p["admin"], s2, leave["id"], expect=None),
                lambda: call(s2["user"], "post", s2, f"timesheets/{sheet.id}/review/", {"action": "approve"}),
            ],
            hold=(s2["workspace"].id, p["member"].id, lambda: None),
        )
        sheet.refresh_from_db()
        row = MemberLeave.objects.get(pk=leave["id"])
        assert results[1].status_code == 200 and sheet.status == TimesheetStatus.APPROVED
        if results[0].status_code == 200:
            # the leave won: it was approved before the week locked
            assert row.status == "approved" and row.reviewed_at < sheet.reviewed_at
        else:
            assert results[0].json()["code"] == "week_locked" and row.status == "pending"


class TestRateLimit:
    def test_asking_and_withdrawing_in_a_loop_is_limited(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        other = make_user(s2["workspace"], 15, "O")
        for _ in range(30):
            withdraw(m, s2, ask(m, s2).data["id"])
        r = ask(m, s2, expect=429)
        assert r.json() == {"error": "Too many leave requests. Please try again later.", "code": "rate_limited"}
        assert int(r["Retry-After"]) > 0
        # reading is not limited, and nobody else is affected
        call(m, "get", s2, "time/leave-requests/", None, 200)
        ask(other, s2)

    def test_withdrawing_removes_the_unread_notices(self, s2, django_capture_on_commit_callbacks):
        p = people(s2)
        with django_capture_on_commit_callbacks(execute=True):
            leave = ask(p["member"], s2).data
            kept = ask(p["member"], s2, OCT[6]).data
        sent = Notification.objects.filter(entity_name="leave_request")
        sent.filter(entity_identifier=leave["id"], receiver=p["admin"]).update(read_at=BEFORE_LEAVE)
        withdraw(p["member"], s2, leave["id"])
        assert [n.receiver_id for n in sent.filter(entity_identifier=leave["id"])] == [p["admin"].id]
        assert sent.filter(entity_identifier=kept["id"]).count() == 2


def test_leave_notices_carry_an_empty_issue_activity(s2, django_capture_on_commit_callbacks):
    p = people(s2)
    with django_capture_on_commit_callbacks(execute=True):
        leave = ask(p["member"], s2, note=NOTE).data
        review(p["admin"], s2, leave["id"], note=REVIEW_NOTE)
    rows = Notification.objects.filter(entity_name="leave_request")
    assert {n.sender.split(":")[-1] for n in rows} == {"leave_submitted", "leave_approved"}
    keys = ("id", "verb", "field", "actor", "new_value", "old_value", "old_identifier", "new_identifier")
    for n in rows:
        assert n.data["issue_activity"] == dict.fromkeys(keys)


@pytest.mark.parametrize("order", [("hours", "half"), ("half", "hours")])
def test_an_empty_half_day_note_never_hides_the_hours_note(s2, order):
    m = make_user(s2["workspace"], 15, "M")
    for portion in order:
        MemberLeave.objects.create(
            workspace=s2["workspace"],
            user=m,
            start_date=OCT[5],
            end_date=OCT[5],
            portion=portion,
            minutes=60 if portion == "hours" else None,
            note="Dentist" if portion == "hours" else "",
            status="approved",
        )
    entry = days_off_many(s2["workspace"].id, [m.id], OCT[5], OCT[5])[m.id][OCT[5]]
    assert entry.leave_note == "Dentist" and entry.leave_minutes == 60


class TestLeaverApproval:
    @pytest.mark.parametrize("change", [{"is_active": False}, {"role": 5}])
    def test_cannot_approve_but_can_reject(self, s2, change):
        p = people(s2)
        leave = ask(p["member"], s2).data
        WorkspaceMember.objects.filter(workspace=s2["workspace"], member=p["member"]).update(**change)
        assert code(review(p["admin"], s2, leave["id"], expect=409)) == "not_a_member"
        assert MemberLeave.objects.get(pk=leave["id"]).status == "pending"
        assert review(p["admin"], s2, leave["id"], "reject").data["status"] == "rejected"


class TestDateLimits:
    @pytest.mark.parametrize(
        "start, end, portion, minutes",
        [
            ("9999-12-31", "9999-12-31", "hours", 60),
            ("9999-12-31", "9999-12-31", "full", None),
            ("1999-12-31", "1999-12-31", "full", None),
            ("2101-01-01", "2101-01-01", "full", None),
            ("0001-01-01", "9999-12-31", "full", None),
        ],
    )
    def test_years(self, s2, start, end, portion, minutes):
        m = make_user(s2["workspace"], 15, "M")
        assert code(ask(m, s2, start, end, portion, minutes, expect=400)) == "invalid_date"
        body = {"user_id": str(m.id), "start_date": start, "end_date": end, "portion": portion}
        if minutes:
            body["minutes"] = minutes
        assert code(call(s2["user"], "post", s2, "time/leave/", body, 400)) == "invalid_date"

    def test_edges_of_the_range_are_fine(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        ask(m, s2, "2000-01-01")
        ask(m, s2, "2100-12-31")

    def test_one_leave_covers_at_most_366_days(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        assert code(ask(m, s2, "2028-01-01", "2029-01-01", expect=400)) == "range_too_long"
        assert code(add_leave(s2, m, "2028-01-01", "2029-01-01", expect=400)) == "range_too_long"
        row = add_leave(s2, m, "2028-01-01", "2028-12-31").data
        r = call(s2["user"], "patch", s2, f"time/leave/{row['id']}/", {"end_date": "2029-01-01"}, 400)
        assert code(r) == "range_too_long"

    def test_an_older_longer_row_can_still_be_read_renamed_and_deleted(self, s2):
        m = make_user(s2["workspace"], 15, "M")
        row = MemberLeave.objects.create(
            workspace=s2["workspace"],
            user=m,
            start_date=date(1998, 1, 1),
            end_date=date(2003, 1, 1),
            status="approved",
        )
        url = f"time/leave/{row.id}/"
        assert [r["id"] for r in call(m, "get", s2, "time/leave/", None, 200).data] == [str(row.id)]
        # the web edit form sends every field back
        same = {"start_date": "1998-01-01", "end_date": "2003-01-01", "portion": "full", "note": "Old"}
        call(s2["user"], "patch", s2, url, same, 200)
        call(s2["user"], "delete", s2, url, None, 204)
