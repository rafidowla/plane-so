/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — "Request leave": always for the signed-in person. The server checks overlaps, the work time
// on the day and locked weeks; its refusal is shown in the dialog.
import { useState } from "react";
import { Button } from "@makeplane/propel/components/button";
import {
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { setToast } from "@plane/blocks/toast";
import { timeTrackingService } from "@/plane-web/services/time-tracking.service";
import {
  emptyLeaveForm,
  endFirstDayEdit,
  hasServerAnswer,
  ownLeaveErrorMessage,
  todayIso,
  toLeavePayload,
  validateLeaveForm,
  type TLeaveForm,
} from "../settings/holidays-utils";
import { LeaveFields } from "./leave-fields";
import { refreshLeaveData } from "./leave-keys";
import { revealElement } from "./reveal";

type Props = { workspaceSlug: string; approvalHint: string; onClose: () => void };

export function LeaveRequestDialog({ workspaceSlug, approvalHint, onClose }: Props) {
  const [form, setForm] = useState<TLeaveForm>(() => emptyLeaveForm(todayIso()));
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [serverError, setServerError] = useState<{ code?: string; message: string } | null>(null);
  const errors = validateLeaveForm(form, { requirePerson: false });
  const firstError = errors.start_date ?? errors.end_date ?? errors.portion ?? errors.minutes;
  const shownError = serverError?.message ?? (touched ? firstError : undefined);

  const submit = async () => {
    setTouched(true);
    setForm(endFirstDayEdit);
    if (Object.keys(errors).length > 0 || busy) return;
    setBusy(true);
    setServerError(null);
    try {
      const { user_id: _self, ...payload } = toLeavePayload(form);
      await timeTrackingService.requestLeave(workspaceSlug, payload);
      await refreshLeaveData(workspaceSlug);
      setToast({ type: "success", title: "Leave request sent", message: approvalHint });
      onClose();
    } catch (err) {
      const message = hasServerAnswer(err)
        ? ownLeaveErrorMessage(err)
        : "We could not confirm that this was saved. Check your leave list before you send it again.";
      setServerError({ code: (err as { code?: string } | undefined)?.code, message });
      setBusy(false);
      // the request may have been saved: show what the server has now
      void refreshLeaveData(workspaceSlug);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent size="sm" data-prevent-outside-click>
        <form
          className="flex min-h-0 flex-1 flex-col"
          data-testid="leave-request-dialog"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>Request leave</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <DialogBody tabIndex={0}>
              <div className="flex flex-col gap-3">
                <p className="text-sm text-secondary">{approvalHint}</p>
                <LeaveFields
                  form={form}
                  onChange={(next) => {
                    setForm(next);
                    setServerError(null);
                  }}
                  errors={touched ? errors : {}}
                  testId="leave-request"
                  layout="stacked"
                />
                {shownError && (
                  <div
                    key={shownError}
                    ref={revealElement}
                    role="alert"
                    data-testid="leave-request-error"
                    data-code={serverError?.code}
                    className="text-sm rounded-md border border-danger-subtle bg-danger-subtle px-3 py-2 text-danger-primary"
                  >
                    {shownError}
                  </div>
                )}
              </div>
            </DialogBody>
          </DialogMain>
          <DialogActions>
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              label="Cancel"
              type="button"
              disabled={busy}
              onClick={onClose}
            />
            <Button
              variant="primary"
              size="md"
              stretch="auto"
              label="Send request"
              type="submit"
              loading={busy}
              disabled={busy}
              data-testid="leave-request-submit"
            />
          </DialogActions>
        </form>
      </DialogContent>
    </Dialog>
  );
}
