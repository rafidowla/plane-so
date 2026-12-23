/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: time-tracking-v2 holidays/leave (PSR-122) — per-person leave entered by workspace admins (no
// approval flow here; requests are reviewed in Approvals). Leave lowers Expected hours; it never blocks logging time.
import { useMemo, useState, type SetStateAction } from "react";
import { Button } from "@makeplane/propel/components/button";
import { Loader } from "@plane/blocks/skeleton";
import { setToast } from "@plane/blocks/toast";
import { cn } from "@plane/utils";
import { timeTrackingService } from "@/plane-web/services/time-tracking.service";
import { LeaveFields } from "../leave/leave-fields";
import { refreshLeaveData } from "../leave/leave-keys";
import { DeleteButton, ErrorLine, SectionHeader, TD_CLASS, TH_CLASS, inputClass } from "./holiday-controls";
import { useLeave } from "./holiday-data";
import {
  emptyLeaveForm,
  halfDayAllowed,
  hasServerAnswer,
  holidayErrorMessage,
  leaveAmountLabel,
  leaveDates,
  leaveTypeLabel,
  todayIso,
  toLeavePayload,
  validateLeaveForm,
  type TLeaveForm,
} from "./holidays-utils";
import { useTrackingMembers } from "./members";
import { useTimeSettingsReadOnly } from "./read-only";
import type { TLeave } from "./types";

type TPerson = { user_id: string; display_name: string; tracked: boolean };

/** Admins and members (role 15+) can take leave; guests can't. Tracked people first, then by name. */
function usePeople(workspaceSlug: string): TPerson[] {
  const { data } = useTrackingMembers(workspaceSlug);
  return useMemo(
    () =>
      (data?.members ?? [])
        .filter((m) => m.role >= 15)
        .map((m) => ({ user_id: m.user_id, display_name: m.display_name, tracked: m.is_tracked }))
        .sort((a, b) => Number(b.tracked) - Number(a.tracked) || a.display_name.localeCompare(b.display_name)),
    [data]
  );
}

type TFormProps = {
  initial: TLeaveForm;
  people: TPerson[];
  submitLabel: string;
  testId: string;
  busy: boolean;
  serverError: string | null;
  /** the form changed or was sent again: an earlier server error no longer applies */
  onEdit: () => void;
  onSubmit: (form: TLeaveForm) => void;
  onCancel?: () => void;
};

function LeaveForm(props: TFormProps) {
  const { initial, people, submitLabel, testId, busy, serverError, onEdit, onSubmit, onCancel } = props;
  const [form, setForm] = useState<TLeaveForm>(initial);
  const change = (next: SetStateAction<TLeaveForm>) => {
    setForm(next);
    onEdit();
  };
  const [touched, setTouched] = useState(false);
  const errors = validateLeaveForm(form);
  const halfOk = halfDayAllowed(form.start_date, form.portion === "hours" ? form.start_date : form.end_date);
  const firstError = errors.user_id ?? errors.start_date ?? errors.end_date ?? errors.portion ?? errors.minutes;

  return (
    <form
      className="flex flex-col gap-1"
      data-testid={testId}
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        setTouched(true);
        onEdit();
        if (Object.keys(errors).length === 0) onSubmit(form);
      }}
    >
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Person"
          data-testid={`${testId}-person`}
          value={form.user_id}
          onChange={(e) => change((f) => ({ ...f, user_id: e.target.value }))}
          className={inputClass(touched && Boolean(errors.user_id))}
        >
          <option value="">Pick a person</option>
          {people.map((p) => (
            <option key={p.user_id} value={p.user_id}>
              {p.display_name}
              {p.tracked ? "" : " (not tracked)"}
            </option>
          ))}
        </select>
        <LeaveFields form={form} onChange={change} errors={touched ? errors : {}} testId={testId} layout="inline" />
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          type="submit"
          label={submitLabel}
          loading={busy}
          disabled={busy}
          data-testid={`${testId}-submit`}
        />
        {onCancel && (
          <button type="button" className="text-xs text-tertiary hover:underline" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
      {!halfOk && <span className="text-xs text-tertiary">Half days are for a single day.</span>}
      <ErrorLine message={serverError ?? (touched ? firstError : null)} testId={`${testId}-error`} />
    </form>
  );
}

const toForm = (leave: TLeave): TLeaveForm => ({
  user_id: leave.user_id,
  start_date: leave.start_date,
  end_date: leave.end_date,
  chosen_end: leave.end_date === leave.start_date ? "" : leave.end_date,
  portion: leave.portion,
  minutes: leave.minutes ?? 60,
  leave_type: leave.leave_type ?? "other",
  note: leave.note,
});

function LeaveRow({ workspaceSlug, leave, people }: { workspaceSlug: string; leave: TLeave; people: TPerson[] }) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const readOnly = useTimeSettingsReadOnly(); // FORK: PSR-125

  const save = async (form: TLeaveForm) => {
    setBusy(true);
    try {
      await timeTrackingService.updateLeave(workspaceSlug, leave.id, toLeavePayload(form));
      await refreshLeaveData(workspaceSlug);
      setEditing(false);
      setError(null);
    } catch (err) {
      setError(
        hasServerAnswer(err)
          ? holidayErrorMessage(err)
          : "We could not confirm that this was saved. Check the leave list before you save it again."
      );
      void refreshLeaveData(workspaceSlug);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    try {
      await timeTrackingService.deleteLeave(workspaceSlug, leave.id);
      await refreshLeaveData(workspaceSlug);
    } catch (err) {
      setToast({ type: "error", title: "Couldn't delete the leave", message: holidayErrorMessage(err) });
    }
  };

  if (editing && !readOnly) {
    return (
      <tr className="border-t border-subtle" data-testid="leave-row" data-editing>
        <td colSpan={6} className="px-3 py-2">
          <LeaveForm
            initial={toForm(leave)}
            people={people}
            submitLabel="Save"
            testId="leave-edit"
            busy={busy}
            serverError={error}
            onEdit={() => setError(null)}
            onSubmit={save}
            onCancel={() => {
              setEditing(false);
              setError(null);
            }}
          />
        </td>
      </tr>
    );
  }
  return (
    <tr className="border-t border-subtle" data-testid="leave-row" data-user-id={leave.user_id}>
      <td className={TD_CLASS}>{leave.display_name}</td>
      <td className={cn(TD_CLASS, "tabular-nums")} title={`${leave.start_date} to ${leave.end_date}`}>
        {leaveDates(leave.start_date, leave.end_date)}
      </td>
      <td className={TD_CLASS}>{leaveTypeLabel(leave.leave_type)}</td>
      <td className={TD_CLASS}>{leaveAmountLabel(leave)}</td>
      <td className={cn(TD_CLASS, "text-secondary")}>{leave.note || "–"}</td>
      <td className="px-3 py-2">
        {!readOnly && (
          <span className="flex items-center justify-end gap-3">
            <button
              type="button"
              className="text-xs text-accent-primary hover:underline"
              data-testid="leave-edit-open"
              onClick={() => setEditing(true)}
            >
              Edit
            </button>
            <DeleteButton label={`Delete leave for ${leave.display_name}`} testId="leave-delete" onConfirm={remove} />
          </span>
        )}
      </td>
    </tr>
  );
}

export function LeaveSettings({ workspaceSlug }: { workspaceSlug: string }) {
  const { data, error, isLoading } = useLeave(workspaceSlug);
  const people = usePeople(workspaceSlug);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // bump to reset the add form after a save
  const [formKey, setFormKey] = useState(0);
  const readOnly = useTimeSettingsReadOnly(); // FORK: PSR-125

  const add = async (form: TLeaveForm) => {
    setBusy(true);
    try {
      await timeTrackingService.createLeave(workspaceSlug, toLeavePayload(form));
      await refreshLeaveData(workspaceSlug);
      setFormError(null);
      setFormKey((k) => k + 1);
      setToast({ type: "success", title: "Leave added" });
    } catch (err) {
      setFormError(
        hasServerAnswer(err)
          ? holidayErrorMessage(err)
          : "We could not confirm that this was saved. Check the leave list before you add it again."
      );
      void refreshLeaveData(workspaceSlug);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="flex flex-col gap-4" data-testid="settings-leave">
      <SectionHeader
        title="Leave"
        hint="Time off for one person, entered by an admin. It lowers that person's expected hours on working days; a day that is also a holiday still counts once. Requests from members are reviewed in Approvals."
      />
      {!readOnly && (
        <LeaveForm
          key={formKey}
          initial={{ ...emptyLeaveForm(todayIso()), leave_type: "other" }}
          people={people}
          submitLabel="Add leave"
          testId="leave-new"
          busy={busy}
          serverError={formError}
          onEdit={() => setFormError(null)}
          onSubmit={add}
        />
      )}
      {error && !data ? (
        <ErrorLine message={holidayErrorMessage(error, "Couldn't load leave.")} />
      ) : isLoading || !data ? (
        <Loader className="space-y-3">
          <Loader.Item height="40px" />
          <Loader.Item height="40px" />
        </Loader>
      ) : data.length === 0 ? (
        <p className="text-sm text-tertiary" data-testid="leave-empty">
          No leave entered yet.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-subtle bg-surface-1">
          <table className="w-full" data-testid="leave-table">
            <thead>
              <tr>
                <th className={TH_CLASS}>Person</th>
                <th className={TH_CLASS}>Dates</th>
                <th className={TH_CLASS}>Type</th>
                <th className={TH_CLASS}>Length</th>
                <th className={TH_CLASS}>Note</th>
                <th className={TH_CLASS} />
              </tr>
            </thead>
            <tbody>
              {data.map((l) => (
                <LeaveRow key={l.id} workspaceSlug={workspaceSlug} leave={l} people={people} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
