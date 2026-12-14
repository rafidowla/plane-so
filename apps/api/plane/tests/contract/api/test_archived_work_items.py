# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the v1 archived work item list (the connector's ``workitem list_archived``), and
for a work item being the same one whether it is read by id or by identifier."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import Issue, Project, State, Workspace
from plane.db.models.api import APIToken
from plane.tests.factories import ProjectFactory, ProjectMemberFactory, UserFactory, WorkspaceMemberFactory

ADMIN, MEMBER, GUEST = 20, 15, 5


def _client(user):
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=APIToken.objects.create(user=user).token)
    return client


def _url(workspace, project, suffix="archived-work-items/"):
    return f"/api/v1/workspaces/{workspace.slug}/projects/{project.id}/{suffix}"


def _issue(project, state, name, **kwargs):
    return Issue.objects.create(name=name, project=project, workspace=project.workspace, state=state, **kwargs)


def _names(response):
    assert response.status_code == status.HTTP_200_OK, response.data
    return {row["name"] for row in response.data["results"]}


@pytest.fixture
def world(db, workspace, create_user):
    project = ProjectFactory(workspace=workspace, identifier="ARC")
    other = ProjectFactory(workspace=workspace, identifier="OTH")
    for each in (project, other):
        ProjectMemberFactory(project=each, member=create_user, role=ADMIN)
    done = State.objects.create(name="Done", group="completed", project=project, workspace=workspace)
    triage = State.objects.create(name="Triage", group="triage", project=project, workspace=workspace)
    other_done = State.objects.create(name="Done", group="completed", project=other, workspace=workspace)
    today = timezone.now().date()

    active = _issue(project, done, "active", priority="high")
    _issue(project, done, "archived high", priority="high", archived_at=today)
    _issue(project, done, "archived low", priority="low", archived_at=today)
    _issue(project, done, "archived draft", archived_at=today, is_draft=True)
    _issue(project, triage, "archived triage", archived_at=today)
    _issue(project, done, "archived deleted", archived_at=today, deleted_at=timezone.now())
    _issue(other, other_done, "archived elsewhere", archived_at=today)
    return SimpleNamespace(ws=workspace, project=project, active=active)


@pytest.mark.contract
@pytest.mark.django_db
class TestArchivedWorkItemList:
    def test_lists_only_this_projects_archived_work_items(self, api_key_client, world):
        response = api_key_client.get(_url(world.ws, world.project), {"per_page": 50})

        assert _names(response) == {"archived high", "archived low"}
        assert response.data["total_count"] == 2
        assert all(row["archived_at"] for row in response.data["results"])

    def test_active_list_still_leaves_archived_out(self, api_key_client, world):
        response = api_key_client.get(_url(world.ws, world.project, "work-items/"))

        assert _names(response) == {"active"}
        assert response.data["total_count"] == 1

    def test_paginates(self, api_key_client, world):
        first = api_key_client.get(_url(world.ws, world.project), {"per_page": 1})
        assert first.data["total_count"] == 2
        assert first.data["next_page_results"] is True

        second = api_key_client.get(_url(world.ws, world.project), {"per_page": 1, "cursor": first.data["next_cursor"]})
        assert second.data["next_page_results"] is False
        assert _names(first) | _names(second) == {"archived high", "archived low"}

    def test_empty_archive_is_an_empty_page(self, api_key_client, world):
        Issue.objects.filter(archived_at__isnull=False).update(archived_at=None)

        response = api_key_client.get(_url(world.ws, world.project))

        assert _names(response) == set()
        assert response.data["total_count"] == 0

    def test_pql_and_fields(self, api_key_client, world):
        response = api_key_client.get(_url(world.ws, world.project), {"pql": 'priority = "high"', "fields": "id,name"})

        assert _names(response) == {"archived high"}
        assert response.data["total_count"] == 1
        assert set(response.data["results"][0]) == {"id", "name"}

    def test_invalid_pql_answers_400(self, api_key_client, world):
        response = api_key_client.get(_url(world.ws, world.project), {"pql": "nonsense ="})
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_archived_project_lists_nothing(self, api_key_client, world):
        Project.objects.filter(id=world.project.id).update(archived_at=timezone.now())
        assert _names(api_key_client.get(_url(world.ws, world.project))) == set()

    @pytest.mark.parametrize(
        "role, expected",
        [
            (MEMBER, status.HTTP_200_OK),
            (GUEST, status.HTTP_403_FORBIDDEN),
            (None, status.HTTP_403_FORBIDDEN),
        ],
    )
    def test_only_project_members_and_admins(self, world, role, expected):
        user = UserFactory()
        WorkspaceMemberFactory(workspace=world.ws, member=user, role=MEMBER if role is None else role)
        if role is not None:
            ProjectMemberFactory(project=world.project, member=user, role=role)

        assert _client(user).get(_url(world.ws, world.project)).status_code == expected

    def test_deactivated_project_member_is_refused(self, world):
        user = UserFactory()
        WorkspaceMemberFactory(workspace=world.ws, member=user, role=MEMBER)
        ProjectMemberFactory(project=world.project, member=user, role=MEMBER, is_active=False)

        assert _client(user).get(_url(world.ws, world.project)).status_code == status.HTTP_403_FORBIDDEN

    def test_project_under_another_workspace_slug_is_refused(self, api_key_client, world, create_user):
        other_ws = Workspace.objects.create(name="Other", slug="other-ws", owner=create_user)
        WorkspaceMemberFactory(workspace=other_ws, member=create_user, role=ADMIN)

        assert api_key_client.get(_url(other_ws, world.project)).status_code == status.HTTP_403_FORBIDDEN

    def test_requires_authentication_and_is_read_only(self, api_key_client, world):
        assert APIClient().get(_url(world.ws, world.project)).status_code == status.HTTP_401_UNAUTHORIZED
        response = api_key_client.post(_url(world.ws, world.project), {"name": "x"}, format="json")
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED


@pytest.mark.contract
@pytest.mark.django_db
class TestWorkItemByIdAndIdentifier:
    @pytest.mark.parametrize("external_source", [None, "imported-assessment"])
    def test_id_from_the_identifier_lookup_works_everywhere(self, api_key_client, world, external_source):
        Issue.objects.filter(id=world.active.id).update(external_source=external_source)
        by_identifier = api_key_client.get(
            f"/api/v1/workspaces/{world.ws.slug}/work-items/ARC-{world.active.sequence_id}/"
        )
        assert by_identifier.status_code == status.HTTP_200_OK
        detail = _url(world.ws, world.project, f"work-items/{by_identifier.data['id']}/")

        by_id = api_key_client.get(detail)
        assert by_id.status_code == status.HTTP_200_OK
        for field in ("id", "name", "sequence_id", "state", "external_source"):
            assert by_id.data[field] == by_identifier.data[field]

        updated = api_key_client.patch(detail, {"name": "renamed"}, format="json")
        assert updated.status_code == status.HTTP_200_OK
        world.active.refresh_from_db()
        assert world.active.name == "renamed"

    def test_an_id_that_does_not_exist_answers_404(self, api_key_client, world):
        response = api_key_client.get(_url(world.ws, world.project, f"work-items/{uuid4()}/"))
        assert response.status_code == status.HTTP_404_NOT_FOUND
