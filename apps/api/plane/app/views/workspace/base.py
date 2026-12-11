# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import csv
import io
import os
from datetime import date
import uuid

from dateutil.relativedelta import relativedelta
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Func, OuterRef, Prefetch, Q

from django.db.models.fields import DateField
from django.db.models.functions import Cast, ExtractDay, ExtractWeek


# Django imports
from django.http import HttpResponse
from django.utils import timezone

# Third party modules
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import (
    WorkSpaceAdminPermission,
    WorkSpaceBasePermission,
    WorkspaceEntityPermission,
)

# Module imports
from plane.app.serializers import WorkSpaceSerializer, WorkspaceThemeSerializer
from plane.app.views.base import BaseAPIView, BaseViewSet
from plane.app.views.workspace.user import _visible_issues_q
from plane.db.models import (
    Issue,
    IssueActivity,
    Workspace,
    WorkspaceMember,
    WorkspaceTheme,
    Profile,
)
from plane.app.permissions import ROLE, allow_permission
from plane.app.permissions import is_workspace_super_admin, super_admin_forbidden  # FORK: PSR-125
from plane.utils import workspace_audit, workspace_lifecycle  # FORK: PSR-125
from plane.db.models import WorkspaceAuditAction, WorkspaceAuditTarget  # FORK: PSR-125
from plane.utils.constants import RESTRICTED_WORKSPACE_SLUGS
from plane.license.utils.instance_value import get_configuration_value
from plane.bgtasks.workspace_seed_task import workspace_seed
from plane.utils.guest_work_item import guest_active_project_q, guest_visible_issues_q  # FORK: guest-access PSR-119
from plane.utils.time_tracking.visibility import exclude_time_request_activity  # FORK: PSR-138
from plane.utils.url import contains_url
from plane.utils.csv_utils import sanitize_csv_row


class WorkSpaceViewSet(BaseViewSet):
    model = Workspace
    serializer_class = WorkSpaceSerializer
    permission_classes = [WorkSpaceBasePermission]

    search_fields = ["name"]
    filterset_fields = ["owner"]

    lookup_field = "slug"

    def get_queryset(self):
        member_count = (
            WorkspaceMember.objects.filter(workspace=OuterRef("id"), member__is_bot=False, is_active=True)
            .order_by()
            .annotate(count=Func(F("id"), function="Count"))
            .values("count")
        )

        return (
            self.filter_queryset(super().get_queryset().select_related("owner"))
            .order_by("name")
            .filter(
                workspace_member__member=self.request.user,
                workspace_member__is_active=True,
            )
            .annotate(total_members=member_count)
        )

    def create(self, request):
        try:
            (DISABLE_WORKSPACE_CREATION,) = get_configuration_value(
                [
                    {
                        "key": "DISABLE_WORKSPACE_CREATION",
                        "default": os.environ.get("DISABLE_WORKSPACE_CREATION", "0"),
                    }
                ]
            )

            if DISABLE_WORKSPACE_CREATION == "1":
                return Response(
                    {"error": "Workspace creation is not allowed"},
                    status=status.HTTP_403_FORBIDDEN,
                )

            # FORK: PSR-125 -- only instance admins and Super Admins may create workspaces.
            if not workspace_lifecycle.can_create_workspace(request.user):
                return Response(
                    {"error": workspace_lifecycle.CREATION_FORBIDDEN_ERROR},
                    status=status.HTTP_403_FORBIDDEN,
                )

            serializer = WorkSpaceSerializer(data=request.data)

            slug = request.data.get("slug", False)
            name = request.data.get("name", False)

            if not name or not slug:
                return Response(
                    {"error": "Both name and slug are required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if len(name) > 80 or len(slug) > 48:
                return Response(
                    {"error": "The maximum length for name is 80 and for slug is 48"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if contains_url(name):
                return Response(
                    {"error": "Name cannot contain a URL"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if serializer.is_valid(raise_exception=True):
                serializer.save(owner=request.user)
                # Create Workspace member
                _ = WorkspaceMember.objects.create(
                    workspace_id=serializer.data["id"],
                    member=request.user,
                    role=20,
                    company_role=request.data.get("company_role", ""),
                    is_super_admin=True,  # FORK: PSR-125 -- the creator owns the new workspace
                )
                workspace_audit.record(  # FORK: PSR-125 -- audit log
                    serializer.instance.id,
                    request.user,
                    WorkspaceAuditAction.WORKSPACE_CREATED,
                    WorkspaceAuditTarget.WORKSPACE,
                    target_id=serializer.instance.id,
                    target_label=serializer.instance.name,
                    after=workspace_audit.workspace_state(serializer.instance),
                )

                # Get total members and role
                total_members = WorkspaceMember.objects.filter(workspace_id=serializer.data["id"]).count()
                data = serializer.data
                data["total_members"] = total_members
                data["role"] = 20
                data["is_super_admin"] = True  # FORK: PSR-125

                workspace_seed.delay(serializer.data["id"])

                return Response(data, status=status.HTTP_201_CREATED)
            return Response(
                [serializer.errors[error][0] for error in serializer.errors],
                status=status.HTTP_400_BAD_REQUEST,
            )

        except IntegrityError as e:
            if "already exists" in str(e):
                return Response(
                    {"slug": "The workspace with the slug already exists"},
                    status=status.HTTP_409_CONFLICT,
                )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    # FORK: put-permission — PUT only had WorkSpaceBasePermission (admin *or member*), so a workspace
    # member could rename the workspace or change its slug; PATCH requires admin. (partial_update calls
    # ModelViewSet.partial_update, which dispatches back to ``update`` — so gate here and stay partial instead
    # of delegating, or the two would recurse.)
    # FORK: PSR-125 -- name, URL (slug) and logo are Super Admin only; Admins keep the other fields.
    # Only a changed value counts: the settings form re-sends the current name and slug on every save.
    SUPER_ADMIN_FIELDS = {
        "name": "name",
        "slug": "slug",
        "logo": "logo",
        "logo_asset": "logo_asset_id",
        "logo_asset_id": "logo_asset_id",
    }

    def _needs_super_admin(self, request, slug):
        if not isinstance(request.data, dict) or is_workspace_super_admin(request.user, slug=slug):
            return False
        sent = {key: request.data[key] for key in self.SUPER_ADMIN_FIELDS if key in request.data}
        if not sent:
            return False
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return False
        for key, value in sent.items():
            current = getattr(workspace, self.SUPER_ADMIN_FIELDS[key])
            if str(current or "") != str(value or ""):
                return True
        return False

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def update(self, request, *args, **kwargs):
        if self._needs_super_admin(request, kwargs["slug"]):
            return super_admin_forbidden()
        kwargs["partial"] = True
        return super().update(request, *args, **kwargs)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def partial_update(self, request, *args, **kwargs):
        if self._needs_super_admin(request, kwargs["slug"]):
            return super_admin_forbidden()
        return super().partial_update(request, *args, **kwargs)

    def perform_update(self, serializer):
        # FORK: PSR-125 -- audit log: record the fields that actually changed.
        before = workspace_audit.workspace_state(serializer.instance)
        with transaction.atomic():
            workspace = serializer.save()
            changed_before, changed_after = workspace_audit.diff(before, workspace_audit.workspace_state(workspace))
            if changed_after:
                workspace_audit.record(
                    workspace.id,
                    self.request.user,
                    WorkspaceAuditAction.WORKSPACE_UPDATED,
                    WorkspaceAuditTarget.WORKSPACE,
                    target_id=workspace.id,
                    target_label=workspace.name,
                    before=changed_before,
                    after=changed_after,
                )

    def perform_destroy(self, instance):
        # FORK: PSR-125 -- audit log. The row survives the soft delete (it has no deleted_at) and is
        # erased by the database cascade only when the workspace itself is purged.
        name, slug = instance.name, instance.slug
        instance.delete()
        workspace_audit.record(
            instance.id,
            self.request.user,
            WorkspaceAuditAction.WORKSPACE_DELETED,
            WorkspaceAuditTarget.WORKSPACE,
            target_id=instance.id,
            target_label=name,
            before={"name": name, "slug": slug},
        )

    def remove_last_workspace_ids_from_user_settings(self, id: uuid.UUID) -> None:
        """
        Remove the last workspace id from the user settings
        """
        Profile.objects.filter(last_workspace_id=id).update(last_workspace_id=None)
        return

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def destroy(self, request, *args, **kwargs):
        # FORK: PSR-125 -- only a Super Admin may delete the workspace, and only after typing its
        # name and re-confirming who they are (password, or an emailed code for accounts without one).
        if not is_workspace_super_admin(request.user, slug=kwargs["slug"]):
            return super_admin_forbidden()
        # Get the workspace
        workspace = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        if str(data.get("confirm_name") or "").strip() != workspace.name.strip():
            return Response(
                {"error": "Type the workspace name exactly to confirm.", "error_code": "WORKSPACE_NAME_MISMATCH"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if workspace_lifecycle.too_many_failed_checks(workspace.id, request.user.id):
            return Response(
                {"error": "Too many failed attempts. Try again in 15 minutes.", "error_code": "TOO_MANY_ATTEMPTS"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        if not workspace_lifecycle.verify_delete_identity(
            request.user, workspace.id, password=data.get("password"), code=data.get("code")
        ):
            workspace_lifecycle.record_failed_check(workspace.id, request.user.id)
            uses_password = workspace_lifecycle.uses_password(request.user)
            return Response(
                {
                    "error": "Your password is incorrect." if uses_password else "The code is wrong or has expired.",
                    "error_code": "PASSWORD_INCORRECT" if uses_password else "CODE_INVALID",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        workspace_lifecycle.clear_delete_checks(workspace.id, request.user.id)
        self.remove_last_workspace_ids_from_user_settings(workspace.id)
        return super().destroy(request, *args, **kwargs)


class UserWorkSpacesEndpoint(BaseAPIView):
    search_fields = ["name"]
    filterset_fields = ["owner"]
    use_read_replica = True

    def get(self, request):
        fields = [field for field in request.GET.get("fields", "").split(",") if field]
        member_count = (
            WorkspaceMember.objects.filter(workspace=OuterRef("id"), member__is_bot=False, is_active=True)
            .order_by()
            .annotate(count=Func(F("id"), function="Count"))
            .values("count")
        )

        role = WorkspaceMember.objects.filter(workspace=OuterRef("id"), member=request.user, is_active=True).values(
            "role"
        )
        # FORK: PSR-125 -- the web app needs to know which workspaces the user is Super Admin of.
        is_super_admin = WorkspaceMember.objects.filter(
            workspace=OuterRef("id"), member=request.user, is_active=True
        ).values("is_super_admin")

        workspace = (
            Workspace.objects.prefetch_related(
                Prefetch(
                    "workspace_member",
                    queryset=WorkspaceMember.objects.filter(member=request.user, is_active=True),
                )
            )
            .annotate(role=role, is_super_admin=is_super_admin, total_members=member_count)
            .filter(workspace_member__member=request.user, workspace_member__is_active=True)
            .distinct()
        )

        workspaces = WorkSpaceSerializer(
            self.filter_queryset(workspace),
            fields=fields if fields else None,
            many=True,
        ).data

        return Response(workspaces, status=status.HTTP_200_OK)


class WorkSpaceAvailabilityCheckEndpoint(BaseAPIView):
    def get(self, request):
        slug = request.GET.get("slug", False)

        if not slug or slug == "":
            return Response(
                {"error": "Workspace Slug is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        workspace = Workspace.objects.filter(slug=slug).exists() or slug in RESTRICTED_WORKSPACE_SLUGS
        return Response({"status": not workspace}, status=status.HTTP_200_OK)


class WeekInMonth(Func):
    function = "FLOOR"
    template = "(((%(expressions)s - 1) / 7) + 1)::INTEGER"


class UserWorkspaceDashboardEndpoint(BaseAPIView):
    def get(self, request, slug):
        issue_activities = (
            IssueActivity.objects.filter(
                actor=request.user,
                workspace__slug=slug,
                created_at__date__gte=date.today() + relativedelta(months=-3),
            )
            .annotate(created_date=Cast("created_at", DateField()))
            .values("created_date")
            .annotate(activity_count=Count("created_date"))
            .order_by("created_date")
        )

        month = request.GET.get("month", 1)

        # FORK: guest-access PSR-119 — a guest only counts what they can open: their own work items in projects that
        # hide others' (view-all projects unchanged) and only projects they are still an active member of
        guest_scope = guest_visible_issues_q(request.user) & guest_active_project_q(request.user, slug)

        completed_issues = (
            Issue.issue_objects.filter(
                guest_scope,
                assignees__in=[request.user],
                workspace__slug=slug,
                completed_at__month=month,
                completed_at__isnull=False,
            )
            .annotate(day_of_month=ExtractDay("completed_at"))
            .annotate(week_in_month=WeekInMonth(F("day_of_month")))
            .values("week_in_month")
            .annotate(completed_count=Count("id"))
            .order_by("week_in_month")
        )

        assigned_issues = Issue.issue_objects.filter(
            guest_scope, workspace__slug=slug, assignees__in=[request.user]
        ).count()

        pending_issues_count = Issue.issue_objects.filter(
            guest_scope,
            ~Q(state__group__in=["completed", "cancelled"]),
            workspace__slug=slug,
            assignees__in=[request.user],
        ).count()

        completed_issues_count = Issue.issue_objects.filter(
            guest_scope, workspace__slug=slug, assignees__in=[request.user], state__group="completed"
        ).count()

        issues_due_week = (
            Issue.issue_objects.filter(guest_scope, workspace__slug=slug, assignees__in=[request.user])
            .annotate(target_week=ExtractWeek("target_date"))
            .filter(target_week=timezone.now().date().isocalendar()[1])
            .count()
        )

        state_distribution = (
            Issue.issue_objects.filter(guest_scope, workspace__slug=slug, assignees__in=[request.user])
            .annotate(state_group=F("state__group"))
            .values("state_group")
            .annotate(state_count=Count("state_group"))
            .order_by("state_group")
        )

        overdue_issues = Issue.issue_objects.filter(
            guest_scope,
            ~Q(state__group__in=["completed", "cancelled"]),
            _visible_issues_q(request.user),
            workspace__slug=slug,
            assignees__in=[request.user],
            target_date__lt=timezone.now(),
            completed_at__isnull=True,
        ).values("id", "name", "workspace__slug", "project_id", "target_date")

        upcoming_issues = Issue.issue_objects.filter(
            guest_scope,
            ~Q(state__group__in=["completed", "cancelled"]),
            _visible_issues_q(request.user),
            start_date__gte=timezone.now(),
            workspace__slug=slug,
            assignees__in=[request.user],
            completed_at__isnull=True,
        ).values("id", "name", "workspace__slug", "project_id", "start_date")

        return Response(
            {
                "issue_activities": issue_activities,
                "completed_issues": completed_issues,
                "assigned_issues_count": assigned_issues,
                "pending_issues_count": pending_issues_count,
                "completed_issues_count": completed_issues_count,
                "issues_due_week_count": issues_due_week,
                "state_distribution": state_distribution,
                "overdue_issues": overdue_issues,
                "upcoming_issues": upcoming_issues,
            },
            status=status.HTTP_200_OK,
        )


class WorkspaceThemeViewSet(BaseViewSet):
    permission_classes = [WorkSpaceAdminPermission]
    model = WorkspaceTheme
    serializer_class = WorkspaceThemeSerializer

    def get_queryset(self):
        return super().get_queryset().filter(workspace__slug=self.kwargs.get("slug"))

    def create(self, request, slug):
        workspace = Workspace.objects.get(slug=slug)
        serializer = WorkspaceThemeSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save(workspace=workspace, actor=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ExportWorkspaceUserActivityEndpoint(BaseAPIView):
    permission_classes = [WorkspaceEntityPermission]

    def generate_csv_from_rows(self, rows):
        """Generate CSV buffer from rows."""
        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer, delimiter=",", quoting=csv.QUOTE_ALL)
        [writer.writerow(sanitize_csv_row(row)) for row in rows]
        csv_buffer.seek(0)
        return csv_buffer

    def post(self, request, slug, user_id):
        if not request.data.get("date"):
            return Response({"error": "Date is required"}, status=status.HTTP_400_BAD_REQUEST)

        user_activities = exclude_time_request_activity(  # FORK: PSR-138
            IssueActivity.objects.filter(
                ~Q(field__in=["comment", "vote", "reaction", "draft"]),
                _visible_issues_q(request.user, prefix="issue__"),
                workspace__slug=slug,
                created_at__date=request.data.get("date"),
                actor_id=user_id,
            ).select_related("actor", "workspace", "issue", "project"),
            request.user.id,
        )[:10000]

        header = [
            "Actor name",
            "Issue ID",
            "Project",
            "Created at",
            "Updated at",
            "Action",
            "Field",
            "Old value",
            "New value",
        ]
        rows = [
            (
                activity.actor.display_name,
                f"{activity.project.identifier} - {activity.issue.sequence_id if activity.issue else ''}",
                activity.project.name,
                activity.created_at,
                activity.updated_at,
                activity.verb,
                activity.field,
                activity.old_value,
                activity.new_value,
            )
            for activity in user_activities
        ]
        csv_buffer = self.generate_csv_from_rows([header] + rows)
        response = HttpResponse(csv_buffer.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="workspace-user-activity.csv"'
        return response
