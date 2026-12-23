/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: PSR-117. The days the calendar export asks for come from the calendar's own date calculation.
import { describe, expect, it } from "vitest";
import { EIssueLayoutTypes, EStartOfTheWeek } from "@plane/types";
import { CalendarStore } from "@/store/issue/issue_calendar_view.store";
import { buildExportRequest } from "./export-request";

/** What the export button sends for the calendar, with the week or month of ``day`` on screen. */
const requestFor = (startOfWeek: EStartOfTheWeek, layout: "week" | "month", day: Date, showWeekends: boolean) => {
  const calendar = new CalendarStore({
    rootStore: { user: { userProfile: { data: { start_of_the_week: startOfWeek } } } },
  } as never);
  calendar.updateCalendarFilters(layout === "week" ? { activeWeekDate: day } : { activeMonthDate: day });
  const { date_from, date_to, show_weekends } = buildExportRequest({
    source: "project",
    provider: "csv",
    layout: EIssueLayoutTypes.CALENDAR,
    displayProperties: {},
    appliedFilters: {},
    cycleView: true,
    moduleView: true,
    estimateEnabled: true,
    calendar: { ...calendar.getStartAndEndDate(layout), showWeekends },
  });
  return { date_from, date_to, show_weekends };
};

// Wednesday 3 March 2027.
const DAY = new Date(2027, 2, 3);

describe("days of the calendar export", () => {
  it.each([
    [EStartOfTheWeek.SUNDAY, "2027-02-28", "2027-03-06"],
    [EStartOfTheWeek.MONDAY, "2027-03-01", "2027-03-07"],
    [EStartOfTheWeek.SATURDAY, "2027-02-27", "2027-03-05"],
  ])("is the week on screen when the week starts on day %s", (startOfWeek, date_from, date_to) => {
    expect(requestFor(startOfWeek, "week", DAY, true)).toEqual({ date_from, date_to, show_weekends: true });
  });

  it.each([
    [EStartOfTheWeek.SUNDAY, "2027-02-28", "2027-04-03"],
    [EStartOfTheWeek.MONDAY, "2027-03-01", "2027-04-04"],
    [EStartOfTheWeek.SATURDAY, "2027-02-27", "2027-04-02"],
  ])("is the month grid on screen when the week starts on day %s", (startOfWeek, date_from, date_to) => {
    expect(requestFor(startOfWeek, "month", DAY, true)).toEqual({ date_from, date_to, show_weekends: true });
  });

  // The server drops Saturdays and Sundays, so the first and last day stay those of the whole grid.
  it.each(["week", "month"] as const)("says that weekends are hidden in the %s layout", (layout) => {
    const shown = requestFor(EStartOfTheWeek.SUNDAY, layout, DAY, true);
    expect(requestFor(EStartOfTheWeek.SUNDAY, layout, DAY, false)).toEqual({ ...shown, show_weekends: false });
  });
});
