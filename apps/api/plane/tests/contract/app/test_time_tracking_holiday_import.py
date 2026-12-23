# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: import a calendar's holidays from CSV (preview, then confirm)."""

import threading
import time
from datetime import date, timedelta

import pytest
from django.db import connection, transaction

from plane.db.models import Holiday, HolidayCalendar

from .test_time_tracking_holidays_leave import add_holiday, audits, call, code, make_calendar
from .time_tracking_s2_support import _load_urlconf, make_user  # noqa: F401
from .time_tracking_s5_support import OCT
from .test_time_tracking_leave_requests import people

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


def send(user, s, calendar, text, confirm=False, expect=None):
    expect = expect or (201 if confirm else 200)
    path = f"time/holiday-calendars/{calendar['id']}/import/"
    return call(user, "post", s, path, {"csv": text, "confirm": confirm}, expect)


def names(calendar):
    return sorted((str(h.date), h.name, h.portion) for h in Holiday.objects.filter(calendar_id=calendar["id"]))


def test_preview_writes_nothing_then_confirm_adds_and_skips(s2):
    cal = make_calendar(s2)
    add_holiday(s2, cal, OCT[5], "Already")
    before = len(audits(s2, "holiday"))
    text = (
        "\ufeffDate,Name,Portion\r\n"
        '2026-10-06,"Feast, day two",half\r\n'
        "\r\n"
        "2026-10-05,Again,\r\n"
        ",,\r\n"
        "2026-10-07,Plain,\r\n"
    )
    r = send(s2["user"], s2, cal, text).json()
    assert r["errors"] == []
    assert [(x["date"], x["name"], x["portion"]) for x in r["to_add"]] == [
        ("2026-10-06", "Feast, day two", "half"),
        ("2026-10-07", "Plain", "full"),
    ]
    assert [x["date"] for x in r["skipped"]] == ["2026-10-05"]
    assert names(cal) == [("2026-10-05", "Already", "full")]
    assert len(audits(s2, "holiday")) == before

    r = send(s2["user"], s2, cal, text, confirm=True).json()
    assert len(r["to_add"]) == 2 and len(r["skipped"]) == 1
    assert names(cal) == [
        ("2026-10-05", "Already", "full"),
        ("2026-10-06", "Feast, day two", "half"),
        ("2026-10-07", "Plain", "full"),
    ]
    rows = audits(s2, "holiday")[before:]
    assert [a.action for a in rows] == ["create", "create"]
    assert all(a.actor_id == s2["user"].id for a in rows)
    assert Holiday.objects.get(date=OCT[6]).created_by_id == s2["user"].id

    again = send(s2["user"], s2, cal, text, confirm=True).json()
    assert again["to_add"] == [] and len(again["skipped"]) == 3


def test_row_errors_and_all_or_nothing(s2):
    cal = make_calendar(s2)
    text = (
        "date,name,portion\n"
        "2026-10-01,Good,\n"
        "01/10/2026,Slashes,\n"
        "2026-13-01,No such month,\n"
        "20261002,Compact,\n"
        "2026-10-02,,\n"
        "2026-10-03," + "x" * 201 + ",\n"
        "2026-10-04,Bad portion,quarter\n"
        "2026-10-01,Twice,\n"
        "2026-10-08,Extra,full,oops\n"
    )
    r = send(s2["user"], s2, cal, text).json()
    assert [(e["row"], e["code"]) for e in r["errors"]] == [
        (3, "invalid_date"),
        (4, "invalid_date"),
        (5, "invalid_date"),
        (6, "invalid_name"),
        (7, "invalid_name"),
        (8, "invalid_portion"),
        (9, "duplicate_date"),
        (10, "invalid_row"),
    ]
    assert all(e["message"] for e in r["errors"])
    assert [x["date"] for x in r["to_add"]] == ["2026-10-01"]
    refused = send(s2["user"], s2, cal, text, confirm=True, expect=400)
    assert code(refused) == "import_has_errors" and len(refused.json()["errors"]) == 8
    assert names(cal) == []


@pytest.mark.parametrize(
    "text, error",
    [
        (None, "invalid_csv"),
        ('date,name\n2026-10-01,"open\n', "invalid_csv"),
        ("date,name\n2026-10-01,a\x00b\n", "invalid_csv"),
        ("", "invalid_header"),
        ("2026-10-01,No header\n", "invalid_header"),
        ("date,title\n", "invalid_header"),
        ("date,name,name\n", "invalid_header"),
        ("date,name\n" + "#" * (256 * 1024), "file_too_large"),
        ("date,name\n" + "".join(f"2026-10-01,{i}\n" for i in range(501)), "too_many_rows"),
    ],
)
def test_bad_files(s2, text, error):
    cal = make_calendar(s2)
    for confirm in (False, True):
        r = send(s2["user"], s2, cal, text, confirm=confirm, expect=400)
        assert code(r) == error
    assert names(cal) == []


def test_500_rows_fit(s2, django_assert_max_num_queries):
    cal = make_calendar(s2)
    text = "date,name\n" + "".join(f"{date(2027, 1, 1) + timedelta(days=i)},d{i}\n" for i in range(500))
    r = send(s2["user"], s2, cal, text).json()
    assert len(r["to_add"]) == 500 and r["errors"] == []
    with django_assert_max_num_queries(25):
        send(s2["user"], s2, cal, text, confirm=True)
    assert Holiday.objects.filter(calendar_id=cal["id"]).count() == 500


def test_who_can_import(s2):
    p = people(s2)
    cal = make_calendar(s2)
    text = "date,name\n2026-10-01,A\n"
    for name in ("admin", "member", "lead", "guest", "outsider"):
        send(p[name], s2, cal, text, expect=403)
        send(p[name], s2, cal, text, confirm=True, expect=403)
    assert names(cal) == []


def test_unknown_calendar_and_confirm_flag(s2):
    cal = make_calendar(s2)
    text = "date,name\n2026-10-01,A\n"
    missing = {"id": "00000000-0000-0000-0000-000000000000"}
    assert code(send(s2["user"], s2, missing, text, expect=404)) == "not_found"
    path = f"time/holiday-calendars/{cal['id']}/import/"
    r = call(s2["user"], "post", s2, path, {"csv": text, "confirm": "false"}, 400)
    assert code(r) == "invalid_confirm" and names(cal) == []


def test_a_date_taken_at_the_same_moment_adds_nothing(s2, monkeypatch):
    cal = make_calendar(s2)
    original = Holiday.objects.bulk_create

    def taken_first(objs, *args, **kwargs):
        Holiday.objects.create(calendar_id=cal["id"], date=OCT[2], name="Sneaked in")
        return original(objs, *args, **kwargs)

    monkeypatch.setattr(Holiday.objects, "bulk_create", taken_first)
    r = send(s2["user"], s2, cal, "date,name\n2026-10-01,A\n2026-10-02,B\n", confirm=True, expect=400)
    assert code(r) == "duplicate_date"
    assert names(cal) == []


@pytest.mark.django_db(transaction=True)
def test_confirm_waits_for_the_calendar_and_skips_what_appeared(s2):
    cal = make_calendar(s2)
    results = []

    def run():
        try:
            results.append(send(s2["user"], s2, cal, "date,name\n2026-10-01,A\n", confirm=True))
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    with transaction.atomic():
        HolidayCalendar.objects.select_for_update().get(pk=cal["id"])
        thread.start()
        time.sleep(1.5)
        assert thread.is_alive()
        Holiday.objects.create(calendar_id=cal["id"], date=OCT[1], name="First")
    thread.join(timeout=30)
    assert [x["date"] for x in results[0].json()["skipped"]] == ["2026-10-01"]
    assert names(cal) == [("2026-10-01", "First", "full")]
