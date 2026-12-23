/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: PSR-117. The export mirrors the list's own sort. The API tests compare the file with the same expected
// orders, so a change to either sort fails one of the two.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/store-context", () => ({ rootStore: {}, store: {} }));
vi.mock("@/services/issue", () => ({ IssueService: vi.fn(), IssueArchiveService: vi.fn() }));
vi.mock("@/services/cycle.service", () => ({ CycleService: vi.fn() }));
vi.mock("@/services/module.service", () => ({ ModuleService: vi.fn() }));
vi.mock("@/plane-web/store/issue/rich-filter-match", () => ({ hasLeftRichFilter: () => false }));

import type { TIssueOrderByOptions } from "@plane/types";
import { BaseIssuesStore } from "@/store/issue/helpers/base-issues.store";

type TSortRecord = {
  name: string;
  created_minute: number;
  updated_minute: number;
  sort_order: number;
  state: string;
  priority: string;
  start_date: string | null;
  target_date: string | null;
  labels: string[];
  modules: string[];
  cycle: string | null;
  assignees: string[];
  estimate: { key?: number; old?: boolean } | null;
  link_count: number | null;
  attachment_count: number | null;
  sub_issues_count: number | null;
};

const cases: { records: TSortRecord[]; expected: Record<string, string[]> } = JSON.parse(
  readFileSync(new URL("../../../api/plane/tests/view_export_sort_cases.json", import.meta.url), "utf8")
);

const at = (minute: number) => new Date(Date.UTC(2026, 2, 1, 12, minute)).toISOString();

// Every name is its own id, so one map serves states, labels, modules and cycles.
const byName = new Proxy({} as Record<string, { name: string; first_name: string }>, {
  get: (_, name: string) => ({ name, first_name: name }),
});

const issues = cases.records.map((record) => ({
  ...record,
  id: record.name,
  project_id: "project",
  created_at: at(record.created_minute),
  updated_at: at(record.updated_minute),
  state_id: record.state,
  label_ids: record.labels,
  module_ids: record.modules,
  cycle_id: record.cycle,
  assignee_ids: record.assignees,
  estimate_point: record.estimate ? `point-${record.name}` : null,
}));

// The current estimate knows nothing about points of an earlier one.
const currentPoints = new Map(
  cases.records
    .filter((record) => record.estimate?.key !== undefined)
    .map((record) => [`point-${record.name}`, { key: record.estimate?.key }])
);

const rootIssueStore = {
  issues: { getIssuesByIds: () => issues },
  stateMap: byName,
  labelMap: byName,
  memberMap: byName,
  moduleMap: byName,
  cycleMap: byName,
  rootStore: {
    projectEstimate: {
      currentActiveEstimateIdByProjectId: () => "estimate",
      estimateById: () => ({ estimatePointById: (id: string) => currentPoints.get(id) }),
    },
  },
};

class Sorter extends BaseIssuesStore {
  fetchParentStats = () => {};
  updateParentStats = () => {};
}

describe("export row order", () => {
  const sorter = new (Sorter as unknown as new (...args: unknown[]) => BaseIssuesStore)(rootIssueStore, {});

  it.each(Object.entries(cases.expected))("is the list's own order for %s", (orderBy, expected) => {
    const ids = issues.map((issue) => issue.id);
    expect(sorter.issuesSortWithOrderBy(ids, orderBy as TIssueOrderByOptions)).toEqual(expected);
  });
});

// An archived cycle is not in the page's cycle list, so the page has no name for it. The API test
// ``TestArchivedCycleName.test_sorts_as_the_screen_does`` expects the same two orders.
describe("sort by cycle when the page has no name for one", () => {
  const items = [
    { id: "none", cycle_id: null, created_at: at(3) },
    { id: "retired", cycle_id: "archived", created_at: at(2) },
    { id: "named", cycle_id: "alpha", created_at: at(1) },
  ];
  const sorter = new (Sorter as unknown as new (...args: unknown[]) => BaseIssuesStore)(
    {
      ...rootIssueStore,
      issues: { getIssuesByIds: () => items },
      cycleMap: { alpha: { name: "Alpha" } },
    },
    {}
  );

  it.each([
    ["issue_cycle__cycle__name", ["retired", "named", "none"]],
    ["-issue_cycle__cycle__name", ["named", "retired", "none"]],
  ])("is blank text for %s, and no cycle stays last", (orderBy, expected) => {
    const ids = items.map((item) => item.id);
    expect(sorter.issuesSortWithOrderBy(ids, orderBy as TIssueOrderByOptions)).toEqual(expected);
  });
});
