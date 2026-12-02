// Resumable demo upload over the tus protocol (server: /api/uploads/, see API_CONTRACT.md).
//
// Cloudflare (Free/Pro) rejects request bodies over 100 MB, so the file is sent
// in PATCH chunks (<= 50 MB, the server announces its limit). tus-js-client
// keeps the upload URL in localStorage: after a network drop it retries by
// itself, and after a page reload selecting the same file again continues
// where it stopped instead of starting over.
import * as tus from "tus-js-client";
import { ApiError, USE_MOCKS, type UploadHandle } from "./client";
import type { UploadResponse } from "./types";

const ENDPOINT = "/api/uploads/";
const DEFAULT_CHUNK = 50 * 1024 * 1024;
// Network drops: keep retrying for ~10 minutes before giving up.
const RETRY_DELAYS = [0, 1000, 3000, 5000, 10000, 20000, 30000, 60000, 60000, 60000, 60000, 60000, 60000, 60000, 60000];

export interface ResumableEvents {
  onProgress: (fraction: number) => void;
  /** Called once it is known whether an earlier partial upload is continued. */
  onResume?: (resumed: boolean) => void;
  /** A retry is scheduled after a network error (attempt number from 1). */
  onRetry?: (attempt: number) => void;
}

async function serverChunkSize(): Promise<number> {
  try {
    const res = await fetch(ENDPOINT, { method: "OPTIONS" });
    const v = Number(res.headers.get("X-Csdemo-Chunk-Max"));
    if (v > 0) return Math.min(v, DEFAULT_CHUNK);
  } catch {
    /* fall back to the default */
  }
  return DEFAULT_CHUNK;
}

function errorFrom(e: Error | tus.DetailedError): ApiError {
  const res = (e as tus.DetailedError).originalResponse;
  if (res) {
    const status = res.getStatus();
    if (status === 401 && !location.pathname.startsWith("/login")) {
      location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
    }
    let msg = `${status} Yuklashda xatolik`;
    try {
      const body = JSON.parse(res.getBody() || "{}");
      if (typeof body.detail === "string") msg = body.detail;
    } catch {
      /* non-JSON body */
    }
    return new ApiError(status, msg);
  }
  return new ApiError(0, "Tarmoq xatosi: yuklash uzildi. Qayta urinib ko'ring — yuklash to'xtagan joyidan davom etadi");
}

/** Upload ``file`` with tus; resolves with the created (or deduplicated) match. */
export function uploadDemoResumable(file: File, ev: ResumableEvents): UploadHandle {
  if (USE_MOCKS) {
    const ctl = new AbortController();
    return {
      promise: import("../mocks/handlers").then((m) => m.uploadDemo(file, ev.onProgress, ctl.signal)),
      abort: () => ctl.abort(),
    };
  }
  let upload: tus.Upload | null = null;
  let cancelled = false;
  let rejectFn: (e: Error) => void = () => {};
  const promise = new Promise<UploadResponse>((resolve, reject) => {
    rejectFn = reject;
    serverChunkSize().then(async (chunkSize) => {
      if (cancelled) return;
      upload = new tus.Upload(file, {
        endpoint: ENDPOINT,
        chunkSize,
        retryDelays: RETRY_DELAYS,
        metadata: { filename: file.name, filetype: file.type || "application/octet-stream" },
        storeFingerprintForResuming: true,
        removeFingerprintOnSuccess: true,
        onProgress: (sent, total) => ev.onProgress(total ? sent / total : 0),
        onShouldRetry: (err, attempt) => {
          const status = err.originalResponse ? err.originalResponse.getStatus() : 0;
          // Network errors, 5xx, 409 (offset changed: tus re-reads it with HEAD), 423.
          const retry = status === 0 || status >= 500 || status === 409 || status === 423;
          if (retry) ev.onRetry?.(attempt + 1);
          return retry;
        },
        onSuccess: ({ lastResponse }) => {
          const id = Number(lastResponse.getHeader("X-Csdemo-Match-Id"));
          if (!id) {
            reject(new ApiError(500, "Server o'yin raqamini qaytarmadi"));
            return;
          }
          ev.onProgress(1);
          resolve({ match_id: id, status: lastResponse.getHeader("X-Csdemo-Match-Status") || "queued" });
        },
        onError: (e) => reject(errorFrom(e)),
      });
      try {
        const previous = await upload.findPreviousUploads();
        if (previous.length > 0) {
          // Newest first: the one most likely still alive on the server.
          previous.sort((a, b) => (a.creationTime < b.creationTime ? 1 : -1));
          upload.resumeFromPreviousUpload(previous[0]);
          ev.onResume?.(true);
        } else {
          ev.onResume?.(false);
        }
      } catch {
        /* localStorage unavailable: plain (non-resumable across reloads) upload */
      }
      if (!cancelled) upload.start();
    });
  });
  return {
    promise,
    abort: () => {
      cancelled = true;
      // Terminate: the server deletes the partial file and the stored URL is forgotten.
      if (upload) upload.abort(true).catch(() => {});
      rejectFn(new ApiError(-1, "Yuklash bekor qilindi"));
    },
    pause: () => {
      cancelled = true;
      // Keep the partial upload and its stored URL: selecting the file again resumes it.
      if (upload) upload.abort(false).catch(() => {});
      rejectFn(new ApiError(-1, "Yuklash to'xtatildi"));
    },
  };
}

/** Unfinished uploads remembered in this browser (to offer resuming after a reload). */
export async function unfinishedUploads(): Promise<{ filename: string; size: number | null; created: string }[]> {
  if (USE_MOCKS || !tus.canStoreURLs) return [];
  try {
    const all = await tus.defaultOptions.urlStorage.findAllUploads();
    return all
      .filter((u) => u.uploadUrl && u.uploadUrl.includes(ENDPOINT))
      .map((u) => ({ filename: u.metadata?.filename ?? "?", size: u.size, created: u.creationTime }));
  } catch {
    return [];
  }
}
