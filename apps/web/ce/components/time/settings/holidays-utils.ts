/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: time-tracking-v2 holidays/leave (PSR-122) — pure helpers for the Holidays & leave settings, the
// timesheet day markers and the report "days off" column (relative imports only: unit-tested by vitest).
import { formatLoggedMinutes } from "../../issues/worklog/timer-utils";
import { dateSpan, formatHours, shortDate } from "../reports/report-utils";
import type {
  TDayOff,
  TDayPortion,
  THolidayCalendar,
  THolidayLeaveErrorCode,
  TLeavePayload,
  TLeavePortion,
  TLeaveType,
} from "./types";

export const PORTION_OPTIONS: { value: TDayPortion; label: string }[] = [
  { value: "full", label: "Full day" },
  { value: "half", label: "Half day" },
];

export function portionLabel(portion: TDayPortion): string {
  return portion === "half" ? "Half day" : "Full day";
}

// ---- Leave: types, amounts and hours (Push 3) ----

export const LEAVE_TYPE_OPTIONS: { value: TLeaveType; label: string }[] = [
  { value: "vacation", label: "Vacation" },
  { value: "sick", label: "Sick" },
  { value: "personal", label: "Personal" },
  { value: "other", label: "Other" },
];

export function leaveTypeLabel(type: TLeaveType | null | undefined): string {
  return LEAVE_TYPE_OPTIONS.find((o) => o.value === type)?.label ?? "Leave";
}

export const LEAVE_LENGTH_OPTIONS: { value: TLeavePortion; label: string }[] = [
  ...PORTION_OPTIONS,
  { value: "hours", label: "Hours" },
];

/** "Full day", "Half day" or "2h 30m". */
export function leaveAmountLabel(leave: { portion: TLeavePortion; minutes?: number | null }): string {
  if (leave.portion === "hours") return formatLoggedMinutes(leave.minutes ?? 0);
  return portionLabel(leave.portion);
}

export const LEAVE_STEP_MINUTES = 30;
const LEAVE_MAX_CHOICE_MINUTES = 12 * 60;

/** Hour choices in 30-minute steps. A longer saved value stays in the list so editing keeps it. */
export function leaveMinuteOptions(current?: number | null): { value: number; label: string }[] {
  const values: number[] = [];
  for (let m = LEAVE_STEP_MINUTES; m <= LEAVE_MAX_CHOICE_MINUTES; m += LEAVE_STEP_MINUTES) values.push(m);
  if (current && !values.includes(current)) values.push(current);
  return values.map((value) => ({ value, label: formatLoggedMinutes(value) }));
}

/** Friendly wording for the codes the holiday/leave endpoints answer with; anything else falls back to the server text. */
const ERROR_MESSAGES: Record<THolidayLeaveErrorCode, string> = {
  duplicate_name: "A holiday list with that name already exists.",
  default_required: "There must always be a default holiday list. Make another list the default instead.",
  default_calendar:
    "The default holiday list can't be deleted while other lists exist. Make another list the default first.",
  duplicate_date: "That list already has a holiday on this date.",
  exceeds_day: "That is more leave than the work time on that day.",
  no_expected_time: "No work time is expected on that day.",
  hours_range: "Leave in hours must be on one day.",
  invalid_date: "Pick a real date between 2000 and 2100.",
  range_too_long: "One entry can cover 366 days at most. Pick a shorter range.",
  rate_limited: "You sent too many leave requests. Wait a while and try again.",
  invalid_minutes: "Choose the hours in steps of 30 minutes.",
  invalid_portion: "Choose full day, half day or hours.",
  invalid_leave_type: "Choose a type of leave.",
  invalid_note: "The note is too long. Use 500 characters or less.",
  invalid_action: "Choose approve or reject.",
  invalid_filter: "That list filter did not work. Reload the page.",
  forbidden_user: "You can only do this for your own leave.",
  cannot_review_own: "Another workspace admin must review your leave.",
  not_found: "That item no longer exists. Reload the page.",
  week_locked: "The timesheet for that week is already approved, so this leave cannot change.",
  already_reviewed: "This request is no longer waiting for review.",
  not_editable: "Only approved leave can be changed here.",
  not_withdrawable: "You can no longer withdraw this leave.",
  invalid_confirm: "The import did not start. Choose the file again.",
  invalid_csv: "This is not a readable CSV file.",
  invalid_header: "The first line must be date,name or date,name,portion.",
  file_too_large: "The file is too large. The limit is 256 KB.",
  too_many_rows: "The file has too many rows. The limit is 500.",
  import_has_errors: "The file has errors. Fix them and choose the file again.",
  invalid_range: "Last day can't be before First day.",
  half_day_range: "A half day can only cover a single day. Use a full day for a longer stretch.",
  overlap: "This person already has leave or a leave request on some of these days.",
  not_a_member: "That person isn't an active member of this workspace.",
  forbidden: "Only workspace admins can change holidays and leave.",
};

type TErrorBody = { code?: string; error?: string; detail?: string; message?: string };

/** A gateway or proxy error page, not a sentence for people. */
const looksLikeHtml = (text: string) => /<(!|\/?[a-z][^<>]*>)/i.test(text);

const sentence = (value: unknown): string | undefined =>
  typeof value === "string" && value && !looksLikeHtml(value) ? value : undefined;

/** False when a request got no answer from the server (network lost, gateway page), so it may have worked. */
export function hasServerAnswer(err: unknown): boolean {
  return typeof err === "object" && err !== null;
}

/** One readable sentence from an error body `{ error, code }` (DRF `{field: [msg]}` and plain strings also work). */
export function holidayErrorMessage(err: unknown, fallback = "Couldn't save.", preferServer = false): string {
  if (typeof err === "string") return sentence(err) ?? fallback;
  if (typeof err !== "object" || err === null) return fallback;
  const body = err as TErrorBody;
  const serverText = sentence(body.error) ?? sentence(body.message);
  if (preferServer && serverText) return serverText;
  if (body.code && body.code in ERROR_MESSAGES) return ERROR_MESSAGES[body.code as THolidayLeaveErrorCode];
  const text = serverText ?? sentence(body.detail);
  if (text) return text;
  for (const value of Object.values(err as Record<string, unknown>)) {
    const found = sentence(Array.isArray(value) ? value[0] : value);
    if (found) return found;
  }
  return fallback;
}

/** The same codes, worded for someone acting on their own leave. */
const OWN_LEAVE_MESSAGES: Partial<Record<THolidayLeaveErrorCode, string>> = {
  overlap: "You already have leave or a request on some of these days.",
  forbidden: "Your role cannot request leave.",
  not_a_member: "You are no longer an active member of this workspace.",
};

export function ownLeaveErrorMessage(err: unknown, fallback = "Couldn't save."): string {
  const code = typeof err === "object" && err !== null ? (err as TErrorBody).code : undefined;
  return (code && OWN_LEAVE_MESSAGES[code as THolidayLeaveErrorCode]) || holidayErrorMessage(err, fallback);
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/** True for a real calendar date written as YYYY-MM-DD. */
export function isIsoDate(text: string): boolean {
  if (!DATE_RE.test(text)) return false;
  const t = Date.parse(`${text}T00:00:00Z`);
  return !Number.isNaN(t) && new Date(t).toISOString().slice(0, 10) === text;
}

/** The server takes leave dates from 2000 to 2100 only. */
function isLeaveYear(date: string): boolean {
  const year = yearOfDate(date);
  return year >= 2000 && year <= 2100;
}

/** A half day only makes sense for a single day (the server refuses `half_day_range`). */
export function halfDayAllowed(start: string, end: string): boolean {
  return Boolean(start) && start === end;
}

const isLeaveDate = (date: string): boolean => isIsoDate(date) && isLeaveYear(date);

/**
 * A half day becomes a full day only for a real later Last day. A date box also reports values while someone
 * types (empty, year 0002, a day before First day): those keep the Length.
 */
export function coercePortion(portion: TLeavePortion, start: string, end: string): TLeavePortion {
  return portion === "half" && isLeaveDate(start) && isLeaveDate(end) && end > start ? "full" : portion;
}

export type TLeaveForm = {
  user_id: string;
  start_date: string;
  end_date: string;
  /** Set only while First day is being typed: the Last day of the range that was on screen before. */
  held_end?: string;
  portion: TLeavePortion;
  /** used when `portion` is "hours" */
  minutes: number;
  leave_type: TLeaveType;
  note: string;
};
export type TLeaveFormErrors = Partial<Record<"user_id" | "start_date" | "end_date" | "portion" | "minutes", string>>;

export function emptyLeaveForm(today: string): TLeaveForm {
  return {
    user_id: "",
    start_date: today,
    end_date: today,
    portion: "full",
    minutes: 60,
    leave_type: "vacation",
    note: "",
  };
}

/**
 * First day changed. A one-day leave takes Last day with it. The Last day of a range stays, and gives way
 * only while First day is past it. Typing a date reports in-between values (a full year before the month is
 * typed), so the range is held until the visit to the First day box ends.
 */
export function withFirstDay(form: TLeaveForm, start: string): TLeaveForm {
  // a half day and hours are one day: there is no range to hold
  const range = form.end_date === form.start_date ? "" : form.end_date;
  const held = form.portion === "full" ? form.held_end || range : "";
  return { ...form, start_date: start, end_date: held > start ? held : start, held_end: held };
}

/** Focus left First day, or the form was sent: from here the dates on screen are the only truth. */
export function endFirstDayEdit(form: TLeaveForm): TLeaveForm {
  return { ...form, held_end: "" };
}

/** Last day changed by the person. */
export function withLastDay(form: TLeaveForm, end: string): TLeaveForm {
  return { ...form, end_date: end, held_end: "", portion: coercePortion(form.portion, form.start_date, end) };
}

/** Length changed by the person. */
export function withPortion(form: TLeaveForm, portion: TLeavePortion): TLeaveForm {
  const end = portion === "hours" || form.end_date < form.start_date ? form.start_date : form.end_date;
  return { ...form, end_date: end, held_end: "", portion: coercePortion(portion, form.start_date, end) };
}

/** A CSV file's text, or null when it is not UTF-8. A byte order mark is dropped. */
export function decodeCsv(bytes: ArrayBuffer): string | null {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

/** The dates to send: hours are always for one day, the first one. */
const leaveEndDate = (form: TLeaveForm): string => (form.portion === "hours" ? form.start_date : form.end_date);

export function validateLeaveForm(form: TLeaveForm, { requirePerson = true } = {}): TLeaveFormErrors {
  const errors: TLeaveFormErrors = {};
  const end = leaveEndDate(form);
  if (requirePerson && !form.user_id) errors.user_id = "Pick a person.";
  if (!isIsoDate(form.start_date))
    errors.start_date = form.portion === "hours" ? "Pick a date." : "Pick the First day.";
  else if (!isLeaveYear(form.start_date)) errors.start_date = "Pick a date between 2000 and 2100.";
  if (!isIsoDate(end)) errors.end_date = "Pick the Last day.";
  else if (!isLeaveYear(end)) errors.end_date = "Pick a date between 2000 and 2100.";
  if (!errors.start_date && !errors.end_date) {
    if (end < form.start_date) errors.end_date = "Last day can't be before First day.";
    else if (form.portion === "half" && !halfDayAllowed(form.start_date, end)) {
      errors.portion = "A half day can only cover a single day.";
    }
  }
  if (form.portion === "hours" && !(form.minutes > 0 && form.minutes % LEAVE_STEP_MINUTES === 0)) {
    errors.minutes = "Choose the hours in steps of 30 minutes.";
  }
  return errors;
}

export function toLeavePayload(form: TLeaveForm): TLeavePayload {
  return {
    user_id: form.user_id,
    start_date: form.start_date,
    end_date: leaveEndDate(form),
    portion: form.portion,
    minutes: form.portion === "hours" ? form.minutes : null,
    leave_type: form.leave_type,
    note: form.note.trim(),
  };
}

export type THolidayForm = { date: string; name: string; portion: TDayPortion };
export type THolidayFormErrors = Partial<Record<"date" | "name", string>>;

export function validateHolidayForm(form: THolidayForm): THolidayFormErrors {
  const errors: THolidayFormErrors = {};
  if (!isIsoDate(form.date)) errors.date = "Pick a date.";
  if (!form.name.trim()) errors.name = "Give the holiday a name.";
  else if (form.name.trim().length > 255) errors.name = "Keep the name under 255 characters.";
  return errors;
}

export function validateCalendarName(name: string, existing: THolidayCalendar[], ignoreId?: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return "Give the list a name.";
  if (trimmed.length > 255) return "Keep the name under 255 characters.";
  const clash = existing.some((c) => c.id !== ignoreId && c.name.trim().toLowerCase() === trimmed.toLowerCase());
  return clash ? "A holiday list with that name already exists." : null;
}

/** Years offered by the holiday year picker: a window around the current year (and the selected one). */
export function yearOptions(currentYear: number, selected?: number, back = 2, forward = 3): number[] {
  const years: number[] = [];
  for (let y = currentYear - back; y <= currentYear + forward; y += 1) years.push(y);
  if (selected && !years.includes(selected)) {
    if (selected < years[0]) years.unshift(selected);
    else years.push(selected);
  }
  return years;
}

export function yearOfDate(date: string): number {
  return Number(date.slice(0, 4));
}

/** First day of a year, a sensible default for the "add holiday" date box. */
export function defaultHolidayDate(year: number, today: string): string {
  return yearOfDate(today) === year ? today : `${year}-01-01`;
}

/** "Workspace default (UK)" / "Workspace default (none yet)". */
export function defaultOptionLabel(calendars: THolidayCalendar[]): string {
  const def = calendars.find((c) => c.is_default);
  return def ? `Workspace default (${def.name})` : "Workspace default (none yet)";
}

/** Select value for a member: "" means "use the default". A stale id (list deleted) also falls back to "". */
export function calendarSelectValue(calendarId: string | null, calendars: THolidayCalendar[]): string {
  return calendarId && calendars.some((c) => c.id === calendarId) ? calendarId : "";
}

// ---- Days off (timesheet markers, report column) ----

/** Short marker for a day header: "Holiday", "Leave", "Leave, 2h", "½ day off"... */
export function dayOffText(off: TDayOff): string {
  if (off.portion === "hours") return `Leave, ${formatLoggedMinutes(off.minutes ?? 0)}`;
  if (off.portion === "half") {
    // half a day off plus some hours of leave
    const extra = off.minutes ? ` + ${formatLoggedMinutes(off.minutes)}` : "";
    if (off.kind === "holiday") return `½ day holiday${extra}`;
    if (off.kind === "leave") return `½ day${extra} leave`;
    return extra ? `½ day holiday${extra} leave` : "½ day off";
  }
  if (off.kind === "holiday") return "Holiday";
  if (off.kind === "leave") return "Leave";
  return "Holiday + leave";
}

/** Hover text for the marker: the label the server built, plus the amount. */
export function dayOffTooltip(off: TDayOff): string {
  if (off.portion === "full") return `${off.label} (full day)`;
  const hours = off.minutes ? formatLoggedMinutes(off.minutes) : "";
  if (off.portion === "hours") return `${off.label} (${hours || "hours"})`;
  return `${off.label} (half day${hours ? ` + ${hours}` : ""})`;
}

/** Whole and half days off: a full day is 1, a half day 0.5. Hours of leave are counted apart. */
export function daysOffTotal(daysOff: TDayOff[] | undefined): number {
  return (daysOff ?? []).reduce((sum, d) => sum + (d.portion === "half" ? 0.5 : d.portion === "full" ? 1 : 0), 0);
}

/** Minutes of hourly leave, on days that are not already a full day off. */
export function leaveMinutesTotal(daysOff: TDayOff[] | undefined): number {
  return (daysOff ?? []).reduce((sum, d) => sum + (d.portion === "full" ? 0 : (d.minutes ?? 0)), 0);
}

/** "–" when none, otherwise "2", "1.5", "2h" or "1.5 + 2h". */
export function formatDaysOff(daysOff: TDayOff[] | undefined): string {
  const total = daysOffTotal(daysOff);
  const minutes = leaveMinutesTotal(daysOff);
  const parts: string[] = [];
  if (total > 0) parts.push(Number.isInteger(total) ? String(total) : total.toFixed(1));
  if (minutes > 0) parts.push(formatLoggedMinutes(minutes));
  return parts.join(" + ") || "–";
}

/** One line per day for a tooltip: "Oct 7: Diwali (half day)". */
export function describeDaysOff(daysOff: TDayOff[] | undefined): string {
  return (daysOff ?? []).map((d) => `${shortDate(d.date)}: ${dayOffTooltip(d)}`).join("\n");
}

/** Hint under the Expected tile: "incl. 8.0 h off", or null when nothing was taken off. */
export function offHint(offMinutes: number | null | undefined): string | null {
  return offMinutes && offMinutes > 0 ? `incl. ${formatHours(offMinutes)} off` : null;
}

/** "Oct 7 – Oct 9", or "Oct 7" for one day. */
export function leaveSpan(start: string, end: string): string {
  return dateSpan(start, end);
}

/** "Oct 7", or "Oct 7 – Oct 9, 2027" when the dates are not in the current year. */
export function leaveDates(start: string, end: string, today: string = todayIso()): string {
  const span = dateSpan(start, end);
  const year = end.slice(0, 4);
  return year === today.slice(0, 4) ? span : `${span}, ${year}`;
}

/** The browser's local date as YYYY-MM-DD, for defaults in date boxes (the server stays the authority). */
export function todayIso(now: Date = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}
