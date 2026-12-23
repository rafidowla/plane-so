/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — a refresh that fails after a save must not look like a failed save.
import { describe, expect, it, vi } from "vitest";

vi.mock("swr", () => ({ mutate: () => Promise.reject(new Error("offline")) }));
vi.mock("../timer/timer-actions", () => ({ timesheetKeyPrefix: (slug: string) => `TIMESHEET_${slug}` }));

import { refreshLeaveData } from "./leave-keys";

describe("refreshLeaveData", () => {
  it("does not reject when the refresh fails", async () => {
    await expect(refreshLeaveData("acme")).resolves.toBeUndefined();
  });
});
