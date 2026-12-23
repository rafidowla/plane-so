/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — SWR keys for leave requests, and one call that refreshes every view leave can change.
import { mutate as globalMutate } from "swr";
import { timesheetKeyPrefix } from "../timer/timer-actions";

export const MY_LEAVE_KEY = (slug: string) => `TIME_LEAVE_MINE_${slug}`;
export const LEAVE_REVIEW_KEY = (slug: string) => `TIME_LEAVE_REVIEW_${slug}`;
export const LEAVE_PENDING_COUNT_KEY = (slug: string) => `TIME_LEAVE_PENDING_${slug}`;

/** Does this SWR key hold data that leave changes: the leave lists, timesheets or reports of `slug`? */
const isLeaveDataKey = (key: unknown, slug: string): boolean => {
  if (Array.isArray(key)) return (key[0] === "time-leave" || key[0] === "time-report-v2") && key[1] === slug;
  if (typeof key !== "string") return false;
  return [MY_LEAVE_KEY, LEAVE_REVIEW_KEY, LEAVE_PENDING_COUNT_KEY, timesheetKeyPrefix].some((prefix) =>
    key.startsWith(prefix(slug))
  );
};

export const refreshLeaveData = async (slug: string): Promise<void> => {
  await globalMutate((key) => isLeaveDataKey(key, slug));
};
