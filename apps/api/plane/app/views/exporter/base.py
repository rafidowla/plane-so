# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import math
from datetime import timedelta

# Django imports
from django.db import transaction
from django.utils import timezone

# Third Party imports
from rest_framework import status
from rest_framework.exceptions import Throttled
from rest_framework.response import Response

from plane.app.permissions import allow_permission, ROLE
from plane.app.serializers import ExporterHistorySerializer
from plane.bgtasks.export_task import issue_export_task, view_export_task
from plane.db.models import ExporterHistory, Project, User, Workspace
from plane.throttles.export import ViewExportThrottle
from plane.utils.issue_view_export import (
    PROJECT_SOURCES,
    ExportRefused,
    check_export_access,
    check_row_cap,
    export_queryset,
    parse_export_request,
)
from plane.utils.order_queryset import EXPORTER_HISTORY_ORDER_BY_ALLOWLIST, sanitize_order_by

# Module imports
from .. import BaseAPIView


class ExportIssuesEndpoint(BaseAPIView):
    model = ExporterHistory
    serializer_class = ExporterHistorySerializer

    @allow_permission(allowed_roles=[ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        # Get the workspace
        workspace = Workspace.objects.get(slug=slug)

        provider = request.data.get("provider", False)
        multiple = request.data.get("multiple", False)
        project_ids = request.data.get("project", [])

        if provider in ["csv", "xlsx", "json"]:
            if not project_ids:
                project_ids = Project.objects.filter(
                    workspace__slug=slug,
                    project_projectmember__member=request.user,
                    project_projectmember__is_active=True,
                    archived_at__isnull=True,
                ).values_list("id", flat=True)
                project_ids = [str(project_id) for project_id in project_ids]

            exporter = ExporterHistory.objects.create(
                workspace=workspace,
                project=project_ids,
                initiated_by=request.user,
                provider=provider,
                type="issue_exports",
            )

            issue_export_task.delay(
                provider=exporter.provider,
                workspace_id=workspace.id,
                project_ids=project_ids,
                token_id=exporter.token,
                multiple=multiple,
                slug=slug,
            )
            return Response(
                {"message": "Once the export is ready you will be able to download it"},
                status=status.HTTP_200_OK,
            )
        else:
            return Response(
                {"error": f"Provider '{provider}' not found."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @allow_permission(allowed_roles=[ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        # Users see only the exports they initiated.
        exporter_history = ExporterHistory.objects.filter(
            workspace__slug=slug, type="issue_exports", initiated_by=request.user
        ).select_related("workspace", "initiated_by")

        if request.GET.get("per_page", False) and request.GET.get("cursor", False):
            return self.paginate(
                order_by=sanitize_order_by(
                    request.GET.get("order_by", "-created_at"), EXPORTER_HISTORY_ORDER_BY_ALLOWLIST, "-created_at"
                ),
                request=request,
                queryset=exporter_history,
                on_results=lambda exporter_history: ExporterHistorySerializer(exporter_history, many=True).data,
            )
        else:
            return Response(
                {"error": "per_page and cursor are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )


# FORK: PSR-117 -- an export that never finished stops blocking new ones after this long
EXPORT_STUCK_AFTER = timedelta(minutes=30)


def _export_running(user) -> bool:
    return ExporterHistory.objects.filter(
        initiated_by=user,
        type="issue_exports",
        status__in=["queued", "processing"],
        created_at__gte=timezone.now() - EXPORT_STUCK_AFTER,
    ).exists()


def _already_running() -> Response:
    return Response(
        {"error": "You already have an export running. Wait for it to finish, then try again."},
        status=status.HTTP_409_CONFLICT,
    )


class ViewExportEndpoint(BaseAPIView):
    """FORK: PSR-117 -- export one project's list (all, cycle, module, saved view or archived) as shown on screen.

    The file appears in the person's own Exports list (``ExportIssuesEndpoint.get``).
    """

    throttle_classes = [ViewExportThrottle]

    def handle_exception(self, exc):
        # The app's shared handler answers a throttle without the "error" text the screen shows.
        if isinstance(exc, Throttled):
            return Response(
                {"error": "Too many exports. Wait a minute, then try again."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(math.ceil(exc.wait or 60))},
            )
        return super().handle_exception(exc)

    @allow_permission(allowed_roles=[ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id):
        return self._queue_export(request, slug, project_id)

    def _queue_export(self, request, slug, project_id):
        """``project_id`` is ``None`` for a workspace-wide list."""
        try:
            try:
                data = request.data
            except RecursionError:
                raise ExportRefused("The export request is not valid.")
            spec = parse_export_request(data)
            check_export_access(request.user, slug, project_id, spec["source"], spec["source_id"])
            # Asked again under the lock below; asked here so a second request costs no count.
            if _export_running(request.user):
                return _already_running()
            queryset = export_queryset(request.user, slug, project_id, spec)
            check_row_cap(queryset)
        except ExportRefused as e:
            return Response({"error": e.message}, status=e.status_code)

        workspace = Workspace.objects.get(slug=slug)
        # The Exports list shows how many projects a file covers.
        if spec["source"] in PROJECT_SOURCES:
            projects = [str(project_id)]
        else:
            projects = [str(pk) for pk in queryset.values_list("project_id", flat=True).order_by().distinct()]
        with transaction.atomic():
            # Lock the person's row so two requests at the same moment cannot both start.
            # ``no_key``: rows that point at the person can still be saved while this is held.
            User.objects.select_for_update(no_key=True).only("id").get(pk=request.user.pk)
            if _export_running(request.user):
                return _already_running()
            exporter = ExporterHistory.objects.create(
                workspace=workspace,
                project=projects,
                initiated_by=request.user,
                provider=spec["provider"],
                type="issue_exports",
                filters={key: value for key, value in spec.items() if key not in ("filters", "provider")},
                rich_filters=spec["filters"],
            )

        try:
            view_export_task.delay(str(exporter.id))
        except Exception:
            # Without this the request stays "queued" and blocks the next one.
            exporter.status = "failed"
            exporter.save(update_fields=["status"])
            raise

        return Response({"id": str(exporter.id), "status": exporter.status}, status=status.HTTP_201_CREATED)


class WorkspaceViewExportEndpoint(ViewExportEndpoint):
    """FORK: PSR-117 -- export a list that crosses projects: workspace views and profile tabs."""

    @allow_permission(allowed_roles=[ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST], level="WORKSPACE")
    def post(self, request, slug):
        return self._queue_export(request, slug, None)
