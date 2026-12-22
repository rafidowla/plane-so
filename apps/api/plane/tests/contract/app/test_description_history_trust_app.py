# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-143: ``skip_activity`` is only a request; the server decides whether a save is a first-open migration.

A save the server does not recognise is a normal edit: history is recorded and ``updated_at``/``updated_by``
move. A real first-open save leaves both alone and records nothing, for every role that can edit the item.
"""

import json
from datetime import timedelta
from pathlib import Path
from unittest import mock
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.bgtasks.issue_activities_task import issue_activity as real_issue_activity
from plane.db.models import (
    Intake,
    IntakeIssue,
    Issue,
    IssueActivity,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)
from plane.utils.content_validator import validate_html_content
from plane.utils.description_migration import is_description_migration_save
from plane.utils.html_processor import strip_tags

CAPTURES = json.loads((Path(__file__).parents[2] / "unit" / "utils" / "editor_migration_captures.json").read_text())
OLD_UPDATED_AT = timezone.now() - timedelta(days=30)
ISSUE_VIEWS = "plane.app.views.issue.base"
INTAKE_VIEWS = "plane.app.views.intake.base"
ROLES = ["admin", "project_admin", "member", "guest"]

STORED = '<p>See <a href="https://example.com/a">the plan</a></p>'
# The same content as the editor writes it back on first open.
MIGRATED = (
    '<p class="editor-paragraph-block" data-id="0b1e7d52-9c3a-4f10-8a51-000000000001">See '
    '<a target="_blank" rel="noopener noreferrer" href="https://example.com/a">the plan</a></p>'
)
# Looks like the save above, but points the link somewhere else.
HIDDEN_CHANGE = MIGRATED.replace("example.com/a", "example.com/elsewhere")


@pytest.fixture(autouse=True)
def _no_background_tasks(mock_celery):
    yield


class World:
    def __init__(self, workspace, project, users):
        self.workspace = workspace
        self.project = project
        self.users = users
        self.clients = {}
        for name, user in users.items():
            client = APIClient()
            client.force_authenticate(user=user)
            self.clients[name] = client

    def item(self, creator, html=STORED, name="Old item"):
        """An item last touched long ago by the admin, with ``html`` stored as the API stores it."""
        _, _, clean = validate_html_content(html)
        html = html if clean is None else clean
        issue = Issue(name=name, project=self.project, workspace=self.workspace)
        issue.save(created_by_id=self.users[creator].id)
        Issue.objects.filter(pk=issue.pk).update(
            description_html=html,
            description_stripped=strip_tags(html),
            updated_at=OLD_UPDATED_AT,
            updated_by_id=self.users["admin"].id,
        )
        return Issue.objects.get(pk=issue.pk)

    def url(self, issue):
        return f"/api/workspaces/{self.workspace.slug}/projects/{self.project.id}/issues/{issue.id}/"

    def intake_url(self, issue):
        return f"/api/workspaces/{self.workspace.slug}/projects/{self.project.id}/intake-issues/{issue.id}/"

    def intake_item(self, creator, html=STORED):
        intake, _ = Intake.objects.get_or_create(
            name="Intake", project=self.project, workspace=self.workspace, is_default=True
        )
        issue = self.item(creator, html=html)
        link = IntakeIssue.objects.create(
            intake=intake, project=self.project, workspace=self.workspace, issue=issue, status=-2
        )
        IntakeIssue.objects.filter(pk=link.pk).update(created_by_id=self.users[creator].id)
        return issue


@pytest.fixture
def world(db, workspace, create_user):
    project = Project.objects.create(name="Trust", identifier="TRS", workspace=workspace, intake_view=True)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    users = {"admin": create_user}
    for name, workspace_role, project_role in [("project_admin", 15, 20), ("member", 15, 15), ("guest", 5, 5)]:
        unique = uuid4().hex[:8]
        user = User.objects.create(email=f"{name}-{unique}@plane.so", username=f"{name}_{unique}")
        WorkspaceMember.objects.create(workspace=workspace, member=user, role=workspace_role)
        ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=project_role)
        users[name] = user
    return World(workspace, project, users)


@pytest.fixture
def activity():
    with mock.patch(f"{ISSUE_VIEWS}.issue_activity") as task:
        yield task


@pytest.fixture
def intake_activity():
    with mock.patch(f"{INTAKE_VIEWS}.issue_activity") as task:
        yield task


def activity_types(task):
    return [call.kwargs["type"] for call in task.delay.call_args_list]


def assert_normal_edit(issue, actor):
    issue.refresh_from_db()
    assert issue.updated_at > OLD_UPDATED_AT
    assert issue.updated_by_id == actor.id


def assert_untouched(issue, admin):
    issue.refresh_from_db()
    assert issue.updated_at == OLD_UPDATED_AT
    assert issue.updated_by_id == admin.id


@pytest.mark.contract
@pytest.mark.django_db
class TestHandMadeSkipActivity:
    @pytest.mark.parametrize("who", ROLES)
    @pytest.mark.parametrize(
        "html",
        [
            HIDDEN_CHANGE,
            '<p class="editor-paragraph-block" data-id="0b1e7d52-9c3a-4f10-8a51-000000000001">Something else</p>',
        ],
        ids=["link-target", "text"],
    )
    def test_hidden_description_change_is_recorded(self, world, activity, who, html):
        issue = world.item(who)

        response = world.clients[who].patch(
            world.url(issue), {"description_html": html, "skip_activity": "true"}, format="json"
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, getattr(response, "data", None)
        assert activity_types(activity) == ["issue.activity.updated"]
        assert activity.delay.call_args.kwargs["actor_id"] == str(world.users[who].id)
        assert_normal_edit(issue, world.users[who])

    @pytest.mark.parametrize("who", ROLES)
    def test_hidden_change_writes_a_history_row(self, world, who):
        issue = world.item(who)
        task = mock.MagicMock()
        task.delay.side_effect = lambda **kw: real_issue_activity.run(**{**kw, "origin": None, "notification": False})

        with mock.patch(f"{ISSUE_VIEWS}.issue_activity", task):
            world.clients[who].patch(
                world.url(issue), {"description_html": HIDDEN_CHANGE, "skip_activity": True}, format="json"
            )

        row = IssueActivity.objects.get(issue=issue, field="description")
        assert row.actor_id == world.users[who].id
        assert "example.com/elsewhere" in row.new_value

    @pytest.mark.parametrize("who", ROLES)
    def test_name_change_next_to_a_migration_is_recorded(self, world, activity, who):
        issue = world.item(who)

        response = world.clients[who].patch(
            world.url(issue),
            {"description_html": MIGRATED, "name": "Renamed", "skip_activity": "true"},
            format="json",
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, getattr(response, "data", None)
        assert activity_types(activity) == ["issue.activity.updated"]
        assert json.loads(activity.delay.call_args.kwargs["requested_data"])["name"] == "Renamed"
        assert_normal_edit(issue, world.users[who])


@pytest.mark.contract
@pytest.mark.django_db
class TestTrueMigrationSave:
    @pytest.mark.parametrize("who", ROLES)
    @pytest.mark.parametrize(
        "capture",
        [
            "table_plain",
            "table_row_attrs",
            "table_thead",
            "cells_spans_no_width",
            "images",
            "task_list",
            "lists_bare_li",
            "mentions",
            "links_sanitised",
            "callout",
            "newlines",
        ],
    )
    def test_first_open_keeps_updated_at_and_writes_no_history(self, world, activity, who, capture):
        sample = CAPTURES[capture]
        issue = world.item(who, html=sample["before"])

        response = world.clients[who].patch(
            world.url(issue), {"description_html": sample["after"], "skip_activity": "true"}, format="json"
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, getattr(response, "data", None)
        assert activity_types(activity) == []
        assert_untouched(issue, world.users["admin"])
        assert "data-id=" in issue.description_html

    def test_without_the_flag_it_is_a_normal_edit(self, world, activity):
        issue = world.item("member")

        world.clients["member"].patch(world.url(issue), {"description_html": MIGRATED}, format="json")

        assert activity_types(activity) == ["issue.activity.updated"]
        assert_normal_edit(issue, world.users["member"])

    def test_restricted_guest_cannot_migrate_someone_elses_item(self, world, activity):
        issue = world.item("member")

        response = world.clients["guest"].patch(
            world.url(issue), {"description_html": MIGRATED, "skip_activity": "true"}, format="json"
        )

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)
        issue.refresh_from_db()
        assert "0b1e7d52-9c3a-4f10-8a51-000000000001" not in issue.description_html
        assert activity_types(activity) == []


@pytest.mark.contract
@pytest.mark.django_db
class TestIntake:
    """The web inbox sends the description (and the flag) inside ``issue``."""

    @pytest.mark.parametrize("who", ["admin", "project_admin", "guest"])
    def test_first_open_keeps_updated_at_and_writes_no_history(self, world, intake_activity, who):
        sample = CAPTURES["table_plain"]
        issue = world.intake_item(who, html=sample["before"])

        response = world.clients[who].patch(
            world.intake_url(issue),
            {"issue": {"description_html": sample["after"], "skip_activity": "true"}},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert activity_types(intake_activity) == []
        assert_untouched(issue, world.users["admin"])
        assert "data-id=" in issue.description_html

    @pytest.mark.parametrize("who", ["admin", "project_admin", "guest"])
    @pytest.mark.parametrize("flag_inside_issue", [True, False], ids=["nested-flag", "top-level-flag"])
    def test_hidden_change_is_recorded(self, world, intake_activity, who, flag_inside_issue):
        issue = world.intake_item(who)
        body = {"issue": {"description_html": HIDDEN_CHANGE}}
        (body["issue"] if flag_inside_issue else body)["skip_activity"] = "true"

        response = world.clients[who].patch(world.intake_url(issue), body, format="json")

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert "issue.activity.updated" in activity_types(intake_activity)
        assert_normal_edit(issue, world.users[who])

    @pytest.mark.parametrize("who", ["admin", "project_admin", "guest"])
    def test_decoy_top_level_description_does_not_hide_the_change(self, world, intake_activity, who):
        issue = world.intake_item(who)
        body = {"issue": {"description_html": HIDDEN_CHANGE}, "description_html": "<p>x</p>", "skip_activity": True}

        response = world.clients[who].patch(world.intake_url(issue), body, format="json")

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert "issue.activity.updated" in activity_types(intake_activity)
        assert_normal_edit(issue, world.users[who])

    def test_name_change_next_to_a_migration_is_recorded(self, world, intake_activity):
        issue = world.intake_item("admin")

        response = world.clients["admin"].patch(
            world.intake_url(issue),
            {"issue": {"name": "Renamed", "description_html": MIGRATED, "skip_activity": "true"}},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert "issue.activity.updated" in activity_types(intake_activity)
        assert_normal_edit(issue, world.users["admin"])


CONCURRENT = "<p>Saved by someone else in between</p>"


def edit_between_check_and_write(views, issue):
    """Run the real migration check, then change the stored description before the view writes."""

    def check(*args):
        verdict = is_description_migration_save(*args)
        assert verdict is True
        Issue.objects.filter(pk=issue.pk).update(description_html=CONCURRENT)
        return verdict

    return mock.patch(f"{views}.is_description_migration_save", side_effect=check)


@pytest.mark.contract
@pytest.mark.django_db
class TestMigrationWriteDoesNotOverwriteANewerEdit:
    @pytest.mark.parametrize("who", ["admin", "guest"])
    def test_work_item(self, world, activity, who):
        issue = world.item(who)

        with edit_between_check_and_write(ISSUE_VIEWS, issue):
            response = world.clients[who].patch(
                world.url(issue), {"description_html": MIGRATED, "skip_activity": "true"}, format="json"
            )

        assert response.status_code == status.HTTP_204_NO_CONTENT, getattr(response, "data", None)
        assert activity_types(activity) == []
        assert_untouched(issue, world.users["admin"])
        assert issue.description_html == CONCURRENT

    @pytest.mark.parametrize("who", ["admin", "guest"])
    def test_intake_item(self, world, intake_activity, who):
        issue = world.intake_item(who)

        with edit_between_check_and_write(INTAKE_VIEWS, issue):
            response = world.clients[who].patch(
                world.intake_url(issue),
                {"issue": {"description_html": MIGRATED, "skip_activity": "true"}},
                format="json",
            )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert activity_types(intake_activity) == []
        assert_untouched(issue, world.users["admin"])
        assert issue.description_html == CONCURRENT
