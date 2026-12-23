/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { useRouter } from "next/navigation";
import { observer } from "mobx-react";
import { ClockOutline } from "@makeplane/propel/icons";
// plane imports
import { Avatar } from "@makeplane/propel/components/avatar";
import { Row } from "@plane/blocks/layout";
import { cn, calculateTimeAgo, renderFormattedDate, renderFormattedTime, getFileURL } from "@plane/utils";
// hooks
import { useWorkspaceNotifications } from "@/hooks/store/notifications";
import { useNotification } from "@/hooks/store/notifications/use-notification";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useWorkspace } from "@/hooks/store/use-workspace";
// FORK: Push 3 — leave rows have no work item and render on their own
import { LeaveNotificationItem } from "@/plane-web/components/time/leave/notification-item";
import { leaveNotificationKind } from "@/plane-web/components/time/leave/notification-utils";
// local imports
import { NotificationContent } from "./content";
import { NotificationOption } from "./options";

type TNotificationItem = {
  workspaceSlug: string;
  notificationId: string;
};

export const NotificationItem = observer(function NotificationItem(props: TNotificationItem) {
  const { workspaceSlug, notificationId } = props;
  // hooks
  const { currentSelectedNotificationId, setCurrentSelectedNotificationId } = useWorkspaceNotifications();
  const { asJson: notification, markNotificationAsRead } = useNotification(notificationId);
  const { getIsIssuePeeked, setPeekIssue } = useIssueDetail();
  const { getWorkspaceBySlug } = useWorkspace();
  const router = useRouter();
  // states
  const [isSnoozeStateModalOpen, setIsSnoozeStateModalOpen] = useState(false);
  const [customSnoozeModal, setCustomSnoozeModal] = useState(false);

  // derived values
  const projectId = notification?.project || undefined;
  const issueId = notification?.data?.issue?.id || undefined;
  const isUnread = notification.read_at === null;
  const workspace = getWorkspaceBySlug(workspaceSlug);

  const notificationField = notification?.data?.issue_activity?.field || undefined; // FORK: may be absent
  const notificationTriggeredBy = notification.triggered_by_details || undefined;

  // FORK: time-tracking-v2 S3b — a time request notification opens the tab where it can be acted on:
  // new requests -> Approvals, decisions -> My requests. Not an issue peek.
  const timeKind = notification?.sender?.startsWith("in_app:time_tracking:")
    ? notification.sender.replace("in_app:time_tracking:", "")
    : undefined;
  const isTimeRequest = timeKind?.startsWith("request_") ?? false;

  const handleTimeRequestClick = async () => {
    setCurrentSelectedNotificationId(notificationId);
    if (notification.read_at === null) {
      try {
        await markNotificationAsRead(workspaceSlug);
      } catch (error) {
        console.error(error);
      }
    }
    router.push(`/${workspaceSlug}/time/${timeKind === "request_submitted" ? "approvals" : "requests"}/`);
  };

  const handleNotificationIssuePeekOverview = async () => {
    if (workspaceSlug && projectId && issueId && !isSnoozeStateModalOpen && !customSnoozeModal) {
      setPeekIssue(undefined);
      setCurrentSelectedNotificationId(notificationId);

      // make the notification as read
      if (notification.read_at === null) {
        try {
          await markNotificationAsRead(workspaceSlug);
        } catch (error) {
          console.error(error);
        }
      }

      if (notification?.is_inbox_issue === false) {
        if (!getIsIssuePeeked(issueId)) {
          setPeekIssue({ workspaceSlug, projectId, issueId });
        }
      }
    }
  };

  // FORK: Push 3 — before the work item checks below, which a leave row can never pass
  const leaveKind = leaveNotificationKind(notification?.sender);
  if (leaveKind)
    return <LeaveNotificationItem workspaceSlug={workspaceSlug} notificationId={notificationId} kind={leaveKind} />;

  if (!workspaceSlug || !notificationId || !notification?.id || !notificationField || !workspace?.id || !projectId)
    return <></>;

  return (
    <Row
      className={cn(
        "group relative flex cursor-pointer items-center gap-2 border-b border-subtle py-4 transition-all",
        {
          "bg-layer-1/30": currentSelectedNotificationId === notification?.id,
        }
      )}
      onClick={isTimeRequest ? handleTimeRequestClick : handleNotificationIssuePeekOverview}
    >
      {isUnread && (
        <div className="absolute top-[50%] left-2 h-1.5 w-1.5 flex-shrink-0 rounded-full bg-accent-primary" />
      )}

      <div className="relative flex w-full gap-2">
        <div className="relative flex h-12 w-12 flex-shrink-0 items-center justify-center rounded-full bg-layer-1">
          {notificationTriggeredBy && (
            <Avatar
              alt={notificationTriggeredBy.display_name || notificationTriggeredBy?.first_name}
              fallback={(notificationTriggeredBy.display_name ||
                notificationTriggeredBy?.first_name)?.[0]?.toUpperCase()}
              src={getFileURL(notificationTriggeredBy.avatar_url)}
              size="xl"
            />
          )}
        </div>

        <div className="w-full space-y-1">
          <div className="relative flex h-8 items-center gap-3">
            <div
              className={cn(
                "-mt-2 line-clamp-1 w-full truncate overflow-hidden break-all whitespace-normal",
                isUnread ? "text-body-xs-semibold text-primary" : "text-body-xs-regular text-secondary"
              )}
            >
              <NotificationContent
                notification={notification}
                workspaceId={workspace.id}
                workspaceSlug={workspaceSlug}
                projectId={projectId}
                isUnread={isUnread}
              />
            </div>
            <NotificationOption
              workspaceSlug={workspaceSlug}
              notificationId={notification?.id}
              isSnoozeStateModalOpen={isSnoozeStateModalOpen}
              setIsSnoozeStateModalOpen={setIsSnoozeStateModalOpen}
              customSnoozeModal={customSnoozeModal}
              setCustomSnoozeModal={setCustomSnoozeModal}
            />
          </div>

          <div className="relative flex items-center gap-3 text-caption-sm-regular text-secondary">
            <div className="line-clamp-1 w-full truncate overflow-hidden break-words whitespace-normal">
              {notification?.data?.issue?.identifier}-{notification?.data?.issue?.sequence_id}&nbsp;
              {notification?.data?.issue?.name}
            </div>
            <div className="flex-shrink-0">
              {notification?.snoozed_till ? (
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
