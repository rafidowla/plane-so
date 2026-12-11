# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: PSR-138 — missing-time requests and their decisions show up in the work item's Activity."""

from unittest import mock

import pytest
from django.db import connection
from freezegun import freeze_time
from rest_framework.test import APIClient

from plane.db.models import APIToken, Issue, IssueActivity, Project, TimeEntryRequest
from plane.utils.time_tracking import entry_requests

from . import time_tracking_s3_support as support
from .time_tracking_s3_support import (  # noqa: F401 (_load_urlconf is an autouse fixture)
    NOW,
    _load_urlconf,
    act,
    client_for,
    entry,
    iso,
    make_issue,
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
        assert row.comment == "requested missing time"
        assert row.old_value is None and row.field == FIELD

    def test_approve_logs_activity_by_the_approver(self, s3, event_guard):
        r = _missing(s3)
        with freeze_time(NOW):
            assert act(client_for(s3["pa"]), s3, r["id"], "approve", note="ok").status_code == 200
        submitted, approved = _rows(s3)
        assert (submitted.new_value, submitted.actor_id) == ("submitted", s3["member"].id)
        assert (approved.verb, approved.new_value, approved.actor_id) == ("updated", "approved", s3["pa"].id)
        assert approved.old_identifier == s3["member"].id and str(approved.new_identifier) == r["id"]
        assert (submitted.comment, approved.comment) == ("requested missing time", "approved a missing-time request")
        assert approved.old_value is None

    def test_reject_logs_activity_by_the_approver(self, s3, event_guard):
        r = _missing(s3)
        with freeze_time(NOW):
            assert act(client_for(s3["pa"]), s3, r["id"], "reject", note="no").status_code == 200
        _, rejected = _rows(s3)
        assert (rejected.verb, rejected.new_value, rejected.actor_id) == ("updated", "rejected", s3["pa"].id)
        assert rejected.old_identifier == s3["member"].id
        assert rejected.comment == "rejected a missing-time request" and rejected.old_value is None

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


class TestApproveTwiceAndRollback:
    def test_second_approval_is_refused_and_logs_nothing_more(self, s3, event_guard):
        r = _missing(s3)
        with freeze_time(NOW):
            assert act(client_for(s3["pa"]), s3, r["id"], "approve").status_code == 200
            assert act(client_for(s3["pa"]), s3, r["id"], "approve").status_code == 409
        assert [row.new_value for row in _rows(s3)] == ["submitted", "approved"]
        assert len([row for row in _rows(s3) if row.new_value == "approved"]) == 1

    def test_activity_rolls_back_with_the_decision(self, s3, event_guard):
        r = _missing(s3)
        client = client_for(s3["pa"])
        client.raise_request_exception = False
        with freeze_time(NOW), mock.patch.object(entry_requests, "_notify", side_effect=RuntimeError("boom")):
            resp = act(client, s3, r["id"], "approve")
        assert resp.status_code == 500
        assert [row.new_value for row in _rows(s3)] == ["submitted"]
        assert TimeEntryRequest.objects.get(pk=r["id"]).status == "pending"

    def test_reject_still_works_when_the_work_item_is_hard_deleted(self, s3, event_guard):
        r = _missing(s3)
        # Hard delete (the request's issue FK has no DB constraint, the activity's does).
        IssueActivity.all_objects.filter(issue=s3["issue"]).delete()
        Issue.all_objects.filter(pk=s3["issue"].id).delete()
        with freeze_time(NOW):
            resp = act(client_for(s3["pa"]), s3, r["id"], "reject", note="gone")
        assert resp.status_code == 200, resp.content
        assert TimeEntryRequest.objects.get(pk=r["id"]).status == "rejected"
        assert IssueActivity.objects.filter(field=FIELD).count() == 0
        connection.check_constraints()  # deferred FKs: no activity row may point at the deleted item


# ---------------------------------------------------------------------------
# Visibility: guests never see who requested / reviewed time
# ---------------------------------------------------------------------------


def _decided(s3, issue):
    """A submitted + approved request on ``issue`` -> two feed rows."""
    with freeze_time(NOW):
        r = missing(client_for(s3["member"]), s3, utc(2026, 6, 22, 3, 0), utc(2026, 6, 22, 5, 0), issue=issue).json()
        assert act(client_for(s3["pa"]), s3, r["id"], "approve").status_code == 200
    assert IssueActivity.objects.filter(issue=issue, field=FIELD).count() == 2


def _api_client(user):
    token = APIToken.objects.create(user=user, label="psr138")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    return client


def _readers(s3, issue, user, include_v1=True):
    """Every endpoint that returns IssueActivity rows -> the ``field`` values the user gets back."""
    slug, pid = s3["slug"], s3["p"].id
    out = {}
    web = client_for(user)
    r = web.get(f"/api/workspaces/{slug}/projects/{pid}/issues/{issue.id}/history/")
    out["history"] = (r.status_code, [a.get("field") for a in r.json()] if r.status_code == 200 else [])
    r = web.get(f"/api/workspaces/{slug}/user-activity/{s3['pa'].id}/", {"per_page": 100})
    out["profile"] = (r.status_code, [a["field"] for a in r.json()["results"]] if r.status_code == 200 else [])
    r = web.post(
        f"/api/workspaces/{slug}/user-activity/{s3['pa'].id}/export/", {"date": NOW.date().isoformat()}, format="json"
    )
    out["export"] = (r.status_code, r.content.decode().count(FIELD) if r.status_code == 200 else 0)
    if include_v1:
        v1 = _api_client(user)
        base = f"/api/v1/workspaces/{slug}/projects/{pid}/issues/{issue.id}/activities/"
        r = v1.get(base)
        rows = r.json()["results"] if r.status_code == 200 else []
        out["v1_list"] = (r.status_code, [a["field"] for a in rows])
        # detail of each time-request row (looked up as a member would)
        ids = [str(a.id) for a in IssueActivity.objects.filter(issue=issue, field=FIELD)]
        out["v1_detail"] = [v1.get(f"{base}{i}/").status_code for i in ids]
    return out


class TestGuestsNeverSeeTimeRequestRows:
    def test_member_sees_the_rows_everywhere(self, s3, event_guard):
        _decided(s3, s3["issue"])
        seen = _readers(s3, s3["issue"], s3["member2"])
        assert seen["history"][1].count(FIELD) == 2
        assert seen["v1_list"][1].count(FIELD) == 2
        assert seen["v1_detail"] == [200, 200]
        assert seen["profile"][1].count(FIELD) >= 1  # pa's approval
        assert seen["export"][1] >= 1

    def test_guest_who_created_the_item_gets_none(self, s3, event_guard):
        own = make_issue(s3["p"], s3["issue"].state, "Guest's item", s3["guest"], assignees=[s3["member"]])
        _decided(s3, own)
        seen = _readers(s3, own, s3["guest"])
        assert seen["history"][0] == 200 and FIELD not in seen["history"][1]
        assert seen["v1_list"][0] == 200 and FIELD not in seen["v1_list"][1]
        assert seen["v1_detail"] == [404, 404]
        assert FIELD not in seen["profile"][1]
        assert seen["export"][1] == 0
        assert seen["profile"][0] == 200 and seen["export"][0] == 403  # guests may not export at all

    def test_guest_in_a_view_all_project_gets_none(self, s3, event_guard):
        Project.objects.filter(pk=s3["p"].id).update(guest_view_all_features=True)
        _decided(s3, s3["issue"])
        seen = _readers(s3, s3["issue"], s3["guest"])
        # The guest can open the work item, just not these rows.
        assert seen["history"][0] == 200 and FIELD not in seen["history"][1]
        assert seen["v1_list"][0] == 200 and FIELD not in seen["v1_list"][1]
        assert seen["v1_detail"] == [404, 404]
        assert FIELD not in seen["profile"][1]
        assert seen["export"][1] == 0

    def test_member_of_another_project_does_not_see_them_in_the_profile_feed(self, s3, event_guard):
        # A user who is a full member of Q but not of P sees pa's feed without P's time-request rows.
        _decided(s3, s3["issue"])
        seen = _readers(s3, s3["issue"], s3["pa_q"], include_v1=False)
        assert seen["profile"][0] == seen["export"][0] == 200
        assert FIELD not in seen["profile"][1] and seen["export"][1] == 0
