/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: e2e — Back on the Notifications page when the address has no trailing slash. The redirect that
// adds the slash must replace the history entry, or Back lands on the slashless one and bounces forward.
import { expect, test, type Page } from "@playwright/test";
import { E2E_WS } from "./helpers";

test.use({ storageState: "e2e/.auth/admin.json" });

const PREVIOUS = `/${E2E_WS}/projects/`;
const INBOX = `/${E2E_WS}/notifications/`;
const FALLBACK = `/${E2E_WS}/`;

const location = (page: Page) => {
  const url = new URL(page.url());
  return url.pathname + url.search;
};
const expectLocation = (page: Page, expected: string) =>
  expect.poll(() => location(page), { timeout: 30_000 }).toBe(expected);
const backButton = (page: Page) => page.getByRole("button", { name: "Go back" });

async function openPage(page: Page, path: string) {
  await page.goto(path);
  // the sidebar only renders once the app shell is up and the slash redirect has run
  await expect(page.getByRole("complementary").first()).toBeVisible({ timeout: 30_000 });
}

async function openInbox(page: Page, path: string) {
  await page.goto(path);
  await expect(backButton(page)).toBeVisible({ timeout: 30_000 });
}

// An in-app (client-side) navigation, as a link or router push inside the running app does it.
const navigateInApp = (page: Page, to: string) =>
  page.evaluate((target) => {
    const router = (window as unknown as { __reactRouterDataRouter: { navigate: (to: string) => Promise<void> } })
      .__reactRouterDataRouter;
    return router.navigate(target);
  }, to);

for (const [label, address] of [
  ["without", `/${E2E_WS}/notifications`],
  ["with", INBOX],
]) {
  test.describe(`inbox address ${label} a trailing slash`, () => {
    // A page load from another page leaves no earlier entry in the app's own history, so the in-app
    // button uses the fallback; it must not stay on the inbox.
    test("page load from another page: the Back button leaves the inbox", async ({ page }) => {
      await openPage(page, PREVIOUS);
      await openInbox(page, address);
      await expectLocation(page, INBOX);
      await backButton(page).click();
      await expectLocation(page, FALLBACK);
    });

    test("page load from another page: browser Back returns to that page", async ({ page }) => {
      await openPage(page, PREVIOUS);
      await openInbox(page, address);
      await expectLocation(page, INBOX);
      await page.goBack();
      await expectLocation(page, PREVIOUS);
    });

    test("in-app navigation from another page: the Back button returns to it", async ({ page }) => {
      await openPage(page, PREVIOUS);
      await navigateInApp(page, address);
      await expectLocation(page, INBOX);
      await backButton(page).click();
      await expectLocation(page, PREVIOUS);
    });

    test("opened directly: the Back button uses the fallback", async ({ page }) => {
      await openInbox(page, address);
      await expectLocation(page, INBOX);
      await backButton(page).click();
      await expectLocation(page, FALLBACK);
    });
  });
}

// The browser keeps a bare "?" in the address, the router drops it: still the same history entry.
test("an address ending in a bare ?: browser Back returns to the earlier page", async ({ page }) => {
  await openPage(page, PREVIOUS);
  await openInbox(page, `/${E2E_WS}/notifications?`);
  await expectLocation(page, INBOX);
  await page.goBack();
  await expectLocation(page, PREVIOUS);
});

test("the slash redirect keeps the query string", async ({ page }) => {
  await openInbox(page, `/${E2E_WS}/notifications?a=1&b=two%20words`);
  await expectLocation(page, `${INBOX}?a=1&b=two%20words`);
});

test("another page opened without a slash: browser Back returns to the earlier page", async ({ page }) => {
  await openInbox(page, INBOX);
  await openPage(page, `/${E2E_WS}/projects`);
  await expectLocation(page, PREVIOUS);
  await page.goBack();
  await expectLocation(page, INBOX);
});

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a slashless address is kept in next_path", async ({ page }) => {
    await page.goto(`/${E2E_WS}/notifications`);
    await expect.poll(() => new URL(page.url()).searchParams.get("next_path"), { timeout: 30_000 }).toBe(INBOX);
  });
});
