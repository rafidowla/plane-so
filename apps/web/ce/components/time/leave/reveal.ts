/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/** Ref for an error message: at phone height a dialog body scrolls, so bring the new message into view. */
export const revealElement = (element: HTMLElement | null) => element?.scrollIntoView({ block: "nearest" });
