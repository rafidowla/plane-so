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
from plane.utils.html_processor import strip_tags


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


# What the editor sends back after it adds its block IDs and default classes to "<p>Written by MCP</p>".
MIGRATED_HTML = '<p class="editor-paragraph-block" data-id="0b1e7d52-9c3a-4f10-8a51-000000000001">Written by MCP</p>'


def set_description(issue, html):
    """Store ``html`` as the item's description the way an API/MCP write does, with an old timestamp."""
    Issue.objects.filter(pk=issue.pk).update(
        description_html=html, description_stripped=strip_tags(html) if html else None, updated_at=OLD_UPDATED_AT
    )
    return Issue.objects.get(pk=issue.pk)


def migrate(client, issue, html, **extra):
    return client.patch(url(issue), {"description_html": html, "skip_activity": "true", **extra}, format="json")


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
        assert "0b1e7d52-9c3a-4f10-8a51-000000000001" in issue.description_html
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

    def test_multi_paragraph_with_newlines_between_blocks_is_a_migration(self, member_client, issue):
        issue = set_description(
            issue, "<h2>Plan</h2>\n<p>First</p>\n<p>Second</p>\n<ul>\n<li>one</li>\n<li>two</li>\n</ul>"
        )
        migrated = (
            '<h2 class="editor-heading-block" data-id="00000000-0000-4000-8000-000000000061">Plan</h2>'
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000062">First</p>'
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000063">Second</p>'
            '<ul class="list-disc pl-7 space-y-(--list-spacing-y)" data-id="00000000-0000-4000-8000-000000000064">'
            '<li class="not-prose space-y-2" data-id="00000000-0000-4000-8000-000000000065">'
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000066">one</p></li>'
            '<li class="not-prose space-y-2" data-id="00000000-0000-4000-8000-000000000067">'
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000068">two</p></li>'
            "</ul>"
        )

        response = migrate(member_client, issue, migrated)

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at == OLD_UPDATED_AT
        assert 'data-id="00000000-0000-4000-8000-000000000068"' in issue.description_html

    def test_entities_are_a_migration(self, member_client, issue):
        issue = set_description(issue, "<p>Tom &amp; Jerry&nbsp;&lt;3</p>")

        response = migrate(
            member_client,
            issue,
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000078">Tom &amp; '
            "Jerry&nbsp;&lt;3</p>",
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at == OLD_UPDATED_AT
        assert issue.description_stripped == "Tom & Jerry\xa0<3"

    def test_link_with_editor_defaults_is_a_migration(self, member_client, issue):
        issue = set_description(issue, '<p>See <a href="https://example.com/a">the doc</a></p>')

        response = migrate(
            member_client,
            issue,
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000078">See <a '
            'target="_blank" rel="noopener noreferrer nofollow" '
            'class="text-accent-secondary underline" href="https://example.com/a">the doc</a></p>',
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at == OLD_UPDATED_AT

    def test_changed_link_href_with_same_text_bumps_updated_at(self, member_client, issue):
        issue = set_description(issue, '<p>See <a href="https://example.com/a">the doc</a></p>')

        response = migrate(member_client, issue, '<p>See <a href="https://evil.example.net/a">the doc</a></p>')

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert "evil.example.net" in issue.description_html

    def test_changed_mention_target_bumps_updated_at(self, member_client, issue):
        old = (
            '<p>Hi <mention-component entity_identifier="11111111-1111-1111-1111-111111111111" '
            'entity_name="user_mention" id="m1"></mention-component></p>'
        )
        new = old.replace("11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222")
        issue = set_description(issue, old)

        response = migrate(member_client, issue, new)

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert "22222222-2222" in issue.description_html

    def test_changed_image_src_bumps_updated_at(self, member_client, issue):
        issue = set_description(issue, '<p>x</p><img src="https://example.com/a.png">')

        response = migrate(member_client, issue, '<p>x</p><img src="https://example.com/b.png">')

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT

    def test_image_added_to_empty_description_bumps_updated_at(self, member_client, issue):
        issue = set_description(issue, "")

        response = migrate(member_client, issue, '<img src="https://example.com/a.png">')

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert "a.png" in issue.description_html

    def test_description_json_with_the_flag_takes_the_normal_path(self, member_client, issue):
        response = migrate(member_client, issue, MIGRATED_HTML, description_json={"type": "doc", "content": []})

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT

    def test_description_binary_with_the_flag_takes_the_normal_path(self, member_client, issue):
        response = migrate(member_client, issue, MIGRATED_HTML, description_binary="AAAA")

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert "0b1e7d52-9c3a-4f10-8a51-000000000001" in issue.description_html

    def test_changed_ruby_text_bumps_updated_at(self, member_client, issue):
        issue = set_description(issue, "<p><ruby>漢<rt>kan</rt></ruby></p>")

        response = migrate(
            member_client, issue, '<p data-id="00000000-0000-4000-8000-000000000078"><ruby>漢<rt>evil</rt></ruby></p>'
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT
        assert "evil" in issue.description_html

    def test_removed_space_inside_inline_element_bumps_updated_at(self, member_client, issue):
        issue = set_description(issue, "<p>a<strong> </strong>b</p>")

        response = migrate(
            member_client, issue, '<p data-id="00000000-0000-4000-8000-000000000078">a<strong></strong>b</p>'
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT

    def test_link_styling_on_a_paragraph_bumps_updated_at(self, member_client, issue):
        response = migrate(
            member_client, issue, '<p class="text-accent-secondary underline cursor-pointer">Written by MCP</p>'
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at > OLD_UPDATED_AT

    def test_image_as_the_editor_sends_it_back_is_a_migration(self, member_client, issue):
        issue = set_description(issue, '<p>x</p><image-component src="asset-1"></image-component>')

        response = migrate(
            member_client,
            issue,
            '<p class="editor-paragraph-block" data-id="00000000-0000-4000-8000-000000000070">x</p>'
            '<image-component src="asset-1" width="35%" '
            'height="auto" alignment="left" status="pending" data-id="00000000-0000-4000-8000-000000000069">'
            "</image-component>",
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        issue.refresh_from_db()
        assert issue.updated_at == OLD_UPDATED_AT
        assert 'data-id="00000000-0000-4000-8000-000000000069"' in issue.description_html

    def test_non_member_cannot_use_migration_save(self, workspace, issue):
        outsider = User.objects.create(email=f"out-{uuid4().hex[:8]}@plane.so", username=f"out_{uuid4().hex[:8]}")
        client = APIClient()
        client.force_authenticate(user=outsider)

        response = client.patch(url(issue), {"description_html": MIGRATED_HTML, "skip_activity": "true"}, format="json")

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)
        issue.refresh_from_db()
        assert "0b1e7d52-9c3a-4f10-8a51-000000000001" not in issue.description_html
