/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: time-tracking-v2 holidays/leave (PSR-122) — shapes of the holiday-calendar, holiday and leave
// endpoints under `time/`, and the `TDayOff` marker that reports and the timesheet carry.

export type TDayPortion = "full" | "half";

/** FORK: PSR Push 3 — leave can also be a number of hours. Holidays stay full or half. */
export type TLeavePortion = TDayPortion | "hours";
export type TLeaveType = "vacation" | "sick" | "personal" | "other";
export type TLeaveStatus = "pending" | "approved" | "rejected" | "withdrawn";

/**
 * A working day that is (partly) off. `portion` is the combined result ("hours": only hours of leave);
 * `minutes` are the leave hours on that day, if any; `label` is ready to show.
 */
export type TDayOff = {
  date: string;
  kind: "holiday" | "leave" | "both";
  portion: TLeavePortion;
  minutes: number | null;
  label: string;
};

export type THolidayCalendar = {
  id: string;
  name: string;
  is_default: boolean;
  member_count: number;
};

export type THolidayCalendarPatch = { name?: string; is_default?: boolean };

export type THoliday = {
  id: string;
  date: string; // YYYY-MM-DD
  name: string;
  portion: TDayPortion;
};

export type THolidayPayload = { date: string; name: string; portion: TDayPortion };

export type TLeave = {
  id: string;
  user_id: string;
  display_name: string;
  start_date: string;
  end_date: string;
  portion: TLeavePortion;
  /** only for `portion: "hours"` */
  minutes: number | null;
  /** empty for people who may not see it */
  leave_type: TLeaveType | null;
  note: string;
  status: TLeaveStatus;
  requested_by: string | null;
  reviewed_by: string | null;
  reviewed_by_name: string | null;
  reviewed_at: string | null;
  review_note: string;
  created_by: string;
  created_at: string;
  can_review: boolean;
  can_withdraw: boolean;
  /** own leave only: it has not started, but its week's timesheet is approved, so it cannot be withdrawn */
  withdraw_locked?: boolean;
};

export type TLeavePayload = {
  user_id: string;
  start_date: string;
  end_date: string;
  portion: TLeavePortion;
  minutes: number | null;
  leave_type: TLeaveType;
  note: string;
};

/** A request is always for the signed-in person, so it carries no user id. */
export type TLeaveRequestPayload = Omit<TLeavePayload, "user_id">;

export type TLeaveRequestList = { count: number; pending_count: number; results: TLeave[] };

export type TLeaveRequestParams = {
  scope: "mine" | "review";
  status?: TLeaveStatus[];
  limit?: number;
  offset?: number;
};

export type THolidayImportRow = { row: number; date: string; name: string; portion: TDayPortion };
export type THolidayImportError = { row: number; code: string; message: string };
export type THolidayImportResult = {
  to_add: THolidayImportRow[];
  skipped: THolidayImportRow[];
  errors: THolidayImportError[];
};

export type TLeaveParams = { user_id?: string; from?: string; to?: string };

export type THolidayCalendarAssignment = { user_id: string; calendar_id: string | null };

/** Machine-readable codes the holiday/leave endpoints answer with (body: `{ error, code }`). */
export type THolidayLeaveErrorCode =
  | "duplicate_name"
  | "default_required"
  | "default_calendar"
  | "duplicate_date"
  | "invalid_range"
  | "half_day_range"
  | "overlap"
  | "not_a_member"
  | "forbidden"
  | "exceeds_day"
  | "no_expected_time"
  | "hours_range"
  | "invalid_date"
  | "invalid_minutes"
  | "invalid_portion"
  | "invalid_leave_type"
  | "invalid_note"
  | "invalid_action"
  | "invalid_filter"
  | "forbidden_user"
  | "cannot_review_own"
  | "not_found"
  | "week_locked"
  | "already_reviewed"
  | "not_editable"
  | "not_withdrawable"
  | "invalid_confirm"
  | "invalid_csv"
  | "invalid_header"
  | "file_too_large"
  | "too_many_rows"
  | "import_has_errors"
  | "range_too_long"
  | "rate_limited";
