/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// FORK: Push 3 — add many holidays to one list from a CSV file: choose, preview, then confirm. The server
// reads the file; nothing is saved until the preview has no errors and the person confirms.
import { useRef, useState } from "react";
import { mutate } from "swr";
import { Button } from "@makeplane/propel/components/button";
import { setToast } from "@plane/blocks/toast";
import { timeTrackingService } from "@/plane-web/services/time-tracking.service";
import { refreshLeaveData } from "../leave/leave-keys";
import { ErrorLine, TD_CLASS, TH_CLASS } from "./holiday-controls";
import { decodeCsv, hasServerAnswer, holidayErrorMessage, portionLabel } from "./holidays-utils";
import type { THolidayCalendar, THolidayImportError, THolidayImportResult } from "./types";

const MAX_BYTES = 256 * 1024;
const EXAMPLE = "date,name,portion\n2027-01-01,New Year's Day,full\n2027-12-24,Christmas Eve,half";

const holidayCount = (n: number) => (n === 1 ? "1 holiday" : `${n} holidays`);

type Props = { workspaceSlug: string; calendar: THolidayCalendar; onImported: (year: number) => void };

export function HolidayImport({ workspaceSlug, calendar, onImported }: Props) {
  const [open, setOpen] = useState(false);
  const [fileName, setFileName] = useState("");
  const [csv, setCsv] = useState("");
  const [preview, setPreview] = useState<THolidayImportResult | null>(null);
  const [rowErrors, setRowErrors] = useState<THolidayImportError[]>([]);
  const [error, setError] = useState<{ code?: string; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const reset = () => {
    setFileName("");
    setCsv("");
    setPreview(null);
    setRowErrors([]);
    setError(null);
  };

  const fail = (err: unknown) => {
    const body = err as { code?: string; errors?: THolidayImportError[] } | undefined;
    if (body?.code === "import_has_errors") setRowErrors(body.errors ?? []);
    // "duplicate_date" here means the list changed under us: the server's sentence says what to do
    const preferServer = body?.code === "duplicate_date";
    setError({ code: body?.code, message: holidayErrorMessage(err, "Couldn't import the file.", preferServer) });
  };

  const refreshHolidays = () =>
    mutate((k) => Array.isArray(k) && k[0] === "time-holidays" && k[2] === calendar.id).catch(() => undefined);

  const choose = async (file: File) => {
    reset();
    setFileName(file.name);
    if (file.size > MAX_BYTES) return fail({ code: "file_too_large" });
    setBusy(true);
    try {
      const text = decodeCsv(await file.arrayBuffer());
      if (text === null) {
        setError({ code: "invalid_encoding", message: "Save the file as CSV UTF-8, then choose it again." });
        return;
      }
      const result = await timeTrackingService.importHolidays(workspaceSlug, calendar.id, {
        csv: text,
        confirm: false,
      });
      setCsv(text);
      setPreview(result);
      setRowErrors(result.errors);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await timeTrackingService.importHolidays(workspaceSlug, calendar.id, { csv, confirm: true });
      await Promise.all([refreshHolidays(), refreshLeaveData(workspaceSlug)]);
      if (result.to_add[0]) onImported(Number(result.to_add[0].date.slice(0, 4)));
      // nothing to add: an earlier send saved them, or someone else did
      if (result.to_add.length === 0) {
        setToast({ type: "info", title: "No new holidays", message: "These dates are already in the list." });
      } else {
        setToast({ type: "success", title: `Added ${holidayCount(result.to_add.length)}`, message: calendar.name });
      }
      reset();
      setOpen(false);
    } catch (err) {
      if (hasServerAnswer(err)) fail(err);
      else
        setError({
          message: "We could not confirm that the holidays were added. Check the list before you try again.",
        });
      // the answer may have been lost after the server saved the rows
      void refreshHolidays();
      void refreshLeaveData(workspaceSlug);
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div>
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          label="Import from CSV"
          data-testid="holiday-import-open"
          onClick={() => setOpen(true)}
        />
      </div>
    );
  }

  // An error with a code is the server refusing this file: choose it again. Without one (network or server
  // fault) the same preview can be sent again.
  const canConfirm = Boolean(preview) && rowErrors.length === 0 && (preview?.to_add.length ?? 0) > 0 && !error?.code;

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-subtle bg-surface-1 p-3" data-testid="holiday-import">
      <div className="flex flex-col gap-1">
        <h4 className="text-sm font-semibold text-primary">Import holidays into {calendar.name}</h4>
        <p className="text-xs text-tertiary">
          The first line must name the columns: date, name and portion. Write dates as YYYY-MM-DD. Portion is full or
          half. You can leave it out, and then it is full. Dates already in this list are skipped.
        </p>
        <pre
          className="text-xs overflow-x-auto rounded bg-layer-1 px-2 py-1 text-secondary"
          data-testid="holiday-import-example"
        >
          {EXAMPLE}
        </pre>
      </div>

      <div className="flex flex-col gap-1">
        <span className="text-xs font-medium text-secondary">CSV file (up to 500 rows)</span>
        <div className="flex flex-wrap items-center gap-2">
          {/* hidden: the browser's own "No file chosen" would contradict the name shown here */}
          <input
            ref={fileInput}
            type="file"
            accept=".csv,text/csv"
            data-testid="holiday-import-file"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0];
              // empty the box, so choosing the same file name again (after fixing it) counts as a change
              e.target.value = "";
              if (file) void choose(file);
            }}
            className="hidden"
          />
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            type="button"
            label="Choose file"
            data-testid="holiday-import-choose"
            disabled={busy}
            onClick={() => fileInput.current?.click()}
          />
          {fileName && (
            <span className="text-xs min-w-0 break-all text-secondary" data-testid="holiday-import-file-name">
              Chosen file: {fileName}
            </span>
          )}
        </div>
      </div>

      {busy && !preview && (
        <p className="text-xs text-tertiary" role="status">
          Reading the file…
        </p>
      )}
      {error && (
        <div data-code={error.code} data-testid="holiday-import-error">
          <ErrorLine message={error.message} />
        </div>
      )}

      {rowErrors.length > 0 && (
        <div className="flex flex-col gap-1" data-testid="holiday-import-errors">
          <p className="text-sm font-medium text-danger-primary">
            Fix {rowErrors.length === 1 ? "1 row" : `${rowErrors.length} rows`} in the file, then choose it again.
          </p>
          <ul className="text-xs max-h-48 overflow-y-auto text-secondary">
            {rowErrors.map((e) => (
              <li key={`${e.row}-${e.code}`} data-testid="holiday-import-error-row">
                Row {e.row}: {e.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      {preview && (
        <div className="flex flex-col gap-2" data-testid="holiday-import-preview">
          <p className="text-sm font-medium text-primary" role="status">
            {holidayCount(preview.to_add.length)} to add
          </p>
          {preview.to_add.length > 0 && (
            <div className="max-h-64 overflow-auto rounded border border-subtle">
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={TH_CLASS}>Row</th>
                    <th className={TH_CLASS}>Date</th>
                    <th className={TH_CLASS}>Holiday</th>
                    <th className={TH_CLASS}>Length</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.to_add.map((r) => (
                    <tr key={r.row} className="border-t border-subtle" data-testid="holiday-import-add-row">
                      <td className={TD_CLASS}>{r.row}</td>
                      <td className={`${TD_CLASS} whitespace-nowrap tabular-nums`}>{r.date}</td>
                      <td className={`${TD_CLASS} break-words`}>{r.name}</td>
                      <td className={TD_CLASS}>{portionLabel(r.portion)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {preview.skipped.length > 0 && (
            <div className="flex flex-col gap-1" data-testid="holiday-import-skipped">
              <p className="text-xs font-medium text-secondary">Skipped, already in this list:</p>
              <ul className="text-xs max-h-32 overflow-y-auto text-tertiary">
                {preview.skipped.map((r) => (
                  <li key={r.row}>
                    Row {r.row}: {r.date} {r.name}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          label="Cancel"
          data-testid="holiday-import-cancel"
          disabled={busy}
          onClick={() => {
            reset();
            setOpen(false);
          }}
        />
        <Button
          variant="primary"
          size="sm"
          stretch="auto"
          label={preview && canConfirm ? `Add ${holidayCount(preview.to_add.length)}` : "Add holidays"}
          loading={busy && Boolean(preview)}
          disabled={busy || !canConfirm}
          data-testid="holiday-import-confirm"
          onClick={() => void confirm()}
        />
      </div>
    </div>
  );
}
