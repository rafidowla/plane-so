/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: PSR-143 regression. Opening a work item refetches sub-issues; that must not bump the parent's updated_at.
import { describe, expect, it, vi } from "vitest";

const subIssues = vi.fn();
vi.mock("@/lib/store-context", () => ({
  rootStore: { projectRoot: { project: { getProjectIdentifierById: () => "P" } } },
}));
vi.mock("@/services/issue", () => ({
  IssueService: vi.fn(function () {
    return { subIssues };
  }),
}));
vi.mock("@plane/utils", () => ({ getCurrentDateTimeInISO: () => new Date().toISOString() }));
vi.mock("./sub_issues_filter.store", () => ({ WorkItemSubIssueFiltersStore: vi.fn() }));

import type { TIssue } from "@plane/types";
import { IssueStore } from "../issue.store";
import { IssueSubIssuesStore } from "./sub_issues.store";

const OLD = "2020-01-01T00:00:00.000Z";

describe("IssueSubIssuesStore.fetchSubIssues", () => {
  it("syncs sub_issues_count without changing the parent's updated_at", async () => {
    const issues = new IssueStore();
    issues.addIssue([{ id: "parent", updated_at: OLD, sub_issues_count: 0 } as TIssue]);
    subIssues.mockResolvedValue({
      state_distribution: {},
      sub_issues: [
        { id: "c1", project_id: "p1" },
        { id: "c2", project_id: "p1" },
      ],
    });
    const store = new IssueSubIssuesStore({ rootIssueStore: { issues } } as never, "issues" as never);

    await store.fetchSubIssues("ws", "p1", "parent");

    expect(issues.issuesMap.parent.sub_issues_count).toBe(2);
    expect(issues.issuesMap.parent.updated_at).toBe(OLD);
    expect(store.subIssues.parent).toEqual(["c1", "c2"]);
  });
});
