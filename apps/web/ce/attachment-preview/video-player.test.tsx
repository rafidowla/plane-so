/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */
// @vitest-environment jsdom
// FORK: PSR-109. Unplayable videos show a clear message and a Download button.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/utils", () => ({ getFileURL: (u: string) => u }));

import { getPreviewKind } from "./helpers";
import { AttachmentVideoPlayer } from "./video-player";

afterEach(cleanup);

describe("getPreviewKind video", () => {
  it.each(["a.mp4", "a.webm", "a.mov", "a.ogv", "a.m4v", "a.wmv", "a.avi", "a.mkv", "A.MP4"])(
    "%s opens in the viewer",
    (n) => {
      expect(getPreviewKind(n)).toBe("video");
    }
  );
});

describe("AttachmentVideoPlayer", () => {
  it("renders a player first", () => {
    const { container } = render(<AttachmentVideoPlayer src="/v.wmv" downloadURL="/d" />);
    expect(container.querySelector("video")).not.toBeNull();
    expect(screen.queryByTestId("video-unsupported")).toBeNull();
  });
  it("shows the fallback with Download when the video errors", () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    const { container } = render(<AttachmentVideoPlayer src="/v.wmv" downloadURL="/d" />);
    fireEvent.error(container.querySelector("video")!);
    expect(screen.getByText("This video format can't be played in the browser.")).toBeTruthy();
    expect(container.querySelector("video")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(open).toHaveBeenCalledWith("/d", "_blank", "noopener,noreferrer");
  });
  it("resets when the source changes", () => {
    const { container, rerender } = render(<AttachmentVideoPlayer src="/a.wmv" downloadURL="/d" />);
    fireEvent.error(container.querySelector("video")!);
    rerender(<AttachmentVideoPlayer src="/b.mp4" downloadURL="/d" />);
    expect(container.querySelector("video")).not.toBeNull();
  });
});
