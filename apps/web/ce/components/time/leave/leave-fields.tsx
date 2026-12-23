/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — the leave form fields, shared by "Request leave" (labelled) and Settings > Leave (one row).
import type { ReactNode } from "react";
import { cn } from "@plane/utils";
import { inputClass } from "../settings/holiday-controls";
import {
  LEAVE_LENGTH_OPTIONS,
  LEAVE_TYPE_OPTIONS,
  coercePortion,
  halfDayAllowed,
  leaveMinuteOptions,
  type TLeaveForm,
  type TLeaveFormErrors,
} from "../settings/holidays-utils";
import type { TLeavePortion, TLeaveType } from "../settings/types";

type Props = {
  form: TLeaveForm;
  onChange: (form: TLeaveForm) => void;
  /** shown as red borders; pass an empty object before the first submit */
  errors: TLeaveFormErrors;
  testId: string;
  /** "stacked": every field has a visible label (dialog). "inline": one wrapping row (settings). */
  layout: "stacked" | "inline";
};

export function LeaveFields({ form, onChange, errors, testId, layout }: Props) {
  const stacked = layout === "stacked";
  const hours = form.portion === "hours";
  const halfOk = halfDayAllowed(form.start_date, hours ? form.start_date : form.end_date);
  const fieldClass = (invalid?: string) => cn(inputClass(Boolean(invalid)), stacked && "w-full py-1.5");

  const field = (label: string, control: ReactNode, wide = false) =>
    stacked ? (
      <label className={cn("flex min-w-0 flex-col gap-1", wide && "col-span-full")}>
        <span className="text-xs font-medium text-secondary">{label}</span>
        {control}
      </label>
    ) : (
      control
    );

  const setStart = (start: string) => {
    // hours are one day; otherwise keep a single day by default and move the last day along
    const end = !hours && form.end_date && form.end_date >= start ? form.end_date : start;
    onChange({ ...form, start_date: start, end_date: end, portion: coercePortion(form.portion, start, end) });
  };

  const setPortion = (portion: TLeavePortion) => {
    const end = portion === "hours" || form.end_date < form.start_date ? form.start_date : form.end_date;
    onChange({ ...form, end_date: end, portion: coercePortion(portion, form.start_date, end) });
  };

  return (
    <div className={stacked ? "grid grid-cols-1 gap-3 sm:grid-cols-2" : "contents"}>
      {field(
        "Type",
        <select
          aria-label="Type of leave"
          data-testid={`${testId}-type`}
          value={form.leave_type}
          onChange={(e) => onChange({ ...form, leave_type: e.target.value as TLeaveType })}
          className={fieldClass()}
        >
          {LEAVE_TYPE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      )}
      {field(
        "Length",
        <select
          aria-label="Length"
          data-testid={`${testId}-portion`}
          value={form.portion}
          onChange={(e) => setPortion(e.target.value as TLeavePortion)}
          className={fieldClass()}
        >
          {LEAVE_LENGTH_OPTIONS.map((o) => (
            <option key={o.value} value={o.value} disabled={o.value === "half" && !halfOk}>
              {o.label}
            </option>
          ))}
        </select>
      )}
      {field(
        hours ? "Date" : "First day",
        <input
          type="date"
          aria-label={hours ? "Date" : "First day"}
          data-testid={`${testId}-start`}
          value={form.start_date}
          onChange={(e) => setStart(e.target.value)}
          className={fieldClass(errors.start_date)}
        />
      )}
      {hours ? (
        field(
          "Hours",
          <select
            aria-label="Hours"
            data-testid={`${testId}-hours`}
            value={form.minutes}
            onChange={(e) => onChange({ ...form, minutes: Number(e.target.value) })}
            className={fieldClass(errors.minutes)}
          >
            {leaveMinuteOptions(form.minutes).map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        )
      ) : (
        <>
          {!stacked && <span className="text-xs text-tertiary">to</span>}
          {field(
            "Last day",
            <input
              type="date"
              aria-label="Last day"
              data-testid={`${testId}-end`}
              value={form.end_date}
              min={form.start_date || undefined}
              onChange={(e) => {
                const end = e.target.value;
                onChange({ ...form, end_date: end, portion: coercePortion(form.portion, form.start_date, end) });
              }}
              className={fieldClass(errors.end_date)}
            />
          )}
        </>
      )}
      {stacked ? (
        field(
          "Note (optional)",
          <textarea
            data-testid={`${testId}-note`}
            rows={3}
            maxLength={500}
            value={form.note}
            onChange={(e) => onChange({ ...form, note: e.target.value })}
            className={cn(fieldClass(), "resize-none")}
          />,
          true
        )
      ) : (
        <input
          type="text"
          aria-label="Note"
          data-testid={`${testId}-note`}
          placeholder="Note (optional)"
          maxLength={500}
          value={form.note}
          onChange={(e) => onChange({ ...form, note: e.target.value })}
          className={cn(inputClass(), "w-48")}
        />
      )}
    </div>
  );
}
