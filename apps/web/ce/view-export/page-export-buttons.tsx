/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117 -- the export button for the pages whose headers do not already hold their filter store.
import { observer } from "mobx-react";
import { useParams } from "next/navigation";
import { EIssuesStoreType } from "@plane/types";
import { useIssues } from "@/hooks/store/use-issues";
import { useMember } from "@/hooks/store/use-member";
import { getWorkspaceViewExport } from "./export-request";
import { ExportViewButton } from "./export-view-button";

/** All work items: built-in and saved workspace views. */
export const WorkspaceViewExportButton = observer(function WorkspaceViewExportButton() {
  const { globalViewId } = useParams();
  const { issuesFilter } = useIssues(EIssuesStoreType.GLOBAL);
  if (!globalViewId) return null;

  return <ExportViewButton {...getWorkspaceViewExport(globalViewId.toString())} issuesFilter={issuesFilter} />;
});

const PROFILE_SOURCES = {
  assigned: "profile_assigned",
  created: "profile_created",
  subscribed: "profile_subscribed",
} as const;

/** The Assigned, Created and Subscribed tabs of a person's profile. */
export const ProfileExportButton = observer(function ProfileExportButton() {
  const { userId, profileViewId } = useParams();
  const { issuesFilter } = useIssues(EIssuesStoreType.PROFILE);
  const {
    workspace: { getWorkspaceMemberDetails },
  } = useMember();
  const tab = profileViewId?.toString();
  if (!userId || !tab || !(tab in PROFILE_SOURCES)) return null;
  // The server exports the lists of current workspace members only.
  if (!getWorkspaceMemberDetails(userId.toString())?.is_active) return null;

  return (
    <ExportViewButton
      source={PROFILE_SOURCES[tab as keyof typeof PROFILE_SOURCES]}
      sourceId={userId.toString()}
      issuesFilter={issuesFilter}
    />
  );
});

/** The project's archived work items. */
export const ArchivedExportButton = observer(function ArchivedExportButton() {
  const { issuesFilter } = useIssues(EIssuesStoreType.ARCHIVED);

  return <ExportViewButton source="archived" issuesFilter={issuesFilter} />;
});
