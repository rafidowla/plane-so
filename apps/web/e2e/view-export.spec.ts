/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: e2e — PSR-117: export the work item list as shown on screen. The filter, sort and hidden columns
// are saved through the same user-properties API the screen uses, then the file is compared with the table.
// Needs the API, its Celery worker and file storage, and the `unzip` command.
import { expect, test } from "@playwright/test";
import type { APIRequestContext, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { E2E_WS, deleteIssue, getE2EProject, localToday } from "./helpers";

/** Columns switched on. Everything else, including Assignees, is hidden. */
const SHOWN = ["key", "state", "priority", "labels", "due_date"];
const HIDDEN = [
  "assignee",
  "start_date",
  "estimate",
  "created_on",
  "updated_on",
  "link",
  "attachment_count",
  "sub_issue_count",
  "modules",
  "cycle",
];

function parseCsv(text: string): string[][] {
  const rows: string[][] = [[]];
  let value = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') value += text[++i];
      else if (char === '"') quoted = false;
      else value += char;
    } else if (char === '"') quoted = true;
    else if (char === ",") {
      rows[rows.length - 1].push(value);
      value = "";
    } else if (char === "\n") {
      rows[rows.length - 1].push(value);
      value = "";
      rows.push([]);
    } else if (char !== "\r") value += char;
  }
  if (value !== "" || rows[rows.length - 1].length > 0) rows[rows.length - 1].push(value);
  return rows.filter((row) => row.length > 0);
}

/** The export is a zip with one file in it. */
function unzipText(zip: Buffer): string {
  const directory = mkdtempSync(path.join(tmpdir(), "view-export-"));
  try {
    const file = path.join(directory, "export.zip");
    writeFileSync(file, zip);
    return execFileSync("unzip", ["-p", file]).toString("utf-8");
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

/** Press the export button on the open page, wait for the file, and return its rows. */
async function exportCsv(page: Page, request: APIRequestContext): Promise<string[][]> {
  await page.getByRole("button", { name: "Export work items" }).click();
  await page.getByRole("menuitem", { name: "CSV" }).click();
  await expect(page.getByText("Your export is ready")).toBeVisible({ timeout: 60_000 });
  // Keep the download link the button would open, then fetch it with the same session.
  await page.evaluate(() => {
    window.open = (url) => {
      document.body.dataset.exportUrl = String(url);
      return null;
    };
  });
  await page.getByRole("button", { name: "Download" }).click();
  const url = await page.evaluate(() => document.body.dataset.exportUrl);
  expect(url).toBeTruthy();
  const download = await request.get(url as string);
  expect(download.ok(), `download failed: ${download.status()}`).toBeTruthy();
  return parseCsv(unzipText(await download.body()));
}

async function createWorkItem(request: APIRequestContext, base: string, data: object): Promise<string> {
  const response = await request.post(`${base}/issues/`, { data });
  expect(response.ok(), `issue create failed: ${response.status()}`).toBeTruthy();
  return ((await response.json()) as { id: string }).id;
}

/** How many rows of the file carry each title. The title is the second column. */
const countTitles = (rows: string[][], titles: string[]) =>
  titles.map((title) => rows.filter((row) => row[1] === title).length);

const FIXED_HEADERS = ["ID", "Work item", "State", "Assignees", "Start date", "Due date"];

test("the CSV file has the rows, order and columns of the table on screen", async ({ browser }) => {
  test.setTimeout(120_000);
  const admin = await browser.newContext({ storageState: "e2e/.auth/admin.json" });
  const page = await admin.newPage();
  const project = await getE2EProject(admin.request);
  const base = `/api/workspaces/${E2E_WS}/projects/${project.id}`;
  const stamp = Date.now();

  const before = await (await admin.request.get(`${base}/user-properties/`)).json();
  const labelResponse = await admin.request.post(`${base}/issue-labels/`, { data: { name: `export-${stamp}` } });
  expect(labelResponse.ok(), `label create failed: ${labelResponse.status()}`).toBeTruthy();
  const label = (await labelResponse.json()) as { id: string; name: string };
  const issueIds: string[] = [];

  try {
    // "low" is filtered out; the other three must come back sorted by priority, not by creation order.
    for (const priority of ["medium", "urgent", "low", "high"]) {
      // oxlint-disable-next-line no-await-in-loop -- sequence numbers follow creation order
      const response = await admin.request.post(`${base}/issues/`, {
        data: { name: `E2E: export ${priority} ${stamp}`, priority, label_ids: [label.id] },
      });
      expect(response.ok(), `issue create failed: ${response.status()}`).toBeTruthy();
      // oxlint-disable-next-line no-await-in-loop
      issueIds.push(((await response.json()) as { id: string }).id);
    }

    const saved = await admin.request.patch(`${base}/user-properties/`, {
      data: {
        rich_filters: { and: [{ label_id__in: label.id }, { priority__in: "urgent,high,medium" }] },
        display_filters: { ...before.display_filters, layout: "spreadsheet", order_by: "-priority", group_by: null },
        display_properties: Object.fromEntries([
          ...SHOWN.map((key) => [key, true]),
          ...HIDDEN.map((key) => [key, false]),
        ]),
      },
    });
    expect(saved.ok(), `preferences not saved: ${saved.status()}`).toBeTruthy();

    await page.goto(`/${E2E_WS}/projects/${project.id}/issues`);
    const tableRows = page.locator("table tbody tr").filter({ hasText: String(stamp) });
    await expect(tableRows).toHaveCount(3, { timeout: 30_000 });
    await expect(page.locator("table tbody tr").filter({ hasText: `export low ${stamp}` })).toHaveCount(0);

    // Custom properties, such as the seeded "Task Type", come after these columns and are not exported.
    const builtIn = ["State", "Priority", "Labels", "Due date"];
    const headers = (await page.locator("table thead th").allInnerTexts()).map((t) => t.trim()).filter(Boolean);
    expect(headers.slice(1, 1 + builtIn.length)).toEqual(builtIn);
    const screen: string[][] = [];
    for (const row of await tableRows.all()) {
      // oxlint-disable-next-line no-await-in-loop -- rows are read in screen order
      screen.push((await row.locator("td").allInnerTexts()).map((t) => t.replace(/\s+/g, " ").trim()));
    }

    const [fileHeaders, ...fileRows] = await exportCsv(page, admin.request);
    // The screen has one "Work items" column; the file splits it into the ID and the title.
    expect(fileHeaders).toEqual(["ID", "Work item", ...builtIn]);
    expect(fileRows).toHaveLength(screen.length);
    fileRows.forEach(([id, name, state, priority, labels], index) => {
      const [title, screenState, screenPriority, screenLabels] = screen[index];
      expect(title).toContain(id);
      expect(title).toContain(name);
      expect([state, priority, labels]).toEqual([screenState, screenPriority, screenLabels]);
    });
    expect(fileRows.map((row) => row[3])).toEqual(["Urgent", "High", "Medium"]);
  } finally {
    await admin.request.patch(`${base}/user-properties/`, {
      data: {
        rich_filters: before.rich_filters,
        display_filters: before.display_filters,
        display_properties: before.display_properties,
      },
    });
    await Promise.all(issueIds.map((id) => deleteIssue(admin.request, project.id, id)));
    await admin.request.delete(`${base}/issue-labels/${label.id}/`);
    await admin.close();
  }
});

// Kanban, calendar and timeline draw no table, so each test checks which items the file holds.
for (const layout of ["kanban", "calendar", "gantt_chart"] as const) {
  test(`the project ${layout} page exports the items it shows`, async ({ browser }) => {
    test.setTimeout(120_000);
    const admin = await browser.newContext({ storageState: "e2e/.auth/admin.json" });
    const page = await admin.newPage();
    const project = await getE2EProject(admin.request);
    const base = `/api/workspaces/${E2E_WS}/projects/${project.id}`;
    const stamp = Date.now();
    const near = `E2E: ${layout} now ${stamp}`;
    const far = `E2E: ${layout} later ${stamp}`;
    const nextYear = `${Number(localToday().slice(0, 4)) + 1}${localToday().slice(4, 7)}-15`;

    const before = await (await admin.request.get(`${base}/user-properties/`)).json();
    const labelResponse = await admin.request.post(`${base}/issue-labels/`, { data: { name: `export-${stamp}` } });
    expect(labelResponse.ok(), `label create failed: ${labelResponse.status()}`).toBeTruthy();
    const label = (await labelResponse.json()) as { id: string };
    const issueIds: string[] = [];

    try {
      issueIds.push(
        await createWorkItem(admin.request, base, { name: near, label_ids: [label.id], target_date: localToday() })
      );
      issueIds.push(
        await createWorkItem(admin.request, base, { name: far, label_ids: [label.id], target_date: nextYear })
      );
      const saved = await admin.request.patch(`${base}/user-properties/`, {
        data: {
          rich_filters: { and: [{ label_id__in: label.id }] },
          display_filters: {
            ...before.display_filters,
            layout,
            group_by: layout === "kanban" ? "state" : null,
            order_by: "-created_at",
            calendar: { layout: "month", show_weekends: true },
          },
        },
      });
      expect(saved.ok(), `preferences not saved: ${saved.status()}`).toBeTruthy();

      await page.goto(`/${E2E_WS}/projects/${project.id}/issues`);
      await expect(page.getByText(near).first()).toBeVisible({ timeout: 30_000 });
      const [headers, ...rows] = await exportCsv(page, admin.request);

      // The calendar file holds only the days on screen.
      expect(countTitles(rows, [near, far])).toEqual(layout === "calendar" ? [1, 0] : [1, 1]);
      if (layout !== "kanban") expect(headers).toEqual(FIXED_HEADERS);
    } finally {
      await admin.request.patch(`${base}/user-properties/`, {
        data: { rich_filters: before.rich_filters, display_filters: before.display_filters },
      });
      await Promise.all(issueIds.map((id) => deleteIssue(admin.request, project.id, id)));
      await admin.request.delete(`${base}/issue-labels/${label.id}/`);
      await admin.close();
    }
  });
}

test("All work items and the profile page export each item once", async ({ browser }) => {
  test.setTimeout(150_000);
  const admin = await browser.newContext({ storageState: "e2e/.auth/admin.json" });
  const page = await admin.newPage();
  const project = await getE2EProject(admin.request);
  const base = `/api/workspaces/${E2E_WS}/projects/${project.id}`;
  const stamp = Date.now();
  const titles = [`E2E: wide first ${stamp}`, `E2E: wide second ${stamp}`];
  const me = (await (await admin.request.get("/api/users/me/")).json()) as { id: string };
  const labelIds: string[] = [];
  const issueIds: string[] = [];

  try {
    for (const name of [`wide-a-${stamp}`, `wide-b-${stamp}`]) {
      // oxlint-disable-next-line no-await-in-loop
      const response = await admin.request.post(`${base}/issue-labels/`, { data: { name } });
      expect(response.ok(), `label create failed: ${response.status()}`).toBeTruthy();
      // oxlint-disable-next-line no-await-in-loop
      labelIds.push(((await response.json()) as { id: string }).id);
    }
    for (const name of titles) {
      // oxlint-disable-next-line no-await-in-loop -- creation order is the order on screen
      const id = await createWorkItem(admin.request, base, { name, label_ids: labelIds, assignee_ids: [me.id] });
      issueIds.push(id);
    }

    await page.goto(`/${E2E_WS}/workspace-views/all-issues`);
    // Newest first, so the second item is above the first.
    await expect(page.locator("table tbody tr").first()).toContainText(titles[1], { timeout: 30_000 });
    const [, ...allRows] = await exportCsv(page, admin.request);
    expect(countTitles(allRows, titles)).toEqual([1, 1]);
    expect(allRows.slice(0, 2).map((row) => row[1])).toEqual([titles[1], titles[0]]);

    await page.goto(`/${E2E_WS}/profile/${me.id}/assigned`);
    await expect(page.getByText(titles[1]).first()).toBeVisible({ timeout: 30_000 });
    const [, ...profileRows] = await exportCsv(page, admin.request);
    expect(countTitles(profileRows, titles)).toEqual([1, 1]);
  } finally {
    await Promise.all(issueIds.map((id) => deleteIssue(admin.request, project.id, id)));
    await Promise.all(labelIds.map((id) => admin.request.delete(`${base}/issue-labels/${id}/`)));
    await admin.close();
  }
});

test("the archived list exports archived items only", async ({ browser }) => {
  test.setTimeout(120_000);
  const admin = await browser.newContext({ storageState: "e2e/.auth/admin.json" });
  const page = await admin.newPage();
  const project = await getE2EProject(admin.request);
  const base = `/api/workspaces/${E2E_WS}/projects/${project.id}`;
  const stamp = Date.now();
  const archived = `E2E: archived ${stamp}`;
  const active = `E2E: not archived ${stamp}`;
  // Only finished work items can be archived, and the seeded project has no finished state.
  const stateResponse = await admin.request.post(`${base}/states/`, {
    data: { name: `export-done-${stamp}`, group: "completed", color: "#46a758" },
  });
  expect(stateResponse.ok(), `state create failed: ${stateResponse.status()}`).toBeTruthy();
  const done = (await stateResponse.json()) as { id: string };
  const issueIds: string[] = [];
  let archivedId: string | undefined;

  try {
    archivedId = await createWorkItem(admin.request, base, { name: archived, state_id: done.id });
    issueIds.push(archivedId);
    issueIds.push(await createWorkItem(admin.request, base, { name: active }));
    const response = await admin.request.post(`${base}/issues/${archivedId}/archive/`);
    expect(response.ok(), `archive failed: ${response.status()}`).toBeTruthy();

    await page.goto(`/${E2E_WS}/projects/${project.id}/archives/issues`);
    await expect(page.getByText(archived).first()).toBeVisible({ timeout: 30_000 });
    const [, ...rows] = await exportCsv(page, admin.request);
    expect(countTitles(rows, [archived, active])).toEqual([1, 0]);
  } finally {
    if (archivedId) await admin.request.delete(`${base}/issues/${archivedId}/archive/`);
    await Promise.all(issueIds.map((id) => deleteIssue(admin.request, project.id, id)));
    await admin.request.delete(`${base}/states/${done.id}/`);
    await admin.close();
  }
});
