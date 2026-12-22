/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117
import { API_BASE_URL } from "@plane/constants";
import { APIService } from "@/services/api.service";
import type { TViewExportRequest } from "./export-request";
import type { TExportRecord } from "./wait-for-export";

export class ViewExportService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  async create(workspaceSlug: string, projectId: string, data: TViewExportRequest): Promise<{ id: string }> {
    return this.post(`/api/workspaces/${workspaceSlug}/projects/${projectId}/export-work-items/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** The person's own latest exports, newest first. */
  async recent(workspaceSlug: string): Promise<TExportRecord[]> {
    return this.get(`/api/workspaces/${workspaceSlug}/export-issues/`, {
      params: { per_page: 10, cursor: "10:0:0" },
    }).then((response) => response?.data?.results ?? []);
  }
}
