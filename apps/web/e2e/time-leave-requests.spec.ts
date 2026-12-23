/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: e2e — Push 3 leave requests: request -> notification -> approval -> timesheet and report; reject with a
// note; withdraw; the hours limit; who sees what; holiday CSV import.
// Sessions: admin (qa-visual, workspace admin), member (qa-member), guest (qa-guest).
/* oxlint-disable no-await-in-loop -- browser steps and cleanup run one after another */
import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { E2E_WS } from "./helpers";

const SHOT_DIR = process.env.E2E_SHOT_DIR;
const api = (path: string) => `/api/workspaces/${E2E_WS}/${path}`;
const NOTE = "E2E leave request";
const csvFile = (text: string) => ({ name: "holidays.csv", mimeType: "text/csv", buffer: Buffer.from(text) });

type TDay = { date: string; is_weekend: boolean; tracked: boolean; expected_minutes: number; off: unknown };
type TLeaveRow = { id: string; note: string | null; status: string; start_date: string };

async function newSession(browser: Browser, who: "admin" | "member" | "guest") {
  const context = await browser.newContext({ storageState: `e2e/.auth/${who}.json` });
  const page = await context.newPage();
  const errors: string[] = [];
  // React #418 (hydration) shows on every deep link of the production build, also on pages this lane never touched.
  page.on("pageerror", (e) => {
    if (!e.message.includes("#418")) errors.push(e.message);
  });
  return { context, page, errors, request: context.request };
}

/** Desktop and 375 px, light and dark. Does nothing unless E2E_SHOT_DIR is set. */
async function shot(page: Page, name: string) {
  if (!SHOT_DIR) return;
  const size = page.viewportSize() ?? { width: 1280, height: 720 };
  const theme = await page.evaluate(() => document.documentElement.getAttribute("data-theme"));
  for (const [width, label] of [
    [size.width, "desktop"],
    [375, "375"],
  ] as const) {
    await page.setViewportSize({ width, height: label === "375" ? 812 : size.height });
    for (const mode of ["light", "dark"]) {
      await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode);
      await page.waitForTimeout(350); // colour transitions
      await page.screenshot({ path: `${SHOT_DIR}/${name}-${label}-${mode}.png` });
    }
  }
  await page.setViewportSize(size);
  await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t ?? "light"), theme);
}

/** A weekday some weeks ahead (random, so leftovers from an earlier run never overlap). */
function futureWeekday(): string {
  const day = new Date(Date.now() + (30 + Math.floor(Math.random() * 250)) * 86_400_000);
  while (day.getUTCDay() === 0 || day.getUTCDay() === 6) day.setUTCDate(day.getUTCDate() + 1);
  return day.toISOString().slice(0, 10);
}

async function requestLeave(request: APIRequestContext, date: string, note: string) {
  const res = await request.post(api("time/leave-requests/"), {
    data: { start_date: date, end_date: date, portion: "full", leave_type: "vacation", note },
  });
  expect(res.ok(), `request failed: ${res.status()} ${await res.text()}`).toBeTruthy();
  return (await res.json()) as { id: string };
}

/** Removes what these tests made: pending rows are withdrawn by their owner, approved ones deleted. */
async function cleanUp(member: APIRequestContext, admin: APIRequestContext) {
  const res = await member.get(api("time/leave-requests/?scope=mine&status=pending,approved&limit=200"));
  if (!res.ok()) return;
  const rows = ((await res.json()) as { results: TLeaveRow[] }).results.filter((r) => r.note?.startsWith(NOTE));
  for (const row of rows) {
    if (row.status === "pending") await member.post(api(`time/leave-requests/${row.id}/withdraw/`));
    else await admin.delete(api(`time/leave/${row.id}/`));
  }
}

async function openMyLeave(page: Page) {
  await page.goto(`/${E2E_WS}/time/leave/`);
  await expect(page.getByTestId("my-leave")).toBeVisible({ timeout: 30_000 });
}

const myRow = (page: Page, id: string) => page.locator(`[data-testid="my-leave-row"][data-leave-id="${id}"]`);
const reviewRow = (page: Page, id: string) => page.locator(`[data-testid="leave-review-row"][data-leave-id="${id}"]`);
const noticeRow = (page: Page, id: string) =>
  page.locator(`[data-testid="leave-notification"][data-leave-id="${id}"]`).first();

test.beforeEach(async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  await cleanUp(member.request, admin.request);
  await Promise.all([admin.context.close(), member.context.close()]);
});

test("member requests 2 hours, admin approves from the notification, timesheet and report show it", async ({
  browser,
}) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  const note = `${NOTE} hours ${Date.now()}`;
  const week = (await (await member.request.get(api("time/timesheet/"))).json()) as { days: TDay[] };
  const day = week.days.find((d) => !d.is_weekend && d.tracked && d.expected_minutes >= 180 && !d.off);
  test.skip(!day, "needs a free tracked working day in the current week");
  const date = day?.date ?? "";

  try {
    await openMyLeave(member.page);
    await expect(member.page.getByTestId("my-leave")).toContainText("A workspace admin must approve your leave");
    await member.page.getByTestId("my-leave-request").click();
    const dialog = member.page.getByTestId("leave-request-dialog");
    await dialog.getByTestId("leave-request-type").selectOption("sick");
    await dialog.getByTestId("leave-request-portion").selectOption("hours");
    await dialog.getByTestId("leave-request-start").fill(date);
    await expect(dialog.getByTestId("leave-request-end")).toHaveCount(0);
    await dialog.getByTestId("leave-request-hours").selectOption("120");
    await dialog.getByTestId("leave-request-note").fill(note);
    await shot(member.page, "request-dialog");
    const created = member.page.waitForResponse(
      (r) => r.url().includes("/time/leave-requests/") && r.request().method() === "POST"
    );
    await member.page.getByTestId("leave-request-submit").click();
    const leaveId = ((await (await created).json()) as { id: string }).id;
    await expect(myRow(member.page, leaveId)).toHaveAttribute("data-status", "pending");
    await expect(myRow(member.page, leaveId)).toContainText("2h");
    await expect(myRow(member.page, leaveId)).toContainText("Sick");

    // ---- admin: the notification opens Approvals (Leave) and asks for no work item ----
    const workItemCalls: string[] = [];
    admin.page.on("request", (r) => {
      if (/\/issues\/(undefined|null)|\/projects\/(undefined|null)/.test(r.url())) workItemCalls.push(r.url());
    });
    await admin.page.goto(`/${E2E_WS}/notifications/`);
    const notice = noticeRow(admin.page, leaveId);
    await expect(notice).toBeVisible({ timeout: 30_000 });
    await expect(notice).toContainText("asked for leave");
    await shot(admin.page, "notification-admin");
    await notice.click();
    await expect(admin.page.getByTestId("leave-approvals")).toBeVisible({ timeout: 30_000 });
    expect(new URL(admin.page.url()).search).toBe("?view=leave");

    // Back returns to a working inbox, with the list still there.
    await admin.page.goBack();
    await expect(noticeRow(admin.page, leaveId)).toBeVisible({ timeout: 30_000 });
    await admin.page.goForward();

    const row = reviewRow(admin.page, leaveId);
    await expect(row).toContainText("Sick");
    await expect(row).toContainText(note);
    await expect(admin.page.getByTestId("approvals-section-leave")).toContainText(/Leave \(\d+\)/);
    await expect(admin.page.getByRole("tab", { name: /Approvals \(\d+\)/ })).toBeVisible();
    await shot(admin.page, "approvals-leave");
    await row.getByTestId("leave-approve").click();
    await shot(admin.page, "approve-dialog");
    await admin.page.getByTestId("leave-review-submit").click();
    await expect(row).toHaveCount(0);
    await admin.page.getByTestId("leave-view-reviewed").click();
    await expect(reviewRow(admin.page, leaveId)).toHaveAttribute("data-status", "approved");
    expect(workItemCalls).toEqual([]);

    // ---- member: decision notification opens My leave ----
    await member.page.goto(`/${E2E_WS}/notifications/`);
    const decision = noticeRow(member.page, leaveId);
    await expect(decision).toContainText("approved your leave request", { timeout: 30_000 });
    await decision.click();
    await expect(myRow(member.page, leaveId)).toHaveAttribute("data-status", "approved", { timeout: 30_000 });
    await shot(member.page, "my-leave");

    // ---- timesheet ----
    await member.page.goto(`/${E2E_WS}/time/timesheet/`);
    const marker = member.page.locator(`[data-testid="timesheet-day-off"][data-date="${date}"]`);
    await expect(marker).toHaveText("Leave, 2h", { timeout: 30_000 });
    await expect(marker).toHaveAttribute("data-portion", "hours");
    await shot(member.page, "timesheet-hours");

    // ---- report ----
    await admin.page.goto(`/${E2E_WS}/time/reports/`);
    const cell = admin.page
      .getByTestId("report-member-row")
      .filter({ hasText: "qa-member" })
      .getByTestId("report-member-days-off");
    await expect(cell).toContainText("2h", { timeout: 30_000 });
    await cell.scrollIntoViewIfNeeded();
    await shot(admin.page, "report-days-off");

    expect([...admin.errors, ...member.errors]).toEqual([]);
  } finally {
    await cleanUp(member.request, admin.request);
    await Promise.all([admin.context.close(), member.context.close()]);
  }
});

test("admin rejects with a note and the member reads it", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  try {
    const { id } = await requestLeave(member.request, futureWeekday(), `${NOTE} reject ${Date.now()}`);
    await admin.page.goto(`/${E2E_WS}/time/approvals/?view=leave`);
    const row = reviewRow(admin.page, id);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await row.getByTestId("leave-reject").click();
    await admin.page.getByTestId("leave-review-note").fill("We need you that week.");
    await admin.page.getByTestId("leave-review-submit").click();
    await expect(row).toHaveCount(0);

    // the time requests view is still one click away
    await admin.page.getByTestId("approvals-section-time").click();
    await expect(admin.page.getByTestId("approvals")).toBeVisible();

    await member.page.goto(`/${E2E_WS}/notifications/`);
    const decision = noticeRow(member.page, id);
    await expect(decision).toContainText("rejected your leave request", { timeout: 30_000 });
    await expect(decision).toContainText("We need you that week.");
    await shot(member.page, "notification-member");
    await decision.click();
    await expect(myRow(member.page, id)).toHaveAttribute("data-status", "rejected", { timeout: 30_000 });
    await expect(myRow(member.page, id).getByTestId("my-leave-review-note")).toContainText("We need you that week.");
    await expect(myRow(member.page, id).getByTestId("my-leave-withdraw")).toHaveCount(0);
    expect([...admin.errors, ...member.errors]).toEqual([]);
  } finally {
    await Promise.all([admin.context.close(), member.context.close()]);
  }
});

test("withdraw asks first; hours over the work day are refused with a clear message", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  try {
    const { id } = await requestLeave(member.request, futureWeekday(), `${NOTE} withdraw ${Date.now()}`);
    await openMyLeave(member.page);
    const row = myRow(member.page, id);
    await row.getByTestId("my-leave-withdraw").click();
    await expect(row.getByTestId("my-leave-withdraw-confirm")).toBeFocused();
    await row.getByTestId("my-leave-withdraw-cancel").click();
    await expect(row).toHaveAttribute("data-status", "pending");
    await row.getByTestId("my-leave-withdraw").click();
    await row.getByTestId("my-leave-withdraw-confirm").click();
    await expect(row).toHaveAttribute("data-status", "withdrawn");
    await expect(row.getByTestId("my-leave-withdraw")).toHaveCount(0);

    // more hours than the day has
    await member.page.getByTestId("my-leave-request").click();
    const dialog = member.page.getByTestId("leave-request-dialog");
    await dialog.getByTestId("leave-request-portion").selectOption("hours");
    await dialog.getByTestId("leave-request-start").fill(futureWeekday());
    await dialog.getByTestId("leave-request-hours").selectOption("720");
    // at phone height the dialog body scrolls: the message must still come into view
    await member.page.setViewportSize({ width: 375, height: 667 });
    await member.page.getByTestId("leave-request-submit").click();
    const error = member.page.getByTestId("leave-request-error");
    await expect(error).toHaveAttribute("data-code", "exceeds_day");
    await expect(error).not.toContainText("exceeds_day");
    await expect(error).toBeInViewport({ ratio: 1 });
    // the member can change the hours and send again
    await expect(member.page.getByTestId("leave-request-submit")).toBeEnabled();
    if (SHOT_DIR) await member.page.screenshot({ path: `${SHOT_DIR}/request-hours-limit-phone-short.png` });
    expect(member.errors).toEqual([]);
  } finally {
    await cleanUp(member.request, admin.request);
    await Promise.all([admin.context.close(), member.context.close()]);
  }
});

test("members get no leave review; guests get no leave at all", async ({ browser }) => {
  const member = await newSession(browser, "member");
  const guest = await newSession(browser, "guest");
  try {
    await openMyLeave(member.page);
    await member.page.goto(`/${E2E_WS}/time/approvals/?view=leave`);
    await expect(member.page.getByRole("complementary").first()).toBeVisible({ timeout: 30_000 });
    await expect(member.page.getByTestId("leave-approvals")).toHaveCount(0);
    await expect(member.page.getByTestId("approvals-section-leave")).toHaveCount(0);
    const review = await member.request.get(api("time/leave-requests/?scope=review"));
    expect(review.status()).toBe(403);

    const refused = await guest.request.get(api("time/leave-requests/?scope=mine"));
    expect(refused.status()).toBe(403);
    await guest.page.goto(`/${E2E_WS}/time/leave/`);
    await expect(guest.page.getByRole("complementary").first()).toBeVisible({ timeout: 30_000 });
    await expect(guest.page.getByTestId("my-leave")).toHaveCount(0);
    await expect(guest.page.getByRole("tab", { name: "My leave" })).toHaveCount(0);
  } finally {
    await Promise.all([member.context.close(), guest.context.close()]);
  }
});

test("holiday import: errors block the confirm, a good file is previewed, then added", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const listName = `E2E import ${Date.now()}`;
  const created = await admin.request.post(api("time/holiday-calendars/"), { data: { name: listName } });
  expect(created.ok(), `list failed: ${created.status()} ${await created.text()}`).toBeTruthy();
  const calendar = (await created.json()) as { id: string };
  const year = new Date().getFullYear() + 1;

  try {
    await admin.request.post(api(`time/holiday-calendars/${calendar.id}/holidays/`), {
      data: { date: `${year}-01-01`, name: "Already there", portion: "full" },
    });
    await admin.page.goto(`/${E2E_WS}/time/settings/`);
    await admin.page.getByTestId("holiday-calendar-select").filter({ hasText: listName }).click();
    await admin.page.getByTestId("holiday-import-open").click();
    const panel = admin.page.getByTestId("holiday-import");
    await expect(panel.getByTestId("holiday-import-example")).toContainText("date,name,portion");

    await panel.getByTestId("holiday-import-file").setInputFiles(csvFile("when,what\n"));
    await expect(panel.getByTestId("holiday-import-error")).toHaveAttribute("data-code", "invalid_header");

    await panel
      .getByTestId("holiday-import-file")
      .setInputFiles(csvFile(`date,name\n${year}-03-01,Good\nnot-a-date,Bad\n`));
    await expect(panel.getByTestId("holiday-import-error-row")).toContainText("Row 3");
    await expect(panel.getByTestId("holiday-import-confirm")).toBeDisabled();
    await panel.getByTestId("holiday-import-confirm").scrollIntoViewIfNeeded();
    await shot(admin.page, "import-errors");

    await panel
      .getByTestId("holiday-import-file")
      .setInputFiles(
        csvFile(`date,name,portion\n${year}-01-01,New year,full\n${year}-03-01,Spring,\n${year}-12-24,Eve,half\n`)
      );
    await expect(panel.getByTestId("holiday-import-add-row")).toHaveCount(2);
    await expect(panel.getByTestId("holiday-import-skipped")).toContainText("Row 2");
    await expect(panel.getByTestId("holiday-import-error-row")).toHaveCount(0);
    await panel.getByTestId("holiday-import-preview").scrollIntoViewIfNeeded();
    await shot(admin.page, "import-preview");
    await panel.getByTestId("holiday-import-confirm").click();
    await expect(admin.page.getByTestId("holiday-import")).toHaveCount(0);
    await expect(admin.page.locator(`[data-testid="holiday-row"][data-date="${year}-12-24"]`)).toContainText("Eve");
    expect(admin.errors).toEqual([]);
  } finally {
    await admin.request.delete(api(`time/holiday-calendars/${calendar.id}/`));
    await admin.context.close();
  }
});
