# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: PSR-138 — missing-time requests and their decisions show up in the work item's Activity."""

import pytest
from freezegun import freeze_time

from plane.db.models import IssueActivity

from . import time_tracking_s3_support as support
from .time_tracking_s3_support import (  # noqa: F401 (_load_urlconf is an autouse fixture)
    NOW,
    _load_urlconf,
    act,
    client_for,
    entry,
    iso,
    missing,
    submit,
    utc,
)

# Fixtures, bound by name so pytest finds them in this module.
event_guard = support.event_guard
s3 = support.s3

pytestmark = [pytest.mark.contract, pytest.mark.django_db]

FIELD = "time_entry_request"


def _rows(s3):
    return list(IssueActivity.objects.filter(issue=s3["issue"], field=FIELD).order_by("created_at"))


def _missing(s3):
    with freeze_time(NOW):
        resp = missing(client_for(s3["member"]), s3, utc(2026, 6, 22, 3, 0), utc(2026, 6, 22, 5, 0))
    assert resp.status_code == 201, resp.json()
    return resp.json()


class TestRequestActivity:
    def test_submit_logs_activity_by_the_requester(self, s3, event_guard):
        r = _missing(s3)
        (row,) = _rows(s3)
        assert row.actor_id == s3["member"].id
        assert (row.verb, row.new_value) == ("created", "submitted")
        assert str(row.new_identifier) == r["id"] and row.old_identifier == s3["member"].id
        assert row.project_id == s3["p"].id and row.workspace_id == s3["workspace"].id
        # No duration, dates or reason in the feed.
        assert "forgot" not in row.comment and "2026" not in row.comment

    def test_approve_logs_activity_by_the_approver(self, s3, event_guard):
        r = _missing(s3)
        with freeze_time(NOW):
            assert act(client_for(s3["pa"]), s3, r["id"], "approve", note="ok").status_code == 200
        submitted, approved = _rows(s3)
        assert (submitted.new_value, submitted.actor_id) == ("submitted", s3["member"].id)
        assert (approved.verb, approved.new_value, approved.actor_id) == ("updated", "approved", s3["pa"].id)
        assert approved.old_identifier == s3["member"].id and str(approved.new_identifier) == r["id"]

    def test_reject_logs_activity_by_the_approver(self, s3, event_guard):
        r = _missing(s3)
        with freeze_time(NOW):
            assert act(client_for(s3["pa"]), s3, r["id"], "reject", note="no").status_code == 200
        _, rejected = _rows(s3)
        assert (rejected.verb, rejected.new_value, rejected.actor_id) == ("updated", "rejected", s3["pa"].id)
        assert rejected.old_identifier == s3["member"].id

    def test_failed_approval_logs_nothing(self, s3, event_guard):
        r = _missing(s3)
        entry(s3, s3["member"], utc(2026, 6, 22, 4, 0), utc(2026, 6, 22, 4, 30))  # overlap appears meanwhile
        with freeze_time(NOW):
            assert act(client_for(s3["pa"]), s3, r["id"], "approve").status_code == 409
            # Not an approver / own request: refused, nothing logged either.
            assert act(client_for(s3["member2"]), s3, r["id"], "reject", note="x").status_code in (403, 404)
        assert [row.new_value for row in _rows(s3)] == ["submitted"]

    def test_refused_submit_logs_nothing(self, s3, event_guard):
        with freeze_time(NOW):
            resp = submit(
                client_for(s3["member"]),
                s3,
                type="missing_time",
                issue_id=str(s3["issue"].id),
                started_at=iso(utc(2026, 6, 22, 3, 0)),
                ended_at=iso(utc(2026, 6, 22, 5, 0)),
                reason="",
            )
        assert resp.status_code == 400
        assert _rows(s3) == []

    def test_time_change_requests_are_not_logged(self, s3, event_guard):
        wl = entry(s3, s3["member"], utc(2026, 6, 22, 3, 0), utc(2026, 6, 22, 4, 0))
        with freeze_time(NOW):
            resp = submit(
                client_for(s3["member"]),
                s3,
                type="time_change",
                worklog_id=str(wl.id),
                started_at=iso(utc(2026, 6, 22, 3, 0)),
                ended_at=iso(utc(2026, 6, 22, 4, 30)),
                reason="longer",
            )
        assert resp.status_code == 201, resp.json()
        assert _rows(s3) == []

    def test_entries_are_served_by_the_issue_history_endpoint(self, s3, event_guard):
        r = _missing(s3)
        with freeze_time(NOW):
            act(client_for(s3["pa"]), s3, r["id"], "approve")
        url = f"/api/workspaces/{s3['slug']}/projects/{s3['p'].id}/issues/{s3['issue'].id}/history/"
        resp = client_for(s3["member2"]).get(url, {"activity_type": "issue-property"})
        assert resp.status_code == 200
        rows = [a for a in resp.json() if a["field"] == FIELD]
        assert [(a["new_value"], a["actor_detail"]["id"]) for a in rows] == [
            ("submitted", str(s3["member"].id)),
            ("approved", str(s3["pa"].id)),
        ]
