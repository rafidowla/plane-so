/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-139
import { describe, expect, it } from "vitest";
import type { TIssue } from "@plane/types";
import { getCreateMoreResetValues } from "./create-more-values";

const defaults: Partial<TIssue> = {
  name: "",
  description_html: "",
  state_id: "",
  priority: "none",
  assignee_ids: [],
};

const submitted: Partial<TIssue> = {
  project_id: "p1",
  type_id: "t1",
  name: "Fix login",
  description_html: "<p>details</p>",
  state_id: "s-progress",
  priority: "high",
  assignee_ids: ["u1", "u2"],
  label_ids: ["l1"],
  cycle_id: "c1",
  module_ids: ["m1"],
  start_date: "2026-12-01",
  target_date: "2026-12-20",
  parent_id: "parent-1",
  estimate_point: "3",
};

describe("getCreateMoreResetValues", () => {
  it("keeps chosen properties", () => {
    const result = getCreateMoreResetValues(submitted, undefined, defaults);
    expect(result).toMatchObject({
      project_id: "p1",
      type_id: "t1",
      state_id: "s-progress",
      priority: "high",
      assignee_ids: ["u1", "u2"],
      label_ids: ["l1"],
      cycle_id: "c1",
      module_ids: ["m1"],
      start_date: "2026-12-01",
      target_date: "2026-12-20",
      parent_id: "parent-1",
      estimate_point: "3",
    });
  });

  it("clears title and description", () => {
    const result = getCreateMoreResetValues(submitted, undefined, defaults);
    expect(result.name).toBe("");
    expect(result.description_html).toBe("<p></p>");
  });

  it("uses the initial description from the modal props when present", () => {
    expect(getCreateMoreResetValues(submitted, { description_html: "<p>tpl</p>" }, defaults).description_html).toBe(
      "<p>tpl</p>"
    );
  });

  it("never carries over ids of the created item", () => {
    const result = getCreateMoreResetValues({ ...submitted, id: "new-id", sequence_id: 7 }, undefined, defaults);
    expect(result).not.toHaveProperty("id");
    expect(result).not.toHaveProperty("sequence_id");
  });

  it("falls back to initial data/defaults for unset values", () => {
    const result = getCreateMoreResetValues(
      { project_id: "p1", state_id: undefined },
      { state_id: "s-default" },
      defaults
    );
    expect(result.state_id).toBe("s-default");
    expect(result.priority).toBe("none");
    expect(result.assignee_ids).toEqual([]);
  });
});
