/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: PSR-143 regression. The silent block-ID migration save must not bump updated_at.
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/store-context", () => ({ rootStore: {}, store: {} }));
vi.mock("@/services/issue", () => ({ IssueService: vi.fn(), IssueArchiveService: vi.fn() }));
vi.mock("@/services/cycle.service", () => ({ CycleService: vi.fn() }));
vi.mock("@/services/module.service", () => ({ ModuleService: vi.fn() }));
vi.mock("@/plane-web/store/issue/rich-filter-match", () => ({ hasLeftRichFilter: () => false }));

import { BaseIssuesStore } from "./base-issues.store";
import { isMigrationUpdatePayload } from "./migration-update";

describe("isMigrationUpdatePayload", () => {
  it("is true for a description-only save with the skip_activity flag", () => {
    expect(isMigrationUpdatePayload({ description_html: "<p>x</p>", skip_activity: "true" })).toBe(true);
  });
  it("is false without the flag", () => {
    expect(isMigrationUpdatePayload({ description_html: "<p>x</p>" })).toBe(false);
  });
  it("is false when description_json or description_binary ride along", () => {
    expect(
      isMigrationUpdatePayload({ description_html: "<p>x</p>", description_json: {}, skip_activity: "true" })
    ).toBe(false);
    expect(
      isMigrationUpdatePayload({ description_html: "<p>x</p>", description_binary: "AA==", skip_activity: "true" })
    ).toBe(false);
  });
  it("is false when anything other than the description is sent", () => {
    expect(isMigrationUpdatePayload({ description_html: "<p>x</p>", name: "y", skip_activity: "true" })).toBe(false);
    expect(isMigrationUpdatePayload({ name: "y", skip_activity: "true" })).toBe(false);
  });
});

describe("BaseIssuesStore.issueUpdate", () => {
  const run = async (data: object) => {
    const updateIssue = vi.fn();
    const fake = {
      rootIssueStore: {
        issues: { getIssueById: () => ({ id: "i1" }), updateIssue },
        stateMap: {},
      },
      issueFilterStore: undefined,
      updateIssueList: vi.fn(),
    };
    await BaseIssuesStore.prototype.issueUpdate.call(fake as never, "ws", "p1", "i1", data, false);
    return updateIssue;
  };

  it("does not touch updated_at for the migration save", async () => {
    const updateIssue = await run({ description_html: "<p>x</p>", skip_activity: "true" });
    expect(updateIssue).toHaveBeenCalledWith("i1", expect.anything(), { touchUpdatedAt: false });
  });
  it("touches updated_at for a normal edit", async () => {
    const updateIssue = await run({ name: "renamed" });
    expect(updateIssue).toHaveBeenCalledWith("i1", { name: "renamed" }, { touchUpdatedAt: true });
  });
  it("touches updated_at for a description edit without the flag", async () => {
    const updateIssue = await run({ description_html: "<p>x</p>" });
    expect(updateIssue).toHaveBeenCalledWith("i1", expect.anything(), { touchUpdatedAt: true });
  });
});
