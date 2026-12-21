/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-143 — the editor's silent block-ID migration save (first open of an API-written description)
// is sent as `{ description_html, skip_activity: "true" }`. It changes nothing a reader can see, so it must
// not touch `updated_at`. The API applies the same rule (plane/utils/description_migration.py): only
// `description_html` may ride with the flag.
const MIGRATION_ALLOWED_KEYS = new Set(["description_html"]);

export const isMigrationUpdatePayload = (data: object | undefined): boolean => {
  if (!data) return false;
  const payload = data as Record<string, unknown>;
  const flag = payload.skip_activity;
  if (flag !== true && flag !== "true") return false;
  const keys = Object.keys(payload).filter((key) => key !== "skip_activity");
  return keys.includes("description_html") && keys.every((key) => MIGRATION_ALLOWED_KEYS.has(key));
};
