/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: e2e — PSR-109: a video attachment opens in the in-app viewer (no new tab). When the
// browser can't play it, the viewer shows a plain message and a Download button.
import { expect, test } from "@playwright/test";
import { createIssue, deleteIssue, getE2EProject, openWorkItem } from "./helpers";

test.use({ storageState: "e2e/.auth/admin.json" });

test("unplayable video opens in the viewer with a download fallback", async ({ page, request, context }) => {
  const project = await getE2EProject(request);
  const issue = await createIssue(request, project.id, "E2E: video attachment");
  try {
    await openWorkItem(page, project.id, issue.id);
    // not a real video: the browser reports a media error, same as an unsupported codec
    // the work item's own attachment picker (the first file input; the second is the comment box)
    await page
      .locator("span.inline-flex > input[type='file']")
      .first()
      .setInputFiles({
        name: "clip.wmv",
        mimeType: "video/x-ms-wmv",
        buffer: Buffer.from("not really a video"),
      });
    const row = page.getByRole("button", { name: /clip\.wmv/ });
    await expect(row).toBeVisible({ timeout: 30_000 });

    let newTab = false;
    context.on("page", () => (newTab = true));
    await row.click();

    await expect(page.getByText("This video format can't be played in the browser.")).toBeVisible({ timeout: 20_000 });
    await expect(page.getByTestId("video-unsupported").getByRole("button", { name: "Download" })).toBeVisible();
    expect(newTab).toBe(false);
  } finally {
    await deleteIssue(request, project.id, issue.id);
  }
});
