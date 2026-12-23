/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — "My leave": your own leave and requests, "Request leave", and Withdraw while it is allowed.
import { useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { Button } from "@makeplane/propel/components/button";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { Loader } from "@plane/blocks/skeleton";
import { setToast } from "@plane/blocks/toast";
import { useWorkspace } from "@/hooks/store/use-workspace";
import { useUserPermissions } from "@/hooks/store/user";
import { timeTrackingService } from "@/plane-web/services/time-tracking.service";
import { StatusBadge } from "../requests/status-badge";
import { ErrorLine } from "../settings/holiday-controls";
import { leaveAmountLabel, leaveDates, leaveTypeLabel, ownLeaveErrorMessage } from "../settings/holidays-utils";
import type { TLeave } from "../settings/types";
import { MY_LEAVE_KEY, refreshLeaveData } from "./leave-keys";
import { LeaveRequestDialog } from "./request-dialog";

const PAGE = 50;
const MAX = 200;

function MyLeaveRow({ workspaceSlug, leave }: { workspaceSlug: string; leave: TLeave }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const dates = leaveDates(leave.start_date, leave.end_date);
  const confirmRef = useRef<HTMLDivElement>(null);

  // keyboard users stay on the question after pressing "Withdraw"
  useEffect(() => {
    if (confirming) confirmRef.current?.querySelector("button")?.focus();
  }, [confirming]);

  const withdraw = async () => {
    setBusy(true);
    try {
      await timeTrackingService.withdrawLeave(workspaceSlug, leave.id);
      setToast({ type: "success", title: "Leave withdrawn" });
    } catch (err) {
      setToast({ type: "error", title: "Couldn't withdraw the leave", message: ownLeaveErrorMessage(err) });
    }
    await refreshLeaveData(workspaceSlug);
    setConfirming(false);
    setBusy(false);
  };

  return (
    <li
      className="flex flex-col gap-1 border-b border-subtle px-3 py-3 last:border-b-0"
      data-testid="my-leave-row"
      data-leave-id={leave.id}
      data-status={leave.status}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm flex flex-wrap items-center gap-x-2 text-primary">
          <span className="font-medium tabular-nums">{dates}</span>
          <span className="text-secondary tabular-nums">{leaveAmountLabel(leave)}</span>
          <span className="text-secondary">{leaveTypeLabel(leave.leave_type)}</span>
        </p>
        <StatusBadge status={leave.status} />
      </div>
      {leave.note && (
        <p className="text-xs break-words text-tertiary">
          {leave.created_by === leave.user_id ? "Your note:" : "Note:"} {leave.note}
        </p>
      )}
      {leave.review_note && (
        <p className="text-xs break-words text-secondary" data-testid="my-leave-review-note">
          {leave.reviewed_by_name ? `Note from ${leave.reviewed_by_name}: ` : "Reviewer's note: "}
          {leave.review_note}
        </p>
      )}
      {leave.withdraw_locked && (
        <p className="text-xs text-secondary" data-testid="my-leave-withdraw-locked">
          You cannot withdraw this leave because the timesheet for that week is approved.
        </p>
      )}
      {leave.can_withdraw &&
        (confirming ? (
          <div
            ref={confirmRef}
            className="flex flex-wrap items-center gap-2"
            role="group"
            aria-label={`Withdraw leave for ${dates}`}
          >
            <span className="text-xs text-secondary">Withdraw this leave?</span>
            <Button
              variant="danger"
              size="sm"
              stretch="auto"
              label="Yes, withdraw"
              loading={busy}
              disabled={busy}
              data-testid="my-leave-withdraw-confirm"
              onClick={() => void withdraw()}
            />
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label="Keep it"
              disabled={busy}
              data-testid="my-leave-withdraw-cancel"
              onClick={() => setConfirming(false)}
            />
          </div>
        ) : (
          <button
            type="button"
            className="text-xs self-start text-accent-primary hover:underline"
            aria-label={`Withdraw leave for ${dates}`}
            data-testid="my-leave-withdraw"
            onClick={() => setConfirming(true)}
          >
            Withdraw
          </button>
        ))}
    </li>
  );
}

export const MyLeaveTab = observer(function MyLeaveTab() {
  const { currentWorkspace } = useWorkspace();
  const { allowPermissions } = useUserPermissions();
  const workspaceSlug = currentWorkspace?.slug ?? "";
  const [limit, setLimit] = useState(PAGE);
  const [requesting, setRequesting] = useState(false);
  const { data, error, isLoading, mutate } = useSWR(
    workspaceSlug ? `${MY_LEAVE_KEY(workspaceSlug)}_${limit}` : null,
    () => timeTrackingService.getLeaveRequests(workspaceSlug, { scope: "mine", limit }),
    { keepPreviousData: true }
  );

  if (!workspaceSlug) return null;

  const isAdmin = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.WORKSPACE);
  const approvalHint = `${isAdmin ? "Another" : "A"} workspace admin must approve your leave before it counts.`;
  const rows = data?.results ?? [];

  return (
    <div className="flex flex-col gap-3 px-4 py-4" data-testid="my-leave">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-col gap-0.5">
          <h2 className="text-16 font-semibold text-primary">My leave</h2>
          <p className="text-sm text-tertiary">{approvalHint}</p>
        </div>
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label="Request leave"
          data-testid="my-leave-request"
          onClick={() => setRequesting(true)}
        />
      </div>

      {error && !data ? (
        <div className="flex flex-wrap items-center gap-3">
          <ErrorLine message={ownLeaveErrorMessage(error, "Couldn't load your leave.")} testId="my-leave-error" />
          <Button variant="secondary" size="sm" stretch="auto" label="Try again" onClick={() => void mutate()} />
        </div>
      ) : isLoading || !data ? (
        <Loader className="space-y-3">
          <Loader.Item height="48px" />
          <Loader.Item height="48px" />
        </Loader>
      ) : rows.length === 0 ? (
        <p className="text-sm py-6 text-center text-tertiary" data-testid="my-leave-empty">
          You have no leave yet. Select Request leave to ask for time off.
        </p>
      ) : (
        <ul className="rounded-lg border border-subtle bg-surface-1" data-testid="my-leave-list">
          {rows.map((leave) => (
            <MyLeaveRow key={leave.id} workspaceSlug={workspaceSlug} leave={leave} />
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

      {requesting && (
        <LeaveRequestDialog
          workspaceSlug={workspaceSlug}
          approvalHint={approvalHint}
          onClose={() => setRequesting(false)}
        />
      )}
    </div>
  );
});
