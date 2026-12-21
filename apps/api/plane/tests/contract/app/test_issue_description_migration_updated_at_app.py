# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-143: the editor's silent block-ID migration save must not bump a work item's ``updated_at``.

Opening an item whose description was written through the API makes the editor add block IDs and save
the result with ``skip_activity``. That save changes no text, so it is persisted without touching
``updated_at``. Anything else (a text change, another field, no flag) bumps it as before.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import Issue, Project, ProjectMember, User, WorkspaceMember


@pytest.fixture(autouse=True)
def _no_background_tasks(mock_celery):
    yield


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(name="Desc", identifier="DSC", workspace=workspace)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    return project


@pytest.fixture
def member_client(workspace, project):
    unique = uuid4().hex[:8]
    user = User.objects.create(email=f"member-{unique}@plane.so", username=f"member_{unique}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=15)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


OLD_UPDATED_AT = timezone.now() - timedelta(days=30)


@pytest.fixture
def issue(project, workspace, create_user):
    issue = Issue(name="API item", project=project, workspace=workspace, description_html="<p>Written by MCP</p>")
    issue.save(created_by_id=create_user.id)
    # Pin an old timestamp (queryset update skips auto_now)
    Issue.objects.filter(pk=issue.pk).update(updated_at=OLD_UPDATED_AT)
    return Issue.objects.get(pk=issue.pk)


def url(issue):
    return f"/api/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/issues/{issue.id}/"


MIGRATED_HTML = '<p id="blk-1" data-block-id="blk-1">Written by MCP</p>'


@pytest.mark.contract
@pytest.mark.django_db
class TestDescriptionMigrationUpdatedAt:
    def test_migration_save_keeps_updated_at_but_saves_description(self, member_client, issue):
        response = member_client.patch(
            url(issue), {"description_html": MIGRATED_HTML, "skip_activity": "true"}, format="json"
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at == OLD_UPDATED_AT
        assert "blk-1" in issue.description_html
        assert issue.description_stripped == "Written by MCP"

    def test_normal_description_edit_bumps_updated_at(self, member_client, issue):
        response = member_client.patch(url(issue), {"description_html": MIGRATED_HTML}, format="json")

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT

    def test_flag_with_changed_text_still_bumps_updated_at(self, member_client, issue):
        response = member_client.patch(
            url(issue), {"description_html": "<p>Rewritten text</p>", "skip_activity": "true"}, format="json"
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert issue.description_stripped == "Rewritten text"

    def test_flag_with_another_field_still_bumps_updated_at(self, member_client, issue):
        response = member_client.patch(
            url(issue), {"description_html": MIGRATED_HTML, "name": "Renamed", "skip_activity": "true"}, format="json"
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert issue.name == "Renamed"

    def test_flag_only_name_edit_bumps_updated_at(self, member_client, issue):
        response = member_client.patch(url(issue), {"name": "Renamed", "skip_activity": "true"}, format="json")

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT

    def test_non_member_cannot_use_migration_save(self, workspace, issue):
        outsider = User.objects.create(email=f"out-{uuid4().hex[:8]}@plane.so", username=f"out_{uuid4().hex[:8]}")
        client = APIClient()
        client.force_authenticate(user=outsider)

        response = client.patch(url(issue), {"description_html": MIGRATED_HTML, "skip_activity": "true"}, format="json")

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)
        issue.refresh_from_db()
        assert "blk-1" not in issue.description_html
