/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117 -- export the work item list as shown on screen.
import { useState } from "react";
import { observer } from "mobx-react";
import { useParams } from "next/navigation";
import { Button } from "@makeplane/propel/elements/button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
// plane imports
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { setToast } from "@plane/blocks/toast";
import type { IIssueFilters } from "@plane/types";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useProjectEstimates } from "@/hooks/store/estimates";
import { useUserPermissions } from "@/hooks/store/user";
import { useAppRouter } from "@/hooks/use-app-router";
// local imports
import { buildExportRequest, canExportLayout } from "./export-request";
import type { TViewExportProvider, TViewExportSource } from "./export-request";
import { ViewExportService } from "./view-export.service";
import { waitForExport } from "./wait-for-export";

const viewExportService = new ViewExportService();

type Props = {
  source: TViewExportSource;
  /** The cycle, module or view. Not used for the project list. */
  sourceId?: string;
  /** The filter store of the page's list. */
  issuesFilter: {
    issueFilters: IIssueFilters | undefined;
    appliedFilters: Partial<Record<string, string | boolean>> | undefined;
  };
};

export const ExportViewButton = observer(function ExportViewButton(props: Props) {
  const { source, sourceId, issuesFilter } = props;
  // router
  const router = useAppRouter();
  const { workspaceSlug: routerWorkspaceSlug, projectId: routerProjectId } = useParams();
  const workspaceSlug = routerWorkspaceSlug?.toString();
  const projectId = routerProjectId?.toString();
  // store hooks
  const { t } = useTranslation();
  const { getProjectById } = useProject();
  const { areEstimateEnabledByProjectId } = useProjectEstimates();
  const { allowPermissions } = useUserPermissions();
  // state
  const [isRequesting, setIsRequesting] = useState(false);

  const layout = issuesFilter.issueFilters?.displayFilters?.layout;
  if (!workspaceSlug || !projectId || !canExportLayout(layout)) return null;

  // Workspace guests cannot export. The server checks this again.
  const canExport =
    allowPermissions(
      [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
      EUserPermissionsLevel.WORKSPACE,
      workspaceSlug
    ) &&
    allowPermissions(
      [EUserPermissions.ADMIN, EUserPermissions.MEMBER, EUserPermissions.GUEST],
      EUserPermissionsLevel.PROJECT,
      workspaceSlug,
      projectId
    );
  if (!canExport) return null;

  const openExports = () => router.push(`/${workspaceSlug}/settings/exports`);

  // Not tied to this button: the message still arrives if the person moves to another page.
  const announceWhenReady = async (exportId: string) => {
    const record = await waitForExport(() => viewExportService.recent(workspaceSlug), exportId);
    if (!record) return;
    if (record.status === "completed" && record.url) {
      const url = record.url;
      setToast({
        type: "success",
        title: t("view_export.ready_title"),
        actionItems: [
          {
            label: t("view_export.download"),
            primary: true,
            onClick: () => window.open(url, "_blank", "noopener,noreferrer"),
          },
        ],
      });
    } else {
      setToast({
        type: "error",
        title: t("view_export.failed_title"),
        message: t("view_export.failed_message"),
        actionItems: [{ label: t("view_export.open_exports"), onClick: openExports }],
      });
    }
  };

  const handleExport = async (provider: TViewExportProvider) => {
    const project = getProjectById(projectId);
    setIsRequesting(true);
    try {
      const request = buildExportRequest({
        source,
        sourceId,
        provider,
        layout,
        displayProperties: issuesFilter.issueFilters?.displayProperties,
        appliedFilters: issuesFilter.appliedFilters,
        cycleView: !!project?.cycle_view,
        moduleView: !!project?.module_view,
        estimateEnabled: !!areEstimateEnabledByProjectId(projectId),
      });
      const { id } = await viewExportService.create(workspaceSlug, projectId, request);
      setToast({
        type: "info",
        title: t("view_export.started_title"),
        message: t("view_export.started_message"),
        actionItems: [{ label: t("view_export.open_exports"), onClick: openExports }],
      });
      void announceWhenReady(id);
    } catch (error) {
      // The server says why in plain words: too many rows, or an export is already running.
      const reason = (error as { error?: unknown } | undefined)?.error;
      setToast({
        type: "error",
        title: t("view_export.error_title"),
        message: typeof reason === "string" ? reason : t("view_export.failed_message"),
      });
    } finally {
      setIsRequesting(false);
    }
  };

  return (
    <Menu>
      <MenuTrigger
        render={
          <Button
            variant="secondary"
            size="md"
            stretch="auto"
            type="button"
            disabled={isRequesting}
            aria-label={t("view_export.label")}
          >
            {t("export")}
          </Button>
        }
      />
      <MenuContent side="bottom" align="end">
        <MenuItem label="CSV" onClick={() => void handleExport("csv")} />
        <MenuItem label="Excel" onClick={() => void handleExport("xlsx")} />
      </MenuContent>
    </Menu>
  );
});
