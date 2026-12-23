# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.
# ruff: noqa: F811 -- pytest fixtures are imported from the other export tests and named again as arguments

"""PSR-117 -- export from the lists that cross projects, from the archive, and from calendar and timeline.

The main question in every test: does the file ever hold a work item the matching page would not show?
"""

import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    Cycle,
    CycleIssue,
    Estimate,
    EstimatePoint,
    ExporterHistory,
    Issue,
    IssueAssignee,
    IssueLabel,
    IssueSubscriber,
    IssueView,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
    Workspace,
    WorkspaceMember,
)
from plane.tests.contract.app.test_view_export_app import (
    client_for,
    export,
    issues,  # noqa: F401
    make_issue,
    make_user,
    names,
    open_zip,
    post_export,
    project,  # noqa: F401
    queue_export,
    read_table,
    run_job,
    states,  # noqa: F401
    uploads,  # noqa: F401
    member,  # noqa: F401
    guest,  # noqa: F401
    queued,  # noqa: F401
)
from plane.utils import issue_view_export

WIDE_URL = "/api/workspaces/{slug}/export-work-items/"
WORKSPACE_LIST_URL = "/api/workspaces/{slug}/issues/"
PROFILE_LIST_URL = "/api/workspaces/{slug}/user-issues/{user_id}/"
ARCHIVE_URL = "/api/workspaces/{slug}/projects/{project_id}/archived-issues/"
PROJECT_LIST_URL = "/api/workspaces/{slug}/projects/{project_id}/issues/"

pytestmark = [pytest.mark.contract, pytest.mark.django_db]

FIXED_HEADER = ["ID", "Work item", "State", "Assignees", "Start date", "Due date"]
BUILT_IN = ["workspace_all", "workspace_assigned", "workspace_created", "workspace_subscribed"]
PROFILE = ["profile_assigned", "profile_created", "profile_subscribed"]

# What the web adds to the list request for each built-in view and profile tab.
NARROWING = {"assigned": "assignees", "created": "created_by", "subscribed": "subscriber"}


def post_wide(user, workspace, **overrides):
    body = {
        "source": "workspace_all",
        "provider": "csv",
        "columns": ["key", "state"],
        "order_by": "-created_at",
        **overrides,
    }
    return client_for(user).post(WIDE_URL.format(slug=workspace.slug), body, format="json")


def export_wide(user, workspace, uploads, **overrides):
    response = post_wide(user, workspace, **overrides)
    assert response.status_code == status.HTTP_201_CREATED, response.data
    exporter = ExporterHistory.objects.get(pk=response.data["id"])
    assert exporter.status == "completed", exporter.reason
    header, *rows = read_table(uploads[-1])
    return header, rows


def page_ids(user, url, **params):
    response = client_for(user).get(url, {"per_page": 100, **params})
    assert response.status_code == status.HTTP_200_OK, response.data
    return [str(row["id"]) for row in response.data["results"]]


def keys_of(ids):
    return sorted(
        f"{identifier}-{sequence}"
        for identifier, sequence in Issue.all_objects.filter(id__in=ids).values_list(
            "project__identifier", "sequence_id"
        )
    )


def make_project(workspace, identifier, **fields):
    return Project.objects.create(name=identifier, identifier=identifier, workspace=workspace, **fields)


def join(project, user, role, **fields):
    return ProjectMember.objects.create(project=project, member=user, workspace=project.workspace, role=role, **fields)


def assign(issue, user, **fields):
    return IssueAssignee.objects.create(issue=issue, assignee=user, project=issue.project, **fields)


def subscribe(issue, user, **fields):
    return IssueSubscriber.objects.create(issue=issue, subscriber=user, project=issue.project, **fields)


@pytest.fixture
def world(workspace, project, create_user):
    """``viewer`` in every kind of relation to a project, with items that must and must not reach their file."""
    admin = create_user
    viewer = make_user("Vic", workspace, 15, project, 15)
    peer = make_user("Pia", workspace, 15, project, 15)
    restricted = make_project(workspace, "OWN", guest_view_all_features=False)
    open_project = make_project(workspace, "OPEN", guest_view_all_features=True)
    secret = make_project(workspace, "SEC")
    gone = make_project(workspace, "GONE")
    shelved = make_project(workspace, "SHELF")
    join(restricted, viewer, 5)
    join(open_project, viewer, 5)
    join(gone, viewer, 15, is_active=False)
    join(shelved, viewer, 15)
    join(secret, peer, 15)
    # Another person in each project.
    for one in (restricted, open_project, secret, gone, shelved):
        join(one, admin, 20)

    far_workspace = Workspace.objects.create(name="Far", slug="far-workspace", owner=make_user("Fay"))
    far = make_project(far_workspace, "FAR")
    WorkspaceMember.objects.create(workspace=far_workspace, member=viewer, role=20)
    join(far, viewer, 20)

    items = {}
    triage = State.objects.create(project=project, workspace=workspace, name="Triage", group="triage", color="#000000")

    def add(name, where, author, assigned=False, subscribed=False, **fields):
        issue = make_issue(where, name, author, minutes=len(items), **fields)
        if assigned:
            assign(issue, viewer)
        if subscribed:
            subscribe(issue, viewer)
        items[name] = issue
        return issue

    both = {"assigned": True, "subscribed": True}
    add("exp-mine", project, viewer, **both)
    add("exp-theirs", project, admin)
    crowded = add("exp-assigned", project, admin, assigned=True)
    add("exp-subscribed", project, admin, subscribed=True)
    add("own-mine", restricted, viewer, **both)
    add("own-hidden", restricted, admin, **both)
    add("open-theirs", open_project, admin, **both)
    add("sec-hidden", secret, admin, **both)
    add("sec-mine", secret, viewer)
    add("gone-mine", gone, viewer, **both)
    shelf = add("shelf-mine", shelved, viewer, **both)
    add("far-mine", far, viewer, **both)
    add("exp-draft", project, viewer, is_draft=True, **both)
    add("exp-archived", project, viewer, archived_at=date(2026, 3, 2), **both)
    add("exp-deleted", project, viewer, deleted_at=timezone.now(), **both)
    add("exp-triage", project, viewer, state=triage, **both)
    # Taken off again: still assigned to someone else, so only the removed rows name the viewer.
    dropped = add("exp-dropped", project, admin)
    assign(dropped, viewer, deleted_at=timezone.now())
    assign(dropped, peer)
    subscribe(dropped, viewer, deleted_at=timezone.now())
    subscribe(dropped, peer)
    Project.objects.filter(pk=shelf.project_id).update(archived_at=timezone.now())

    # Several assignees, labels and subscribers must not repeat a row.
    assign(crowded, peer)
    assign(crowded, admin)
    subscribe(crowded, peer)
    for label_name in ("red", "blue"):
        label = Label.objects.create(project=project, workspace=workspace, name=label_name)
        IssueLabel.objects.create(issue=crowded, label=label, project=project)

    return SimpleNamespace(
        workspace=workspace,
        far=far_workspace,
        admin=admin,
        viewer=viewer,
        peer=peer,
        exp=project,
        restricted=restricted,
        open=open_project,
        secret=secret,
        items=items,
    )


SEEN = {
    "all": {"exp-mine", "exp-theirs", "exp-assigned", "exp-subscribed", "exp-dropped", "own-mine", "open-theirs"},
    "assigned": {"exp-mine", "exp-assigned", "own-mine", "open-theirs"},
    "created": {"exp-mine", "own-mine"},
    "subscribed": {"exp-mine", "exp-subscribed", "own-mine", "open-theirs"},
}


class TestWorkspaceViews:
    def test_a_deleted_membership_row_grants_nothing(self, world, uploads):
        # A leftover admin row. The workspace view page reads it today; the file must not.
        # bulk_create: save() would add a second set of display settings for the pair.
        row = {"member": world.viewer, "workspace": world.workspace, "role": 20, "deleted_at": timezone.now()}
        ProjectMember.objects.bulk_create(
            [ProjectMember(project=one, **row) for one in (world.restricted, world.secret)]
        )

        header, rows = export_wide(world.viewer, world.workspace, uploads)

        assert sorted(names(header, rows)) == sorted(SEEN["all"])

    @pytest.mark.parametrize("source", BUILT_IN)
    def test_built_in_view_holds_what_the_page_holds(self, world, uploads, source):
        kind = source.rpartition("_")[2]
        header, rows = export_wide(
            world.viewer, world.workspace, uploads, source=source, columns=["key", "assignee", "labels"]
        )

        assert sorted(names(header, rows)) == sorted(SEEN[kind])
        params = {NARROWING[kind]: str(world.viewer.id)} if kind in NARROWING else {}
        screen = page_ids(world.viewer, WORKSPACE_LIST_URL.format(slug=world.workspace.slug), **params)
        assert sorted(row[0] for row in rows) == keys_of(screen)

    def test_one_row_with_every_assignee_and_label(self, world, uploads):
        header, rows = export_wide(world.viewer, world.workspace, uploads, columns=["key", "assignee", "labels"])

        (row,) = [row for row in rows if row[1] == "exp-assigned"]
        expected = {world.admin.display_name, world.peer.display_name, world.viewer.display_name}
        assert sorted(row[header.index("Assignees")].split(", ")) == sorted(expected)
        assert row[header.index("Labels")] == "blue, red"

    def test_the_narrowing_comes_from_the_source_only(self, world, uploads):
        header, rows = export_wide(
            world.viewer,
            world.workspace,
            uploads,
            source="workspace_created",
            created_by=str(world.admin.id),
            assignees=str(world.admin.id),
            source_id=str(world.admin.id),
        )

        assert sorted(names(header, rows)) == sorted(SEEN["created"])

    def test_filters_of_the_page_narrow_further(self, world, uploads):
        header, rows = export_wide(
            world.viewer, world.workspace, uploads, filters={"project_id__in": str(world.restricted.id)}
        )

        assert names(header, rows) == ["own-mine"]

    def test_filters_cannot_reach_a_hidden_project(self, world, uploads):
        header, rows = export_wide(
            world.viewer,
            world.workspace,
            uploads,
            filters={"or": [{"project_id__in": str(world.secret.id)}, {"priority__in": "urgent"}]},
        )

        assert rows == []

    def test_sub_items_can_be_left_out(self, world, uploads):
        Issue.objects.filter(pk=world.items["exp-theirs"].pk).update(parent=world.items["exp-mine"])

        header, rows = export_wide(world.viewer, world.workspace, uploads, sub_issue=False)

        assert sorted(names(header, rows)) == sorted(SEEN["all"] - {"exp-theirs"})

    def test_file_name_and_projects_of_the_stored_export(self, world, uploads):
        export_wide(world.viewer, world.workspace, uploads)

        assert open_zip(uploads[-1])[0] == "test-workspace-work-items.csv"
        exporter = ExporterHistory.objects.get()
        assert sorted(str(pk) for pk in exporter.project) == sorted(
            str(one.id) for one in (world.exp, world.restricted, world.open)
        )

    def test_row_cap_counts_every_project(self, world, queued):
        with patch.object(issue_view_export, "EXPORT_ROW_CAP", 6):
            response = post_wide(world.viewer, world.workspace)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "7 work items" in response.data["error"]

    def test_one_export_at_a_time_across_both_addresses(self, world, queued):
        assert post_export(world.viewer, world.exp).status_code == status.HTTP_201_CREATED

        assert post_wide(world.viewer, world.workspace).status_code == status.HTTP_409_CONFLICT


class TestSavedWorkspaceView:
    def make_view(self, workspace, owner, access=1, project=None):
        return IssueView.objects.create(
            name="Saved", workspace=workspace, project=project, owned_by=owner, access=access
        )

    @pytest.mark.parametrize("own", [True, False])
    def test_own_and_public_views(self, world, uploads, own):
        view = self.make_view(world.workspace, world.viewer if own else world.admin, access=0 if own else 1)

        header, rows = export_wide(
            world.viewer, world.workspace, uploads, source="workspace_view", source_id=str(view.id)
        )

        assert sorted(names(header, rows)) == sorted(SEEN["all"])

    @pytest.mark.parametrize("case", ["private", "project", "other-workspace", "deleted", "unknown"])
    def test_a_view_the_person_cannot_open(self, world, queued, case):
        if case == "private":
            source_id = self.make_view(world.workspace, world.admin, access=0).id
        elif case == "project":
            source_id = self.make_view(world.workspace, world.viewer, project=world.exp).id
        elif case == "other-workspace":
            source_id = self.make_view(world.far, world.viewer).id
        elif case == "deleted":
            view = self.make_view(world.workspace, world.viewer)
            IssueView.objects.filter(pk=view.pk).update(deleted_at=timezone.now())
            source_id = view.id
        else:
            source_id = uuid4()

        response = post_wide(world.viewer, world.workspace, source="workspace_view", source_id=str(source_id))

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.data
        assert not ExporterHistory.objects.exists()

    def test_made_private_before_the_job_runs(self, world, uploads):
        view = self.make_view(world.workspace, world.admin, access=1)
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_wide(world.viewer, world.workspace, source="workspace_view", source_id=str(view.id))
        IssueView.objects.filter(pk=view.pk).update(access=0)

        exporter = run_job(response.data["id"])

        assert exporter.status == "failed"
        assert "not found" in exporter.reason
        assert uploads == []


class TestSavedWorkspaceViewWithUnsavedChanges:
    def test_saved_filters_and_the_unsaved_one_on_top(self, project, create_user, member, uploads):
        # The web sends the whole expression on screen: what the view saved, plus what was added since.
        saved = {"and": [{"priority__in": "urgent,high"}]}
        on_screen = {"and": [{"priority__in": "urgent,high"}, {"target_date__range": "2027-03-01,2027-03-31"}]}
        in_march, in_may = date(2027, 3, 5), date(2027, 5, 5)
        both = make_issue(project, "both", create_user, minutes=1, priority="high", target_date=in_march)
        make_issue(project, "saved-only", create_user, minutes=2, priority="urgent", target_date=in_may)
        make_issue(project, "unsaved-only", create_user, minutes=3, priority="low", target_date=in_march)
        view = IssueView.objects.create(
            name="Saved", workspace=project.workspace, owned_by=member, access=1, rich_filters=saved
        )

        header, rows = export_wide(
            member,
            project.workspace,
            uploads,
            source="workspace_view",
            source_id=str(view.id),
            filters=json.dumps(on_screen),
        )

        assert names(header, rows) == ["both"]
        screen = page_ids(member, WORKSPACE_LIST_URL.format(slug=project.workspace.slug), filters=json.dumps(on_screen))
        assert screen == [str(both.id)]


class TestProfileTabs:
    @pytest.mark.parametrize("source", PROFILE)
    def test_own_profile_holds_what_the_page_holds(self, world, uploads, source):
        kind = source.rpartition("_")[2]
        header, rows = export_wide(
            world.viewer, world.workspace, uploads, source=source, source_id=str(world.viewer.id)
        )

        assert sorted(names(header, rows)) == sorted(SEEN[kind])
        screen = page_ids(
            world.viewer,
            PROFILE_LIST_URL.format(slug=world.workspace.slug, user_id=world.viewer.id),
            **{NARROWING[kind]: str(world.viewer.id)},
        )
        assert sorted(row[0] for row in rows) == keys_of(screen)

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            # Pia is in EXP and SEC only, so nothing of Vic's work in OWN or OPEN.
            ("profile_assigned", {"exp-mine", "exp-assigned", "sec-hidden"}),
            ("profile_created", {"exp-mine", "sec-mine"}),
            ("profile_subscribed", {"exp-mine", "exp-subscribed", "sec-hidden"}),
        ],
    )
    def test_someone_elses_profile_shows_only_my_projects(self, world, uploads, source, expected):
        kind = source.rpartition("_")[2]
        header, rows = export_wide(world.peer, world.workspace, uploads, source=source, source_id=str(world.viewer.id))

        assert sorted(names(header, rows)) == sorted(expected)
        screen = page_ids(
            world.peer,
            PROFILE_LIST_URL.format(slug=world.workspace.slug, user_id=world.viewer.id),
            **{NARROWING[kind]: str(world.viewer.id)},
        )
        assert sorted(row[0] for row in rows) == keys_of(screen)

    @pytest.mark.parametrize("case", ["stranger", "other-workspace", "removed", "unknown"])
    def test_person_outside_the_workspace(self, world, queued, case):
        if case == "stranger":
            target = make_user("Sam").id
        elif case == "other-workspace":
            someone = make_user("Ola")
            WorkspaceMember.objects.create(workspace=world.far, member=someone, role=15)
            target = someone.id
        elif case == "removed":
            target = world.peer.id
            WorkspaceMember.objects.filter(workspace=world.workspace, member=world.peer).update(is_active=False)
        else:
            target = uuid4()

        response = post_wide(world.viewer, world.workspace, source="profile_created", source_id=str(target))

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.data

    def test_person_removed_before_the_job_runs(self, world, uploads):
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_wide(world.viewer, world.workspace, source="profile_assigned", source_id=str(world.peer.id))
        WorkspaceMember.objects.filter(workspace=world.workspace, member=world.peer).update(is_active=False)

        assert run_job(response.data["id"]).status == "failed"
        assert uploads == []


def wide_body(source, viewer):
    body = {"source": source}
    if source == "workspace_view":
        view = IssueView.objects.create(name="Saved", workspace=viewer.workspace, owned_by=viewer.owner, access=1)
        body["source_id"] = str(view.id)
    elif source in PROFILE:
        body["source_id"] = str(viewer.owner.id)
    return body


class TestWhoMayExportAcrossProjects:
    @pytest.mark.parametrize("source", [*BUILT_IN, "workspace_view", *PROFILE])
    @pytest.mark.parametrize(
        ("persona", "expected"),
        [
            ("workspace-admin", status.HTTP_201_CREATED),
            ("member", status.HTTP_201_CREATED),
            ("project-admin", status.HTTP_201_CREATED),
            ("project-guest", status.HTTP_201_CREATED),
            ("workspace-guest", status.HTTP_403_FORBIDDEN),
            ("non-member", status.HTTP_403_FORBIDDEN),
            ("removed-member", status.HTTP_403_FORBIDDEN),
            ("other-workspace", status.HTTP_403_FORBIDDEN),
            ("inactive-account", status.HTTP_403_FORBIDDEN),
        ],
    )
    def test_matrix(self, workspace, project, issues, create_user, queued, source, persona, expected):
        roles = {
            "workspace-admin": (20, None),
            "member": (15, 15),
            "project-admin": (15, 20),
            "project-guest": (15, 5),
            "workspace-guest": (5, 5),
            "non-member": (None, None),
            "removed-member": (15, 15),
            "other-workspace": (None, None),
            "inactive-account": (15, 15),
        }
        workspace_role, project_role = roles[persona]
        user = make_user(
            "Ray",
            workspace if workspace_role else None,
            workspace_role,
            project if project_role else None,
            project_role,
        )
        if persona == "removed-member":
            WorkspaceMember.objects.filter(workspace=workspace, member=user).update(is_active=False)
        if persona == "other-workspace":
            far = Workspace.objects.create(name="Far", slug="far-workspace", owner=make_user("Fay"))
            WorkspaceMember.objects.create(workspace=far, member=user, role=20)
        if persona == "inactive-account":
            user.is_active = False
            user.save()
        body = wide_body(source, SimpleNamespace(workspace=workspace, owner=create_user))

        response = post_wide(user, workspace, **body)

        assert response.status_code == expected, response.data
        assert ExporterHistory.objects.exists() == (expected == status.HTTP_201_CREATED)

    def test_workspace_admin_outside_every_project_gets_no_rows(self, workspace, project, issues, uploads):
        admin = make_user("Ada", workspace, 20)

        header, rows = export_wide(admin, workspace, uploads)

        assert rows == []

    @pytest.mark.parametrize("guest_sees_all", [False, True])
    def test_project_guest(self, project, issues, guest, uploads, guest_sees_all):
        Project.objects.filter(pk=project.pk).update(guest_view_all_features=guest_sees_all)

        header, rows = export_wide(guest, project.workspace, uploads)

        assert sorted(names(header, rows)) == (["Alpha", "Bravo", "Charlie"] if guest_sees_all else ["Charlie"])

    @pytest.mark.parametrize(
        ("change", "outcome"),
        [("leave-workspace", "failed"), ("workspace-guest", "failed"), ("leave-project", "empty"), ("guest", "empty")],
    )
    def test_access_lost_before_the_job_runs(self, project, issues, member, uploads, change, outcome):
        with patch("plane.app.views.exporter.base.view_export_task.delay"):
            response = post_wide(member, project.workspace)
        assert response.status_code == status.HTTP_201_CREATED
        memberships = WorkspaceMember.objects.filter(workspace=project.workspace, member=member)
        if change == "leave-workspace":
            memberships.update(is_active=False)
        elif change == "workspace-guest":
            memberships.update(role=5)
        elif change == "leave-project":
            ProjectMember.objects.filter(project=project, member=member).update(is_active=False)
        else:
            # The member made Bravo, so as a guest they keep that one only.
            ProjectMember.objects.filter(project=project, member=member).update(role=5)

        exporter = run_job(response.data["id"])

        if outcome == "failed":
            assert exporter.status == "failed"
            assert "permission" in exporter.reason
            assert uploads == []
        else:
            header, *rows = read_table(uploads[-1])
            assert names(header, rows) == ([] if change == "leave-project" else ["Bravo"])

    @pytest.mark.parametrize("source", ["project", "cycle", "module", "view", "archived"])
    def test_a_project_source_has_no_workspace_address(self, project, member, queued, source):
        response = post_wide(member, project.workspace, source=source, source_id=str(uuid4()))

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.parametrize("source", [*BUILT_IN, "workspace_view", *PROFILE])
    def test_a_workspace_source_has_no_project_address(self, project, member, queued, source):
        response = post_export(member, project, source=source, source_id=str(member.id))

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_bad_person_id(self, project, member, queued):
        response = post_wide(member, project.workspace, source="profile_created", source_id="me")

        assert response.status_code == status.HTTP_400_BAD_REQUEST


class TestRowsFromSeveralProjects:
    def add_estimate(self, issue, type, value):
        estimate = Estimate.objects.create(name=type, project=issue.project, type=type)
        point = EstimatePoint.objects.create(estimate=estimate, project=issue.project, key=1, value=value)
        Project.objects.filter(pk=issue.project_id).update(estimate=estimate)
        Issue.objects.filter(pk=issue.pk).update(estimate_point=point)

    def put_in_cycle_and_module(self, issue, owner, name):
        cycle = Cycle.objects.create(name=f"Sprint {name}", project=issue.project, owned_by=owner)
        CycleIssue.objects.create(issue=issue, cycle=cycle, project=issue.project)
        module = Module.objects.create(name=f"Module {name}", project=issue.project)
        ModuleIssue.objects.create(issue=issue, module=module, project=issue.project)

    def test_key_estimate_cycle_and_module_follow_each_items_project(self, world, uploads):
        points, hours = world.items["exp-mine"], world.items["open-theirs"]
        self.add_estimate(points, "points", "5")
        self.add_estimate(hours, "time", "90")
        Project.objects.filter(pk=world.exp.pk).update(cycle_view=True, module_view=True)
        Project.objects.filter(pk=world.open.pk).update(cycle_view=False, module_view=False)
        self.put_in_cycle_and_module(points, world.admin, "on")
        self.put_in_cycle_and_module(hours, world.admin, "off")

        header, rows = export_wide(
            world.viewer, world.workspace, uploads, columns=["key", "estimate", "cycle", "modules"]
        )

        by_name = {row[1]: dict(zip(header, row)) for row in rows}
        assert by_name["exp-mine"] == {
            "ID": f"EXP-{points.sequence_id}",
            "Work item": "exp-mine",
            "Estimate": "5",
            "Cycle": "Sprint on",
            "Modules": "Module on",
        }
        assert by_name["open-theirs"] == {
            "ID": f"OPEN-{hours.sequence_id}",
            "Work item": "open-theirs",
            "Estimate": "1h 30m",
            # The All work items table shows them even where the project has the feature off.
            "Cycle": "Sprint off",
            "Modules": "Module off",
        }
        assert by_name["own-mine"]["ID"].startswith("OWN-")

    @pytest.mark.parametrize("source", [*BUILT_IN, "workspace_view", *PROFILE])
    def test_cycle_and_module_of_a_project_with_the_feature_off(self, world, uploads, source):
        mine = world.items["own-mine"]
        Project.objects.filter(pk=mine.project_id).update(cycle_view=False, module_view=False)
        self.put_in_cycle_and_module(mine, world.admin, "off")
        overrides = {"source": source, "columns": ["key", "cycle", "modules"]}
        if source == "workspace_view":
            view = IssueView.objects.create(name="Saved", workspace=world.workspace, owned_by=world.viewer, access=1)
            overrides["source_id"] = str(view.id)
        elif source in PROFILE:
            overrides["source_id"] = str(world.viewer.id)

        header, rows = export_wide(world.viewer, world.workspace, uploads, **overrides)

        cells = {row[1]: row[2:] for row in rows}["own-mine"]
        # A profile page hides them per project; every All work items list shows them.
        assert cells == (["", ""] if source in PROFILE else ["Sprint off", "Module off"])

    @pytest.mark.parametrize("field", ["issue_cycle__cycle__name", "issue_module__module__name"])
    @pytest.mark.parametrize("source", ["workspace_assigned", "profile_assigned"])
    def test_a_hidden_name_does_not_decide_the_order(self, world, uploads, source, field):
        # The newer item has the later name, so the name order and the created order differ.
        first = make_issue(world.open, "name-a", world.admin, minutes=50)
        second = make_issue(world.open, "name-b", world.admin, minutes=51)
        for issue, name in ((first, "a"), (second, "b")):
            assign(issue, world.viewer)
            self.put_in_cycle_and_module(issue, world.admin, name)
        Project.objects.filter(pk=world.open.pk).update(cycle_view=False, module_view=False)

        header, rows = export_wide(
            world.viewer,
            world.workspace,
            uploads,
            source=source,
            source_id=str(world.viewer.id),
            order_by=field,
        )

        got = [name for name in names(header, rows) if name.startswith("name-")]
        assert got == (["name-b", "name-a"] if source == "profile_assigned" else ["name-a", "name-b"])

    def test_no_query_per_project(self, world):
        columns = ["key", "estimate", "cycle", "modules", "assignee", "labels"]
        self.add_estimate(world.items["exp-mine"], "points", "5")
        self.add_estimate(world.items["open-theirs"], "time", "90")

        def queries(filters):
            spec = issue_view_export.parse_export_request(
                {"source": "workspace_all", "provider": "csv", "columns": columns, "filters": filters}
            )
            queryset = issue_view_export.export_queryset(world.viewer, world.workspace.slug, None, spec)
            with CaptureQueriesContext(connection) as captured:
                issue_view_export.build_export_table(world.viewer, None, queryset, spec)
            return len(captured)

        assert queries({"project_id__in": str(world.exp.id)}) == queries({})


def add_dated(project, author, days, **fields):
    """One item per due date; ``None`` for no date."""
    return {
        label: make_issue(project, label, author, minutes=index, target_date=day, **fields)
        for index, (label, day) in enumerate(days.items())
    }


# The month grid of March 2027 runs from Sunday 28 February to Saturday 3 April.
GRID = {"date_from": "2027-02-28", "date_to": "2027-04-03"}
DAYS = {
    "before": date(2027, 2, 27),
    "first": date(2027, 2, 28),  # Sunday
    "monday": date(2027, 3, 1),
    "saturday": date(2027, 3, 6),
    "friday": date(2027, 4, 2),
    "last": date(2027, 4, 3),  # Saturday
    "after": date(2027, 4, 4),
    "undated": None,
}


class TestCalendar:
    @pytest.fixture
    def dated(self, project, create_user):
        return add_dated(project, create_user, DAYS)

    @pytest.mark.parametrize(
        ("show_weekends", "expected"),
        [(True, ["first", "monday", "saturday", "friday", "last"]), (False, ["monday", "friday"])],
    )
    def test_only_the_days_on_screen(self, project, dated, member, uploads, show_weekends, expected):
        header, rows = export(member, project, uploads, layout="calendar", show_weekends=show_weekends, **GRID)

        assert names(header, rows) == expected
        screen = page_ids(
            member,
            PROJECT_LIST_URL.format(slug=project.workspace.slug, project_id=project.id),
            target_date=f"{GRID['date_from']};after,{GRID['date_to']};before",
        )
        if not show_weekends:
            # The screen asks for the whole grid and then draws Monday to Friday only.
            screen = [
                pk
                for pk, day in Issue.objects.filter(id__in=screen).values_list("id", "target_date")
                if day.weekday() < 5
            ]
        assert sorted(row[0] for row in rows) == keys_of(screen)

    def test_weekends_are_hidden_unless_the_request_says_otherwise(self, project, dated, member, uploads):
        header, rows = export(member, project, uploads, layout="calendar", **GRID)

        assert names(header, rows) == ["monday", "friday"]

    def test_one_day(self, project, dated, member, uploads):
        header, rows = export(member, project, uploads, layout="calendar", date_from="2027-03-01", date_to="2027-03-01")

        assert names(header, rows) == ["monday"]

    def test_days_in_date_order_then_in_list_order(self, project, create_user, member, uploads):
        monday, tuesday = date(2027, 3, 1), date(2027, 3, 2)
        for minutes, (name, day, priority) in enumerate(
            [
                ("t-low", tuesday, "low"),
                ("m-low", monday, "low"),
                ("t-top", tuesday, "urgent"),
                ("m-top", monday, "urgent"),
            ]
        ):
            make_issue(project, name, create_user, minutes=minutes, target_date=day, priority=priority)

        header, rows = export(
            member,
            project,
            uploads,
            layout="calendar",
            order_by="-priority",
            date_from="2027-03-01",
            date_to="2027-03-05",
        )

        assert names(header, rows) == ["m-top", "m-low", "t-top", "t-low"]

    @pytest.mark.parametrize("source", ["project", "cycle", "module", "view"])
    @pytest.mark.parametrize("layout", ["calendar", "gantt_chart"])
    def test_fixed_columns_whatever_is_asked(self, project, dated, member, uploads, source, layout):
        overrides = {"source": source}
        if source == "cycle":
            cycle = Cycle.objects.create(name="Sprint", project=project, owned_by=member)
            CycleIssue.objects.create(issue=dated["monday"], cycle=cycle, project=project)
            overrides["source_id"] = str(cycle.id)
        elif source == "module":
            module = Module.objects.create(name="Billing", project=project)
            ModuleIssue.objects.create(issue=dated["monday"], module=module, project=project)
            overrides["source_id"] = str(module.id)
        elif source == "view":
            view = IssueView.objects.create(
                name="V", project=project, workspace=project.workspace, owned_by=member, access=1
            )
            overrides["source_id"] = str(view.id)

        header, rows = export(
            member, project, uploads, layout=layout, columns=["priority", "labels"], **GRID, **overrides
        )

        assert header == FIXED_HEADER
        if source in ("cycle", "module"):
            assert names(header, rows) == ["monday"]

    def test_restricted_guest(self, project, dated, guest, uploads):
        make_issue(project, "guests own", guest, target_date=date(2027, 3, 3))

        header, rows = export(guest, project, uploads, layout="calendar", **GRID)

        assert names(header, rows) == ["guests own"]

    def test_timeline_has_every_item_with_or_without_dates(self, project, dated, member, uploads):
        header, rows = export(member, project, uploads, layout="gantt_chart")

        assert sorted(names(header, rows)) == sorted(DAYS)

    @pytest.mark.parametrize(
        "dates",
        [
            {},
            {"date_from": "2027-03-01"},
            {"date_from": "2027-03-02", "date_to": "2027-03-01"},
            {"date_from": "2027-03-01", "date_to": "2027-04-12"},  # 43 days
            {"date_from": "2027-02-30", "date_to": "2027-03-01"},
            {"date_from": "20270301", "date_to": "20270302"},
            {"date_from": "2027-3-1", "date_to": "2027-3-2"},
            {"date_from": "2027-03-01\n", "date_to": "2027-03-02"},
            {"date_from": "2027-03-01;after", "date_to": "2027-03-02"},
            {"date_from": "\u09e8027-03-01", "date_to": "2027-03-02"},
            {"date_from": 20270301, "date_to": "2027-03-02"},
            {"date_from": ["2027-03-01"], "date_to": "2027-03-02"},
            {"date_from": "2027-03-01", "date_to": "2027-03-02", "show_weekends": "yes"},
        ],
    )
    def test_bad_dates(self, project, member, queued, dates):
        response = post_export(member, project, layout="calendar", **dates)

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.data
        assert not ExporterHistory.objects.exists()

    def test_the_widest_range(self, project, member, queued):
        response = post_export(member, project, layout="calendar", date_from="2027-03-01", date_to="2027-04-11")

        assert response.status_code == status.HTTP_201_CREATED

    @pytest.mark.parametrize("layout", ["list", "kanban", "", 1, ["calendar"]])
    def test_unknown_layout(self, project, member, queued, layout):
        response = post_export(member, project, layout=layout, **GRID)

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.parametrize("source", ["archived", "workspace_all", "profile_created"])
    def test_pages_without_a_calendar(self, project, member, queued, source):
        if source == "archived":
            response = post_export(member, project, source=source, layout="calendar", **GRID)
        else:
            response = post_wide(
                member, project.workspace, source=source, source_id=str(member.id), layout="gantt_chart"
            )

        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.fixture
def archive(project, states, create_user, member, guest):
    """Two archived items, and everything that must stay out of the archive file."""
    shelved = date(2026, 3, 9)
    triage = State.objects.create(
        project=project, workspace=project.workspace, name="Triage", group="triage", color="#000000"
    )
    other = make_project(project.workspace, "OTH")
    join(other, member, 15)
    items = {
        "old": make_issue(project, "old", create_user, minutes=1, archived_at=shelved),
        "older": make_issue(project, "older", member, minutes=2, archived_at=shelved),
    }
    make_issue(project, "live", member)
    make_issue(project, "draft", member, archived_at=shelved, is_draft=True)
    make_issue(project, "intake", member, archived_at=shelved, state=triage)
    make_issue(project, "deleted", member, archived_at=shelved, deleted_at=timezone.now())
    make_issue(other, "elsewhere", member, archived_at=shelved)
    assign(items["old"], member)
    assign(items["old"], create_user)
    for label_name in ("red", "blue"):
        label = Label.objects.create(project=project, workspace=project.workspace, name=label_name)
        IssueLabel.objects.create(issue=items["old"], label=label, project=project)
    return items


class TestArchivedList:
    def test_holds_what_the_page_holds_except_drafts_and_intake_items(self, project, archive, member, uploads):
        header, rows = export(member, project, uploads, source="archived", columns=["key", "assignee", "labels"])

        assert names(header, rows) == ["older", "old"]
        screen = page_ids(member, ARCHIVE_URL.format(slug=project.workspace.slug, project_id=project.id))
        # The page also lists archived drafts and intake items; the file never has them.
        kept = Issue.all_objects.filter(id__in=screen).exclude(name__in=["draft", "intake"])
        assert sorted(row[0] for row in rows) == keys_of(kept.values_list("id", flat=True))

    def test_sub_items_can_be_left_out(self, project, archive, member, uploads):
        Issue.objects.filter(pk=archive["older"].pk).update(parent=archive["old"])

        header, rows = export(member, project, uploads, source="archived", sub_issue=False)

        assert names(header, rows) == ["old"]

    def test_archived_project(self, project, archive, member, queued):
        Project.objects.filter(pk=project.pk).update(archived_at=timezone.now())

        response = post_export(member, project, source="archived")

        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.parametrize(
        "persona", ["project-guest", "workspace-guest", "non-member", "removed", "other-workspace"]
    )
    def test_refused(self, project, archive, queued, persona):
        roles = {
            "project-guest": (15, 5),
            "workspace-guest": (5, 15),
            "non-member": (15, None),
            "removed": (15, 15),
            "other-workspace": (None, None),
        }
        workspace_role, project_role = roles[persona]
        user = make_user(
            "Ray",
            project.workspace if workspace_role else None,
            workspace_role,
            project if project_role else None,
            project_role,
        )
        if persona == "removed":
            ProjectMember.objects.filter(project=project, member=user).update(is_active=False)

        response = post_export(user, project, source="archived")

        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_made_a_project_guest_before_the_job_runs(self, project, archive, member, uploads):
        export_id = queue_export(member, project, source="archived")
        ProjectMember.objects.filter(project=project, member=member).update(role=5)

        exporter = run_job(export_id)

        assert exporter.status == "failed"
        assert "permission" in exporter.reason
        assert uploads == []


class TestArchivedCycleName:
    """The pages have no name for an archived cycle, so the file has none either."""

    def put_in_cycle(self, issue, owner, name, **fields):
        cycle = Cycle.objects.create(name=name, project=issue.project, owned_by=owner, **fields)
        CycleIssue.objects.create(issue=issue, cycle=cycle, project=issue.project)

    @pytest.mark.parametrize("source", ["project", "workspace_all", "profile_created"])
    def test_restricted_guest(self, world, uploads, source):
        mine = world.items["own-mine"]
        live = make_issue(mine.project, "own-live", world.viewer, minutes=50)
        # On, so that only the archive can blank the cell on a profile.
        Project.objects.filter(pk=mine.project_id).update(cycle_view=True)
        self.put_in_cycle(mine, world.admin, "Retired sprint", archived_at=timezone.now())
        self.put_in_cycle(live, world.admin, "Current sprint")

        if source == "project":
            header, rows = export(world.viewer, mine.project, uploads, columns=["cycle"])
        else:
            overrides = {"source_id": str(world.viewer.id)} if source == "profile_created" else {}
            header, rows = export_wide(
                world.viewer, world.workspace, uploads, source=source, columns=["cycle"], **overrides
            )

        cells = dict(zip(names(header, rows), (row[header.index("Cycle")] for row in rows)))
        assert cells["own-mine"] == ""
        assert cells["own-live"] == "Current sprint"

    def test_member_in_the_archive(self, project, create_user, member, uploads):
        shelved = date(2026, 3, 9)
        old = make_issue(project, "old", create_user, minutes=1, archived_at=shelved)
        kept = make_issue(project, "kept", create_user, minutes=2, archived_at=shelved)
        self.put_in_cycle(old, create_user, "Retired sprint", archived_at=timezone.now())
        self.put_in_cycle(kept, create_user, "Current sprint")

        header, rows = export(member, project, uploads, source="archived", columns=["cycle"])

        cells = dict(zip(names(header, rows), (row[header.index("Cycle")] for row in rows)))
        assert cells == {"old": "", "kept": "Current sprint"}

    @pytest.mark.parametrize(
        ("order_by", "expected"),
        [
            # An archived cycle sorts as blank text, and an item with no cycle stays at the bottom. The web test
            # ``screen-order.test.ts`` holds the same two orders.
            ("issue_cycle__cycle__name", ["retired", "named", "none"]),
            ("-issue_cycle__cycle__name", ["named", "retired", "none"]),
        ],
    )
    def test_sorts_as_the_screen_does(self, project, create_user, member, uploads, order_by, expected):
        named = make_issue(project, "named", create_user, minutes=1)
        retired = make_issue(project, "retired", create_user, minutes=2)
        make_issue(project, "none", create_user, minutes=3)
        self.put_in_cycle(named, create_user, "Alpha")
        self.put_in_cycle(retired, create_user, "Zulu", archived_at=timezone.now())

        header, rows = export(member, project, uploads, order_by=order_by, columns=["key"])

        assert names(header, rows) == expected


# name -> (priority, due date). Created in this order, so the default order is the reverse.
ORDER_ITEMS = {
    "low-late": ("low", date(2027, 3, 20)),
    "urgent-undated": ("urgent", None),
    "none-early": ("none", date(2027, 3, 1)),
    "high-mid": ("high", date(2027, 3, 10)),
}
ORDERS = [
    ("-priority", ["urgent-undated", "high-mid", "low-late", "none-early"]),
    ("target_date", ["none-early", "high-mid", "low-late", "urgent-undated"]),
]


class TestRowOrder:
    """The other tests compare what is in the file. These compare the order of the rows."""

    def add_items(self, projects, author, **fields):
        items = {}
        for minutes, (name, (priority, day)) in enumerate(ORDER_ITEMS.items()):
            items[name] = make_issue(
                projects[minutes % len(projects)],
                name,
                author,
                minutes=minutes,
                priority=priority,
                target_date=day,
                **fields,
            )
        return items

    def key(self, issue):
        return f"{issue.project.identifier}-{issue.sequence_id}"

    @pytest.mark.parametrize(("order_by", "expected"), ORDERS)
    @pytest.mark.parametrize("source", ["workspace_all", "profile_assigned"])
    def test_across_projects(self, project, create_user, member, uploads, source, order_by, expected):
        other = make_project(project.workspace, "TWO")
        join(other, member, 15)
        items = self.add_items([project, other], create_user)
        for issue in items.values():
            assign(issue, member)
        overrides = {"source_id": str(member.id)} if source == "profile_assigned" else {}

        header, rows = export_wide(
            member, project.workspace, uploads, source=source, order_by=order_by, columns=["key"], **overrides
        )

        assert [row[0] for row in rows] == [self.key(items[name]) for name in expected]

    @pytest.mark.parametrize(("order_by", "expected"), ORDERS)
    def test_archived(self, project, create_user, member, uploads, order_by, expected):
        items = self.add_items([project], create_user, archived_at=date(2026, 3, 9))

        header, rows = export(member, project, uploads, source="archived", order_by=order_by, columns=["key"])

        assert [row[0] for row in rows] == [self.key(items[name]) for name in expected]
