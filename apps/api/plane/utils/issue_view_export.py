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
import math
import re
import unicodedata
import uuid
import zoneinfo
from collections import defaultdict
from collections.abc import Mapping
from datetime import date

# Django imports
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Q

# Third party imports
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from rest_framework.exceptions import ValidationError as DRFValidationError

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
    IssueSubscriber,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    StateGroup,
    WorkspaceMember,
)
from plane.utils.csv_utils import sanitize_csv_row
from plane.utils.filters import ComplexFilterBackend, IssueFilterSet
from plane.utils.guest_work_item import (
    guest_rows_q,
    guest_visible_issues_q,
    is_restricted_guest,
    member_visible_issues_q,
)

EXPORT_ROW_CAP = 10_000
# What can be exported. Project sources belong to one project; workspace sources cross projects.
PROJECT_SOURCES = ("project", "cycle", "module", "view", "archived")
# Sources that narrow a list to one person's items: the person asking (built-in workspace views) or the person
# whose profile is open. The narrowing comes from the source, never from request parameters.
PROFILE_SOURCES = {
    "profile_assigned": "assigned",
    "profile_created": "created",
    "profile_subscribed": "subscribed",
}
NARROWED_SOURCES = {
    "workspace_assigned": "assigned",
    "workspace_created": "created",
    "workspace_subscribed": "subscribed",
    **PROFILE_SOURCES,
}
WORKSPACE_SOURCES = ("workspace_all", "workspace_view", *NARROWED_SOURCES)
EXPORT_SOURCES = (*PROJECT_SOURCES, *WORKSPACE_SOURCES)
# Sources whose request names one thing: a cycle, a module, a saved view or a person.
SOURCES_WITH_ID = ("cycle", "module", "view", "workspace_view", *PROFILE_SOURCES)

# Calendar and timeline have no columns of their own, so their file has a fixed set.
FIXED_LAYOUTS = ("calendar", "gantt_chart")
SOURCES_WITH_FIXED_LAYOUTS = ("project", "cycle", "module", "view")
FIXED_LAYOUT_COLUMNS = ("key", "state", "assignee", "start_date", "due_date")
# A month grid shows six weeks at most.
MAX_CALENDAR_DAYS = 42
EXPORT_PROVIDERS = ("csv", "xlsx")

# How much one export request may ask for. The filters are what the web sends: one key per condition, with the
# picked people, labels or states as one list, so the size cap also caps the values in a list.
MAX_FILTER_BYTES = 16 * 1024
MAX_FILTER_CONDITIONS = 100
MAX_ORDER_BY_LENGTH = 100
FILTERS_NOT_VALID = "These filters are not valid."
FILTERS_TOO_LARGE = "These filters are too large. Choose fewer filters and try again."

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


def _walk_filters(filters) -> None:
    """Refuse too many conditions, and text the database cannot store. Uses a stack, never recursion."""
    conditions, stack = 0, [filters]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            conditions += len(node)
            if conditions > MAX_FILTER_CONDITIONS:
                raise ExportRefused(FILTERS_TOO_LARGE)
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str) and "\x00" in node:
            raise ExportRefused(FILTERS_NOT_VALID)


def _read_filters(raw) -> dict:
    """The filters as a dictionary, refused if they are broken or would ask for too much work."""
    try:
        # Checked before parsing, so an oversized text is never read.
        if isinstance(raw, str):
            if len(raw.encode("utf-8", "surrogatepass")) > MAX_FILTER_BYTES:
                raise ExportRefused(FILTERS_TOO_LARGE)
            raw = json.loads(raw)
        if not isinstance(raw, dict):
            raise ExportRefused(FILTERS_NOT_VALID)
        _walk_filters(raw)
        # Encoding also refuses a lone surrogate, NaN and Infinity, none of which can be stored.
        stored = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, RecursionError):
        raise ExportRefused(FILTERS_NOT_VALID)
    if len(stored) > MAX_FILTER_BYTES:
        raise ExportRefused(FILTERS_TOO_LARGE)
    return raw


def _read_order_by(raw) -> str:
    """A sort key the web knows. Any other short, printable one means newest first, as on the list."""
    order_by = raw or "-created_at"
    if not isinstance(order_by, str) or len(order_by) > MAX_ORDER_BY_LENGTH or not order_by.isprintable():
        raise ExportRefused("The export request is not valid.")
    return order_by if order_by.removeprefix("-") in (*_SORT_KEYS, "priority") else "-created_at"


def _read_date(raw) -> date:
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    raise ExportRefused("The calendar dates are not valid.")


def _read_layout(data, source) -> dict:
    """Nothing for a list of rows and columns. For calendar and timeline, the layout and the dates on screen."""
    layout = data.get("layout")
    if layout is None:
        return {}
    if layout not in FIXED_LAYOUTS or source not in SOURCES_WITH_FIXED_LAYOUTS:
        raise ExportRefused("This layout cannot be exported.")
    if layout != "calendar":
        return {"layout": layout}

    first, last = _read_date(data.get("date_from")), _read_date(data.get("date_to"))
    if not 0 <= (last - first).days < MAX_CALENDAR_DAYS:
        raise ExportRefused("The calendar dates are not valid.")
    show_weekends = data.get("show_weekends", False)
    if not isinstance(show_weekends, bool):
        raise ExportRefused("The export request is not valid.")
    return {
        "layout": layout,
        "date_from": first.isoformat(),
        "date_to": last.isoformat(),
        "show_weekends": show_weekends,
    }


def parse_export_request(data) -> dict:
    """Validate the request body and return the plain, storable description of the export."""
    if not isinstance(data, Mapping):
        raise ExportRefused("The export request is not valid.")

    source = data.get("source")
    if source not in EXPORT_SOURCES:
        raise ExportRefused("This list cannot be exported.")

    source_id = None
    if source in SOURCES_WITH_ID:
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

    filters = _read_filters(data.get("filters") or {})
    order_by = _read_order_by(data.get("order_by"))

    sub_issue = data.get("sub_issue", True)
    if not isinstance(sub_issue, bool):
        raise ExportRefused("The export request is not valid.")

    layout = _read_layout(data, source)

    return {
        "source": source,
        "source_id": source_id,
        "provider": provider,
        # Calendar and timeline files have fixed columns, whatever the request asks for.
        "columns": list(FIXED_LAYOUT_COLUMNS) if layout else list(dict.fromkeys(columns)),
        "filters": filters,
        "order_by": order_by,
        "sub_issue": sub_issue,
        **layout,
    }


def check_export_access(user, slug, project_id, source, source_id) -> Project | None:
    """Refuse unless ``user`` may export this list now.

    Returns the project, or ``None`` for a workspace-wide list (``project_id`` is then ``None`` too).
    """
    denied = ExportRefused("You do not have permission to export these work items.", 403)
    # A workspace source has its own address and no project; a project source always has one.
    if (source in WORKSPACE_SOURCES) != (project_id is None):
        raise ExportRefused("This list cannot be exported.")
    # Workspace guests cannot export; neither can anyone who is not a member of the workspace.
    workspace_role = (
        WorkspaceMember.objects.filter(workspace__slug=slug, member=user, is_active=True)
        .values_list("role", flat=True)
        .first()
    )
    full_roles = (ROLE.ADMIN.value, ROLE.MEMBER.value)
    if not user.is_active or workspace_role not in full_roles:
        raise denied

    if source in WORKSPACE_SOURCES:
        _check_workspace_source(user, slug, source, source_id)
        return None

    project_role = (
        ProjectMember.objects.filter(workspace__slug=slug, project_id=project_id, member=user, is_active=True)
        .values_list("role", flat=True)
        .first()
    )
    if project_role is None:
        raise denied
    # The cycle, module and archive screens refuse project guests. A workspace admin in the project passes, as
    # in ``allow_permission``.
    if (
        source in ("cycle", "module", "archived")
        and project_role not in full_roles
        and workspace_role != ROLE.ADMIN.value
    ):
        raise denied

    project = Project.objects.filter(pk=project_id, workspace__slug=slug, archived_at__isnull=True).first()
    if project is None:
        raise ExportRefused("This project was not found.", 404)

    if source in SOURCE_MODELS:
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


def _check_workspace_source(user, slug, source, source_id) -> None:
    """The saved view or the person a workspace-wide list is about must be visible in this workspace."""
    if source == "workspace_view":
        # Same rule as the workspace views page: your own views and public ones, with no project.
        readable = Q(owned_by=user) | Q(access=1)
        if not IssueView.objects.filter(readable, pk=source_id, workspace__slug=slug, project__isnull=True).exists():
            raise ExportRefused("This view was not found.", 404)
    elif source in PROFILE_SOURCES:
        # The profile page shows only people who are members of this workspace.
        if not WorkspaceMember.objects.filter(workspace__slug=slug, member_id=source_id, is_active=True).exists():
            raise ExportRefused("This person was not found.", 404)


def _base_issues(slug, project_id, source):
    """The work items a list starts from, before its filters and the person's own access."""
    if source == "archived":
        # The archive page's base (``IssueArchiveViewSet``), without drafts and intake items.
        return (
            Issue.objects.filter(Q(type__isnull=True) | Q(type__is_epic=False))
            .filter(
                project_id=project_id,
                workspace__slug=slug,
                archived_at__isnull=False,
                deleted_at__isnull=True,
                project__archived_at__isnull=True,
            )
            .exclude(is_draft=True)
            .exclude(state__group=StateGroup.TRIAGE.value)
        )
    # ``issue_objects`` leaves out intake items, drafts, archived items and archived projects.
    queryset = Issue.issue_objects.filter(workspace__slug=slug)
    if source in WORKSPACE_SOURCES:
        return queryset.filter(project__deleted_at__isnull=True)
    return queryset.filter(project_id=project_id)


def _narrowed_to(user, queryset, spec):
    """A "mine" list or a profile tab, filtered as the web's own parameters would. Subqueries add no rows."""
    kind = NARROWED_SOURCES.get(spec["source"])
    if kind is None:
        return queryset
    person = spec["source_id"] if spec["source"] in PROFILE_SOURCES else user.id
    if kind == "created":
        return queryset.filter(created_by_id=person)
    if kind == "assigned":
        return queryset.filter(id__in=IssueAssignee.objects.filter(assignee_id=person).values("issue_id"))
    return queryset.filter(id__in=IssueSubscriber.objects.filter(subscriber_id=person).values("issue_id"))


def export_queryset(user, slug, project_id, spec):
    """The rows of the list: same base, filters and access rule as the page's own endpoint."""
    source = spec["source"]
    queryset = _base_issues(slug, project_id, source)
    try:
        if spec["filters"]:
            queryset = ComplexFilterBackend().filter_queryset(
                None, queryset, _FilterContext, filter_data=spec["filters"]
            )
        # The cycle and module pages show only their own items.
        if source == "cycle":
            queryset = queryset.filter(issue_cycle__cycle_id=spec["source_id"], issue_cycle__deleted_at__isnull=True)
        elif source == "module":
            queryset = queryset.filter(issue_module__module_id=spec["source_id"], issue_module__deleted_at__isnull=True)
        queryset = _narrowed_to(user, queryset, spec)
        # The calendar shows the items due on the days of its grid.
        if spec.get("layout") == "calendar":
            queryset = queryset.filter(target_date__gte=spec["date_from"], target_date__lte=spec["date_to"])
            if not spec["show_weekends"]:
                # 1 is Sunday and 7 is Saturday.
                queryset = queryset.exclude(target_date__week_day__in=(1, 7))
        if not spec["sub_issue"]:
            queryset = queryset.filter(parent__isnull=True)
        # Across projects, only the person's own projects. Within one, the guest rule of its list.
        visible = member_visible_issues_q(user) if source in WORKSPACE_SOURCES else guest_rows_q(user, project_id)
        return queryset.filter(visible).distinct()
    except (DjangoValidationError, DRFValidationError, ValueError, TypeError):
        raise ExportRefused(FILTERS_NOT_VALID)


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
            "project_id",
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
    in_cycle = set()
    if "cycle" in wanted or sort_field == "issue_cycle__cycle__name":
        for issue_id, name, archived_at, deleted_at in CycleIssue.objects.filter(issue_id__in=ids).values_list(
            "issue_id", "cycle__name", "cycle__archived_at", "cycle__deleted_at"
        ):
            # The page knows an item is in an archived cycle, but it does not get that cycle's name.
            in_cycle.add(issue_id)
            if archived_at is None and deleted_at is None:
                cycles[issue_id] = name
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
        record["has_modules"] = bool(record["modules"])
        record["cycle"] = cycles.get(issue_id)
        record["has_cycle"] = issue_id in in_cycle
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
    "issue_module__module__name": (lambda r: _names(r["modules"]), lambda r: not r["has_modules"]),
    # As on screen, an item whose cycle has no name to show sorts as blank text, not as an item with no cycle.
    "issue_cycle__cycle__name": (
        lambda r: (r["cycle"] or "").lower() if r["has_cycle"] else None,
        lambda r: not r["has_cycle"],
    ),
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


def user_zone(user) -> zoneinfo.ZoneInfo:
    """The person's time zone, or UTC if the stored one is not known."""
    try:
        return zoneinfo.ZoneInfo(user.user_timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return zoneinfo.ZoneInfo("UTC")


def export_file_name(identifier, provider) -> str:
    """The name of the file inside the zip. A project identifier may hold "/" or a line break."""
    # "M" keeps the vowel signs of scripts such as Bengali with their letters.
    safe = "".join(
        c for c in identifier if c in "_-" or unicodedata.category(c)[0] in "LM" or unicodedata.category(c) == "Nd"
    )
    return f"{safe}-work-items.{provider}" if safe else f"work-items.{provider}"


def _hours_and_minutes(value) -> str:
    """A time estimate as the screen writes it (``convertMinutesToHoursMinutesString``)."""
    try:
        total = float(value)
        hours, minutes = int(total // 60), int(math.fmod(total, 60) // 1)
    except (TypeError, ValueError, OverflowError):
        return ""
    return " ".join(part for part in (hours and f"{hours}h", minutes and f"{minutes}m") if part)


def build_export_table(user, project, queryset, spec):
    """Return ``(headers, rows)`` for the file, in the screen's column and row order.

    ``project`` is ``None`` for a workspace-wide list: the key, estimate, cycle and modules of each row then
    follow that row's own project.
    """
    columns = [column for column in spec["columns"] if column != "key"]
    show_key = "key" in spec["columns"]
    records = _load_records(user, queryset, spec["order_by"], columns)
    if project is None:
        # One query for all the projects in the list.
        projects = {
            own.id: own
            for own in Project.objects.filter(id__in={r["project_id"] for r in records}).select_related("estimate")
        }
    else:
        projects = {project.id: project}
    for record in records:
        own = projects[record["project_id"]]
        record["identifier"] = own.identifier
        # The profile page hides a cycle or module where the project has that feature off; the All work items
        # table shows it. A name that is hidden does not decide the order either.
        if spec["source"] in PROFILE_SOURCES:
            if not own.cycle_view:
                record["cycle"] = None
            if not own.module_view:
                record["modules"] = []
        # Only points of the project's current estimate are shown on screen.
        current = own.estimate_id is not None and record["estimate_point__estimate_id"] == own.estimate_id
        record["estimate_value"] = record["estimate_point__value"] if current else None
        record["time_estimate"] = current and "estimate" in columns and own.estimate.type == "time"
        key = record["estimate_point__key"]
        # A point of an earlier estimate is not "empty" on screen: it sorts as blank text.
        record["estimate_key"] = str(key) if current and key is not None else ""
    sort_like_screen(records, spec["order_by"])
    # The calendar reads day by day; within a day the order above stays.
    if spec.get("layout") == "calendar":
        records.sort(key=lambda r: r["target_date"])

    timezone = user_zone(user)

    cells = {
        "state": lambda r: r["state__name"] or "",
        "priority": lambda r: PRIORITY_LABELS.get(r["priority"], "None"),
        "assignee": lambda r: ", ".join(sorted((name for name, _ in r["assignees"]), key=str.lower)),
        "labels": lambda r: ", ".join(sorted(r["labels"], key=str.lower)),
        "modules": lambda r: ", ".join(sorted(r["modules"], key=str.lower)),
        "cycle": lambda r: r["cycle"] or "",
        "start_date": lambda r: _date(r["start_date"]),
        "due_date": lambda r: _date(r["target_date"]),
        "estimate": lambda r: (
            _hours_and_minutes(r["estimate_value"]) if r["time_estimate"] else r["estimate_value"] or ""
        ),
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
        row = [f"{record['identifier']}-{record['sequence_id']}"] if show_key else []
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
