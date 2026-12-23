# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""PSR-117 -- export a work item list (project, cycle, module, saved view) as shown on screen.

The request is made over HTTP and the background job is run inline; only the upload to storage is replaced,
so the tests open the very zip a person would download.
"""

import csv
import io
import json
import signal
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.db import connection, transaction
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework import status
from rest_framework.test import APIClient

from plane.bgtasks.export_task import view_export_task
from plane.db.models import (
    Cycle,
    CycleIssue,
    Estimate,
    EstimatePoint,
    ExporterHistory,
    FileAsset,
    Issue,
    IssueAssignee,
    IssueDescriptionVersion,
    IssueLabel,
    IssueLink,
    IssueView,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.utils import issue_view_export

EXPORT_URL = "/api/workspaces/{slug}/projects/{project_id}/export-work-items/"
LIST_URL = "/api/workspaces/{slug}/projects/{project_id}/issues/"
HISTORY_URL = "/api/workspaces/{slug}/export-issues/"

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


def make_user(first_name, workspace=None, workspace_role=15, project=None, project_role=None):
    unique = uuid4().hex[:8]
    user = User.objects.create(
        email=f"{first_name.lower()}-{unique}@plane.so",
        username=f"{first_name.lower()}_{unique}",
        first_name=first_name,
        last_name="Tester",
        display_name=first_name.lower(),
    )
    if workspace:
        WorkspaceMember.objects.create(workspace=workspace, member=user, role=workspace_role)
    if project and project_role:
        ProjectMember.objects.create(project=project, member=user, workspace=project.workspace, role=project_role)
    return user


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def make_issue(project, name, author, minutes=0, **fields):
    """A work item with a fixed author and creation time (``save`` overwrites both otherwise)."""
    issue = Issue(name=name, project=project, workspace=project.workspace, **fields)
    issue.save(created_by_id=author.id)
    created = datetime(2026, 3, 1, 12, 0, tzinfo=dt_timezone.utc) + timedelta(minutes=minutes)
    Issue.all_objects.filter(pk=issue.pk).update(created_at=created, updated_at=created)
    return issue


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(
        name="Export Project",
        identifier="EXP",
        workspace=workspace,
        created_by=create_user,
        cycle_view=True,
        module_view=True,
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    return project


@pytest.fixture
def states(project):
    return {
        name: State.objects.create(
            project=project, workspace=project.workspace, name=name, group=group, color="#000000"
        )
        for name, group in (("Todo", "unstarted"), ("Doing", "started"))
    }


@pytest.fixture
def member(workspace, project):
    return make_user("Mina", workspace, 15, project, 15)


@pytest.fixture
def guest(workspace, project):
    """A project guest of a project that hides other people's work items (the default)."""
    return make_user("Gus", workspace, 15, project, 5)


@pytest.fixture
def issues(project, states, create_user, member, guest):
    """Three visible items (one by the guest), in a known order."""
    return {
        "alpha": make_issue(
            project,
            "Alpha",
            create_user,
            minutes=1,
            state=states["Todo"],
            priority="low",
            start_date=date(2026, 3, 5),
            target_date=date(2026, 3, 20),
        ),
        "bravo": make_issue(
            project, "Bravo", member, minutes=2, state=states["Doing"], priority="urgent", start_date=date(2026, 3, 2)
        ),
        "charlie": make_issue(project, "Charlie", guest, minutes=3, state=states["Todo"], priority="medium"),
    }


@pytest.fixture
def uploads():
    """Run the job inline and keep each zip instead of sending it to storage."""
    captured = []

    def fake_upload(zip_file, workspace_id, token_id, slug):
        captured.append(zip_file.getvalue())
        ExporterHistory.objects.filter(token=token_id).update(status="completed", url="https://files.test/x.zip")

    with (
        patch("plane.bgtasks.export_task.upload_to_s3", side_effect=fake_upload),
        patch("plane.app.views.exporter.base.view_export_task.delay", side_effect=view_export_task),
    ):
        yield captured


@pytest.fixture
def queued():
    """Accept requests but do not run the job, so a test can run it later."""
    with patch("plane.app.views.exporter.base.view_export_task.delay") as delay:
        yield delay


def post_export(user, project, **overrides):
    body = {
        "source": "project",
        "provider": "csv",
        "columns": ["key", "state", "priority"],
        "order_by": "-created_at",
        **overrides,
    }
    url = EXPORT_URL.format(slug=project.workspace.slug, project_id=project.id)
    return client_for(user).post(url, body, format="json")


def open_zip(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        (name,) = archive.namelist()
        return name, archive.read(name)


def read_table(blob):
    name, content = open_zip(blob)
    if name.endswith(".csv"):
        return list(csv.reader(io.StringIO(content.decode("utf-8"), newline="")))
    sheet = load_workbook(io.BytesIO(content)).active
    return [["" if cell is None else cell for cell in row] for row in sheet.iter_rows(values_only=True)]


def export(user, project, uploads, **overrides):
    """Export and return ``(header, rows)``."""
    response = post_export(user, project, **overrides)
    assert response.status_code == status.HTTP_201_CREATED, response.data
    exporter = ExporterHistory.objects.get(pk=response.data["id"])
    assert exporter.status == "completed", exporter.reason
    header, *rows = read_table(uploads[-1])
    return header, rows


def names(header, rows):
    column = header.index("Work item")
    return [row[column] for row in rows]


def list_names(user, project, **params):
    url = LIST_URL.format(slug=project.workspace.slug, project_id=project.id)
    response = client_for(user).get(url, {"per_page": 100, **params})
    assert response.status_code == status.HTTP_200_OK, response.data
    return [row["name"] for row in response.data["results"]]


class TestFileMatchesScreen:
    @pytest.mark.parametrize("provider", ["csv", "xlsx"])
    def test_columns_headers_and_values(self, project, issues, member, uploads, provider):
        label_b = Label.objects.create(project=project, workspace=project.workspace, name="beta")
        label_a = Label.objects.create(project=project, workspace=project.workspace, name="Apple")
        for label in (label_b, label_a):
            IssueLabel.objects.create(issue=issues["alpha"], label=label, project=project)
        IssueAssignee.objects.create(issue=issues["alpha"], assignee=member, project=project)
        cycle = Cycle.objects.create(name="Sprint 1", project=project, owned_by=member)
        CycleIssue.objects.create(issue=issues["alpha"], cycle=cycle, project=project)
        module = Module.objects.create(name="Billing", project=project)
        ModuleIssue.objects.create(issue=issues["alpha"], module=module, project=project)
        estimate = Estimate.objects.create(name="Points", project=project, type="points")
        point = EstimatePoint.objects.create(estimate=estimate, project=project, key=1, value="5")
        Project.objects.filter(pk=project.pk).update(estimate=estimate)
        Issue.all_objects.filter(pk=issues["alpha"].pk).update(estimate_point=point)
        IssueLink.objects.create(issue=issues["alpha"], url="https://example.com", project=project)
        FileAsset.objects.create(
            issue=issues["alpha"],
            project=project,
            workspace=project.workspace,
            entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
            is_uploaded=True,
            asset="a.txt",
        )
        make_issue(project, "Alpha child", member, minutes=0, parent=issues["alpha"])
        columns = [
            "estimate",
            "key",
            "state",
            "priority",
            "assignee",
            "labels",
            "modules",
            "cycle",
            "start_date",
            "due_date",
            "created_on",
            "updated_on",
            "link",
            "attachment_count",
            "sub_issue_count",
        ]

        header, rows = export(member, project, uploads, provider=provider, columns=columns, sub_issue=False)

        assert header == [
            "ID",
            "Work item",
            "Estimate",
            "State",
            "Priority",
            "Assignees",
            "Labels",
            "Modules",
            "Cycle",
            "Start date",
            "Due date",
            "Created on",
            "Updated on",
            "Link",
            "Attachment",
            "Sub-work item",
        ]
        alpha = dict(zip(header, rows[names(header, rows).index("Alpha")]))
        assert {key: str(value) for key, value in alpha.items()} == {
            "ID": f"EXP-{issues['alpha'].sequence_id}",
            "Work item": "Alpha",
            "Estimate": "5",
            "State": "Todo",
            "Priority": "Low",
            "Assignees": "mina",
            "Labels": "Apple, beta",
            "Modules": "Billing",
            "Cycle": "Sprint 1",
            "Start date": "Mar 05, 2026",
            "Due date": "Mar 20, 2026",
            "Created on": "Mar 01, 2026",
            "Updated on": "Mar 01, 2026",
            "Link": "1",
            "Attachment": "1",
            "Sub-work item": "1",
        }

    def test_only_requested_columns_and_title_is_always_there(self, project, issues, member, uploads):
        header, rows = export(member, project, uploads, columns=["priority"])
        assert header == ["Work item", "Priority"]
        assert all(len(row) == 2 for row in rows)

    def test_no_columns_at_all(self, project, issues, member, uploads):
        header, rows = export(member, project, uploads, columns=[])
        assert header == ["Work item"]
        assert len(rows) == 3

    def test_dates_use_the_persons_time_zone(self, project, issues, member, uploads):
        # 12:01 UTC on Mar 1 is already Mar 2 in Auckland.
        User.objects.filter(pk=member.pk).update(user_timezone="Pacific/Auckland")
        header, rows = export(member, project, uploads, columns=["created_on", "due_date"])
        alpha = rows[names(header, rows).index("Alpha")]
        assert alpha[1:] == ["Mar 02, 2026", "Mar 20, 2026"]

    @pytest.mark.parametrize(
        "order_by", ["sort_order", "-created_at", "-updated_at", "start_date", "-priority", "target_date"]
    )
    def test_same_order_as_the_list(self, project, issues, member, uploads, order_by):
        """Every order the list's sort menu offers gives the file the order the list itself returns."""
        expected = list_names(member, project, order_by=order_by)
        header, rows = export(member, project, uploads, order_by=order_by)
        assert names(header, rows) == expected

    @pytest.mark.parametrize("sub_issue", [True, False])
    @pytest.mark.parametrize("filters", [{}, {"priority__in": "urgent,low"}, {"and": [{"priority__in": "urgent,low"}]}])
    def test_same_rows_as_the_list(self, project, issues, member, uploads, filters, sub_issue):
        make_issue(project, "Alpha child", member, minutes=9, parent=issues["alpha"], priority="urgent")
        expected = list_names(member, project, filters=json.dumps(filters), sub_issue="true" if sub_issue else "false")
        header, rows = export(member, project, uploads, filters=filters, sub_issue=sub_issue)
        assert names(header, rows) == expected

    def test_filters_may_be_a_json_string(self, project, issues, member, uploads):
        header, rows = export(member, project, uploads, filters=json.dumps({"priority__in": "urgent"}))
        assert names(header, rows) == ["Bravo"]

    def test_no_archived_draft_or_intake_rows(self, project, states, issues, member, uploads):
        make_issue(project, "Archived", member, archived_at=date(2026, 3, 1))
        make_issue(project, "Draft", member, is_draft=True)
        triage = State.all_state_objects.create(
            project=project, workspace=project.workspace, name="Triage", group="triage", color="#000000"
        )
        make_issue(project, "Intake", member, state=triage)
        deleted = make_issue(project, "Deleted", member)
        Issue.all_objects.filter(pk=deleted.pk).update(deleted_at=timezone.now())

        header, rows = export(member, project, uploads)
        assert names(header, rows) == ["Charlie", "Bravo", "Alpha"]

    def test_no_repeated_rows_with_many_assignees_labels_and_modules(self, project, issues, member, uploads):
        other = make_user("Omar", project.workspace, 15, project, 15)
        cycle = Cycle.objects.create(name="Sprint 1", project=project, owned_by=member)
        CycleIssue.objects.create(issue=issues["alpha"], cycle=cycle, project=project)
        labels = [Label.objects.create(project=project, workspace=project.workspace, name=n) for n in ("x", "y")]
        modules = [Module.objects.create(name=n, project=project) for n in ("m1", "m2")]
        for user in (member, other):
            IssueAssignee.objects.create(issue=issues["alpha"], assignee=user, project=project)
        for label in labels:
            IssueLabel.objects.create(issue=issues["alpha"], label=label, project=project)
        for module in modules:
            ModuleIssue.objects.create(issue=issues["alpha"], module=module, project=project)
        filters = {
            "and": [
                {"assignee_id__in": f"{member.id},{other.id}"},
                {"label_id__in": f"{labels[0].id},{labels[1].id}"},
                {"module_id__in": f"{modules[0].id},{modules[1].id}"},
            ]
        }

        header, rows = export(
            member,
            project,
            uploads,
            filters=filters,
            columns=["assignee", "labels", "modules"],
            order_by="labels__name",
        )
        assert rows == [["Alpha", "mina, omar", "x, y", "m1, m2"]]

    @pytest.mark.parametrize(
        "order_by,expected",
        [
            # Empty values stay at the bottom in both directions.
            ("assignees__first_name", ["Bravo", "Alpha", "Charlie"]),
            ("-assignees__first_name", ["Alpha", "Bravo", "Charlie"]),
            ("labels__name", ["Charlie", "Alpha", "Bravo"]),
            ("state__name", ["Bravo", "Charlie", "Alpha"]),
            ("-state__name", ["Charlie", "Alpha", "Bravo"]),
            ("priority", ["Alpha", "Charlie", "Bravo"]),
            # As on screen: items with no links count as "largest".
            ("link_count", ["Bravo", "Charlie", "Alpha"]),
            ("-link_count", ["Charlie", "Alpha", "Bravo"]),
        ],
    )
    def test_column_header_sorts_match_the_screen(self, project, issues, member, uploads, order_by, expected):
        zed = make_user("Zed", project.workspace, 15, project, 15)
        IssueAssignee.objects.create(issue=issues["alpha"], assignee=zed, project=project)
        IssueAssignee.objects.create(issue=issues["bravo"], assignee=member, project=project)
        label = Label.objects.create(project=project, workspace=project.workspace, name="ant")
        other = Label.objects.create(project=project, workspace=project.workspace, name="Bee")
        IssueLabel.objects.create(issue=issues["charlie"], label=label, project=project)
        IssueLabel.objects.create(issue=issues["alpha"], label=other, project=project)
        IssueLink.objects.create(issue=issues["bravo"], url="https://example.com/1", project=project)

        header, rows = export(member, project, uploads, order_by=order_by)
        assert names(header, rows) == expected


class TestSources:
    def test_cycle_page_exports_only_that_cycle(self, project, issues, member, uploads):
        cycle = Cycle.objects.create(name="Sprint 1", project=project, owned_by=member)
        CycleIssue.objects.create(issue=issues["bravo"], cycle=cycle, project=project)
        header, rows = export(member, project, uploads, source="cycle", source_id=str(cycle.id))
        assert names(header, rows) == ["Bravo"]

    def test_module_page_exports_only_that_module(self, project, issues, member, uploads):
        module = Module.objects.create(name="Billing", project=project)
        ModuleIssue.objects.create(issue=issues["alpha"], module=module, project=project)
        header, rows = export(member, project, uploads, source="module", source_id=str(module.id))
        assert names(header, rows) == ["Alpha"]

    @pytest.mark.parametrize("access", [0, 1])
    def test_own_view_and_public_view(self, project, issues, member, uploads, access):
        owner = member if access == 0 else make_user("Owen", project.workspace, 15, project, 15)
        view = IssueView.objects.create(
            name="Mine", project=project, workspace=project.workspace, owned_by=owner, access=access
        )
        header, rows = export(
            member, project, uploads, source="view", source_id=str(view.id), filters={"priority__in": "urgent"}
        )
        assert names(header, rows) == ["Bravo"]

    def test_someone_elses_private_view_is_not_found(self, project, issues, member, queued):
        owner = make_user("Owen", project.workspace, 15, project, 15)
        view = IssueView.objects.create(
            name="Private", project=project, workspace=project.workspace, owned_by=owner, access=0
        )
        response = post_export(member, project, source="view", source_id=str(view.id))
        assert response.status_code == status.HTTP_404_NOT_FOUND
        queued.assert_not_called()

    def test_restricted_guest_cannot_use_another_persons_public_view(self, project, issues, member, guest, queued):
        view = IssueView.objects.create(
            name="Public", project=project, workspace=project.workspace, owned_by=member, access=1
        )
        response = post_export(guest, project, source="view", source_id=str(view.id))
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.parametrize("source", ["cycle", "module", "view"])
    def test_source_of_another_project_is_not_found(self, project, issues, member, queued, source):
        other = Project.objects.create(name="Other", identifier="OTH", workspace=project.workspace)
        ProjectMember.objects.create(project=other, member=member, workspace=project.workspace, role=15)
        record = {
            "cycle": lambda: Cycle.objects.create(name="C", project=other, owned_by=member),
            "module": lambda: Module.objects.create(name="M", project=other),
            "view": lambda: IssueView.objects.create(
                name="V", project=other, workspace=project.workspace, owned_by=member
            ),
        }[source]()
        response = post_export(member, project, source=source, source_id=str(record.id))
        assert response.status_code == status.HTTP_404_NOT_FOUND
        queued.assert_not_called()

    def test_archived_cycle_is_not_found(self, project, member, queued):
        cycle = Cycle.objects.create(name="Old", project=project, owned_by=member, archived_at=timezone.now())
        response = post_export(member, project, source="cycle", source_id=str(cycle.id))
        assert response.status_code == status.HTTP_404_NOT_FOUND


class TestWhoMayExport:
    def test_workspace_admin_project_admin_and_member_get_every_row(
        self, workspace, project, issues, create_user, member, uploads
    ):
        project_admin = make_user("Pia", workspace, 15, project, 20)
        for user in (create_user, project_admin, member):
            header, rows = export(user, project, uploads)
            assert names(header, rows) == ["Charlie", "Bravo", "Alpha"]

    def test_restricted_guest_gets_only_their_own_rows(self, project, issues, guest, uploads):
        header, rows = export(guest, project, uploads)
        assert names(header, rows) == ["Charlie"] == list_names(guest, project)

    def test_project_guest_allowed_to_see_everything_gets_every_row(self, project, issues, guest, uploads):
        Project.objects.filter(pk=project.pk).update(guest_view_all_features=True)
        header, rows = export(guest, project, uploads)
        assert names(header, rows) == ["Charlie", "Bravo", "Alpha"] == list_names(guest, project)

    def test_restricted_guest_counts_only_sub_items_they_can_see(self, project, issues, member, guest, uploads):
        make_issue(project, "Hidden child", member, parent=issues["charlie"])
        make_issue(project, "Own child", guest, parent=issues["charlie"])
        header, rows = export(guest, project, uploads, columns=["sub_issue_count"], sub_issue=False)
        assert rows == [["Charlie", "1"]]

    def test_workspace_guest_is_refused(self, workspace, project, issues, queued):
        user = make_user("Wes", workspace, 5, project, 5)
        response = post_export(user, project)
        assert response.status_code == status.HTTP_403_FORBIDDEN
        queued.assert_not_called()

    @pytest.mark.parametrize("workspace_role", [15, 20, None])
    def test_non_member_of_the_project_is_refused(self, workspace, project, issues, queued, workspace_role):
        user = make_user("Nia", workspace if workspace_role else None, workspace_role)
        response = post_export(user, project)
        assert response.status_code == status.HTTP_403_FORBIDDEN
        queued.assert_not_called()

    def test_removed_member_is_refused(self, project, issues, member, queued):
        ProjectMember.objects.filter(project=project, member=member).update(is_active=False)
        assert post_export(member, project).status_code == status.HTTP_403_FORBIDDEN

    def test_member_removed_from_the_workspace_is_refused(self, project, issues, member, queued):
        WorkspaceMember.objects.filter(member=member).update(is_active=False)
        assert post_export(member, project).status_code == status.HTTP_403_FORBIDDEN

    def test_signed_out_is_refused(self, project, issues, queued):
        url = EXPORT_URL.format(slug=project.workspace.slug, project_id=project.id)
        response = APIClient().post(url, {"source": "project"}, format="json")
        assert response.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)
        queued.assert_not_called()

    def test_project_of_another_workspace_is_refused(self, project, issues, member, queued):
        url = EXPORT_URL.format(slug="someone-else", project_id=project.id)
        response = client_for(member).post(url, {"source": "project"}, format="json")
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_only_the_person_who_asked_sees_the_export(self, project, issues, member, create_user, uploads):
        export(member, project, uploads)
        url = HISTORY_URL.format(slug=project.workspace.slug)
        params = {"per_page": 10, "cursor": "10:0:0"}
        mine = client_for(member).get(url, params).data["results"]
        theirs = client_for(create_user).get(url, params).data["results"]
        assert [row["status"] for row in mine] == ["completed"]
        assert theirs == []


class TestJobChecksAgain:
    """The job trusts nothing but the stored request; access and rows are decided when it runs."""

    def run_queued(self, response):
        view_export_task(response.data["id"])
        return ExporterHistory.objects.get(pk=response.data["id"])

    def test_access_removed_before_the_job_runs(self, project, issues, member, queued, uploads):
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_export(member, project)
        ProjectMember.objects.filter(project=project, member=member).update(is_active=False)
        exporter = self.run_queued(response)
        assert exporter.status == "failed"
        assert "permission" in exporter.reason
        assert uploads == []

    def test_made_a_restricted_guest_before_the_job_runs(self, project, issues, member, uploads):
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_export(member, project)
        ProjectMember.objects.filter(project=project, member=member).update(role=5)
        assert self.run_queued(response).status == "completed"
        header, *rows = read_table(uploads[-1])
        assert names(header, rows) == ["Bravo"]

    def test_view_made_private_before_the_job_runs(self, project, issues, member, create_user, uploads):
        view = IssueView.objects.create(
            name="Public", project=project, workspace=project.workspace, owned_by=create_user, access=1
        )
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_export(member, project, source="view", source_id=str(view.id))
        IssueView.objects.filter(pk=view.pk).update(access=0)
        assert self.run_queued(response).status == "failed"
        assert uploads == []

    def test_row_cap_is_checked_again(self, project, issues, member, uploads, monkeypatch):
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_export(member, project)
        monkeypatch.setattr(issue_view_export, "EXPORT_ROW_CAP", 2)
        exporter = self.run_queued(response)
        assert exporter.status == "failed"
        assert "up to 2" in exporter.reason
        assert uploads == []

    def test_a_failure_marks_the_export_failed(self, project, issues, member):
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_export(member, project)
        with patch("plane.bgtasks.export_task.upload_to_s3", side_effect=RuntimeError("storage is down")):
            exporter = self.run_queued(response)
        assert exporter.status == "failed"


class TestLimits:
    def test_row_cap(self, project, issues, member, queued, monkeypatch):
        assert issue_view_export.EXPORT_ROW_CAP == 10_000
        monkeypatch.setattr(issue_view_export, "EXPORT_ROW_CAP", 2)
        response = post_export(member, project)
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["error"] == (
            "This list has 3 work items. You can export up to 2. Add a filter and try again."
        )
        assert not ExporterHistory.objects.exists()
        queued.assert_not_called()

        monkeypatch.setattr(issue_view_export, "EXPORT_ROW_CAP", 3)
        assert post_export(member, project).status_code == status.HTTP_201_CREATED

    def test_one_export_at_a_time(self, project, issues, member, create_user, queued):
        assert post_export(member, project).status_code == status.HTTP_201_CREATED
        second = post_export(member, project)
        assert second.status_code == status.HTTP_409_CONFLICT
        assert "already have an export running" in second.data["error"]
        # Someone else is not blocked.
        assert post_export(create_user, project).status_code == status.HTTP_201_CREATED

        ExporterHistory.objects.filter(initiated_by=member).update(status="processing")
        assert post_export(member, project).status_code == status.HTTP_409_CONFLICT

        ExporterHistory.objects.filter(initiated_by=member).update(status="completed")
        assert post_export(member, project).status_code == status.HTTP_201_CREATED

    def test_a_stuck_export_stops_blocking(self, project, issues, member, queued):
        assert post_export(member, project).status_code == status.HTTP_201_CREATED
        ExporterHistory.objects.update(created_at=timezone.now() - timedelta(minutes=31))
        assert post_export(member, project).status_code == status.HTTP_201_CREATED

    def test_a_job_that_cannot_be_queued_does_not_block(self, project, issues, member):
        with patch("plane.app.views.exporter.base.view_export_task.delay", side_effect=RuntimeError("no broker")):
            assert post_export(member, project).status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert ExporterHistory.objects.get().status == "failed"

    def test_workspace_export_still_works(self, project, issues, member):
        with patch("plane.app.views.exporter.base.issue_export_task.delay") as delay:
            response = client_for(member).post(
                HISTORY_URL.format(slug=project.workspace.slug),
                {"provider": "csv", "project": [str(project.id)]},
                format="json",
            )
        assert response.status_code == status.HTTP_200_OK
        delay.assert_called_once()


class TestBadRequests:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"source": "workspace"},
            {"source": None},
            {"source": "cycle"},
            {"source": "cycle", "source_id": "not-an-id"},
            {"provider": "json"},
            {"provider": None},
            {"columns": ["key", "password"]},
            {"columns": "key"},
            {"columns": [{"key": 1}]},
            {"columns": None},
            {"filters": "{not json"},
            {"filters": "[1]"},
            {"filters": [1]},
            {"filters": {"created_by__password": "x"}},
            {"filters": {"priority__in": "urgent", "nope": 1}},
            {"filters": {"assignee_id__in": "not-an-id"}},
            {"filters": {"and": "x"}},
            {"filters": {"start_date__exact": "yesterday-ish"}},
            {"order_by": ["priority"]},
            {"sub_issue": "false"},
        ],
    )
    def test_bad_request(self, project, issues, member, queued, overrides):
        response = post_export(member, project, **overrides)
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.data
        assert not ExporterHistory.objects.exists()
        queued.assert_not_called()

    def test_body_that_is_not_an_object(self, project, member, queued):
        url = EXPORT_URL.format(slug=project.workspace.slug, project_id=project.id)
        response = client_for(member).post(url, ["project"], format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_unknown_order_falls_back_like_the_list(self, project, issues, member, uploads):
        header, rows = export(member, project, uploads, order_by="created_by__password")
        assert names(header, rows) == ["Charlie", "Bravo", "Alpha"]


class TestFormulasAndEmptyFiles:
    @pytest.mark.parametrize("provider", ["csv", "xlsx"])
    @pytest.mark.parametrize(
        "name",
        ['=HYPERLINK("http://evil.test")', "+1+1", "-2+3", "@SUM(A1)", "\tcmd", "\rcmd"],
    )
    def test_formula_cells_are_escaped(self, project, states, member, uploads, provider, name):
        issue = make_issue(project, "placeholder", member, state=states["Todo"])
        Issue.all_objects.filter(pk=issue.pk).update(name=name)
        label = Label.objects.create(project=project, workspace=project.workspace, name="=1+1")
        IssueLabel.objects.create(issue=issue, label=label, project=project)

        header, rows = export(member, project, uploads, provider=provider, columns=["labels"])

        assert rows == [["'" + name, "'=1+1"]]
        if provider == "xlsx":
            sheet = load_workbook(io.BytesIO(open_zip(uploads[-1])[1])).active
            assert [cell.data_type for cell in sheet[2]] == ["s", "s"]

    def test_control_characters_cannot_hide_a_formula(self, project, member, uploads):
        issue = make_issue(project, "placeholder", member)
        Issue.all_objects.filter(pk=issue.pk).update(name="\x0b=1+1")
        header, rows = export(member, project, uploads, provider="xlsx", columns=[])
        assert rows == [["'=1+1"]]

    @pytest.mark.parametrize("provider", ["csv", "xlsx"])
    def test_no_rows_still_has_headers(self, project, member, uploads, provider):
        header, rows = export(member, project, uploads, provider=provider)
        assert header == ["ID", "Work item", "State", "Priority"]
        assert rows == []

    @pytest.mark.parametrize("provider", ["csv", "xlsx"])
    def test_file_name(self, project, issues, member, uploads, provider):
        export(member, project, uploads, provider=provider)
        assert open_zip(uploads[-1])[0] == f"EXP-work-items.{provider}"


def queue_export(user, project, **overrides):
    """Send the request and leave the job unrun; returns the export's id."""
    with patch("plane.app.views.exporter.base.view_export_task.delay"):
        response = post_export(user, project, **overrides)
    assert response.status_code == status.HTTP_201_CREATED, response.data
    return response.data["id"]


def run_job(export_id):
    """Run the job as a worker does: no request, so nothing has activated the person's time zone."""
    timezone.deactivate()
    view_export_task(export_id)
    return ExporterHistory.objects.get(pk=export_id)


class TestPersonsDays:
    """A date filter means the person's own days, as on the list."""

    @pytest.mark.parametrize(
        "filters", [{"created_at__exact": "2026-03-02"}, {"updated_at__range": "2026-03-02,2026-03-02"}]
    )
    def test_day_filter_uses_the_persons_time_zone(self, project, member, uploads, filters):
        User.objects.filter(pk=member.pk).update(user_timezone="Pacific/Auckland")
        member.refresh_from_db()
        make_issue(project, "Early", member, minutes=1)  # 1 Mar 12:01 UTC is 2 Mar in Auckland
        make_issue(project, "Late", member, minutes=24 * 60)  # 2 Mar 12:00 UTC is 3 Mar in Auckland
        export_id = queue_export(member, project, filters=filters)

        assert run_job(export_id).status == "completed"
        header, *rows = read_table(uploads[-1])
        assert names(header, rows) == ["Early"] == list_names(member, project, filters=json.dumps(filters))
        timezone.deactivate()

    def test_an_unknown_stored_time_zone_falls_back_to_utc(self, project, issues, member, uploads):
        export_id = queue_export(member, project, columns=["created_on"])
        User.objects.filter(pk=member.pk).update(user_timezone="Not/AZone")

        assert run_job(export_id).status == "completed"
        assert len(read_table(uploads[-1])) == 4


TOO_LARGE = "These filters are too large. Choose fewer filters and try again."


class TestTooMuchWork:
    @pytest.mark.parametrize(
        "filters",
        [
            {"and": [{"priority__in": "low"}] * 100},  # 101 conditions
            {"assignee_id__in": [str(uuid4()) for _ in range(500)]},  # about 20 KB
            '{"priority__in": "low"' + " " * 20_000 + "}",
            {"name__in": "\u00e9" * 9_000},  # 18,000 bytes in 9,000 characters
        ],
        ids=["conditions", "bytes", "padded-text", "multi-byte"],
    )
    def test_very_wide_filters_are_refused(self, project, issues, member, queued, filters):
        response = post_export(member, project, filters=filters)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["error"] == TOO_LARGE
        assert not ExporterHistory.objects.exists()
        queued.assert_not_called()

    def test_filters_just_under_the_caps_work(self, project, issues, member, states, uploads):
        conditions = {"and": [{"priority__in": "urgent,medium,low"}] * 99}
        header, rows = export(member, project, uploads, filters=conditions)
        assert names(header, rows) == ["Charlie", "Bravo", "Alpha"]

        # A long pick of people, labels and states, sent as the web sends it: one string of ids.
        def ids(*real):
            return ",".join([str(value) for value in real] + [str(uuid4()) for _ in range(130)])

        picked = json.dumps(
            {
                "and": [
                    {"state_id__in": ids(states["Doing"].id)},
                    {"created_by_id__in": ids(member.id)},
                    {"priority__in": "urgent"},
                ]
            }
        )
        assert 9_000 < len(picked) <= 16 * 1024
        header, rows = export(member, project, uploads, filters=picked)
        assert names(header, rows) == ["Bravo"]

    def test_a_running_export_is_refused_before_the_list_is_counted(self, project, issues, member, queued):
        assert post_export(member, project).status_code == status.HTTP_201_CREATED
        with patch("plane.app.views.exporter.base.check_row_cap") as count:
            assert post_export(member, project).status_code == status.HTTP_409_CONFLICT
        count.assert_not_called()

    def test_one_person_cannot_ask_over_and_over(self, project, issues, member, create_user, queued):
        codes = []
        for _ in range(11):
            response = post_export(member, project)
            codes.append(response.status_code)
            ExporterHistory.objects.update(status="completed")
        assert codes == [201] * 10 + [429]
        assert response.data["error"] == "Too many exports. Wait a minute, then try again."
        # Someone else is not held back, and the list itself is not limited.
        assert post_export(create_user, project).status_code == status.HTTP_201_CREATED
        assert list_names(member, project)


@pytest.mark.django_db(transaction=True)
class TestExportsAtTheSameMoment:
    def _run_parallel(self, calls):
        def run(call):
            try:
                return call()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            return [future.result() for future in [pool.submit(run, call) for call in calls]]

    def test_two_requests_at_once_start_one_export(self, project, issues, member, queued):
        both_counting = threading.Barrier(2, timeout=10)

        def count_together(queryset):
            both_counting.wait()

        with patch("plane.app.views.exporter.base.check_row_cap", count_together):
            responses = self._run_parallel([lambda: post_export(member, project)] * 2)

        assert sorted(response.status_code for response in responses) == [201, 409]
        assert ExporterHistory.objects.count() == 1

    def test_the_lock_does_not_block_rows_that_point_at_the_person(self, project, issues, member, queued):
        """A background job saving a row for the same person must commit while the request holds its lock."""
        issue = issues["alpha"]
        locked, saved = threading.Event(), threading.Event()
        create = ExporterHistory.objects.create

        def create_after_the_save(**fields):
            locked.set()
            saved.wait(timeout=5)  # times out only if the save is blocked by the lock
            return create(**fields)

        def request():
            with patch.object(ExporterHistory.objects, "create", create_after_the_save):
                return post_export(member, project).status_code

        def background_save():
            assert locked.wait(timeout=10)
            with transaction.atomic():
                IssueDescriptionVersion.objects.create(
                    workspace_id=issue.workspace_id,
                    project_id=issue.project_id,
                    issue_id=issue.id,
                    owned_by_id=member.id,
                )
            request_still_open = not ExporterHistory.objects.exists()
            saved.set()
            return request_still_open

        code, committed_during_request = self._run_parallel([request, background_save])
        assert code == status.HTTP_201_CREATED
        assert committed_during_request


@pytest.mark.django_db(transaction=True)
class TestTimeLimit:
    def test_a_job_stopped_in_the_middle_of_a_query_is_marked_failed(self, project, issues, member, uploads):
        """Celery raises the soft limit from a signal, so it can land while the database is still answering."""
        assert (view_export_task.soft_time_limit, view_export_task.time_limit) == (300, 360)
        export_id = queue_export(member, project)

        def time_is_up(signum, frame):
            raise SoftTimeLimitExceeded()

        def slow_table(*args):
            signal.setitimer(signal.ITIMER_REAL, 0.5)
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(10)")

        before = signal.signal(signal.SIGALRM, time_is_up)
        try:
            with patch("plane.bgtasks.export_task.build_export_table", side_effect=slow_table):
                exporter = run_job(export_id)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, before)

        assert exporter.status == "failed"
        assert exporter.reason == "This export took too long. Add a filter and try again."
        assert uploads == []
        # The person is not held back by the export that was stopped.
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            assert post_export(member, project).status_code == status.HTTP_201_CREATED


SORT_CASES = json.loads((Path(__file__).parents[2] / "view_export_sort_cases.json").read_text())

SCREEN_URLS = {
    "project": "/api/workspaces/{slug}/projects/{project_id}/issues/",
    "view": "/api/workspaces/{slug}/projects/{project_id}/issues/",
    "cycle": "/api/workspaces/{slug}/projects/{project_id}/cycles/{source_id}/cycle-issues/",
    "module": "/api/workspaces/{slug}/projects/{project_id}/modules/{source_id}/issues/",
    "archived": "/api/workspaces/{slug}/projects/{project_id}/archived-issues/",
}


def make_source(project, source, owner):
    """The id of a cycle, module or view of the project; ``None`` for the project page."""
    if source == "cycle":
        return Cycle.objects.create(name="Sprint 1", project=project, owned_by=owner).id
    if source == "module":
        return Module.objects.create(name="Billing", project=project).id
    if source == "view":
        return IssueView.objects.create(
            name="Mine", project=project, workspace=project.workspace, owned_by=owner, access=1
        ).id
    return None


class TestWhoMayExportEachList:
    @pytest.mark.parametrize("source", ["project", "cycle", "module", "view", "archived"])
    @pytest.mark.parametrize(
        ("workspace_role", "project_role"), [(20, 20), (15, 20), (15, 15), (15, 5), (20, 5), (5, 5)]
    )
    def test_never_more_than_the_screen_list_allows(
        self, project, issues, queued, source, workspace_role, project_role
    ):
        user = make_user("Ray", project.workspace, workspace_role, project, project_role)
        source_id = make_source(project, source, user)
        screen = client_for(user).get(
            SCREEN_URLS[source].format(slug=project.workspace.slug, project_id=project.id, source_id=source_id)
        )
        response = post_export(user, project, source=source, source_id=str(source_id) if source_id else None)

        # A workspace guest never exports, whatever the list shows.
        allowed = workspace_role != 5 and screen.status_code == status.HTTP_200_OK
        assert response.status_code == (status.HTTP_201_CREATED if allowed else status.HTTP_403_FORBIDDEN)
        if source in ("cycle", "module", "archived"):
            assert allowed == ((workspace_role, project_role) not in [(15, 5), (5, 5)])

    @pytest.mark.parametrize("source", ["cycle", "module"])
    def test_made_a_project_guest_before_the_job_runs(self, project, issues, member, uploads, source):
        source_id = str(make_source(project, source, member))
        export_id = queue_export(member, project, source=source, source_id=source_id)
        ProjectMember.objects.filter(project=project, member=member).update(role=5)

        exporter = run_job(export_id)
        assert exporter.status == "failed"
        assert "permission" in exporter.reason
        assert uploads == []


class TestBadInput:
    @pytest.mark.parametrize(
        "body",
        [
            {"filters": '{"a":' * 100_000},
            {"filters": '{"a":' * 3_000},  # under the size cap, too deep to parse
            {"filters": '{"and": ' + "[" * 7_000 + "]" * 7_000 + "}"},
            {"filters": {"priority__in": "\x00"}},
            {"filters": '{"priority__in": "\\u0000"}'},
            {"filters": {"a\x00": "b"}},
            {"filters": '{"priority__in": "\\ud800"}'},
            {"filters": '{"priority__in": NaN}'},
            {"order_by": "name\x00"},
            {"order_by": "x" * 2_000_000},
            {"order_by": ["priority"]},
        ],
        ids=[
            "deep-long",
            "deep-short",
            "deep-list",
            "nul-value",
            "nul-escaped",
            "nul-key",
            "surrogate",
            "nan",
            "order-nul",
            "order-huge",
            "order-list",
        ],
    )
    def test_is_refused_not_an_error(self, project, issues, member, queued, body):
        response = post_export(member, project, **body)

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.status_code
        assert isinstance(response.data["error"], str)
        assert not ExporterHistory.objects.exists()

    def test_a_body_nested_too_deep_is_refused(self, project, issues, member, queued):
        url = EXPORT_URL.format(slug=project.workspace.slug, project_id=project.id)
        body = '{"filters": ' + "[" * 100_000 + "]" * 100_000 + "}"
        response = client_for(member).post(url, body, content_type="application/json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.parametrize("order_by", ["name", "-name", "--priority", "owned_by__password"])
    def test_an_unknown_order_means_newest_first_and_is_not_stored(self, project, issues, member, uploads, order_by):
        header, rows = export(member, project, uploads, order_by=order_by)
        assert names(header, rows) == ["Charlie", "Bravo", "Alpha"]
        assert ExporterHistory.objects.get().filters["order_by"] == "-created_at"

    @pytest.mark.parametrize(
        "filters",
        [{"not_a_field": "x"}, {"and": []}, {"priority__in": {"a": 1}}, {"state_id__in": "nope"}],
    )
    def test_filters_the_list_refuses_come_with_a_plain_message(self, project, issues, member, queued, filters):
        response = post_export(member, project, filters=filters)
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data == {"error": "These filters are not valid."}


class TestFileNameInTheZip:
    @pytest.mark.parametrize(
        ("identifier", "expected"),
        [
            ("A/B\n..C", "ABC"),
            ("../..", ""),
            ("//", ""),
            ("X_1-Y", "X_1-Y"),
            ("\u09ac\u09be\u0982\u09b2\u09be", "\u09ac\u09be\u0982\u09b2\u09be"),
        ],
    )
    def test_holds_no_path_or_line_break(self, project, issues, member, uploads, identifier, expected):
        Project.objects.filter(pk=project.pk).update(identifier=identifier)
        export(member, project, uploads)
        name, _ = open_zip(uploads[-1])
        assert name == (f"{expected}-work-items.csv" if expected else "work-items.csv")


def make_estimate(project, type, *values, current=True):
    """An estimate with one point per value, keyed 1, 2, ... in the given order."""
    estimate = Estimate.objects.create(
        name=f"{type}-{uuid4().hex[:6]}", project=project, workspace=project.workspace, type=type
    )
    points = [
        EstimatePoint.objects.create(
            estimate=estimate, project=project, workspace=project.workspace, key=key, value=value
        )
        for key, value in enumerate(values, start=1)
    ]
    if current:
        Project.objects.filter(pk=project.pk).update(estimate=estimate)
    return points


class TestEstimatesAsOnScreen:
    @pytest.mark.parametrize(
        ("value", "shown"), [("90", "1h 30m"), ("60", "1h"), ("45", "45m"), ("1500", "25h"), ("0", ""), ("x", "")]
    )
    def test_time_estimates_are_written_in_hours_and_minutes(self, project, member, uploads, value, shown):
        (point,) = make_estimate(project, "time", value)
        make_issue(project, "Timed", member, estimate_point=point)
        header, rows = export(member, project, uploads, columns=["estimate"])
        assert rows == [["Timed", shown]]

    def test_other_estimates_keep_their_value(self, project, member, uploads):
        (point,) = make_estimate(project, "points", "90")
        make_issue(project, "Sized", member, estimate_point=point)
        assert export(member, project, uploads, columns=["estimate"])[1] == [["Sized", "90"]]


class TestSameOrderAsScreen:
    """``view_export_sort_cases.json`` holds the order the web list shows after it re-sorts the rows."""

    @pytest.fixture
    def cases(self, project, states, member):
        points = make_estimate(project, "points", *[str(key) for key in range(1, 11)])
        (old_point,) = make_estimate(project, "points", "99", current=False)
        workspace = project.workspace
        common = {"project": project, "workspace": workspace}
        labels, modules, cycles, people = {}, {}, {}, {}
        for record in SORT_CASES["records"]:
            estimate = record["estimate"]
            issue = make_issue(
                project,
                record["name"],
                member,
                minutes=record["created_minute"],
                state=states[record["state"]],
                priority=record["priority"],
                start_date=record["start_date"],
                target_date=record["target_date"],
                estimate_point=(old_point if estimate.get("old") else points[estimate["key"] - 1])
                if estimate
                else None,
            )
            Issue.all_objects.filter(pk=issue.pk).update(
                sort_order=record["sort_order"],
                updated_at=datetime(2026, 3, 1, 12, record["updated_minute"], tzinfo=dt_timezone.utc),
            )
            for name in record["labels"]:
                if name not in labels:
                    labels[name] = Label.objects.create(name=name, **common)
                IssueLabel.objects.create(issue=issue, label=labels[name], **common)
            for name in record["modules"]:
                if name not in modules:
                    modules[name] = Module.objects.create(name=name, project=project)
                ModuleIssue.objects.create(issue=issue, module=modules[name], project=project)
            if record["cycle"]:
                name = record["cycle"]
                if name not in cycles:
                    cycles[name] = Cycle.objects.create(name=name, project=project, owned_by=member)
                CycleIssue.objects.create(issue=issue, cycle=cycles[name], project=project)
            for name in record["assignees"]:
                if name not in people:
                    people[name] = make_user(name, workspace, 15, project, 15)
                IssueAssignee.objects.create(issue=issue, assignee=people[name], **common)
            for _ in range(record["link_count"] or 0):
                IssueLink.objects.create(issue=issue, url=f"https://example.test/{uuid4().hex}", **common)
            for _ in range(record["attachment_count"] or 0):
                FileAsset.objects.create(
                    issue=issue,
                    entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
                    is_uploaded=True,
                    asset=f"{uuid4().hex}.txt",
                    **common,
                )
            for index in range(record["sub_issues_count"] or 0):
                make_issue(project, f"{record['name']} child {index}", member, parent=issue)

    def test_every_sort(self, project, member, uploads, cases):
        got = {}
        with patch("plane.throttles.export.ViewExportThrottle.allow_request", return_value=True):
            for order_by in SORT_CASES["expected"]:
                header, rows = export(member, project, uploads, columns=["key"], order_by=order_by, sub_issue=False)
                got[order_by] = names(header, rows)
        assert got == SORT_CASES["expected"]
