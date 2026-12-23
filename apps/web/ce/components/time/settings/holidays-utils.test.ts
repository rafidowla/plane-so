/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: time-tracking-v2 holidays/leave (PSR-122)
import { describe, expect, it } from "vitest";
import {
  calendarSelectValue,
  coercePortion,
  dayOffText,
  dayOffTooltip,
  emptyLeaveForm,
  leaveAmountLabel,
  leaveDates,
  leaveMinuteOptions,
  leaveMinutesTotal,
  leaveTypeLabel,
  ownLeaveErrorMessage,
  toLeavePayload,
  defaultHolidayDate,
  defaultOptionLabel,
  describeDaysOff,
  daysOffTotal,
  formatDaysOff,
  halfDayAllowed,
  holidayErrorMessage,
  isIsoDate,
  leaveSpan,
  offHint,
  portionLabel,
  todayIso,
  validateCalendarName,
  validateHolidayForm,
  validateLeaveForm,
  yearOptions,
  decodeCsv,
  hasServerAnswer,
  withFirstDay,
  withLastDay,
  withPortion,
  endFirstDayEdit,
  type TLeaveForm,
} from "./holidays-utils";
import type { TDayOff, THolidayCalendar } from "./types";

const off = (over: Partial<TDayOff> = {}): TDayOff => ({
  date: "2026-10-07",
  kind: "holiday",
  portion: "full",
  minutes: null,
  label: "Diwali",
  ...over,
});

const calendars: THolidayCalendar[] = [
  { id: "a", name: "UK", is_default: true, member_count: 3 },
  { id: "b", name: "India", is_default: false, member_count: 1 },
];

describe("holidayErrorMessage", () => {
  it("maps the known codes to friendly wording", () => {
    for (const code of [
      "duplicate_name",
      "default_required",
      "default_calendar",
      "duplicate_date",
      "invalid_range",
      "half_day_range",
      "overlap",
      "not_a_member",
    ]) {
      const message = holidayErrorMessage({ code, error: "raw server text" });
      expect(message).not.toBe("raw server text");
      expect(message.length).toBeGreaterThan(10);
    }
  });

  it("falls back to the server text, then to DRF-style bodies, then to the fallback", () => {
    expect(holidayErrorMessage({ code: "something_new", error: "Nope." })).toBe("Nope.");
    expect(holidayErrorMessage({ name: ["Required."] })).toBe("Required.");
    expect(holidayErrorMessage("plain")).toBe("plain");
    expect(holidayErrorMessage(undefined, "Couldn't save.")).toBe("Couldn't save.");
    expect(holidayErrorMessage({}, "x")).toBe("x");
  });

  it("can prefer the server's own sentence over the canned one", () => {
    const body = { code: "default_calendar", error: "Make another list the default first." };
    expect(holidayErrorMessage(body, "x", true)).toBe("Make another list the default first.");
    expect(holidayErrorMessage({ code: "default_calendar" }, "x", true)).toContain("default holiday list");
  });
});

describe("dates and portions", () => {
  it("recognises real ISO dates only", () => {
    expect(isIsoDate("2026-10-07")).toBe(true);
    expect(isIsoDate("2026-02-30")).toBe(false);
    expect(isIsoDate("07/10/2026")).toBe(false);
    expect(isIsoDate("")).toBe(false);
  });

  it("allows a half day only on a single day", () => {
    expect(halfDayAllowed("2026-10-07", "2026-10-07")).toBe(true);
    expect(halfDayAllowed("2026-10-07", "2026-10-08")).toBe(false);
    expect(halfDayAllowed("", "")).toBe(false);
  });

  it("drops a half day back to full when the range grows", () => {
    expect(coercePortion("half", "2026-10-07", "2026-10-09")).toBe("full");
    expect(coercePortion("half", "2026-10-07", "2026-10-07")).toBe("half");
    expect(coercePortion("full", "2026-10-07", "2026-10-09")).toBe("full");
  });

  it("labels portions", () => {
    expect(portionLabel("full")).toBe("Full day");
    expect(portionLabel("half")).toBe("Half day");
  });
});

describe("validateLeaveForm", () => {
  const ok: TLeaveForm = {
    ...emptyLeaveForm("2026-10-07"),
    user_id: "u1",
    end_date: "2026-10-09",
  };

  it("accepts a valid range", () => {
    expect(validateLeaveForm(ok)).toEqual({});
    expect(validateLeaveForm({ ...ok, end_date: ok.start_date, portion: "half" })).toEqual({});
  });

  it("requires a person and both dates", () => {
    const errors = validateLeaveForm({ ...ok, user_id: "", start_date: "", end_date: "" });
    expect(errors.user_id).toBeTruthy();
    expect(errors.start_date).toBeTruthy();
    expect(errors.end_date).toBeTruthy();
  });

  it("refuses years the server does not take", () => {
    expect(validateLeaveForm({ ...ok, start_date: "1999-12-31" }).start_date).toBeTruthy();
    expect(validateLeaveForm({ ...ok, end_date: "2101-01-01" }).end_date).toBeTruthy();
  });

  it("refuses an end before the start", () => {
    expect(validateLeaveForm({ ...ok, end_date: "2026-10-01" }).end_date).toBeTruthy();
  });

  it("refuses a half day over several days", () => {
    const errors = validateLeaveForm({ ...ok, portion: "half" });
    expect(errors.portion).toBeTruthy();
    expect(errors.end_date).toBeUndefined();
  });

  it("does not ask for a person on your own request", () => {
    expect(validateLeaveForm({ ...ok, user_id: "" }, { requirePerson: false })).toEqual({});
  });

  it("keeps hours to the first day, in 30-minute steps", () => {
    expect(validateLeaveForm({ ...ok, portion: "hours", minutes: 90 })).toEqual({});
    expect(validateLeaveForm({ ...ok, portion: "hours", minutes: 0 }).minutes).toBeTruthy();
    expect(validateLeaveForm({ ...ok, portion: "hours", minutes: 45 }).minutes).toBeTruthy();
  });
});

describe("leave payload and labels", () => {
  const form: TLeaveForm = { ...emptyLeaveForm("2026-10-07"), end_date: "2026-10-09", note: "  Trip  " };

  it("sends minutes only for hours, and one day for hours", () => {
    expect(toLeavePayload(form)).toMatchObject({ end_date: "2026-10-09", minutes: null, note: "Trip" });
    expect(toLeavePayload({ ...form, portion: "hours", minutes: 120 })).toMatchObject({
      end_date: "2026-10-07",
      minutes: 120,
    });
  });

  it("labels types and amounts", () => {
    expect(leaveTypeLabel("sick")).toBe("Sick");
    expect(leaveTypeLabel(null)).toBe("Leave");
    expect(leaveAmountLabel({ portion: "full" })).toBe("Full day");
    expect(leaveAmountLabel({ portion: "half" })).toBe("Half day");
    expect(leaveAmountLabel({ portion: "hours", minutes: 150 })).toBe("2h 30m");
  });

  it("offers 30-minute steps and keeps a longer saved value", () => {
    expect(
      leaveMinuteOptions()
        .slice(0, 3)
        .map((o) => o.label)
    ).toEqual(["30m", "1h", "1h 30m"]);
    expect(leaveMinuteOptions(14 * 60).at(-1)).toEqual({ value: 840, label: "14h" });
  });
});

describe("error wording", () => {
  it("has a plain sentence for every server code", () => {
    const codes = [
      "overlap",
      "exceeds_day",
      "no_expected_time",
      "hours_range",
      "half_day_range",
      "invalid_range",
      "invalid_date",
      "invalid_minutes",
      "invalid_portion",
      "invalid_leave_type",
      "invalid_note",
      "invalid_action",
      "invalid_filter",
      "not_a_member",
      "invalid_confirm",
      "invalid_csv",
      "invalid_header",
      "file_too_large",
      "too_many_rows",
      "import_has_errors",
      "duplicate_date",
      "forbidden",
      "forbidden_user",
      "cannot_review_own",
      "not_found",
      "week_locked",
      "already_reviewed",
      "not_editable",
      "not_withdrawable",
      "range_too_long",
      "rate_limited",
    ];
    for (const code of codes) {
      expect(holidayErrorMessage({ code, error: "server text" }), code).not.toBe("server text");
    }
  });

  it("words your own overlap differently", () => {
    expect(ownLeaveErrorMessage({ code: "overlap" })).toMatch(/^You already/);
    expect(ownLeaveErrorMessage({ code: "week_locked" })).toMatch(/approved/);
  });
});

describe("validateHolidayForm / validateCalendarName", () => {
  it("needs a date and a name", () => {
    expect(validateHolidayForm({ date: "2026-12-25", name: "Christmas", portion: "full" })).toEqual({});
    const errors = validateHolidayForm({ date: "", name: "  ", portion: "full" });
    expect(errors.date).toBeTruthy();
    expect(errors.name).toBeTruthy();
  });

  it("rejects blank and duplicate list names (case-insensitive), ignoring the list being renamed", () => {
    expect(validateCalendarName(" ", calendars)).toBeTruthy();
    expect(validateCalendarName("uk", calendars)).toBeTruthy();
    expect(validateCalendarName("uk", calendars, "a")).toBeNull();
    expect(validateCalendarName("Canada", calendars)).toBeNull();
  });
});

describe("year picker and defaults", () => {
  it("builds a window around the current year and keeps a selected year outside it", () => {
    expect(yearOptions(2026)).toEqual([2024, 2025, 2026, 2027, 2028, 2029]);
    expect(yearOptions(2026, 2035)).toContain(2035);
    expect(yearOptions(2026, 2035).at(-1)).toBe(2035);
  });

  it("defaults the holiday date to today in the current year, else 1 January", () => {
    expect(defaultHolidayDate(2026, "2026-10-17")).toBe("2026-10-17");
    expect(defaultHolidayDate(2027, "2026-10-17")).toBe("2027-01-01");
  });
});

describe("todayIso", () => {
  it("pads month and day from the local date", () => {
    expect(todayIso(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05");
    expect(todayIso(new Date(2026, 9, 17))).toBe("2026-10-17");
  });
});

describe("member holiday list select", () => {
  it("names the default list in the first option", () => {
    expect(defaultOptionLabel(calendars)).toBe("Workspace default (UK)");
    expect(defaultOptionLabel([])).toBe("Workspace default (none yet)");
  });

  it("falls back to the default option for null or a stale id", () => {
    expect(calendarSelectValue(null, calendars)).toBe("");
    expect(calendarSelectValue("b", calendars)).toBe("b");
    expect(calendarSelectValue("gone", calendars)).toBe("");
  });
});

describe("days off display", () => {
  it("words the day marker by kind and portion", () => {
    expect(dayOffText(off())).toBe("Holiday");
    expect(dayOffText(off({ kind: "leave", label: "Leave" }))).toBe("Leave");
    expect(dayOffText(off({ portion: "half" }))).toBe("½ day holiday");
    expect(dayOffText(off({ kind: "leave", portion: "half" }))).toBe("½ day leave");
    expect(dayOffText(off({ kind: "both", portion: "full" }))).toBe("Holiday + leave");
    expect(dayOffText(off({ kind: "both", portion: "half" }))).toBe("½ day off");
  });

  it("adds the portion to the tooltip", () => {
    expect(dayOffTooltip(off())).toBe("Diwali (full day)");
    expect(dayOffTooltip(off({ portion: "half" }))).toBe("Diwali (half day)");
  });

  it("words hours of leave", () => {
    const hours = off({ kind: "leave", portion: "hours", minutes: 120, label: "Leave" });
    expect(dayOffText(hours)).toBe("Leave, 2h");
    expect(dayOffTooltip(hours)).toBe("Leave (2h)");
    const halfAndHours = off({ kind: "leave", portion: "half", minutes: 60, label: "Leave" });
    expect(dayOffText(halfAndHours)).toBe("½ day + 1h leave");
    expect(dayOffTooltip(halfAndHours)).toBe("Leave (half day + 1h)");
    expect(dayOffText(off({ kind: "both", portion: "half", minutes: 60 }))).toBe("½ day holiday + 1h leave");
  });

  it("counts hours apart from days", () => {
    const hours = off({ kind: "leave", portion: "hours", minutes: 120 });
    expect(daysOffTotal([hours])).toBe(0);
    expect(leaveMinutesTotal([hours, hours, off()])).toBe(240);
    expect(formatDaysOff([hours])).toBe("2h");
    expect(formatDaysOff([off(), off({ portion: "half" }), hours])).toBe("1.5 + 2h");
  });

  it("counts half days as 0.5", () => {
    expect(daysOffTotal(undefined)).toBe(0);
    expect(daysOffTotal([off(), off({ portion: "half" })])).toBe(1.5);
    expect(formatDaysOff([])).toBe("–");
    expect(formatDaysOff([off(), off({ date: "2026-10-08" })])).toBe("2");
    expect(formatDaysOff([off(), off({ portion: "half" })])).toBe("1.5");
  });

  it("lists dates and labels for the tooltip", () => {
    expect(
      describeDaysOff([off(), off({ date: "2026-10-09", kind: "leave", portion: "half", label: "Dentist" })])
    ).toBe("Oct 7: Diwali (full day)\nOct 9: Dentist (half day)");
    expect(describeDaysOff([])).toBe("");
  });

  it("hints how much expected time was taken off", () => {
    expect(offHint(0)).toBeNull();
    expect(offHint(undefined)).toBeNull();
    expect(offHint(480)).toBe("incl. 8.0 h off");
    expect(offHint(240)).toBe("incl. 4.0 h off");
  });

  it("adds the year to dates outside the current year", () => {
    expect(leaveDates("2026-10-07", "2026-10-07", "2026-12-22")).toBe("Oct 7");
    expect(leaveDates("2027-01-04", "2027-01-05", "2026-12-22")).toBe("Jan 4 – Jan 5, 2027");
  });

  it("formats a leave span", () => {
    expect(leaveSpan("2026-10-07", "2026-10-07")).toBe("Oct 7");
    expect(leaveSpan("2026-10-07", "2026-10-09")).toBe("Oct 7 – Oct 9");
  });
});

describe("First day and Last day", () => {
  const today = emptyLeaveForm("2026-12-22");
  const range = withLastDay(withFirstDay(today, "2027-03-10"), "2027-03-12");
  // the values a date box reports while someone types, year first
  const typeFirst = (form: TLeaveForm, ...values: string[]) => values.reduce(withFirstDay, form);

  it("keeps a half day while a date box is empty between two key presses", () => {
    const half = { ...emptyLeaveForm("2026-10-07"), portion: "half" as const };
    expect(withFirstDay(half, "").portion).toBe("half");
    expect(withFirstDay(withFirstDay(half, ""), "2026-10-09").portion).toBe("half");
    expect(withLastDay(half, "").portion).toBe("half");
  });

  it("moves an untouched Last day with First day, earlier and later", () => {
    expect(withFirstDay(today, "2026-12-15")).toMatchObject({ start_date: "2026-12-15", end_date: "2026-12-15" });
    expect(withFirstDay(today, "2027-01-04")).toMatchObject({ start_date: "2027-01-04", end_date: "2027-01-04" });
  });

  it("leaves no wrong Last day behind after an in-between typed value", () => {
    expect(typeFirst(today, "2027-12-22", "2027-01-22", "2027-01-04")).toMatchObject({ end_date: "2027-01-04" });
    expect(typeFirst(today, "", "2027-01-04")).toMatchObject({ end_date: "2027-01-04" });
  });

  it("keeps a chosen range and moves Last day only when First day passes it", () => {
    expect(withFirstDay(range, "2027-03-08")).toMatchObject({ start_date: "2027-03-08", end_date: "2027-03-12" });
    expect(withFirstDay(range, "2027-03-20")).toMatchObject({ start_date: "2027-03-20", end_date: "2027-03-20" });
  });

  it("does not lose a chosen Last day to an in-between typed value", () => {
    expect(typeFirst(range, "2027-12-22", "2027-03-11")).toMatchObject({ end_date: "2027-03-12" });
  });

  it("follows First day again once Last day is set back to the same day", () => {
    const single = withLastDay(range, "2027-03-10");
    expect(withFirstDay(single, "2027-03-02")).toMatchObject({ end_date: "2027-03-02" });
  });

  it("keeps a half day a half day while the leave is one day", () => {
    const half: TLeaveForm = { ...today, portion: "half" };
    expect(withFirstDay(half, "2026-12-15")).toMatchObject({ end_date: "2026-12-15", portion: "half" });
  });

  it("keeps hours to one day", () => {
    const hours: TLeaveForm = { ...range, portion: "hours", end_date: range.start_date };
    expect(withFirstDay(hours, "2027-03-01")).toMatchObject({ end_date: "2027-03-01", portion: "hours" });
  });
});

// the values a date box reports while the year of 2027 is typed
const yearOf = (rest: string) => ["0002", "0020", "0202", "2027"].map((year) => `${year}${rest}`);
const day = (date: string, portion: "full" | "half" = "full") => ({ start_date: date, end_date: date, portion });

describe("a Last day held during First day typing", () => {
  const today = emptyLeaveForm("2026-12-22");
  const range = withLastDay(withFirstDay(today, "2027-03-10"), "2027-03-12");
  // one visit to a date box: the values it reports while someone types, then focus leaves it
  const typeFirst = (form: TLeaveForm, ...values: string[]) => endFirstDayEdit(values.reduce(withFirstDay, form));
  const typeLast = (form: TLeaveForm, ...values: string[]) => values.reduce(withLastDay, form);
  const collapsed = typeFirst(range, "2027-04-20");
  const half = withPortion(collapsed, "half");

  it("is forgotten once First day editing ends with one day on screen", () => {
    expect(collapsed).toMatchObject(day("2027-04-20"));
    expect(typeFirst(half, "2027-03-08")).toMatchObject(day("2027-03-08", "half"));
    expect(typeFirst(collapsed, "2027-03-08")).toMatchObject(day("2027-03-08"));
    expect(typeFirst(typeFirst(range, "2027-04-01"), "2026-12-21")).toMatchObject(day("2026-12-21"));
  });

  it("is forgotten when Length changes", () => {
    // no blur: the Length list can change while the date box still has focus
    const open = withFirstDay(range, "2027-04-20");
    expect(withFirstDay(withPortion(open, "half"), "2027-03-08")).toMatchObject(day("2027-03-08", "half"));
    expect(withFirstDay(withPortion(open, "full"), "2027-03-08")).toMatchObject(day("2027-03-08"));
  });

  it("is never used by a half day or hours", () => {
    const typed = yearOf("-04-20").reduce(withFirstDay, half);
    expect(typed).toMatchObject(day("2027-04-20", "half"));
    for (const value of yearOf("-04-20"))
      expect(withFirstDay(half, value)).toMatchObject({ end_date: value, portion: "half" });
    expect(withFirstDay(withPortion(range, "hours"), "2027-03-01")).toMatchObject({ end_date: "2027-03-01" });
  });

  it("does not turn a half day into a full day while Last day is retyped", () => {
    // day "20" passes through "2", a date before First day
    expect(typeLast(half, "2027-04-02")).toMatchObject({ portion: "half" });
    expect(typeLast(half, "2027-04-02", "2027-04-20")).toMatchObject(day("2027-04-20", "half"));
    for (const value of ["", ...yearOf("-04-20")])
      expect(typeLast(half, value)).toMatchObject({ portion: "half", end_date: value });
    expect(typeLast(half, ...yearOf("-04-20"))).toMatchObject(day("2027-04-20", "half"));
  });

  it("turns a half day into a full day only for a real later Last day", () => {
    expect(typeLast(half, "2027-04-22")).toMatchObject({ end_date: "2027-04-22", portion: "full" });
    const earlier = typeLast(half, "2027-04-18");
    expect(earlier).toMatchObject({ end_date: "2027-04-18", portion: "half" });
    expect(validateLeaveForm(earlier, { requirePerson: false }).end_date).toBe("Last day can't be before First day.");
    const farAway = typeLast(half, "2150-04-22");
    expect(farAway.portion).toBe("half");
    expect(validateLeaveForm(farAway, { requirePerson: false }).end_date).toBe("Pick a date between 2000 and 2100.");
  });

  it("keeps a range on screen when First day is edited again", () => {
    const moved = typeFirst(range, "2027-03-08");
    expect(moved).toMatchObject({ start_date: "2027-03-08", end_date: "2027-03-12" });
    expect(typeFirst(moved, ...yearOf("-03-08"))).toMatchObject({ start_date: "2027-03-08", end_date: "2027-03-12" });
    // past the range and back again in one visit: nothing is lost
    expect(typeFirst(range, "2027-12-22", "2027-03-11")).toMatchObject({ end_date: "2027-03-12" });
  });
});

describe("leave wording", () => {
  const ok: TLeaveForm = { ...emptyLeaveForm("2026-10-07"), user_id: "u1" };

  it("names the fields First day and Last day", () => {
    expect(validateLeaveForm({ ...ok, start_date: "", end_date: "" })).toMatchObject({
      start_date: "Pick the First day.",
      end_date: "Pick the Last day.",
    });
    expect(validateLeaveForm({ ...ok, portion: "hours", start_date: "" }).start_date).toBe("Pick a date.");
    const before = "Last day can't be before First day.";
    expect(validateLeaveForm({ ...ok, end_date: "2026-10-01" }).end_date).toBe(before);
    expect(holidayErrorMessage({ code: "invalid_range" })).toBe(before);
  });

  it("says a reviewed request is no longer waiting", () => {
    expect(holidayErrorMessage({ code: "already_reviewed" })).toBe("This request is no longer waiting for review.");
  });

  it("never shows text that looks like HTML", () => {
    const page = "<html>\r\n<head><title>502 Bad Gateway</title></head><body></body></html>";
    expect(holidayErrorMessage(page, "x")).toBe("x");
    expect(holidayErrorMessage("<!DOCTYPE html>", "x")).toBe("x");
    expect(holidayErrorMessage({ error: page }, "x")).toBe("x");
    expect(holidayErrorMessage({ error: page }, "x", true)).toBe("x");
    expect(holidayErrorMessage({ other: [page] }, "x")).toBe("x");
    expect(ownLeaveErrorMessage(page, "x")).toBe("x");
    expect(holidayErrorMessage("Use a number < 5.", "x")).toBe("Use a number < 5.");
  });

  it("knows when the server did not answer", () => {
    expect(hasServerAnswer(undefined)).toBe(false);
    expect(hasServerAnswer("")).toBe(false);
    expect(hasServerAnswer("<html></html>")).toBe(false);
    expect(hasServerAnswer({ code: "overlap" })).toBe(true);
  });
});

const bytes = (...values: number[]) => new Uint8Array(values).buffer;

describe("decodeCsv", () => {
  it("reads UTF-8, with and without a byte order mark", () => {
    expect(decodeCsv(new TextEncoder().encode("date,name\n2027-01-01,Fête").buffer)).toBe("date,name\n2027-01-01,Fête");
    expect(decodeCsv(bytes(0xef, 0xbb, 0xbf, 0x64, 0x61, 0x74, 0x65))).toBe("date");
  });

  it("refuses other encodings", () => {
    // "Fête" saved as Windows-1252, and a UTF-16 byte order mark
    expect(decodeCsv(bytes(0x46, 0xea, 0x74, 0x65))).toBeNull();
    expect(decodeCsv(bytes(0xff, 0xfe, 0x64, 0x00))).toBeNull();
  });
});
