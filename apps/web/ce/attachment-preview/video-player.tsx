/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Download, File as FileIcon } from "lucide-react";

type Props = {
  src: string;
  /** Direct download link. Shown on the fallback screen when the browser can't play the file. */
  downloadURL?: string;
};

/**
 * Video player for the attachment viewers. If the browser can't play the file
 * (for example .wmv, .avi or an unsupported codec) the <video> fires `error`
 * and we show a plain message with a Download button instead of a broken player.
 */
export function AttachmentVideoPlayer({ src, downloadURL }: Props) {
  // keyed by src so switching files starts from a clean state
  const [failedSrc, setFailedSrc] = useState<string | null>(null);

  if (failedSrc === src) {
    return (
      <div
        className="flex h-full w-full flex-col items-center justify-center gap-3 bg-layer-1 text-tertiary"
        data-testid="video-unsupported"
      >
        <FileIcon className="size-10" strokeWidth={1.5} />
        <p className="text-sm">This video format can&apos;t be played in the browser.</p>
        {downloadURL && (
          <button
            type="button"
            className="text-sm flex items-center gap-1.5 rounded-md border border-subtle px-3 py-1.5 text-secondary hover:bg-layer-2"
            onClick={() => window.open(downloadURL, "_blank", "noopener,noreferrer")}
          >
            <Download className="size-3.5" />
            Download
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="flex h-full w-full items-center justify-center bg-black p-2">
      {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
      <video
        src={src}
        controls
        preload="metadata"
        className="max-h-full max-w-full"
        onError={() => setFailedSrc(src)}
      />
    </div>
  );
}
