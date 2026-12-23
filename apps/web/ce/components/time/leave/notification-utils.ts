/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — wording and target of leave notifications (pure, so it is unit tested).
import type { TLeavePortion } from "../settings/types";

export type TLeaveNotificationData = {
  id?: string;
  start_date: string;
  end_date: string;
  portion: TLeavePortion;
  minutes: number | null;
  person_name?: string | null;
  review_note?: string | null;
};

const PREFIX = "in_app:time_tracking:";

/** "leave_submitted" | "leave_approved" | "leave_rejected" from the sender, else undefined. */
export function leaveNotificationKind(sender: string | null | undefined): string | undefined {
  const kind = sender?.startsWith(PREFIX) ? sender.slice(PREFIX.length) : undefined;
  return kind?.startsWith("leave_") ? kind : undefined;
}

export function leaveNotificationPath(workspaceSlug: string, kind: string): string {
  return kind === "leave_submitted" ? `/${workspaceSlug}/time/approvals/?view=leave` : `/${workspaceSlug}/time/leave/`;
}

export function leaveNotificationText(
  kind: string,
  leave: TLeaveNotificationData | undefined,
  actorName: string | undefined
): { title: string; note?: string } {
  if (kind === "leave_submitted") return { title: `${leave?.person_name || actorName || "Someone"} asked for leave.` };
  const verb = kind === "leave_rejected" ? "rejected" : "approved";
  const note = leave?.review_note ? `Note: ${leave.review_note}` : undefined;
  return { title: `${actorName || "A workspace admin"} ${verb} your leave request.`, note };
}
