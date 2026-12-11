/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-138 — wording for the work item Activity rows written for missing-time requests
// (`field === "time_entry_request"`; `new_value` is the action, `old_identifier` the requester).
export const TIME_REQUEST_ACTIVITY_FIELD = "time_entry_request";

export type TTimeRequestActivityAction = "submitted" | "approved" | "rejected";

const isAction = (value: string | undefined): value is TTimeRequestActivityAction =>
  value === "submitted" || value === "approved" || value === "rejected";

/**
 * Text after the actor's name. Approvals and rejections name whose request it was, unless the actor is that
 * person (or the name is unknown, e.g. a member who left). Returns null for an action it doesn't know.
 */
export const timeRequestActivityText = (
  action: string | undefined,
  requesterName: string | undefined,
  actorIsRequester: boolean
): string | null => {
  if (!isAction(action)) return null;
  if (action === "submitted") return "requested missing time";
  const verb = action === "approved" ? "approved" : "rejected";
  if (!requesterName || actorIsRequester) return `${verb} a missing-time request`;
  return `${verb} ${requesterName}'s missing-time request`;
};
