# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Imported pytest fixtures are requested by parameter name, which F811 misreads as redefinition.
# ruff: noqa: F811

"""A restricted guest reads an image they uploaded while it is not linked to anything yet (for example an
image added to a work item that is still being written). Once it is linked, the normal rule applies, and
nobody else gains access.

Reuses the fixtures of the sibling sub-resource test module.
"""

from unittest import mock
from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    FileAsset,
    Page,
    ProjectMember,
    ProjectPage,
    User,
    WorkspaceMember,
)
from plane.tests.contract.app.test_guest_issue_subresource_scope_app import (  # noqa: F401
    _make_comment,
    foreign_issue,
    guest,
    guest_client,
    own_issue,
    project,
)

S3_STORAGE_PATH = "plane.app.views.asset.v2.S3Storage"

READ_URLS = [
    "/api/assets/v2/workspaces/{slug}/download/{asset_id}/",
    "/api/assets/v2/workspaces/{slug}/projects/{project_id}/download/{asset_id}/",
    "/api/assets/v2/workspaces/{slug}/{asset_id}/",
    "/api/assets/v2/workspaces/{slug}/projects/{project_id}/{asset_id}/",
]
WORKSPACE_ASSET_URL = "/api/assets/v2/workspaces/{slug}/{asset_id}/"

ALL_ALLOWED = [status.HTTP_302_FOUND] * 4
ALL_REFUSED = [status.HTTP_403_FORBIDDEN] * 4


def _codes(client, workspace, project, asset):
    """Status codes of every read route for ``asset``; storage is mocked."""
    with mock.patch(S3_STORAGE_PATH) as storage:
        storage.return_value.generate_presigned_url.return_value = "https://example.com/s"
        return [
            client.get(tpl.format(slug=workspace.slug, project_id=project.id, asset_id=asset.id)).status_code
            for tpl in READ_URLS
        ]


def _image(workspace, project, uploader, entity_type=FileAsset.EntityTypeContext.ISSUE_DESCRIPTION, **fields):
    mime = fields.pop("mime", "image/png")
    asset = FileAsset.objects.create(
        attributes={"name": "shot.png", "type": mime, "size": 100},
        asset=f"{workspace.id}/{uuid4().hex}-shot.png",
        workspace=workspace,
        project=project,
        entity_type=entity_type,
        is_uploaded=True,
        **fields,
    )
    # save() takes created_by from the request, and there is none here
    FileAsset.objects.filter(pk=asset.pk).update(created_by=uploader)
    asset.refresh_from_db()
    assert asset.created_by_id == uploader.id
    return asset


def _person(workspace, project, role, in_project=True):
    unique = uuid4().hex[:8]
    user = User.objects.create(email=f"p-{unique}@plane.so", username=f"p_{unique}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=role)
    if in_project:
        ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return user, client


IMAGE_TYPES = [FileAsset.EntityTypeContext.ISSUE_DESCRIPTION, FileAsset.EntityTypeContext.COMMENT_DESCRIPTION]


@pytest.mark.contract
@pytest.mark.django_db
class TestGuestOwnUnlinkedImage:
    @pytest.mark.parametrize("entity_type", IMAGE_TYPES)
    def test_restricted_guest_reads_their_own(self, guest, guest_client, workspace, project, entity_type):
        asset = _image(workspace, project, guest, entity_type)

        assert _codes(guest_client, workspace, project, asset) == ALL_ALLOWED

    def test_linked_to_their_own_item_stays_readable(self, guest, guest_client, workspace, project, own_issue):
        asset = _image(workspace, project, guest, issue_id=own_issue.id)

        assert _codes(guest_client, workspace, project, asset) == ALL_ALLOWED

    def test_linked_to_someone_elses_item_is_refused(
        self, guest, guest_client, workspace, project, foreign_issue, create_user
    ):
        on_issue = _image(workspace, project, guest, issue_id=foreign_issue.id)
        comment = _make_comment(foreign_issue, project, workspace, create_user)
        on_comment = _image(
            workspace, project, guest, FileAsset.EntityTypeContext.COMMENT_DESCRIPTION, comment_id=comment.id
        )

        assert _codes(guest_client, workspace, project, on_issue) == ALL_REFUSED
        assert _codes(guest_client, workspace, project, on_comment) == ALL_REFUSED

    def test_linked_to_a_page_is_refused(self, guest, guest_client, workspace, project, create_user):
        page = Page.objects.create(name="Notes", workspace=workspace, owned_by=create_user)
        ProjectPage.objects.create(page=page, project=project, workspace=workspace)
        asset = _image(workspace, project, guest, page_id=page.id)

        assert _codes(guest_client, workspace, project, asset) == ALL_REFUSED

    def test_other_restricted_guest_is_refused(self, guest, workspace, project):
        asset = _image(workspace, project, guest)
        _, other = _person(workspace, project, role=5)

        assert _codes(other, workspace, project, asset) == ALL_REFUSED

    def test_someone_outside_the_project_is_refused(self, guest, workspace, project):
        asset = _image(workspace, project, guest)
        _, outsider = _person(workspace, project, role=15, in_project=False)

        codes = _codes(outsider, workspace, project, asset)

        assert set(codes) <= {status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND}

    def test_guest_removed_from_the_project_is_refused(self, guest, guest_client, workspace, project):
        asset = _image(workspace, project, guest)
        ProjectMember.objects.filter(project=project, member=guest).update(is_active=False)

        assert _codes(guest_client, workspace, project, asset) == ALL_REFUSED

    def test_guest_removed_from_the_workspace_is_refused(self, guest, guest_client, workspace, project):
        asset = _image(workspace, project, guest)
        ProjectMember.objects.filter(project=project, member=guest).update(is_active=False)
        WorkspaceMember.objects.filter(workspace=workspace, member=guest).update(is_active=False)

        assert _codes(guest_client, workspace, project, asset) == ALL_REFUSED

    @pytest.mark.parametrize(
        "entity_type,mime",
        [
            (FileAsset.EntityTypeContext.COMMENT_DESCRIPTION, "application/pdf"),
            (FileAsset.EntityTypeContext.ISSUE_ATTACHMENT, "image/png"),
        ],
        ids=["comment-file-not-an-image", "work-item-attachment"],
    )
    def test_other_unlinked_files_are_still_refused(self, guest, guest_client, workspace, project, entity_type, mime):
        asset = _image(workspace, project, guest, entity_type, mime=mime)

        assert _codes(guest_client, workspace, project, asset) == ALL_REFUSED

    def test_reading_does_not_allow_changing(self, guest, guest_client, workspace, project):
        asset = _image(workspace, project, guest)
        url = WORKSPACE_ASSET_URL.format(slug=workspace.slug, asset_id=asset.id)

        assert guest_client.patch(url, {}, format="json").status_code == status.HTTP_403_FORBIDDEN
        assert guest_client.delete(url).status_code == status.HTTP_403_FORBIDDEN
        asset.refresh_from_db()
        assert asset.is_deleted is False

    @pytest.mark.parametrize("role", [20, 15], ids=["project_admin", "member"])
    def test_team_access_is_unchanged(self, guest, workspace, project, role):
        asset = _image(workspace, project, guest)
        _, client = _person(workspace, project, role=role)

        assert _codes(client, workspace, project, asset) == ALL_ALLOWED
