# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: PSR-117 -- export a work item list the way it is shown on screen.

Used by the request (``ViewExportEndpoint``) and by the background job (``view_export_task``), so both apply
the same access check, the same rows and the same row cap.
"""

# Python imports
import csv
import io
import json
import uuid
import zoneinfo
from collections import defaultdict
from collections.abc import Mapping

# Django imports
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Q

# Third party imports
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

# Module imports
from plane.app.permissions import ROLE
from plane.db.models import (
    Cycle,
    CycleIssue,
    FileAsset,
    Issue,
    IssueAssignee,
    IssueLabel,
    IssueLink,
    IssueView,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    WorkspaceMember,
)
from plane.utils.csv_utils import sanitize_csv_row
from plane.utils.filters import ComplexFilterBackend, IssueFilterSet
from plane.utils.guest_work_item import guest_rows_q, guest_visible_issues_q, is_restricted_guest

EXPORT_ROW_CAP = 10_000
EXPORT_SOURCES = ("project", "cycle", "module", "view")
EXPORT_PROVIDERS = ("csv", "xlsx")

# Screen column (the web's display property key) -> header in the file. Allowlist: nothing else can be asked for.
EXPORT_COLUMNS = {
    "key": "ID",
    "state": "State",
    "priority": "Priority",
    "assignee": "Assignees",
    "labels": "Labels",
    "modules": "Modules",
    "cycle": "Cycle",
    "start_date": "Start date",
    "due_date": "Due date",
    "estimate": "Estimate",
    "created_on": "Created on",
    "updated_on": "Updated on",
    "link": "Link",
    "attachment_count": "Attachment",
    "sub_issue_count": "Sub-work item",
}
TITLE_HEADER = "Work item"

PRIORITY_LABELS = {"urgent": "Urgent", "high": "High", "medium": "Medium", "low": "Low", "none": "None"}
PRIORITY_RANK = {priority: rank for rank, priority in enumerate(PRIORITY_LABELS)}

SOURCE_MODELS = {"cycle": Cycle, "module": Module, "view": IssueView}


class ExportRefused(Exception):
    """A request the export will not carry out. ``message`` is shown to the person who asked."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class _FilterContext:
    """What ``ComplexFilterBackend`` needs from a view: the same FilterSet the work item list uses."""

    filterset_class = IssueFilterSet


def parse_export_request(data) -> dict:
    """Validate the request body and return the plain, storable description of the export."""
    if not isinstance(data, Mapping):
        raise ExportRefused("The export request is not valid.")

    source = data.get("source")
    if source not in EXPORT_SOURCES:
        raise ExportRefused("This list cannot be exported.")

    source_id = None
    if source != "project":
        try:
            source_id = str(uuid.UUID(str(data.get("source_id"))))
        except ValueError:
            raise ExportRefused("The export request is not valid.")

    provider = data.get("provider")
    if provider not in EXPORT_PROVIDERS:
        raise ExportRefused("Choose CSV or Excel.")

    columns = data.get("columns")
    if not isinstance(columns, list) or not all(isinstance(c, str) and c in EXPORT_COLUMNS for c in columns):
        raise ExportRefused("One of the columns cannot be exported.")

    filters = data.get("filters") or {}
    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except json.JSONDecodeError:
            raise ExportRefused("These filters are not valid.")
    if not isinstance(filters, dict):
        raise ExportRefused("These filters are not valid.")

    order_by = data.get("order_by") or "-created_at"
    if not isinstance(order_by, str):
        raise ExportRefused("The export request is not valid.")

    sub_issue = data.get("sub_issue", True)
    if not isinstance(sub_issue, bool):
        raise ExportRefused("The export request is not valid.")

    return {
        "source": source,
        "source_id": source_id,
        "provider": provider,
        "columns": list(dict.fromkeys(columns)),
        "filters": filters,
        "order_by": order_by,
        "sub_issue": sub_issue,
    }


def check_export_access(user, slug, project_id, source, source_id) -> Project:
    """Refuse unless ``user`` may export this list now. Returns the project."""
    denied = ExportRefused("You do not have permission to export these work items.", 403)
    # Workspace guests cannot export; neither can anyone who is not a member of the project.
    if not user.is_active or not (
        WorkspaceMember.objects.filter(
            workspace__slug=slug, member=user, is_active=True, role__in=[ROLE.ADMIN.value, ROLE.MEMBER.value]
        ).exists()
        and ProjectMember.objects.filter(
            workspace__slug=slug, project_id=project_id, member=user, is_active=True
        ).exists()
    ):
        raise denied

    project = Project.objects.filter(pk=project_id, workspace__slug=slug, archived_at__isnull=True).first()
    if project is None:
        raise ExportRefused("This project was not found.", 404)

    if source != "project":
        scope = Q(pk=source_id, project_id=project_id, workspace__slug=slug)
        if source == "view":
            # Same rule as the saved view pages: your own views and public ones; restricted guests only own.
            readable = Q(owned_by=user)
            if not is_restricted_guest(user, project_id):
                readable |= Q(access=1)
            scope &= readable
        else:
            scope &= Q(archived_at__isnull=True)
        if not SOURCE_MODELS[source].objects.filter(scope).exists():
            raise ExportRefused(f"This {source} was not found.", 404)

    return project


def export_queryset(user, slug, project_id, spec):
    """The rows of the list: same base, filters and guest rule as ``IssueViewSet.list``."""
    queryset = Issue.issue_objects.filter(project_id=project_id, workspace__slug=slug)
    try:
        if spec["filters"]:
            queryset = ComplexFilterBackend().filter_queryset(
                None, queryset, _FilterContext, filter_data=spec["filters"]
            )
        # The cycle and module pages show only their own items.
        if spec["source"] == "cycle":
            queryset = queryset.filter(issue_cycle__cycle_id=spec["source_id"], issue_cycle__deleted_at__isnull=True)
        elif spec["source"] == "module":
            queryset = queryset.filter(issue_module__module_id=spec["source_id"], issue_module__deleted_at__isnull=True)
        if not spec["sub_issue"]:
            queryset = queryset.filter(parent__isnull=True)
        return queryset.filter(guest_rows_q(user, project_id)).distinct()
    except (DjangoValidationError, ValueError, TypeError):
        raise ExportRefused("These filters are not valid.")


def check_row_cap(queryset) -> None:
    total = queryset.values("id").order_by().distinct().count()
    if total > EXPORT_ROW_CAP:
        raise ExportRefused(
            f"This list has {total:,} work items. You can export up to {EXPORT_ROW_CAP:,}. Add a filter and try again."
        )


def _grouped(pairs) -> dict:
    result = defaultdict(list)
    for issue_id, value in pairs:
        result[issue_id].append(value)
    return result


def _counts(queryset, key) -> dict:
    return dict(queryset.values(key).order_by().annotate(count=Count("id")).values_list(key, "count"))


def _load_records(user, queryset, order_by, columns) -> list:
    """One dict per work item. Related data is fetched separately, so several assignees never repeat a row."""
    records = list(
        queryset.values(
            "id",
            "sequence_id",
            "name",
            "priority",
            "sort_order",
            "created_at",
            "updated_at",
            "start_date",
            "target_date",
            "state__name",
            "estimate_point_id",
            "estimate_point__key",
            "estimate_point__value",
            "estimate_point__estimate_id",
        ).order_by()
    )
    ids = [record["id"] for record in records]
    wanted = set(columns)
    sort_field = order_by.lstrip("-")

    assignees, labels, modules, cycles, links, attachments, sub_items = {}, {}, {}, {}, {}, {}, {}
    if "assignee" in wanted or sort_field == "assignees__first_name":
        assignees = _grouped(
            (issue_id, (display_name, first_name))
            for issue_id, display_name, first_name in IssueAssignee.objects.filter(issue_id__in=ids).values_list(
                "issue_id", "assignee__display_name", "assignee__first_name"
            )
        )
    if "labels" in wanted or sort_field == "labels__name":
        labels = _grouped(
            IssueLabel.objects.filter(issue_id__in=ids, label__deleted_at__isnull=True).values_list(
                "issue_id", "label__name"
            )
        )
    if "modules" in wanted or sort_field == "issue_module__module__name":
        modules = _grouped(
            ModuleIssue.objects.filter(
                issue_id__in=ids, module__archived_at__isnull=True, module__deleted_at__isnull=True
            ).values_list("issue_id", "module__name")
        )
    if "cycle" in wanted or sort_field == "issue_cycle__cycle__name":
        cycles = dict(
            CycleIssue.objects.filter(issue_id__in=ids, cycle__deleted_at__isnull=True).values_list(
                "issue_id", "cycle__name"
            )
        )
    if "link" in wanted or sort_field == "link_count":
        links = _counts(IssueLink.objects.filter(issue_id__in=ids), "issue_id")
    if "attachment_count" in wanted or sort_field == "attachment_count":
        attachments = _counts(
            FileAsset.objects.filter(
                issue_id__in=ids, entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT, is_uploaded=True
            ),
            "issue_id",
        )
    if "sub_issue_count" in wanted or sort_field == "sub_issues_count":
        # Sub-items a guest cannot see are not counted, as in the list.
        sub_items = _counts(Issue.issue_objects.filter(guest_visible_issues_q(user), parent_id__in=ids), "parent_id")

    for record in records:
        issue_id = record["id"]
        record["assignees"] = assignees.get(issue_id, [])
        record["labels"] = labels.get(issue_id, [])
        record["modules"] = modules.get(issue_id, [])
        record["cycle"] = cycles.get(issue_id)
        record["link_count"] = links.get(issue_id)
        record["attachment_count"] = attachments.get(issue_id)
        record["sub_issues_count"] = sub_items.get(issue_id)
    return records


def _milliseconds(value) -> int:
    return int(value.timestamp() * 1000)


def _missing_last(value):
    """The web's sort puts a missing value last when ascending and first when descending."""
    return (1, "") if value is None else (0, value)


def _names(values) -> str:
    return ",".join(sorted(value.lower() for value in values if value))


# field -> (value to sort by, "is empty" flag that keeps empty rows at the bottom in both directions)
_SORT_KEYS = {
    "sort_order": (lambda r: r["sort_order"], None),
    "state__name": (lambda r: r["state__name"].lower() if r["state__name"] else None, None),
    "created_at": (lambda r: _milliseconds(r["created_at"]), None),
    "updated_at": (lambda r: _milliseconds(r["updated_at"]), None),
    "start_date": (lambda r: r["start_date"], lambda r: r["start_date"] is None),
    "target_date": (lambda r: r["target_date"], lambda r: r["target_date"] is None),
    "link_count": (lambda r: r["link_count"], None),
    "attachment_count": (lambda r: r["attachment_count"], None),
    "sub_issues_count": (lambda r: r["sub_issues_count"], None),
    # The web compares estimate keys as text.
    "estimate_point__key": (lambda r: r["estimate_key"], lambda r: r["estimate_point_id"] is None),
    "labels__name": (lambda r: _names(r["labels"]), lambda r: not r["labels"]),
    "issue_module__module__name": (lambda r: _names(r["modules"]), lambda r: not r["modules"]),
    "issue_cycle__cycle__name": (lambda r: r["cycle"].lower() if r["cycle"] else None, lambda r: not r["cycle"]),
    "assignees__first_name": (
        lambda r: _names(first_name for _, first_name in r["assignees"]),
        lambda r: not r["assignees"],
    ),
}


def sort_like_screen(records, order_by) -> list:
    """Order rows as the web list does.

    The web re-sorts the rows it receives (``issuesSortWithOrderBy`` in
    ``apps/web/store/issue/helpers/base-issues.store.ts``), and for several columns that order differs from the
    server's. This mirrors it, so keep the two in step. Python's sort is stable, like the web's.
    """
    records.sort(key=lambda r: _milliseconds(r["created_at"]), reverse=True)
    descending = order_by.startswith("-")
    field = order_by.lstrip("-")

    if field == "priority":
        # "-priority" means urgent first.
        records.sort(key=lambda r: PRIORITY_RANK.get(r["priority"], -1), reverse=not descending)
    elif field in _SORT_KEYS and order_by != "-sort_order":
        value, is_empty = _SORT_KEYS[field]
        records.sort(key=lambda r: _missing_last(value(r)), reverse=descending)
        if is_empty:
            records.sort(key=is_empty)
    return records


def _date(value) -> str:
    return value.strftime("%b %d, %Y") if value else ""


def build_export_table(user, project, queryset, spec):
    """Return ``(headers, rows)`` for the file, in the screen's column and row order."""
    columns = [column for column in spec["columns"] if column != "key"]
    show_key = "key" in spec["columns"]
    records = _load_records(user, queryset, spec["order_by"], columns)
    for record in records:
        # Only points of the project's current estimate are shown on screen.
        current = project.estimate_id is not None and record["estimate_point__estimate_id"] == project.estimate_id
        record["estimate_value"] = record["estimate_point__value"] if current else None
        key = record["estimate_point__key"]
        record["estimate_key"] = str(key) if current and key is not None else None
    sort_like_screen(records, spec["order_by"])

    try:
        timezone = zoneinfo.ZoneInfo(user.user_timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        timezone = zoneinfo.ZoneInfo("UTC")

    cells = {
        "state": lambda r: r["state__name"] or "",
        "priority": lambda r: PRIORITY_LABELS.get(r["priority"], "None"),
        "assignee": lambda r: ", ".join(sorted((name for name, _ in r["assignees"]), key=str.lower)),
        "labels": lambda r: ", ".join(sorted(r["labels"], key=str.lower)),
        "modules": lambda r: ", ".join(sorted(r["modules"], key=str.lower)),
        "cycle": lambda r: r["cycle"] or "",
        "start_date": lambda r: _date(r["start_date"]),
        "due_date": lambda r: _date(r["target_date"]),
        "estimate": lambda r: r["estimate_value"] or "",
        "created_on": lambda r: _date(r["created_at"].astimezone(timezone)),
        "updated_on": lambda r: _date(r["updated_at"].astimezone(timezone)),
        "link": lambda r: r["link_count"] or 0,
        "attachment_count": lambda r: r["attachment_count"] or 0,
        "sub_issue_count": lambda r: r["sub_issues_count"] or 0,
    }

    headers = ([EXPORT_COLUMNS["key"]] if show_key else []) + [TITLE_HEADER]
    headers += [EXPORT_COLUMNS[column] for column in columns]
    rows = []
    for record in records:
        row = [f"{project.identifier}-{record['sequence_id']}"] if show_key else []
        row.append(record["name"])
        row += [cells[column](record) for column in columns]
        rows.append(row)
    return headers, rows


def _safe_row(row) -> list:
    """Escape formulas. Control characters go first, so removing one can never uncover a leading "="."""
    return sanitize_csv_row(
        [ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value for value in row]
    )


def render_export_file(headers, rows, provider):
    """CSV text or XLSX bytes. The header row is written even when there are no rows."""
    table = [_safe_row(headers)] + [_safe_row(row) for row in rows]

    if provider == "csv":
        output = io.StringIO()
        csv.writer(output).writerows(table)
        return output.getvalue()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Work items"
    for row in table:
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
