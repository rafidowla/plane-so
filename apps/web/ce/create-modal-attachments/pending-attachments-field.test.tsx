/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// @vitest-environment jsdom
// FORK: PSR-142 — the create-modal attach control: one pick of N files must queue N files and report
// no "Already added"; closing/clearing and Create more must allow the same file again.
import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const setToast = vi.fn();
vi.mock("@plane/blocks/toast", () => ({ setToast: (...args: unknown[]) => setToast(...args) }));
vi.mock("@plane/utils", () => ({ convertBytesToSize: (n: number) => `${n} B` }));
vi.mock("@/hooks/use-file-size", () => ({ useFileSize: () => ({ maxFileSize: 5 * 1024 * 1024 }) }));
vi.mock("@/hooks/store/use-issue-detail", () => ({
  useIssueDetail: () => ({ attachment: { getAttachmentsUploadStatusByIssueId: () => undefined } }),
}));

import { PendingAttachmentsField } from "./pending-attachments-field";
import { usePendingAttachmentQueue } from "./use-pending-attachment-queue";

let queueRef: ReturnType<typeof usePendingAttachmentQueue>;
function Harness() {
  const queue = usePendingAttachmentQueue();
  queueRef = queue;
  return <PendingAttachmentsField queue={queue} />;
}

const pick = (input: HTMLInputElement, files: File[]) => {
  Object.defineProperty(input, "files", { value: files, configurable: true });
  fireEvent.change(input);
};
const wmv = () => new File(["x"], "ca notification.wmv", { type: "", lastModified: 5 });
const mp4 = () => new File(["y"], "demo.mp4", { type: "video/mp4", lastModified: 6 });

describe("PendingAttachmentsField", () => {
  beforeEach(() => setToast.mockClear());
  afterEach(cleanup);

  it("queues both files of a single pick without any error toast", () => {
    const { container, getAllByTestId } = render(<Harness />);
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    pick(input, [wmv(), mp4()]);
    expect(getAllByTestId("pending-attachment")).toHaveLength(2);
    expect(setToast).not.toHaveBeenCalled();
  });

  it("allows the same file again after the queue is cleared (close/reopen, Create more)", () => {
    const { container, getAllByTestId } = render(<Harness />);
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    pick(input, [wmv()]);
    act(() => queueRef.clear());
    pick(input, [wmv()]);
    expect(getAllByTestId("pending-attachment")).toHaveLength(1);
    expect(setToast).not.toHaveBeenCalled();
  });

  it("still blocks the same file twice in the same open modal", () => {
    const { container, getAllByTestId } = render(<Harness />);
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    pick(input, [wmv()]);
    pick(input, [wmv()]);
    expect(getAllByTestId("pending-attachment")).toHaveLength(1);
    expect(setToast).toHaveBeenCalledTimes(1);
  });
});
