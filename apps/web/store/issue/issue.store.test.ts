/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: PSR-143 regression. A local-only sync must not bump updated_at.
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/store-context", () => ({
  rootStore: { projectRoot: { project: { getProjectIdentifierById: () => "P" } } },
}));
vi.mock("@/services/issue", () => ({ IssueService: vi.fn() }));
vi.mock("@plane/utils", () => ({ getCurrentDateTimeInISO: () => new Date().toISOString() }));

import type { TIssue } from "@plane/types";
import { IssueStore } from "./issue.store";

const OLD = "2020-01-01T00:00:00.000Z";
const make = () => {
  const store = new IssueStore();
  store.addIssue([{ id: "i1", updated_at: OLD, sub_issues_count: 0 } as TIssue]);
  return store;
};

describe("IssueStore.updateIssue", () => {
  it("bumps updated_at on a normal edit", () => {
    const store = make();
    store.updateIssue("i1", { name: "x" });
    expect(store.issuesMap.i1.updated_at).not.toBe(OLD);
  });
  it("keeps updated_at when touchUpdatedAt is false", () => {
    const store = make();
    store.updateIssue("i1", { sub_issues_count: 3 }, { touchUpdatedAt: false });
    expect(store.issuesMap.i1.sub_issues_count).toBe(3);
    expect(store.issuesMap.i1.updated_at).toBe(OLD);
  });
});
