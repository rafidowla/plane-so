/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// @vitest-environment jsdom
// FORK: PSR-132. A hidden tab must keep polling the running timer so it still learns
// that the "Still working?" check is due (the server stops the timer if it goes unanswered).
import { act, cleanup, renderHook } from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getRunningTimer = vi.fn();
vi.mock("@/plane-web/services/time-tracking.service", () => ({
  timeTrackingService: { getRunningTimer: (...a: unknown[]) => getRunningTimer(...a) },
}));

import { TIMER_POLL_MS } from "@/plane-web/components/time/timer/idle-check";
import { useRunningTimer } from "./use-running-timer";

const setVisibility = (state: "visible" | "hidden") => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  Object.defineProperty(document, "hidden", { configurable: true, get: () => state === "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
};

const wrapper = ({ children }: { children: React.ReactNode }) => (
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{children}</SWRConfig>
);

describe("useRunningTimer polling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    getRunningTimer.mockReset();
    getRunningTimer.mockResolvedValue({ id: "t1", idle_check_enabled: false });
  });
  afterEach(() => {
    cleanup();
    setVisibility("visible");
    vi.useRealTimers();
  });

  it("keeps polling while the tab is hidden", async () => {
    renderHook(() => useRunningTimer("ws"), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    setVisibility("hidden");
    getRunningTimer.mockClear();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(TIMER_POLL_MS * 3 + 100);
    });
    expect(getRunningTimer.mock.calls.length).toBeGreaterThanOrEqual(3);
  });

  it("stops polling in a hidden tab when no timer is running", async () => {
    getRunningTimer.mockResolvedValue({});
    renderHook(() => useRunningTimer("ws"), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    setVisibility("hidden");
    getRunningTimer.mockClear();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(TIMER_POLL_MS * 5 + 100);
    });
    // at most the one poll that was already scheduled when the tab was hidden
    expect(getRunningTimer.mock.calls.length).toBeLessThanOrEqual(1);
  });

  it("keeps polling in a visible tab when no timer is running", async () => {
    getRunningTimer.mockResolvedValue({});
    renderHook(() => useRunningTimer("ws"), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    getRunningTimer.mockClear();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(TIMER_POLL_MS * 3 + 100);
    });
    expect(getRunningTimer.mock.calls.length).toBeGreaterThanOrEqual(3);
  });
});
