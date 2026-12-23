/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117 -- what the screen shows, as an export request. Kept free of React so it is unit tested.
import { EUserPermissions, SPREADSHEET_PROPERTY_LIST } from "@plane/constants";
import { EIssueLayoutTypes } from "@plane/types";
import type { IIssueDisplayProperties } from "@plane/types";

/** Lists inside one project. */
type TProjectSource = "project" | "cycle" | "module" | "view" | "archived";
/** Lists across the workspace: All work items (built-in and saved views) and the profile tabs. */
type TWorkspaceSource =
  | "workspace_all"
  | "workspace_view"
  | "workspace_assigned"
  | "workspace_created"
  | "workspace_subscribed"
  | "profile_assigned"
  | "profile_created"
  | "profile_subscribed";
export type TViewExportSource = TProjectSource | TWorkspaceSource;
export type TViewExportProvider = "csv" | "xlsx";

export type TViewExportRequest = {
  source: TViewExportSource;
  source_id?: string;
  provider: TViewExportProvider;
  columns: string[];
  filters: string;
  order_by?: string;
  sub_issue: boolean;
  /** Only for the calendar and the timeline. The server picks their columns. */
  layout?: "calendar" | "gantt_chart";
  date_from?: string;
  date_to?: string;
  show_weekends?: boolean;
};

export const isWorkspaceExportSource = (source: TViewExportSource): source is TWorkspaceSource =>
  source.startsWith("workspace_") || source.startsWith("profile_");

/** Project roles that may export a list. Cycle, module and archive pages refuse project guests, so their export does too. */
export const getExportProjectRoles = (source: TViewExportSource): EUserPermissions[] =>
  source === "cycle" || source === "module" || source === "archived"
    ? [EUserPermissions.ADMIN, EUserPermissions.MEMBER]
    : [EUserPermissions.ADMIN, EUserPermissions.MEMBER, EUserPermissions.GUEST];

type TProjectFeatures = {
  cycleView: boolean;
  moduleView: boolean;
  estimateEnabled: boolean;
};

/** The layout the page draws. Workspace views are always a table and the archive is always a list. */
export const getScreenLayout = (
  source: TViewExportSource,
  savedLayout: EIssueLayoutTypes | undefined
): EIssueLayoutTypes | undefined => {
  if (source.startsWith("workspace_")) return EIssueLayoutTypes.SPREADSHEET;
  if (source === "archived") return EIssueLayoutTypes.LIST;
  return savedLayout;
};

/** The profile tabs have a list and a board only. Every other page exports each layout it draws. */
export const canExportLayout = (source: TViewExportSource, layout: EIssueLayoutTypes | undefined): boolean => {
  if (layout === undefined) return false;
  if (source.startsWith("profile_")) return layout === EIssueLayoutTypes.LIST || layout === EIssueLayoutTypes.KANBAN;
  return Object.values(EIssueLayoutTypes).includes(layout);
};

/** The list the All work items page is showing: a built-in view or a saved one. */
export const getWorkspaceViewExport = (globalViewId: string): { source: TViewExportSource; sourceId?: string } => {
  if (globalViewId === "all-issues") return { source: "workspace_all" };
  if (globalViewId === "assigned") return { source: "workspace_assigned" };
  if (globalViewId === "created") return { source: "workspace_created" };
  if (globalViewId === "subscribed") return { source: "workspace_subscribed" };
  return { source: "workspace_view", sourceId: globalViewId };
};

const SOURCES_WITHOUT_ID = new Set<TViewExportSource>([
  "project",
  "archived",
  "workspace_all",
  "workspace_assigned",
  "workspace_created",
  "workspace_subscribed",
]);

/** The columns on screen, in table order. The title column is always in the file. */
export const getExportColumns = (
  layout: EIssueLayoutTypes | undefined,
  displayProperties: IIssueDisplayProperties | undefined,
  features: TProjectFeatures
): string[] =>
  (["key", ...SPREADSHEET_PROPERTY_LIST] as (keyof IIssueDisplayProperties)[]).filter((property) => {
    if (!displayProperties?.[property]) return false;
    if (property === "cycle") return features.cycleView;
    if (property === "modules") return features.moduleView;
    if (property === "estimate") return features.estimateEnabled;
    // The list layout does not show these two, even when they are switched on for the spreadsheet.
    if (property === "created_on" || property === "updated_on") return layout === EIssueLayoutTypes.SPREADSHEET;
    return true;
  });

type TBuildArgs = TProjectFeatures & {
  source: TViewExportSource;
  sourceId?: string;
  provider: TViewExportProvider;
  layout: EIssueLayoutTypes | undefined;
  displayProperties: IIssueDisplayProperties | undefined;
  /** The same parameters the list sends to the server (`issuesFilter.appliedFilters`). */
  appliedFilters: Partial<Record<string, string | boolean>> | undefined;
  /** The saved sort. The calendar sorts on screen and does not send it to the list. */
  savedOrderBy?: string;
  /** The first and last day of the calendar on screen. */
  calendar?: { startDate?: string; endDate?: string; showWeekends: boolean };
};

const getLayoutFields = (
  layout: EIssueLayoutTypes | undefined,
  calendar: TBuildArgs["calendar"]
): Partial<TViewExportRequest> => {
  if (layout === EIssueLayoutTypes.GANTT) return { layout: "gantt_chart" };
  if (layout !== EIssueLayoutTypes.CALENDAR) return {};
  return {
    layout: "calendar",
    date_from: calendar?.startDate,
    date_to: calendar?.endDate,
    show_weekends: !!calendar?.showWeekends,
  };
};

export const buildExportRequest = (args: TBuildArgs): TViewExportRequest => {
  const { source, sourceId, provider, layout, displayProperties, appliedFilters } = args;
  const orderBy = appliedFilters?.order_by ?? args.savedOrderBy;
  const filters = appliedFilters?.filters;

  return {
    source,
    ...(SOURCES_WITHOUT_ID.has(source) ? {} : { source_id: sourceId }),
    provider,
    columns: getExportColumns(layout, displayProperties, args),
    filters: typeof filters === "string" ? filters : "{}",
    ...(typeof orderBy === "string" ? { order_by: orderBy } : {}),
    sub_issue: String(appliedFilters?.sub_issue ?? true) !== "false",
    ...getLayoutFields(layout, args.calendar),
  };
};
