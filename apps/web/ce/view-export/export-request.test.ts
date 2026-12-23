/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117
import { describe, expect, it } from "vitest";
import { EUserPermissions } from "@plane/constants";
import { EIssueLayoutTypes } from "@plane/types";
import type { IIssueDisplayProperties } from "@plane/types";
import {
  buildExportRequest,
  canExportLayout,
  getExportColumns,
  getExportProjectRoles,
  getScreenLayout,
  getWorkspaceViewExport,
  isWorkspaceExportSource,
} from "./export-request";

const ALL_ON: IIssueDisplayProperties = {
  assignee: true,
  start_date: true,
  due_date: true,
  labels: true,
  key: true,
  priority: true,
  state: true,
  sub_issue_count: true,
  link: true,
  attachment_count: true,
  estimate: true,
  created_on: true,
  updated_on: true,
  modules: true,
  cycle: true,
};

const FEATURES = { cycleView: true, moduleView: true, estimateEnabled: true };

const TABLE_ORDER = [
  "key",
  "state",
  "priority",
  "assignee",
  "labels",
  "modules",
  "cycle",
  "start_date",
  "due_date",
  "estimate",
  "created_on",
  "updated_on",
  "link",
  "attachment_count",
  "sub_issue_count",
];

const EVERY_LAYOUT = Object.values(EIssueLayoutTypes);

describe("canExportLayout", () => {
  it("allows every layout of the project, cycle, module and view pages", () => {
    for (const source of ["project", "cycle", "module", "view"] as const) {
      for (const layout of EVERY_LAYOUT) expect(canExportLayout(source, layout)).toBe(true);
    }
  });

  it("allows the list and the board of a profile tab only", () => {
    expect(EVERY_LAYOUT.filter((layout) => canExportLayout("profile_assigned", layout))).toEqual([
      EIssueLayoutTypes.LIST,
      EIssueLayoutTypes.KANBAN,
    ]);
  });

  it("does not allow an unknown layout", () => {
    expect(canExportLayout("project", undefined)).toBe(false);
  });
});

describe("getScreenLayout", () => {
  it("is a table for workspace views and a list for the archive, whatever is saved", () => {
    expect(getScreenLayout("workspace_all", EIssueLayoutTypes.LIST)).toBe(EIssueLayoutTypes.SPREADSHEET);
    expect(getScreenLayout("workspace_view", undefined)).toBe(EIssueLayoutTypes.SPREADSHEET);
    expect(getScreenLayout("archived", EIssueLayoutTypes.GANTT)).toBe(EIssueLayoutTypes.LIST);
  });

  it("is the saved layout everywhere else", () => {
    expect(getScreenLayout("cycle", EIssueLayoutTypes.CALENDAR)).toBe(EIssueLayoutTypes.CALENDAR);
    expect(getScreenLayout("profile_created", EIssueLayoutTypes.KANBAN)).toBe(EIssueLayoutTypes.KANBAN);
  });
});

describe("getWorkspaceViewExport", () => {
  it("names each built-in view", () => {
    expect(["all-issues", "assigned", "created", "subscribed"].map((id) => getWorkspaceViewExport(id))).toEqual([
      { source: "workspace_all" },
      { source: "workspace_assigned" },
      { source: "workspace_created" },
      { source: "workspace_subscribed" },
    ]);
  });

  it("treats any other id as a saved view", () => {
    expect(getWorkspaceViewExport("view-1")).toEqual({ source: "workspace_view", sourceId: "view-1" });
  });

  it("marks the lists that cross projects", () => {
    expect(isWorkspaceExportSource("workspace_view")).toBe(true);
    expect(isWorkspaceExportSource("profile_subscribed")).toBe(true);
    expect(isWorkspaceExportSource("view")).toBe(false);
    expect(isWorkspaceExportSource("archived")).toBe(false);
  });
});

describe("getExportColumns", () => {
  it("keeps the order of the table on screen", () => {
    expect(getExportColumns(EIssueLayoutTypes.SPREADSHEET, ALL_ON, FEATURES)).toEqual(TABLE_ORDER);
  });

  it("leaves out hidden columns", () => {
    const columns = getExportColumns(
      EIssueLayoutTypes.SPREADSHEET,
      { ...ALL_ON, priority: false, labels: false, key: false },
      FEATURES
    );
    expect(columns).toEqual(TABLE_ORDER.filter((c) => !["key", "priority", "labels"].includes(c)));
  });

  it("leaves out columns the project has switched off", () => {
    const columns = getExportColumns(EIssueLayoutTypes.SPREADSHEET, ALL_ON, {
      cycleView: false,
      moduleView: false,
      estimateEnabled: false,
    });
    expect(columns).toEqual(TABLE_ORDER.filter((c) => !["modules", "cycle", "estimate"].includes(c)));
  });

  it("leaves out the two dates that the list layout never shows", () => {
    expect(getExportColumns(EIssueLayoutTypes.LIST, ALL_ON, FEATURES)).toEqual(
      TABLE_ORDER.filter((c) => !["created_on", "updated_on"].includes(c))
    );
  });

  it("asks for no columns when the display settings are not loaded", () => {
    expect(getExportColumns(EIssueLayoutTypes.LIST, undefined, FEATURES)).toEqual([]);
  });
});

describe("buildExportRequest", () => {
  const base = {
    ...FEATURES,
    provider: "csv" as const,
    layout: EIssueLayoutTypes.SPREADSHEET,
    displayProperties: { state: true },
  };

  it("sends the filters, sort and sub-work item setting of the list", () => {
    const request = buildExportRequest({
      ...base,
      source: "cycle",
      sourceId: "cycle-1",
      appliedFilters: {
        filters: '{"priority__in":"high"}',
        order_by: "-target_date",
        sub_issue: false,
        group_by: "state_id",
        layout: "spreadsheet",
      },
    });
    expect(request).toEqual({
      source: "cycle",
      source_id: "cycle-1",
      provider: "csv",
      columns: ["state"],
      filters: '{"priority__in":"high"}',
      order_by: "-target_date",
      sub_issue: false,
    });
  });

  it("sends no source id for the project list", () => {
    const request = buildExportRequest({ ...base, source: "project", sourceId: "ignored", appliedFilters: {} });
    expect(request).toEqual({
      source: "project",
      provider: "csv",
      columns: ["state"],
      filters: "{}",
      sub_issue: true,
    });
  });

  it("sends a source id only where the server needs one", () => {
    const sourceIdOf = (source: Parameters<typeof buildExportRequest>[0]["source"]) =>
      buildExportRequest({ ...base, source, sourceId: "id-1", appliedFilters: {} }).source_id;
    for (const source of ["cycle", "module", "view", "workspace_view", "profile_assigned"] as const) {
      expect(sourceIdOf(source)).toBe("id-1");
    }
    for (const source of ["project", "archived", "workspace_all", "workspace_subscribed"] as const) {
      expect(sourceIdOf(source)).toBeUndefined();
    }
  });

  it("sends the days on screen for the calendar, with the saved sort", () => {
    const request = buildExportRequest({
      ...base,
      source: "project",
      layout: EIssueLayoutTypes.CALENDAR,
      appliedFilters: {},
      savedOrderBy: "-priority",
      calendar: { startDate: "2027-02-28", endDate: "2027-04-03", showWeekends: false },
    });
    expect(request).toMatchObject({
      layout: "calendar",
      date_from: "2027-02-28",
      date_to: "2027-04-03",
      show_weekends: false,
      order_by: "-priority",
    });
  });

  it("prefers the sort the list itself sends", () => {
    const request = buildExportRequest({
      ...base,
      source: "project",
      appliedFilters: { order_by: "target_date" },
      savedOrderBy: "-priority",
    });
    expect(request.order_by).toBe("target_date");
  });

  it("names the timeline and sends no dates", () => {
    const request = buildExportRequest({
      ...base,
      source: "module",
      sourceId: "module-1",
      layout: EIssueLayoutTypes.GANTT,
      appliedFilters: {},
    });
    expect(request.layout).toBe("gantt_chart");
    expect(request).not.toHaveProperty("date_from");
  });

  it("sends no layout for the list and the board", () => {
    for (const layout of [EIssueLayoutTypes.LIST, EIssueLayoutTypes.KANBAN]) {
      const request = buildExportRequest({ ...base, source: "project", layout, appliedFilters: {} });
      expect(request).not.toHaveProperty("layout");
    }
  });

  it("reads the sub-work item setting when it arrives as text", () => {
    const request = buildExportRequest({ ...base, source: "project", appliedFilters: { sub_issue: "false" } });
    expect(request.sub_issue).toBe(false);
  });
});

describe("getExportProjectRoles", () => {
  it("does not offer a cycle, module or archive export to a project guest", () => {
    for (const source of ["cycle", "module", "archived"] as const) {
      expect(getExportProjectRoles(source)).toEqual([EUserPermissions.ADMIN, EUserPermissions.MEMBER]);
    }
  });

  it("offers the project and view export to every project role", () => {
    for (const source of ["project", "view"] as const) {
      expect(getExportProjectRoles(source)).toEqual([
        EUserPermissions.ADMIN,
        EUserPermissions.MEMBER,
        EUserPermissions.GUEST,
      ]);
    }
  });
});
