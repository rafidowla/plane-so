/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: e2e — Push 3 leave requests: request -> notification -> approval -> timesheet and report; reject with a
// note; withdraw; the hours limit; who sees what; holiday CSV import; First day and Last day typed by hand.
// Sessions: admin (qa-visual, workspace admin), member (qa-member), guest (qa-guest).
/* oxlint-disable no-await-in-loop -- browser steps and cleanup run one after another */
import { writeFileSync } from "node:fs";
import { expect, test, type APIRequestContext, type Browser, type Locator, type Page } from "@playwright/test";
import { E2E_WS, localToday } from "./helpers";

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

const addDays = (iso: string, days: number) =>
  new Date(Date.parse(`${iso}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);

/** Holds a request back until the test lets it go. */
function gate() {
  let resolve!: () => void;
  const held = new Promise<void>((done) => {
    resolve = done;
  });
  return { held, release: () => resolve() };
}

type TPart = "year" | "month" | "day";

/** The order of the three parts in a date box. It follows the computer's region, so it is measured. Call with no dialog open. */
async function dateOrder(page: Page): Promise<TPart[]> {
  await page.evaluate(() => {
    const probe = document.createElement("input");
    probe.type = "date";
    probe.id = "date-probe";
    document.body.append(probe);
  });
  const probe = page.locator("#date-probe");
  const order: TPart[] = [];
  await probe.fill("2001-02-03");
  await probe.blur();
  await probe.focus();
  for (let index = 0; index < 3; index++) {
    const before = (await probe.inputValue()).split("-");
    await page.keyboard.press("ArrowUp");
    const after = (await probe.inputValue()).split("-");
    order.push((["year", "month", "day"] as const)[after.findIndex((part, i) => part !== before[i])]);
    await page.keyboard.press("ArrowRight");
  }
  await probe.evaluate((node) => node.remove());
  expect(new Set(order)).toEqual(new Set(["day", "month", "year"]));
  return order;
}

/** Key by key into the named parts of a focused date box, in the order given. */
async function typeParts(page: Page, input: Locator, order: TPart[], iso: string, parts: TPart[]) {
  const [year, month, day] = iso.split("-");
  const text = { year, month, day };
  await input.focus();
  for (const part of parts) {
    for (let i = 0; i < 2; i++) await page.keyboard.press("ArrowLeft"); // back to the first part
    for (let i = 0; i < order.indexOf(part); i++) await page.keyboard.press("ArrowRight");
    await page.keyboard.type(text[part]);
  }
}

/** As a person does it: left to right. */
const typeDate = (page: Page, input: Locator, order: TPart[], iso: string) => typeParts(page, input, order, iso, order);

async function dateFormChecks(page: Page, form: Locator, testId: string, order: TPart[]) {
  const start = form.getByTestId(`${testId}-start`);
  const end = form.getByTestId(`${testId}-end`);
  const today = localToday();
  const nextYear = `${Number(today.slice(0, 4)) + 1}-01-04`;
  await expect(start).toHaveValue(today);

  // a day in the past: one day, not a range up to today
  await typeDate(page, start, order, addDays(today, -7));
  await expect(start).toHaveValue(addDays(today, -7));
  await expect(end).toHaveValue(addDays(today, -7));

  // a half day stays a half day, earlier and later
  await form.getByTestId(`${testId}-portion`).selectOption("half");
  for (const date of [addDays(today, -14), addDays(today, 21)]) {
    await typeDate(page, start, order, date);
    await expect(end).toHaveValue(date);
    await expect(form.getByTestId(`${testId}-portion`)).toHaveValue("half");
  }
  await form.getByTestId(`${testId}-portion`).selectOption("full");

  // the year typed first leaves no Last day behind
  await typeDate(page, start, order, today);
  await typeParts(page, start, order, nextYear, ["year", "month", "day"]);
  await expect(start).toHaveValue(nextYear);
  await expect(end).toHaveValue(nextYear);

  // a Last day the person picked stays, until First day passes it
  await typeDate(page, end, order, addDays(nextYear, 10));
  await typeDate(page, start, order, addDays(nextYear, 2));
  await expect(end).toHaveValue(addDays(nextYear, 10));
  await typeDate(page, start, order, addDays(nextYear, 15));
  await expect(end).toHaveValue(addDays(nextYear, 15));
}

test("Request leave: Last day follows First day when typed by hand", async ({ browser }) => {
  const member = await newSession(browser, "member");
  try {
    await openMyLeave(member.page);
    const order = await dateOrder(member.page);
    await member.page.getByTestId("my-leave-request").click();
    const dialog = member.page.getByTestId("leave-request-dialog");
    await dateFormChecks(member.page, dialog, "leave-request", order);
    expect(member.errors).toEqual([]);
  } finally {
    await member.context.close();
  }
});

test("Add leave: Last day follows First day; an old server message goes when the form changes", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  try {
    await admin.page.goto(`/${E2E_WS}/time/settings/`);
    const section = admin.page.getByTestId("settings-leave");
    await expect(section).toBeVisible({ timeout: 30_000 });
    await dateFormChecks(admin.page, section, "leave-new", await dateOrder(admin.page));

    // nothing is saved: the browser answers for the server
    await admin.page.route("**/time/leave/", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({ status: 400, json: { error: "The server refused this leave." } })
        : route.continue()
    );
    await section.getByTestId("leave-new-person").selectOption({ index: 1 });
    await section.getByTestId("leave-new-submit").click();
    const error = section.getByTestId("leave-new-error");
    await expect(error).toContainText("The server refused this leave.");
    await section.getByTestId("leave-new-note").fill("x");
    await expect(error).toHaveCount(0);

    await section.getByTestId("leave-new-submit").click();
    await expect(error).toContainText("The server refused this leave.");
    await section.getByTestId("leave-new-start").fill("");
    await section.getByTestId("leave-new-submit").click();
    await expect(error).toContainText("Pick the First day.");
    await shot(admin.page, "admin-add-new-error");
    expect(admin.errors).toEqual([]);
  } finally {
    await admin.context.close();
  }
});

test("Request leave: an old Last day does not come back, and typing keeps a half day", async ({ browser }) => {
  const member = await newSession(browser, "member");
  try {
    await openMyLeave(member.page);
    const order = await dateOrder(member.page);
    await member.page.getByTestId("my-leave-request").click();
    const dialog = member.page.getByTestId("leave-request-dialog");
    const start = dialog.getByTestId("leave-request-start");
    const end = dialog.getByTestId("leave-request-end");
    const length = dialog.getByTestId("leave-request-portion");
    const year = Number(localToday().slice(0, 4)) + 1;
    const d = (monthDay: string) => `${year}-${monthDay}`;
    const type = (input: Locator, monthDay: string) => typeDate(member.page, input, order, d(monthDay));
    const retype = (input: Locator, monthDay: string, part: TPart) =>
      typeParts(member.page, input, order, d(monthDay), [part]);
    const onScreen = async (first: string, last: string, portion: "full" | "half") => {
      await expect(start).toHaveValue(d(first));
      await expect(end).toHaveValue(d(last));
      await expect(length).toHaveValue(portion);
    };

    // a range survives being passed and typed back within one visit to First day
    await type(start, "03-10");
    await type(end, "03-12");
    await retype(start, "05-10", "month");
    await retype(start, "03-10", "month");
    await onScreen("03-10", "03-12", "full");

    // sequence 1: the range is gone once First day passed it, so a half day stays one
    await type(start, "04-20");
    await onScreen("04-20", "04-20", "full");
    await length.selectOption("half");
    await type(start, "03-08");
    await onScreen("03-08", "03-08", "half");

    // sequence 2: retyping only the year passes through 0002
    await length.selectOption("full");
    await type(start, "03-10");
    await type(end, "03-12");
    await type(start, "04-20");
    await length.selectOption("half");
    await retype(start, "04-20", "year");
    await onScreen("04-20", "04-20", "half");

    // sequence 3: after leaving First day, an old range stays gone
    await length.selectOption("full");
    await type(start, "03-10");
    await type(end, "03-12");
    await type(start, "04-01");
    await dialog.getByTestId("leave-request-note").focus();
    await type(start, "02-20");
    await onScreen("02-20", "02-20", "full");

    // sequence 4: retyping Last day of a half day ("20" passes through "2", before First day)
    await type(start, "04-20");
    await length.selectOption("half");
    await type(end, "04-20");
    await retype(end, "04-20", "year");
    await onScreen("04-20", "04-20", "half");

    // a Last day before First day keeps the Length, and nothing is sent
    let sent = 0;
    let body: unknown;
    await member.page.route("**/time/leave-requests/", (route) => {
      if (route.request().method() !== "POST") return route.continue();
      sent += 1;
      body = route.request().postDataJSON();
      return route.fulfill({ status: 400, json: { error: "Not saved by this test." } });
    });
    await type(end, "04-18");
    await onScreen("04-20", "04-18", "half");
    await dialog.getByTestId("leave-request-submit").click();
    await expect(dialog.getByTestId("leave-request-error")).toHaveText("Last day can't be before First day.");
    expect(sent).toBe(0);

    // what is on screen is what is sent
    await type(end, "04-20");
    await dialog.getByTestId("leave-request-submit").click();
    await expect(dialog.getByTestId("leave-request-error")).toHaveText("Not saved by this test.");
    expect(body).toMatchObject({ start_date: d("04-20"), end_date: d("04-20"), portion: "half" });

    // only a real later Last day makes a half day a full day
    await type(end, "04-22");
    await onScreen("04-20", "04-22", "full");
    expect(member.errors).toEqual([]);
  } finally {
    await member.context.close();
  }
});

test("Edit leave: retyping the year of First day leaves a range as it was", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  const note = `${NOTE} edit ${Date.now()}`;
  try {
    const me = (await (await member.request.get("/api/users/me/")).json()) as { id: string };
    const first = futureWeekday();
    const last = addDays(first, 4);
    const res = await admin.request.post(api("time/leave/"), {
      data: { user_id: me.id, start_date: first, end_date: last, portion: "full", leave_type: "vacation", note },
    });
    expect(res.ok(), `leave failed: ${res.status()} ${await res.text()}`).toBeTruthy();

    await admin.page.goto(`/${E2E_WS}/time/settings/`);
    const section = admin.page.getByTestId("settings-leave");
    const row = section.getByTestId("leave-row").filter({ hasText: note });
    await expect(row).toBeVisible({ timeout: 30_000 });
    const order = await dateOrder(admin.page);
    await row.getByTestId("leave-edit-open").click();
    const start = section.getByTestId("leave-edit-start");
    await typeParts(admin.page, start, order, first, ["year"]);
    await expect(start).toHaveValue(first);
    await expect(section.getByTestId("leave-edit-end")).toHaveValue(last);
    await expect(section.getByTestId("leave-edit-portion")).toHaveValue("full");
    expect(admin.errors).toEqual([]);
  } finally {
    await cleanUp(member.request, admin.request);
    await Promise.all([admin.context.close(), member.context.close()]);
  }
});

test("a lost answer says to check the list, and the list shows the saved request", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  const note = `${NOTE} lost ${Date.now()}`;
  try {
    await openMyLeave(member.page);
    const { held, release } = gate();
    let savedStatus = 0;
    // the server saves the request, then the answer never arrives
    await member.page.route("**/time/leave-requests/", async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      savedStatus = (await route.fetch()).status();
      await held;
      return route.abort();
    });
    const order = await dateOrder(member.page);
    await member.page.getByTestId("my-leave-request").click();
    const dialog = member.page.getByTestId("leave-request-dialog");
    await typeDate(member.page, dialog.getByTestId("leave-request-start"), order, futureWeekday());
    await dialog.getByTestId("leave-request-note").fill(note);
    await dialog.getByTestId("leave-request-submit").click();

    // no closing while it is being sent
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
    await member.page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();

    // a refusal here (429 after many runs in an hour) would otherwise look like a missing row
    await expect.poll(() => savedStatus).toBe(201);
    release();
    await expect(dialog.getByTestId("leave-request-error")).toHaveText(
      "We could not confirm that this was saved. Check your leave list before you send it again."
    );
    await expect(member.page.getByTestId("my-leave-row").filter({ hasText: note })).toHaveCount(1);
    await shot(member.page, "request-lost-answer");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(member.errors).toEqual([]);
  } finally {
    await cleanUp(member.request, admin.request);
    await Promise.all([admin.context.close(), member.context.close()]);
  }
});

test("My leave: the note of admin-entered leave, the reason it cannot be withdrawn, and a gateway page", async ({
  browser,
}) => {
  const admin = await newSession(browser, "admin");
  const member = await newSession(browser, "member");
  const note = `${NOTE} by admin ${Date.now()}`;
  try {
    const me = (await (await member.request.get("/api/users/me/")).json()) as { id: string };
    const date = futureWeekday();
    const res = await admin.request.post(api("time/leave/"), {
      data: { user_id: me.id, start_date: date, end_date: date, portion: "full", leave_type: "vacation", note },
    });
    expect(res.ok(), `leave failed: ${res.status()} ${await res.text()}`).toBeTruthy();
    const { id } = (await res.json()) as { id: string };

    await openMyLeave(member.page);
    const row = myRow(member.page, id);
    await expect(row).toContainText(`Note: ${note}`);
    await expect(row).not.toContainText("Your note:");

    // an approved timesheet week: the server's flag is set here (the API tests cover when it is sent)
    await member.page.route("**/time/leave-requests/?**", async (route) => {
      const response = await route.fetch();
      const body = (await response.json()) as { results: { id: string }[] };
      body.results = body.results.map((r) => (r.id === id ? { ...r, can_withdraw: false, withdraw_locked: true } : r));
      await route.fulfill({ response, json: body });
    });
    await openMyLeave(member.page);
    await expect(row.getByTestId("my-leave-withdraw-locked")).toHaveText(
      "You cannot withdraw this leave because the timesheet for that week is approved."
    );
    await expect(row.getByTestId("my-leave-withdraw")).toHaveCount(0);
    await shot(member.page, "my-leave-locked");

    await member.page.unroute("**/time/leave-requests/?**");
    await member.page.route("**/time/leave-requests/?**", (route) =>
      route.fulfill({
        status: 502,
        contentType: "text/html",
        body: "<html><body><h1>502 Bad Gateway</h1></body></html>",
      })
    );
    await openMyLeave(member.page);
    const mine = member.page.getByTestId("my-leave");
    await expect(mine).toContainText("Couldn't load", { timeout: 30_000 });
    await expect(mine).not.toContainText("<html>");
    await expect(mine).not.toContainText("Bad Gateway");
    await shot(member.page, "my-leave-gateway-error");
  } finally {
    await member.page.unrouteAll({ behavior: "ignoreErrors" });
    await cleanUp(member.request, admin.request);
    await Promise.all([admin.context.close(), member.context.close()]);
  }
});

const NOT_CONFIRMED = "We could not confirm that the holidays were added. Check the list before you try again.";

test("holiday import: a lost answer says to check the list; sending again adds nothing", async ({ browser }) => {
  const admin = await newSession(browser, "admin");
  const listName = `E2E lost import ${Date.now()}`;
  const created = await admin.request.post(api("time/holiday-calendars/"), { data: { name: listName } });
  expect(created.ok(), `list failed: ${created.status()} ${await created.text()}`).toBeTruthy();
  const calendar = (await created.json()) as { id: string };
  const year = new Date().getFullYear() + 1;

  try {
    await admin.page.goto(`/${E2E_WS}/time/settings/`);
    await admin.page.getByTestId("holiday-calendar-select").filter({ hasText: listName }).click();
    await admin.page.getByTestId("holiday-import-open").click();
    const panel = admin.page.getByTestId("holiday-import");
    await panel
      .getByTestId("holiday-import-file")
      .setInputFiles(csvFile(`date,name\n${year}-03-01,Spring\n${year}-12-24,Eve\n`));
    await expect(panel.getByTestId("holiday-import-add-row")).toHaveCount(2);

    // the server saves the rows, then the answer never arrives
    let saved: number | undefined;
    await admin.page.route(
      "**/import/",
      async (route) => {
        saved = (await route.fetch()).status();
        await route.abort();
      },
      { times: 1 }
    );
    const leaveReadAgain = admin.page.waitForRequest(
      (r) => r.method() === "GET" && /\/time\/leave\/(\?|$)/.test(r.url())
    );
    await panel.getByTestId("holiday-import-confirm").click();
    await expect(panel.getByTestId("holiday-import-error")).toHaveText(NOT_CONFIRMED);
    await leaveReadAgain;
    expect(saved).toBe(201);
    await shot(admin.page, "import-lost-answer");

    await panel.getByTestId("holiday-import-confirm").click();
    await expect(admin.page.getByTestId("holiday-import")).toHaveCount(0);
    await expect(admin.page.getByText("These dates are already in the list.")).toBeVisible();
    await expect(admin.page.getByText(/Added 0/)).toHaveCount(0);
    await admin.page.getByTestId("holiday-year").selectOption(String(year));
    await expect(admin.page.getByTestId("holiday-row")).toHaveCount(2);
    expect(admin.errors).toEqual([]);
  } finally {
    await admin.request.delete(api(`time/holiday-calendars/${calendar.id}/`));
    await admin.context.close();
  }
});

test("holiday import: the same file, fixed on disk, can be chosen again", async ({ browser }, testInfo) => {
  const admin = await newSession(browser, "admin");
  const listName = `E2E reimport ${Date.now()}`;
  const created = await admin.request.post(api("time/holiday-calendars/"), { data: { name: listName } });
  expect(created.ok(), `list failed: ${created.status()} ${await created.text()}`).toBeTruthy();
  const calendar = (await created.json()) as { id: string };
  const year = new Date().getFullYear() + 1;
  const path = testInfo.outputPath("holidays.csv");

  try {
    await admin.page.goto(`/${E2E_WS}/time/settings/`);
    await admin.page.getByTestId("holiday-calendar-select").filter({ hasText: listName }).click();
    await admin.page.getByTestId("holiday-import-open").click();
    const panel = admin.page.getByTestId("holiday-import");
    const input = panel.getByTestId("holiday-import-file");

    // saved in another encoding
    writeFileSync(path, Buffer.from(`date,name\n${year}-03-01,F\u00eate\n`, "latin1"));
    await input.setInputFiles(path);
    await expect(panel.getByTestId("holiday-import-error")).toContainText(
      "Save the file as CSV UTF-8, then choose it again."
    );
    await expect(input).toHaveValue("");

    writeFileSync(path, `date,name\nnot-a-date,Bad\n`);
    await input.setInputFiles(path);
    await expect(panel.getByTestId("holiday-import-error-row")).toContainText("Row 2");
    // an empty box is what makes the browser report the same file name again
    await expect(input).toHaveValue("");
    await expect(panel.getByTestId("holiday-import-file-name")).toHaveText("Chosen file: holidays.csv");

    // the name is shown once: the browser's own file box, which would say "No file chosen", is not on screen
    await expect(input).toBeHidden();

    // opening the picker and choosing nothing changes nothing
    const choose = panel.getByTestId("holiday-import-choose");
    await Promise.all([admin.page.waitForEvent("filechooser"), choose.click()]);
    await expect(panel.getByTestId("holiday-import-file-name")).toHaveText("Chosen file: holidays.csv");
    await expect(panel.getByTestId("holiday-import-error-row")).toContainText("Row 2");

    // the same file again, through the button and the picker
    writeFileSync(path, `\ufeffdate,name\n${year}-03-01,F\u00eate\n`);
    const [chooser] = await Promise.all([admin.page.waitForEvent("filechooser"), choose.click()]);
    await chooser.setFiles(path);
    await expect(panel.getByTestId("holiday-import-add-row")).toHaveCount(1);
    await expect(panel.getByTestId("holiday-import-error-row")).toHaveCount(0);
    await panel.getByTestId("holiday-import-preview").scrollIntoViewIfNeeded();
    await shot(admin.page, "import-same-file");

    // a gateway fault on Add: the same preview can be sent again, and Cancel waits for the answer
    const { held, release } = gate();
    await admin.page.route(
      "**/import/",
      async (route) => {
        await held;
        await route.fulfill({ status: 502, contentType: "text/html", body: "<html>502 Bad Gateway</html>" });
      },
      { times: 1 }
    );
    await panel.getByTestId("holiday-import-confirm").click();
    await expect(panel.getByTestId("holiday-import-cancel")).toBeDisabled();
    release();
    await expect(panel.getByTestId("holiday-import-error")).toContainText(NOT_CONFIRMED);
    await expect(panel.getByTestId("holiday-import-error")).not.toContainText("Bad Gateway");
    await panel.getByTestId("holiday-import-confirm").click();
    await expect(admin.page.getByTestId("holiday-import")).toHaveCount(0);
    await expect(admin.page.locator(`[data-testid="holiday-row"][data-date="${year}-03-01"]`)).toContainText(
      "F\u00eate"
    );
  } finally {
    await admin.request.delete(api(`time/holiday-calendars/${calendar.id}/`));
    await admin.context.close();
  }
});
