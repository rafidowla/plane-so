/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117
import { describe, expect, it, vi } from "vitest";
import { waitForExport } from "./wait-for-export";

const options = { sleep: () => Promise.resolve(), attempts: 4 };

describe("waitForExport", () => {
  it("waits until this export is completed", async () => {
    const fetchExports = vi
      .fn()
      .mockResolvedValueOnce([{ id: "other", status: "completed", url: "other-url" }])
      .mockResolvedValueOnce([{ id: "mine", status: "processing" }])
      .mockResolvedValue([{ id: "mine", status: "completed", url: "my-url" }]);

    await expect(waitForExport(fetchExports, "mine", options)).resolves.toEqual({
      id: "mine",
      status: "completed",
      url: "my-url",
    });
    expect(fetchExports).toHaveBeenCalledTimes(3);
  });

  it("returns a failed export so the person is told", async () => {
    const fetchExports = vi.fn().mockResolvedValue([{ id: "mine", status: "failed" }]);
    await expect(waitForExport(fetchExports, "mine", options)).resolves.toMatchObject({ status: "failed" });
  });

  it("keeps trying after a failed check", async () => {
    const fetchExports = vi
      .fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue([{ id: "mine", status: "completed", url: "my-url" }]);
    await expect(waitForExport(fetchExports, "mine", options)).resolves.toMatchObject({ url: "my-url" });
  });

  it("gives up in the end", async () => {
    const fetchExports = vi.fn().mockResolvedValue([{ id: "mine", status: "queued" }]);
    await expect(waitForExport(fetchExports, "mine", options)).resolves.toBeUndefined();
    expect(fetchExports).toHaveBeenCalledTimes(4);
  });
});
