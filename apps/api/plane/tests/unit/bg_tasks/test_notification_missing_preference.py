# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""notifications: a user with no UserNotificationPreference row (bot users never get one) must not
abort the whole run. Everyone else still gets their in-app notifications and email logs (PSR-110)."""

import json
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.serializers.json import DjangoJSONEncoder

from plane.app.serializers import IssueActivitySerializer
from plane.bgtasks.email_notification_task import send_email_notification
from plane.bgtasks.notification_task import notifications
from plane.db.models import (
    EmailNotificationLog,
    Issue,
    IssueActivity,
    IssueComment,
    IssueSubscriber,
    Notification,
    Project,
    ProjectMember,
    State,
    User,
    UserNotificationPreference,
    WorkspaceMember,
)

pytestmark = pytest.mark.unit

ADMIN, MEMBER = 20, 15


def _reraise(error):
    raise error


@pytest.fixture(autouse=True)
def raise_task_errors():
    # The task logs and swallows errors; re-raise so "nothing was created" can't pass on a crash.
    with patch("plane.bgtasks.notification_task.log_exception", side_effect=_reraise):
        yield


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(name="Notify", identifier="NTP", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=ADMIN)
    State.objects.create(name="Backlog", group="backlog", default=True, project=project, workspace=workspace)
    return project


@pytest.fixture
def make_member(db, workspace, project):
    def make(is_bot=False, with_preference=True):
        unique_id = uuid4().hex[:8]
        user = User.objects.create(email=f"user-{unique_id}@plane.so", username=f"user_{unique_id}", is_bot=is_bot)
        WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
        ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=MEMBER)
        if with_preference and not UserNotificationPreference.objects.filter(user=user).exists():
            UserNotificationPreference.objects.create(user=user)
        if not with_preference:
            UserNotificationPreference.all_objects.filter(user=user).delete()
            assert not UserNotificationPreference.all_objects.filter(user=user).exists()
        return user

    return make


@pytest.fixture
def parent_issue(project, create_user):
    issue = Issue(name="Parent work item", project=project, workspace=project.workspace)
    issue.save(created_by_id=create_user.id)
    return issue


@pytest.fixture
def sub_issue(project, create_user, parent_issue):
    issue = Issue(name="Sub work item", project=project, workspace=project.workspace, parent=parent_issue)
    issue.save(created_by_id=create_user.id)
    return issue


def _mention(*users):
    return "".join(
        f'<mention-component entity_name="user_mention" entity_identifier="{user.id}"></mention-component>'
        for user in users
    )


def _comment(issue, actor, html):
    comment = IssueComment.objects.create(
        issue=issue, project=issue.project, workspace=issue.workspace, actor=actor, comment_html=html
    )
    activity = IssueActivity.objects.create(
        issue=issue,
        project=issue.project,
        workspace=issue.workspace,
        actor=actor,
        verb="created",
        field="comment",
        comment="created a comment",
        new_value=html,
        new_identifier=comment.id,
        issue_comment=comment,
    )
    notifications(
        type="comment.activity.created",
        issue_id=str(issue.id),
        project_id=str(issue.project_id),
        actor_id=str(actor.id),
        subscriber=False,
        issue_activities_created=json.dumps(IssueActivitySerializer([activity], many=True).data, cls=DjangoJSONEncoder),
        requested_data=json.dumps({"id": str(comment.id), "comment_html": html}),
        current_instance=None,
    )


def _describe(issue, actor, html):
    activity = IssueActivity.objects.create(
        issue=issue,
        project=issue.project,
        workspace=issue.workspace,
        actor=actor,
        verb="updated",
        field="description",
        comment="updated the description to",
        new_value=html,
    )
    notifications(
        type="issue.activity.updated",
        issue_id=str(issue.id),
        project_id=str(issue.project_id),
        actor_id=str(actor.id),
        subscriber=False,
        issue_activities_created=json.dumps(IssueActivitySerializer([activity], many=True).data, cls=DjangoJSONEncoder),
        requested_data=json.dumps({"description_html": html}),
        current_instance=json.dumps({"description_html": "<p></p>"}),
    )


def _subscribe(issue, user):
    IssueSubscriber.objects.create(issue=issue, project=issue.project, workspace=issue.workspace, subscriber=user)


def _has_notification(user, issue):
    return Notification.objects.filter(receiver=user, entity_identifier=issue.id).exists()


def _has_email(user, issue):
    return EmailNotificationLog.objects.filter(receiver=user, entity_identifier=issue.id).exists()


@pytest.mark.parametrize("issue_fixture", ["parent_issue", "sub_issue"])
def test_comment_mention_emails_mentioned_user(request, issue_fixture, make_member, create_user):
    issue = request.getfixturevalue(issue_fixture)
    mentioned = make_member()

    _comment(issue, create_user, f"<p>{_mention(mentioned)}</p>")

    assert _has_notification(mentioned, issue)
    assert _has_email(mentioned, issue)


@pytest.mark.parametrize("issue_fixture", ["parent_issue", "sub_issue"])
def test_bot_subscriber_without_preference_does_not_block_mention(request, issue_fixture, make_member, create_user):
    issue = request.getfixturevalue(issue_fixture)
    bot = make_member(is_bot=True, with_preference=False)
    mentioned = make_member()
    _subscribe(issue, bot)

    _comment(issue, create_user, f"<p>{_mention(mentioned)}</p>")

    assert _has_notification(mentioned, issue)
    assert _has_email(mentioned, issue)
    # Bots never become recipients, and no preference row is created for them
    assert not _has_notification(bot, issue)
    assert not _has_email(bot, issue)
    assert not UserNotificationPreference.all_objects.filter(user=bot).exists()


@pytest.mark.parametrize("issue_fixture", ["parent_issue", "sub_issue"])
def test_bot_with_preference_row_is_still_not_notified(request, issue_fixture, make_member, create_user):
    issue = request.getfixturevalue(issue_fixture)
    bot = make_member(is_bot=True, with_preference=True)
    _subscribe(issue, bot)

    _comment(issue, create_user, f"<p>{_mention(bot)}</p>")

    assert not _has_notification(bot, issue)
    assert not _has_email(bot, issue)


def test_bot_is_not_notified_of_description_mention(parent_issue, make_member, create_user):
    bot = make_member(is_bot=True, with_preference=False)
    mentioned = make_member()

    _describe(parent_issue, create_user, f"<p>{_mention(bot, mentioned)}</p>")

    assert not _has_notification(bot, parent_issue)
    assert not _has_email(bot, parent_issue)
    assert _has_notification(mentioned, parent_issue)
    assert _has_email(mentioned, parent_issue)


def test_description_mention_without_preference_row_is_notified_and_emailed(parent_issue, make_member, create_user):
    mentioned = make_member(with_preference=False)

    _describe(parent_issue, create_user, f"<p>{_mention(mentioned)}</p>")

    assert _has_notification(mentioned, parent_issue)
    # Model defaults have mention emails on
    assert _has_email(mentioned, parent_issue)
    assert not UserNotificationPreference.all_objects.filter(user=mentioned).exists()


PREFERENCE_URL = "/api/users/me/notification-preferences/"


def test_user_without_preference_row_can_read_and_opt_out(parent_issue, make_member, create_user, api_client):
    user = make_member(with_preference=False)
    api_client.force_authenticate(user=user)

    response = api_client.get(PREFERENCE_URL)
    assert response.status_code == 200
    assert response.data["mention"] is True
    assert response.data["comment"] is True

    response = api_client.patch(PREFERENCE_URL, {"mention": False, "comment": False}, format="json")
    assert response.status_code == 200
    assert UserNotificationPreference.objects.filter(user=user, mention=False, comment=False).count() == 1

    # The next notification run respects the opt-out: in-app notification yes, email no
    _describe(parent_issue, create_user, f"<p>{_mention(user)}</p>")
    assert _has_notification(user, parent_issue)
    assert not _has_email(user, parent_issue)


@pytest.mark.parametrize("issue_fixture", ["parent_issue", "sub_issue"])
def test_subscriber_without_preference_still_notified_on_comment(request, issue_fixture, make_member, create_user):
    issue = request.getfixturevalue(issue_fixture)
    watcher = make_member(with_preference=False)
    _subscribe(issue, watcher)

    _comment(issue, create_user, "<p>A plain comment</p>")

    assert _has_notification(watcher, issue)
    # Model defaults have comment emails on
    assert _has_email(watcher, issue)


@pytest.mark.parametrize("issue_fixture", ["parent_issue", "sub_issue"])
def test_mentioned_user_without_preference_still_notified(request, issue_fixture, make_member, create_user):
    issue = request.getfixturevalue(issue_fixture)
    mentioned = make_member(with_preference=False)
    other = make_member()

    _comment(issue, create_user, f"<p>{_mention(mentioned, other)}</p>")

    assert _has_notification(mentioned, issue)
    assert _has_email(mentioned, issue)
    assert _has_notification(other, issue)
    assert _has_email(other, issue)


@pytest.mark.parametrize("issue_fixture", ["parent_issue", "sub_issue"])
def test_mention_email_preference_off_gets_notification_but_no_email(
    request, issue_fixture, make_member, create_user
):
    issue = request.getfixturevalue(issue_fixture)
    quiet = make_member()
    UserNotificationPreference.objects.filter(user=quiet).update(mention=False)
    loud = make_member()

    _comment(issue, create_user, f"<p>{_mention(quiet, loud)}</p>")

    assert _has_notification(quiet, issue)
    assert not _has_email(quiet, issue)
    assert _has_notification(loud, issue)
    assert _has_email(loud, issue)


def test_unexpected_error_is_logged_and_does_not_crash_the_task(sub_issue, make_member, create_user):
    mentioned = make_member()

    with (
        patch("plane.bgtasks.notification_task.log_exception") as log_exception,
        patch("plane.bgtasks.notification_task.get_notification_preference", side_effect=RuntimeError("boom")),
    ):
        _comment(sub_issue, create_user, f"<p>{_mention(mentioned)}</p>")

    assert log_exception.call_count == 1
    assert isinstance(log_exception.call_args.args[0], RuntimeError)
    assert not _has_notification(mentioned, sub_issue)


@pytest.mark.parametrize("kind", ["human", "bot", "inactive"])
def test_send_email_notification_skips_bot_and_inactive_receivers(kind, parent_issue, make_member):
    receiver = make_member(is_bot=kind == "bot")
    if kind == "inactive":
        User.objects.filter(pk=receiver.pk).update(is_active=False)

    with (
        patch("plane.bgtasks.email_notification_task.render_to_string", side_effect=RuntimeError("stop")) as render,
        patch("plane.bgtasks.email_notification_task.log_exception"),
        patch("plane.bgtasks.email_notification_task.EmailMultiAlternatives") as mail,
    ):
        send_email_notification(
            issue_id=str(parent_issue.id),
            notification_data={},
            receiver_id=str(receiver.id),
            email_notification_ids=[uuid4()],
        )

    mail.assert_not_called()
    # Only a human who is active gets as far as building the email
    assert render.called == (kind == "human")
