# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# FORK: comments added, edited or deleted through the public API (the MCP connector) notify like the web app.
# The activity and notification tasks run for real (inline), so the assertions are on the rows a person sees.

import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.bgtasks.issue_activities_task import issue_activity
from plane.bgtasks.notification_task import notifications
from plane.db.models import (
    EmailNotificationLog,
    Issue,
    IssueAssignee,
    IssueComment,
    IssueSubscriber,
    Notification,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.db.models.api import APIToken

MENTIONED = "in_app:issue_activities:mentioned"


def _user(name, workspace, role):
    user = User.objects.create(email=f"{name}@notify.test", username=f"notify-{name}", display_name=name)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=role)
    return user


def _client(user):
    token = APIToken.objects.create(user=user, label=f"t-{user.username}", token=f"tok-{user.username}")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    return client


def mention(user):
    return (
        f'<p>hello <mention-component entity_name="user_mention" entity_identifier="{user.id}" '
        f'id="m-{user.id}"></mention-component></p>'
    )


@pytest.fixture
def world(db, workspace, create_user):
    """``create_user`` is the workspace admin. Project ``open`` lets guests see everything, ``closed`` does not."""
    w = type("World", (), {})()
    w.ws, w.admin = workspace, create_user
    w.member = _user("member", workspace, 15)
    w.project_admin = _user("padmin", workspace, 15)
    w.guest = _user("guest", workspace, 5)
    w.restricted = _user("restricted", workspace, 5)

    def project(name, identifier, view_all, guest):
        p = Project.objects.create(
            name=name, identifier=identifier, workspace=workspace, guest_view_all_features=view_all
        )
        for user, role in ((w.admin, 20), (w.member, 15), (w.project_admin, 20), (guest, 5)):
            ProjectMember.objects.create(project=p, member=user, role=role, is_active=True)
        State.objects.create(name="Backlog", group="backlog", default=True, project=p, workspace=workspace)
        return p

    w.open = project("Open", "OPN", True, w.guest)
    w.closed = project("Closed", "CLS", False, w.restricted)

    def issue(name, project, creator):
        i = Issue.objects.create(name=name, project=project, workspace=workspace)
        Issue.objects.filter(pk=i.pk).update(created_by=creator)
        return Issue.objects.get(pk=i.pk)

    w.i_open = issue("open item", w.open, w.member)
    w.i_closed = issue("closed item", w.closed, w.member)
    w.i_restricted = issue("restricted own item", w.closed, w.restricted)
    w.c = {name: _client(getattr(w, name)) for name in ("admin", "member", "project_admin", "guest", "restricted")}
    return w


@pytest.fixture
def tasks():
    """Run ``issue_activity`` and ``notifications`` inline; surface the errors they would otherwise swallow."""

    def reraise(error, *args, **kwargs):
        raise error

    with (
        patch.object(issue_activity, "delay", side_effect=lambda **kw: issue_activity.run(**kw)) as activity,
        patch.object(notifications, "delay", side_effect=lambda **kw: notifications.run(**kw)) as notify,
        patch("plane.api.views.issue.model_activity.delay"),
        patch("plane.bgtasks.issue_activities_task.redis_instance"),
        patch("plane.bgtasks.issue_activities_task.log_exception", side_effect=reraise),
        patch("plane.bgtasks.notification_task.log_exception", side_effect=reraise),
    ):
        yield type("Tasks", (), {"activity": activity, "notify": notify})()


def url(w, issue, comment_id=None):
    base = f"/api/v1/workspaces/{w.ws.slug}/projects/{issue.project_id}/issues/{issue.id}/comments/"
    return f"{base}{comment_id}/" if comment_id else base


def received(user):
    return Notification.objects.filter(receiver=user)


def post(w, who, issue, html="<p>hello</p>", **extra):
    response = w.c[who].post(url(w, issue), {"comment_html": html, **extra}, format="json")
    assert response.status_code == status.HTTP_201_CREATED, response.data
    return response


def subscribe(issue, *users):
    for user in users:
        IssueSubscriber.objects.create(issue=issue, subscriber=user, project=issue.project)


@pytest.mark.contract
class TestCreate:
    @pytest.mark.parametrize("author", ["admin", "member", "project_admin", "guest"])
    def test_subscribers_and_assignees_are_told(self, world, tasks, author):
        other = "member" if author != "member" else "admin"
        subscribe(world.i_open, getattr(world, other))
        post(world, author, world.i_open)
        row = received(getattr(world, other)).get()
        assert row.triggered_by_id == getattr(world, author).id
        assert row.data["issue_activity"]["field"] == "comment"
        assert EmailNotificationLog.objects.filter(receiver=getattr(world, other)).count() == 1
        assert not received(getattr(world, author)).exists()

    def test_restricted_guest_comment_on_own_item_notifies(self, world, tasks):
        subscribe(world.i_restricted, world.member)
        post(world, "restricted", world.i_restricted)
        assert received(world.member).count() == 1

    def test_dispatch_matches_the_web_app(self, world, tasks):
        post(world, "member", world.i_open)
        kwargs = tasks.activity.call_args.kwargs
        assert kwargs["notification"] is True
        assert kwargs["origin"]

    def test_the_history_row_points_at_the_comment(self, world, tasks):
        response = post(world, "member", world.i_open)
        row = IssueComment.objects.get(pk=response.data["id"]).issue_comment.get()
        assert str(row.new_identifier) == str(response.data["id"])

    @pytest.mark.parametrize(
        "who,issue",
        [
            ("admin", "i_open"),
            ("project_admin", "i_open"),
            ("guest", "i_open"),
            ("restricted", "i_restricted"),
        ],
    )
    def test_a_mention_notifies_exactly_once(self, world, tasks, who, issue):
        target = getattr(world, issue)
        mentioned = getattr(world, who)
        subscribe(target, mentioned)  # even a subscriber gets only the mention
        author = "member"
        post(world, author, target, mention(mentioned))
        assert [n.sender for n in received(mentioned)] == [MENTIONED]
        assert EmailNotificationLog.objects.filter(receiver=mentioned).count() == 1

    def test_a_member_mention_notifies_exactly_once(self, world, tasks):
        post(world, "admin", world.i_open, mention(world.member))
        assert [n.sender for n in received(world.member)] == [MENTIONED]

    def test_a_restricted_guest_is_not_told_about_a_hidden_item(self, world, tasks):
        subscribe(world.i_closed, world.restricted, world.project_admin)
        post(world, "member", world.i_closed, mention(world.restricted))
        assert not received(world.restricted).exists()
        assert received(world.project_admin).count() == 1  # control: the pipeline ran


@pytest.mark.contract
class TestBackDatedImport:
    def test_back_dated_comment_notifies_nobody(self, world, tasks):
        subscribe(world.i_open, world.member, world.project_admin)
        IssueAssignee.objects.create(issue=world.i_open, assignee=world.guest, project=world.open)
        response = post(world, "admin", world.i_open, mention(world.member), created_at="2020-01-01T00:00:00Z")
        assert not Notification.objects.exists()
        assert not EmailNotificationLog.objects.exists()
        comment = IssueComment.objects.get(pk=response.data["id"])
        assert comment.created_at.year == 2020
        assert comment.issue_comment.count() == 1  # history is still written

    def test_back_dated_comment_attributed_to_someone_else_notifies_nobody(self, world, tasks):
        subscribe(world.i_open, world.member, world.project_admin)
        post(
            world,
            "admin",
            world.i_open,
            mention(world.member),
            created_at="2020-01-01T00:00:00Z",
            created_by=str(world.project_admin.id),
        )
        assert not Notification.objects.exists()

    def test_admin_sending_the_current_time_still_notifies(self, world, tasks):
        subscribe(world.i_open, world.member)
        post(world, "admin", world.i_open, created_at=(timezone.now() - timedelta(seconds=20)).isoformat())
        assert received(world.member).count() == 1

    @pytest.mark.parametrize("author", ["member", "project_admin", "guest"])
    def test_only_a_workspace_admin_can_back_date(self, world, tasks, author):
        subscribe(world.i_open, world.admin)
        post(world, author, world.i_open, created_at="2020-01-01T00:00:00Z")
        assert received(world.admin).count() == 1


@pytest.mark.contract
class TestEditAndDelete:
    def _existing(self, world, tasks, html="<p>first</p>", author="member"):
        response = post(world, author, world.i_open, html)
        Notification.objects.all().delete()
        EmailNotificationLog.objects.all().delete()
        return response.data["id"]

    @pytest.mark.parametrize("editor", ["member", "admin"])
    def test_edit_tells_subscribers(self, world, tasks, editor):
        subscribe(world.i_open, world.project_admin)
        comment_id = self._existing(world, tasks)
        response = world.c[editor].patch(
            url(world, world.i_open, comment_id), {"comment_html": "<p>second</p>"}, format="json"
        )
        assert response.status_code == status.HTTP_200_OK, response.data
        row = received(world.project_admin).get()
        assert row.data["issue_activity"]["verb"] == "updated"
        assert tasks.activity.call_args.kwargs["notification"] is True
        assert tasks.activity.call_args.kwargs["origin"]

    def test_edit_that_adds_a_mention_notifies_once(self, world, tasks):
        comment_id = self._existing(world, tasks)
        world.c["member"].patch(
            url(world, world.i_open, comment_id), {"comment_html": mention(world.guest)}, format="json"
        )
        assert [n.sender for n in received(world.guest)] == [MENTIONED]

    def test_edit_that_keeps_a_mention_does_not_mention_again(self, world, tasks):
        comment_id = self._existing(world, tasks, mention(world.project_admin))
        world.c["member"].patch(
            url(world, world.i_open, comment_id),
            {"comment_html": mention(world.project_admin) + "<p>more</p>"},
            format="json",
        )
        assert MENTIONED not in [n.sender for n in received(world.project_admin)]
        assert received(world.project_admin).count() == 1  # as a subscriber, once

    @pytest.mark.parametrize("deleter", ["member", "admin"])
    def test_delete_tells_subscribers(self, world, tasks, deleter):
        subscribe(world.i_open, world.project_admin)
        comment_id = self._existing(world, tasks)
        response = world.c[deleter].delete(url(world, world.i_open, comment_id))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        row = received(world.project_admin).get()
        assert row.data["issue_activity"]["verb"] == "deleted"
        assert tasks.activity.call_args.kwargs["notification"] is True
        assert tasks.activity.call_args.kwargs["origin"]

    def test_a_refused_edit_notifies_nobody(self, world, tasks):
        subscribe(world.i_open, world.project_admin)
        comment_id = self._existing(world, tasks, author="admin")
        response = world.c["guest"].patch(
            url(world, world.i_open, comment_id), {"comment_html": "<p>hijack</p>"}, format="json"
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert not Notification.objects.exists()


def _bad_mention(identifier):
    attr = "" if identifier is None else f' entity_identifier="{identifier}"'
    return f'<p><mention-component entity_name="user_mention"{attr} id="m-bad"></mention-component></p>'


BAD_IDS = pytest.mark.parametrize("bad", ["not-a-uuid", "", None], ids=["junk", "empty", "missing"])


@pytest.mark.contract
class TestAMalformedMentionDoesNotStopTheOthers:
    @BAD_IDS
    def test_comment(self, world, tasks, bad):
        subscribe(world.i_open, world.project_admin)
        post(world, "member", world.i_open, mention(world.guest) + _bad_mention(bad))
        assert [n.sender for n in received(world.guest)] == [MENTIONED]
        assert received(world.project_admin).count() == 1

    @BAD_IDS
    def test_description(self, world, tasks, bad):
        subscribe(world.i_open, world.project_admin)
        with patch("plane.api.views.issue.model_activity.delay"):
            response = world.c["member"].patch(
                f"/api/v1/workspaces/{world.ws.slug}/projects/{world.open.id}/work-items/{world.i_open.id}/",
                # The priority change is what a subscriber is told about: a description edit alone tells them nothing.
                {"description_html": mention(world.guest) + _bad_mention(bad), "priority": "high"},
                format="json",
            )
        assert response.status_code == status.HTTP_200_OK, response.data
        assert MENTIONED in [n.sender for n in received(world.guest)]
        assert received(world.project_admin).count() == 1


@pytest.mark.contract
class TestCommentEditSendsOnlyAcceptedFields:
    def test_a_description_key_mentions_and_subscribes_nobody(self, world, tasks):
        comment_id = post(world, "member", world.i_open, "<p>first</p>").data["id"]
        Notification.objects.all().delete()

        with patch("plane.api.views.issue.model_activity.delay") as webhook:
            response = world.c["member"].patch(
                url(world, world.i_open, comment_id),
                {"comment_html": "<p>second</p>", "description_html": mention(world.guest), "junk": "x"},
                format="json",
            )

        assert response.status_code == status.HTTP_200_OK, response.data
        assert not IssueSubscriber.objects.filter(issue=world.i_open, subscriber=world.guest).exists()
        assert not received(world.guest).exists()
        assert json.loads(tasks.activity.call_args.kwargs["requested_data"]) == {"comment_html": "<p>second</p>"}
        assert dict(webhook.call_args.kwargs["requested_data"]) == {"comment_html": "<p>second</p>"}
