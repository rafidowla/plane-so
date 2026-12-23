/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — the Leave view of Approvals (workspace admins only). The server never lists your own leave here.
import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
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
import { Loader } from "@plane/blocks/skeleton";
import { setToast } from "@plane/blocks/toast";
import { cn } from "@plane/utils";
import { useWorkspace } from "@/hooks/store/use-workspace";
import { timeTrackingService } from "@/plane-web/services/time-tracking.service";
import { StatusBadge } from "../requests/status-badge";
import { ErrorLine } from "../settings/holiday-controls";
import { holidayErrorMessage, leaveAmountLabel, leaveDates, leaveTypeLabel } from "../settings/holidays-utils";
import type { TLeave, TLeaveStatus } from "../settings/types";
import { LEAVE_REVIEW_KEY, refreshLeaveData } from "./leave-keys";
import { revealElement } from "./reveal";

const PAGE = 50;
const MAX = 200;

type TView = "pending" | "reviewed";
const VIEWS: { key: TView; label: string; statuses: TLeaveStatus[] }[] = [
  { key: "pending", label: "Pending", statuses: ["pending"] },
  { key: "reviewed", label: "Reviewed", statuses: ["approved", "rejected", "withdrawn"] },
];

type TDecision = { leave: TLeave; action: "approve" | "reject" };

const summary = (leave: TLeave) =>
  `${leaveDates(leave.start_date, leave.end_date)} · ${leaveAmountLabel(leave)} · ${leaveTypeLabel(leave.leave_type)}`;

/** The server lists oldest first. Pending keeps that order; reviewed shows the newest ones first. */
async function fetchReviewList(workspaceSlug: string, view: TView, limit: number) {
  const status = VIEWS.find((v) => v.key === view)!.statuses;
  const params = { scope: "review" as const, status, limit };
  const first = await timeTrackingService.getLeaveRequests(workspaceSlug, params);
  if (view === "pending") return first;
  const newest =
    first.count > limit
      ? await timeTrackingService.getLeaveRequests(workspaceSlug, { ...params, offset: first.count - limit })
      : first;
  // oxlint-disable-next-line unicorn/no-array-reverse -- a copy; this TS lib has no toReversed
  return { ...newest, results: [...newest.results].reverse() };
}

function LeaveReviewDialog({
  workspaceSlug,
  decision,
  onClose,
}: {
  workspaceSlug: string;
  decision: TDecision;
  onClose: () => void;
}) {
  const { leave, action } = decision;
  const approve = action === "approve";
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ code?: string; message: string } | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await timeTrackingService.reviewLeave(workspaceSlug, leave.id, { action, note: note.trim() });
      await refreshLeaveData(workspaceSlug);
      setToast({ type: "success", title: approve ? "Leave approved" : "Leave rejected" });
      onClose();
    } catch (err) {
      const code = (err as { code?: string } | undefined)?.code;
      // "not_a_member": the server's sentence also says that the request can be rejected
      setError({ code, message: holidayErrorMessage(err, "Couldn't save.", code === "not_a_member") });
      setBusy(false);
      // someone else may have acted first: show the current list behind the dialog
      await refreshLeaveData(workspaceSlug);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent size="sm" data-prevent-outside-click>
        <form
          className="flex min-h-0 flex-1 flex-col"
          data-testid="leave-review-dialog"
          data-action={action}
          onSubmit={(e) => {
            e.preventDefault();
            if (!busy) void submit();
          }}
        >
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{approve ? "Approve leave" : "Reject leave"}</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <DialogBody tabIndex={0}>
              <div className="flex flex-col gap-3">
                <div className="text-sm rounded-md border border-subtle bg-layer-1 px-3 py-2">
                  <p className="font-medium text-primary">{leave.display_name}</p>
                  <p className="text-secondary">{summary(leave)}</p>
                </div>
                <label className="flex flex-col gap-1">
                  <span className="text-xs font-medium text-secondary">Note (optional)</span>
                  <textarea
                    data-testid="leave-review-note"
                    rows={3}
                    maxLength={500}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    className="text-sm w-full resize-none rounded-md border border-subtle bg-transparent px-3 py-2 outline-none focus:border-accent-strong"
                  />
                  <span className="text-xs text-tertiary">{leave.display_name} can read this note.</span>
                </label>
                {error && (
                  <div
                    key={error.message}
                    ref={revealElement}
                    role="alert"
                    data-testid="leave-review-error"
                    data-code={error.code}
                    className="text-sm rounded-md border border-danger-subtle bg-danger-subtle px-3 py-2 text-danger-primary"
                  >
                    {error.message}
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
              variant={approve ? "primary" : "danger"}
              size="md"
              stretch="auto"
              label={approve ? "Approve" : "Reject"}
              type="submit"
              loading={busy}
              disabled={busy}
              data-testid="leave-review-submit"
            />
          </DialogActions>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export const LeaveApprovals = observer(function LeaveApprovals() {
  const { currentWorkspace } = useWorkspace();
  const workspaceSlug = currentWorkspace?.slug ?? "";
  const [view, setView] = useState<TView>("pending");
  const [limit, setLimit] = useState(PAGE);
  const [decision, setDecision] = useState<TDecision | null>(null);
  const { data, error, isLoading, mutate } = useSWR(
    workspaceSlug ? `${LEAVE_REVIEW_KEY(workspaceSlug)}_${view}_${limit}` : null,
    () => fetchReviewList(workspaceSlug, view, limit)
  );

  if (!workspaceSlug) return null;
  const rows = data?.results ?? [];

  return (
    <div className="flex flex-col gap-3 px-4 py-4" data-testid="leave-approvals">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-16 font-semibold text-primary">Leave requests</h2>
        <div className="flex items-center gap-1 rounded-md bg-layer-1 p-0.5" role="tablist" aria-label="Leave status">
          {VIEWS.map((v) => (
            <button
              key={v.key}
              type="button"
              role="tab"
              aria-selected={view === v.key}
              data-testid={`leave-view-${v.key}`}
              onClick={() => {
                setView(v.key);
                setLimit(PAGE);
              }}
              className={cn(
                "text-sm rounded px-3 py-1 text-secondary",
                view === v.key && "bg-surface-1 font-medium text-primary shadow-raised-100"
              )}
            >
              {v.label}
            </button>
          ))}
        </div>
      </div>

      {error && !data ? (
        <div className="flex flex-wrap items-center gap-3">
          <ErrorLine message={holidayErrorMessage(error, "Couldn't load leave requests.")} />
          <Button variant="secondary" size="sm" stretch="auto" label="Try again" onClick={() => void mutate()} />
        </div>
      ) : isLoading || !data ? (
        <Loader className="space-y-3">
          <Loader.Item height="56px" />
          <Loader.Item height="56px" />
        </Loader>
      ) : rows.length === 0 ? (
        <p className="text-sm py-6 text-center text-tertiary" data-testid="leave-approvals-empty">
          {view === "pending" ? "No leave is waiting for review." : "No reviewed leave yet."}
        </p>
      ) : (
        <ul className="rounded-lg border border-subtle bg-surface-1" data-testid="leave-approvals-list">
          {rows.map((leave) => (
            <li
              key={leave.id}
              className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle px-3 py-3 last:border-b-0"
              data-testid="leave-review-row"
              data-leave-id={leave.id}
              data-status={leave.status}
            >
              <div className="flex min-w-0 flex-col gap-0.5">
                <p className="text-sm font-medium text-primary">{leave.display_name}</p>
                <p className="text-sm text-secondary tabular-nums">{summary(leave)}</p>
                {leave.note && <p className="text-xs break-words text-tertiary">Note: {leave.note}</p>}
                {leave.review_note && (
                  <p className="text-xs break-words text-tertiary">
                    {leave.reviewed_by_name ? `${leave.reviewed_by_name}: ` : "Reviewer: "}
                    {leave.review_note}
                  </p>
                )}
              </div>
              {leave.status === "pending" ? (
                leave.can_review && (
                  <div className="flex items-center gap-2">
                    <Button
                      variant="primary"
                      size="sm"
                      stretch="auto"
                      label="Approve"
                      aria-label={`Approve leave for ${leave.display_name}`}
                      data-testid="leave-approve"
                      onClick={() => setDecision({ leave, action: "approve" })}
                    />
                    <Button
                      variant="secondary"
                      size="sm"
                      stretch="auto"
                      label="Reject"
                      aria-label={`Reject leave for ${leave.display_name}`}
                      data-testid="leave-reject"
                      onClick={() => setDecision({ leave, action: "reject" })}
                    />
                  </div>
                )
              ) : (
                <StatusBadge status={leave.status} />
              )}
            </li>
          ))}
        </ul>
      )}

      {data && data.count > rows.length && limit < MAX && (
        <div className="flex justify-center">
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            label="Show more"
            onClick={() => setLimit((l) => Math.min(l + PAGE, MAX))}
          />
        </div>
      )}

      {decision && (
        <LeaveReviewDialog workspaceSlug={workspaceSlug} decision={decision} onClose={() => setDecision(null)} />
      )}
    </div>
  );
});
