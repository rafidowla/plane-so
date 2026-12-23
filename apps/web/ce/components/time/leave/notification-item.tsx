/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — a leave notification has no project and no work item. It opens the screen where it can be
// acted on: a new request -> Approvals (Leave), a decision -> My leave. No work item is ever requested.
import { useState } from "react";
import { observer } from "mobx-react";
import { useRouter } from "next/navigation";
import { Avatar } from "@makeplane/propel/components/avatar";
import { ClockOutline } from "@makeplane/propel/icons";
import { Row } from "@plane/blocks/layout";
import { calculateTimeAgo, cn, getFileURL, renderFormattedDate, renderFormattedTime } from "@plane/utils";
import { NotificationOption } from "@/components/workspace-notifications/sidebar/notification-card/options";
import { useWorkspaceNotifications } from "@/hooks/store/notifications";
import { useNotification } from "@/hooks/store/notifications/use-notification";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { leaveAmountLabel, leaveDates } from "../settings/holidays-utils";
import { leaveNotificationText, leaveNotificationPath, type TLeaveNotificationData } from "./notification-utils";

type Props = { workspaceSlug: string; notificationId: string; kind: string };

export const LeaveNotificationItem = observer(function LeaveNotificationItem(props: Props) {
  const { workspaceSlug, notificationId, kind } = props;
  const { setCurrentSelectedNotificationId } = useWorkspaceNotifications();
  const { asJson: notification, markNotificationAsRead } = useNotification(notificationId);
  const { setPeekIssue } = useIssueDetail();
  const router = useRouter();
  const [isSnoozeStateModalOpen, setIsSnoozeStateModalOpen] = useState(false);
  const [customSnoozeModal, setCustomSnoozeModal] = useState(false);

  if (!workspaceSlug || !notification?.id) return <></>;

  const leave = (notification.data as { leave_request?: TLeaveNotificationData } | undefined)?.leave_request;
  const actor = notification.triggered_by_details;
  const actorName = (actor?.is_bot ? actor.first_name : actor?.display_name) || undefined;
  const isUnread = notification.read_at === null;
  const { title, note } = leaveNotificationText(kind, leave, actorName);

  const handleClick = async () => {
    if (isSnoozeStateModalOpen || customSnoozeModal) return;
    // nothing to preview: keep the list in place (at phone width a selection hides it)
    setPeekIssue(undefined);
    setCurrentSelectedNotificationId(undefined);
    if (notification.read_at === null) {
      try {
        await markNotificationAsRead(workspaceSlug);
      } catch (error) {
        console.error(error);
      }
    }
    router.push(leaveNotificationPath(workspaceSlug, kind));
  };

  return (
    <Row
      className="group relative flex cursor-pointer items-center gap-2 border-b border-subtle py-4 transition-all"
      onClick={handleClick}
      tabIndex={0}
      onKeyDown={(e: React.KeyboardEvent) => {
        if (e.key === "Enter" && e.target === e.currentTarget) void handleClick();
      }}
      data-testid="leave-notification"
      data-leave-id={leave?.id}
      data-kind={kind}
    >
      {isUnread && (
        <div className="absolute top-[50%] left-2 h-1.5 w-1.5 flex-shrink-0 rounded-full bg-accent-primary" />
      )}
      <div className="relative flex w-full gap-2">
        <div className="relative flex h-12 w-12 flex-shrink-0 items-center justify-center rounded-full bg-layer-1">
          {actor && (
            <Avatar
              alt={actor.display_name || actor.first_name}
              fallback={(actor.display_name || actor.first_name)?.[0]?.toUpperCase()}
              src={getFileURL(actor.avatar_url)}
              size="xl"
            />
          )}
        </div>
        <div className="w-full min-w-0 space-y-1">
          <div className="relative flex h-8 items-center gap-3">
            <div
              className={cn(
                "-mt-2 line-clamp-2 w-full overflow-hidden break-words",
                isUnread ? "text-body-xs-semibold text-primary" : "text-body-xs-regular text-secondary"
              )}
            >
              {title}
            </div>
            <NotificationOption
              workspaceSlug={workspaceSlug}
              notificationId={notification.id}
              isSnoozeStateModalOpen={isSnoozeStateModalOpen}
              setIsSnoozeStateModalOpen={setIsSnoozeStateModalOpen}
              customSnoozeModal={customSnoozeModal}
              setCustomSnoozeModal={setCustomSnoozeModal}
            />
          </div>
          {note && <p className="line-clamp-2 text-caption-sm-regular break-words text-secondary">{note}</p>}
          <div className="relative flex items-center gap-3 text-caption-sm-regular text-secondary">
            <div className="line-clamp-1 w-full min-w-0 overflow-hidden break-words">
              {leave && `${leaveDates(leave.start_date, leave.end_date)} · ${leaveAmountLabel(leave)}`}
            </div>
            <div className="flex-shrink-0">
              {notification.snoozed_till ? (
                <p className="flex flex-shrink-0 items-center justify-end gap-x-1 text-tertiary">
                  <ClockOutline className="h-4 w-4" />
                  <span>
                    Till {renderFormattedDate(notification.snoozed_till)},&nbsp;
                    {renderFormattedTime(notification.snoozed_till, "12-hour")}
                  </span>
                </p>
              ) : (
                <p className="mt-auto flex-shrink-0 text-tertiary">
                  {notification.created_at && calculateTimeAgo(notification.created_at)}
                </p>
              )}
            </div>
          </div>
        </div>
      </div>
    </Row>
  );
});
