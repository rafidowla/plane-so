/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
import { describe, expect, it } from "vitest";
import { timeRequestActivityText } from "./request-activity";

describe("timeRequestActivityText", () => {
  it("words a submission", () => {
    expect(timeRequestActivityText("submitted", "Mem", true)).toBe("requested missing time");
  });

  it("names the requester on approve and reject", () => {
    expect(timeRequestActivityText("approved", "Mem", false)).toBe("approved Mem's missing-time request");
    expect(timeRequestActivityText("rejected", "Mem", false)).toBe("rejected Mem's missing-time request");
  });

  it("drops the name when unknown or when the actor is the requester", () => {
    expect(timeRequestActivityText("approved", undefined, false)).toBe("approved a missing-time request");
    expect(timeRequestActivityText("rejected", "Mem", true)).toBe("rejected a missing-time request");
  });

  it("returns null for an unknown action", () => {
    expect(timeRequestActivityText("withdrawn", "Mem", false)).toBeNull();
    expect(timeRequestActivityText(undefined, "Mem", false)).toBeNull();
  });
});
