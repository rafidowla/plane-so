/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
import { describe, expect, it } from "vitest";
import { leaveNotificationKind, leaveNotificationPath, leaveNotificationText } from "./notification-utils";

const leave = { start_date: "2026-03-02", end_date: "2026-03-02", portion: "full" as const, minutes: null };

describe("leave notifications", () => {
  it("knows leave senders only", () => {
    expect(leaveNotificationKind("in_app:time_tracking:leave_approved")).toBe("leave_approved");
    expect(leaveNotificationKind("in_app:time_tracking:request_approved")).toBeUndefined();
    expect(leaveNotificationKind("in_app:issue_activities:assigned")).toBeUndefined();
    expect(leaveNotificationKind(undefined)).toBeUndefined();
  });

  it("opens Approvals for a new request and My leave for a decision", () => {
    expect(leaveNotificationPath("acme", "leave_submitted")).toBe("/acme/time/approvals/?view=leave");
    expect(leaveNotificationPath("acme", "leave_approved")).toBe("/acme/time/leave/");
    expect(leaveNotificationPath("acme", "leave_rejected")).toBe("/acme/time/leave/");
  });

  it("names the person who asked and shows the reviewer's note on a decision", () => {
    expect(leaveNotificationText("leave_submitted", { ...leave, person_name: "Sam" }, "Ann").title).toBe(
      "Sam asked for leave."
    );
    expect(leaveNotificationText("leave_rejected", { ...leave, review_note: "Busy week" }, "Ann")).toEqual({
      title: "Ann rejected your leave request.",
      note: "Note: Busy week",
    });
    expect(leaveNotificationText("leave_approved", undefined, undefined).title).toBe(
      "A workspace admin approved your leave request."
    );
  });
});
