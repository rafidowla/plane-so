/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-138 — activity row for `field === "time_entry_request"` (a missing-time request was submitted /
// approved / rejected). `new_value` is the action, `old_identifier` the requester.
import { observer } from "mobx-react";
import { Clock } from "lucide-react";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useMember } from "@/hooks/store/use-member";
// plane-web
import { timeRequestActivityText } from "@/plane-web/components/time/requests/request-activity";
// components
import { IssueActivityBlockComponent } from "./";

type TIssueTimeRequestActivity = { activityId: string; ends: "top" | "bottom" | undefined };

export const IssueTimeRequestActivity = observer(function IssueTimeRequestActivity(props: TIssueTimeRequestActivity) {
  const { activityId, ends } = props;
  // hooks
  const {
    activity: { getActivityById },
  } = useIssueDetail();
  const { getUserDetails } = useMember();

  const activity = getActivityById(activityId);
  if (!activity) return <></>;

  const requesterId = activity.old_identifier;
  const text = timeRequestActivityText(
    activity.new_value,
    requesterId ? getUserDetails(requesterId)?.display_name : undefined,
    !!requesterId && requesterId === activity.actor
  );
  if (!text) return <></>;

  return (
    <IssueActivityBlockComponent
      icon={<Clock className="h-4 w-4 flex-shrink-0 text-secondary" aria-hidden="true" />}
      activityId={activityId}
      ends={ends}
    >
      <span>{text}.</span>
    </IssueActivityBlockComponent>
  );
});
