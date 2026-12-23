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
import { IconButton } from "@makeplane/propel/elements/icon-button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import { ExportOutline } from "@makeplane/propel/icons";
// plane imports
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { setToast } from "@plane/blocks/toast";
import { EIssueLayoutTypes } from "@plane/types";
import type { IIssueFilters } from "@plane/types";
// hooks
import { useCalendarView } from "@/hooks/store/use-calendar-view";
import { useProject } from "@/hooks/store/use-project";
import { useProjectEstimates } from "@/hooks/store/estimates";
import { useUserPermissions } from "@/hooks/store/user";
import { useAppRouter } from "@/hooks/use-app-router";
// local imports
import {
  buildExportRequest,
  canExportLayout,
  getExportProjectRoles,
  getScreenLayout,
  isWorkspaceExportSource,
} from "./export-request";
import type { TViewExportProvider, TViewExportSource } from "./export-request";
import { ViewExportService } from "./view-export.service";
import { waitForExport } from "./wait-for-export";

const viewExportService = new ViewExportService();

/** Header widths below which the button is an icon. Whole class names, so Tailwind finds them. */
const ICON_BELOW = {
  "4xl": { icon: "flex @4xl:hidden", text: "hidden @4xl:flex" },
  "5xl": { icon: "flex @5xl:hidden", text: "hidden @5xl:flex" },
} as const;

type Props = {
  source: TViewExportSource;
  /** The cycle, module, view or person. Not used for the project, archive and built-in workspace lists. */
  sourceId?: string;
  /** For crowded headers: show an icon when the header is narrower than this. */
  iconBelow?: keyof typeof ICON_BELOW;
  /** The filter store of the page's list. */
  issuesFilter: {
    issueFilters: IIssueFilters | undefined;
    appliedFilters: Partial<Record<string, string | boolean>> | undefined;
  };
};

export const ExportViewButton = observer(function ExportViewButton(props: Props) {
  const { source, sourceId, iconBelow, issuesFilter } = props;
  // router
  const router = useAppRouter();
  const { workspaceSlug: routerWorkspaceSlug, projectId: routerProjectId } = useParams();
  const workspaceSlug = routerWorkspaceSlug?.toString();
  const isWorkspaceList = isWorkspaceExportSource(source);
  const projectId = isWorkspaceList ? undefined : routerProjectId?.toString();
  // store hooks
  const { t } = useTranslation();
  const { getProjectById } = useProject();
  const { areEstimateEnabledByProjectId } = useProjectEstimates();
  const { allowPermissions } = useUserPermissions();
  const { getStartAndEndDate } = useCalendarView();
  // state
  const [isRequesting, setIsRequesting] = useState(false);

  const displayFilters = issuesFilter.issueFilters?.displayFilters;
  const layout = getScreenLayout(source, displayFilters?.layout);
  // Nothing to export until the page has loaded its saved filters.
  if (!workspaceSlug || !issuesFilter.issueFilters || !canExportLayout(source, layout)) return null;
  if (!isWorkspaceList && !projectId) return null;

  // Workspace guests cannot export. The server checks this again.
  const canExport =
    allowPermissions(
      [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
      EUserPermissionsLevel.WORKSPACE,
      workspaceSlug
    ) &&
    (isWorkspaceList ||
      allowPermissions(getExportProjectRoles(source), EUserPermissionsLevel.PROJECT, workspaceSlug, projectId));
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
    const project = projectId ? getProjectById(projectId) : undefined;
    setIsRequesting(true);
    try {
      const request = buildExportRequest({
        source,
        sourceId,
        provider,
        layout,
        displayProperties: issuesFilter.issueFilters?.displayProperties,
        appliedFilters: issuesFilter.appliedFilters,
        // Across projects the column stays. On a profile list the server leaves a cell empty where that project has the
        // feature off; the All work items lists show it.
        cycleView: isWorkspaceList || !!project?.cycle_view,
        moduleView: isWorkspaceList || !!project?.module_view,
        estimateEnabled: isWorkspaceList || (!!projectId && !!areEstimateEnabledByProjectId(projectId)),
        savedOrderBy: displayFilters?.order_by,
        calendar:
          layout === EIssueLayoutTypes.CALENDAR
            ? {
                ...getStartAndEndDate(displayFilters?.calendar?.layout ?? "month"),
                showWeekends: !!displayFilters?.calendar?.show_weekends,
              }
            : undefined,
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

  const renderMenu = (trigger: React.ReactElement) => (
    <Menu>
      <MenuTrigger render={trigger} />
      <MenuContent side="bottom" align="end">
        <MenuItem label="CSV" onClick={() => void handleExport("csv")} />
        <MenuItem label="Excel" onClick={() => void handleExport("xlsx")} />
      </MenuContent>
    </Menu>
  );

  const textMenu = renderMenu(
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
  );
  if (!iconBelow) return textMenu;

  return (
    <>
      <span className={ICON_BELOW[iconBelow].text}>{textMenu}</span>
      <span className={ICON_BELOW[iconBelow].icon}>
        {renderMenu(
          <IconButton
            variant="secondary"
            size="md"
            type="button"
            disabled={isRequesting}
            aria-label={t("view_export.label")}
          >
            <ExportOutline className="size-4" />
          </IconButton>
        )}
      </span>
    </>
  );
});
