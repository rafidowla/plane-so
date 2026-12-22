/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// FORK: PSR-117 -- wait until the background job has built the file.
export type TExportRecord = {
  id: string;
  status: string;
  url?: string | null;
};

type TOptions = {
  intervalMs?: number;
  attempts?: number;
  sleep?: (ms: number) => Promise<void>;
};

const defaultSleep = (ms: number) =>
  new Promise<void>((resolve) => {
    setTimeout(resolve, ms);
  });

/**
 * Polls the person's export history until `exportId` is completed or failed.
 * Returns undefined when it does not finish in time, so the caller can say nothing more: it stays in Exports.
 */
export const waitForExport = async (
  fetchExports: () => Promise<TExportRecord[]>,
  exportId: string,
  { intervalMs = 3000, attempts = 100, sleep = defaultSleep }: TOptions = {}
): Promise<TExportRecord | undefined> => {
  for (let attempt = 0; attempt < attempts; attempt++) {
    // oxlint-disable-next-line no-await-in-loop -- polling is one request after another
    await sleep(intervalMs);
    // A failed check is not a failed export; try again.
    // oxlint-disable-next-line no-await-in-loop
    const records = await fetchExports().catch(() => [] as TExportRecord[]);
    const record = records.find((item) => item.id === exportId);
    if (record && (record.status === "completed" || record.status === "failed")) return record;
  }
  return undefined;
};
