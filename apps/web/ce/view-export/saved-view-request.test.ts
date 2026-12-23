/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: PSR-117. A saved workspace view with its own filters, and unsaved changes on top, through the real filter store.
import { describe, expect, it, vi } from "vitest";

const getViewDetails = vi.hoisted(() => vi.fn());
vi.mock("@/services/workspace.service", () => ({
  WorkspaceService: class {
    getViewDetails = getViewDetails;
  },
}));

import { EIssueLayoutTypes } from "@plane/types";
import type { TWorkItemFilterExpression } from "@plane/types";
import { WorkspaceIssuesFilter } from "@/store/issue/workspace/filter.store";
import { buildExportRequest, getWorkspaceViewExport } from "./export-request";

const SAVED = { and: [{ priority__in: "urgent,high" }] } as TWorkItemFilterExpression;
const WITH_UNSAVED = {
  and: [{ priority__in: "urgent,high" }, { target_date__range: "2027-03-01,2027-03-31" }],
} as TWorkItemFilterExpression;

describe("export of a saved workspace view", () => {
  it("sends the saved filters, then the saved and unsaved ones together", async () => {
    getViewDetails.mockResolvedValue({
      rich_filters: SAVED,
      display_filters: { order_by: "-priority" },
      display_properties: { state: true },
    });
    const store = new WorkspaceIssuesFilter({
      globalViewId: "view-1",
      workspaceIssues: { fetchIssuesWithExistingPagination: vi.fn() },
    } as never);
    const request = () =>
      buildExportRequest({
        ...getWorkspaceViewExport("view-1"),
        provider: "csv",
        layout: EIssueLayoutTypes.SPREADSHEET,
        displayProperties: store.issueFilters?.displayProperties,
        appliedFilters: store.appliedFilters,
        cycleView: true,
        moduleView: true,
        estimateEnabled: true,
      });

    await store.fetchFilters("acme", "view-1");
    expect(request()).toMatchObject({
      source: "workspace_view",
      source_id: "view-1",
      filters: JSON.stringify(SAVED),
      order_by: "-priority",
    });

    // What the filter row does when a condition is added without saving the view.
    await store.updateFilterExpression("acme", "view-1", WITH_UNSAVED);
    expect(request().filters).toBe(JSON.stringify(WITH_UNSAVED));
  });
});
