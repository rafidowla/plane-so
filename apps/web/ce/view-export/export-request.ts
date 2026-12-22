/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117 -- what the screen shows, as an export request. Kept free of React so it is unit tested.
import { EUserPermissions, SPREADSHEET_PROPERTY_LIST } from "@plane/constants";
import { EIssueLayoutTypes } from "@plane/types";
import type { IIssueDisplayProperties } from "@plane/types";

export type TViewExportSource = "project" | "cycle" | "module" | "view";
export type TViewExportProvider = "csv" | "xlsx";

export type TViewExportRequest = {
  source: TViewExportSource;
  source_id?: string;
  provider: TViewExportProvider;
  columns: string[];
  filters: string;
  order_by?: string;
  sub_issue: boolean;
};

/** Project roles that may export a list. Cycle and module pages refuse project guests, so their export does too. */
export const getExportProjectRoles = (source: TViewExportSource): EUserPermissions[] =>
  source === "cycle" || source === "module"
    ? [EUserPermissions.ADMIN, EUserPermissions.MEMBER]
    : [EUserPermissions.ADMIN, EUserPermissions.MEMBER, EUserPermissions.GUEST];

type TProjectFeatures = {
  cycleView: boolean;
  moduleView: boolean;
  estimateEnabled: boolean;
};

/** Only these layouts are lists of rows and columns. */
export const canExportLayout = (layout: EIssueLayoutTypes | undefined): boolean =>
  layout === EIssueLayoutTypes.LIST || layout === EIssueLayoutTypes.SPREADSHEET;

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
};

export const buildExportRequest = (args: TBuildArgs): TViewExportRequest => {
  const { source, sourceId, provider, layout, displayProperties, appliedFilters } = args;
  const orderBy = appliedFilters?.order_by;
  const filters = appliedFilters?.filters;

  return {
    source,
    ...(source === "project" ? {} : { source_id: sourceId }),
    provider,
    columns: getExportColumns(layout, displayProperties, args),
    filters: typeof filters === "string" ? filters : "{}",
    ...(typeof orderBy === "string" ? { order_by: orderBy } : {}),
    sub_issue: String(appliedFilters?.sub_issue ?? true) !== "false",
  };
};
