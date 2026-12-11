/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-139
// Pure logic for "Create more" in the create work item modal: after a save the modal stays open
// and the next item starts from the properties the user already chose.
import type { TIssue } from "@plane/types";

/** Fields that describe the item just created and must NOT carry over to the next one. */
const CREATE_MORE_RESET_FIELDS = ["id", "name", "description_html", "description", "sequence_id"] as const;

/**
 * Form values for the next item: everything the user picked (state, priority, assignees, labels,
 * cycle, modules, dates, parent, estimate, type, ...) is kept; title and description are cleared.
 * `initialData` (modal props) fills any field the form has no value for; `defaults` is the form's
 * blank state (DEFAULT_WORK_ITEM_FORM_VALUES, passed in so this file stays free of package imports).
 */
export const getCreateMoreResetValues = (
  submitted: Partial<TIssue>,
  initialData: Partial<TIssue> | undefined,
  defaults: Partial<TIssue>
): Partial<TIssue> => {
  const kept: Record<string, unknown> = {};
  Object.entries(submitted).forEach(([key, value]) => {
    if ((CREATE_MORE_RESET_FIELDS as readonly string[]).includes(key)) return;
    // an unset value must not wipe a default/initial one
    if (value === undefined) return;
    kept[key] = value;
  });
  return {
    ...defaults,
    ...initialData,
    ...(kept as Partial<TIssue>),
    name: defaults.name ?? "",
    // the editor is cleared too, so a prefilled (copied) description must not be re-saved silently
    description_html: "<p></p>",
  };
};
