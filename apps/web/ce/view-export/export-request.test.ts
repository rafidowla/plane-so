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
import { buildExportRequest, canExportLayout, getExportColumns, getExportProjectRoles } from "./export-request";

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

describe("canExportLayout", () => {
  it("allows the list and the table", () => {
    expect(canExportLayout(EIssueLayoutTypes.LIST)).toBe(true);
    expect(canExportLayout(EIssueLayoutTypes.SPREADSHEET)).toBe(true);
  });

  it("does not allow board, calendar, timeline or an unknown layout", () => {
    for (const layout of [EIssueLayoutTypes.KANBAN, EIssueLayoutTypes.CALENDAR, EIssueLayoutTypes.GANTT, undefined]) {
      expect(canExportLayout(layout)).toBe(false);
    }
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

  it("reads the sub-work item setting when it arrives as text", () => {
    const request = buildExportRequest({ ...base, source: "project", appliedFilters: { sub_issue: "false" } });
    expect(request.sub_issue).toBe(false);
  });
});

describe("getExportProjectRoles", () => {
  it("does not offer a cycle or module export to a project guest", () => {
    for (const source of ["cycle", "module"] as const) {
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
