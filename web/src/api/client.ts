import type { Kill, MatchDetail, MatchSummary, UploadResponse } from "./types";

export const USE_MOCKS = import.meta.env.VITE_USE_MOCKS === "1";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const loadMocks = () => import("../mocks/handlers");

export async function errorFromResponse(res: Response): Promise<ApiError> {
  // Phase 2: not logged in (Steam login) -> login page.
  if (res.status === 401 && !location.pathname.startsWith("/login")) {
    location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
  }
  let msg = `${res.status} ${res.statusText}`;
  try {
    const body = await res.json();
    if (body && typeof body.detail === "string") msg = body.detail;
    else if (body && typeof body.error === "string") msg = body.error;
  } catch {
    /* non-JSON body */
  }
  return new ApiError(res.status, msg);
}

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { headers: { Accept: "application/json" }, signal });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "Serverga ulanib bo'lmadi");
  }
  if (!res.ok) throw await errorFromResponse(res);
  return (await res.json()) as T;
}

export function listMatches(signal?: AbortSignal): Promise<MatchSummary[]> {
  if (USE_MOCKS) return loadMocks().then((m) => m.listMatches());
  return getJson("/api/matches", signal);
}

export function getMatch(id: number, signal?: AbortSignal): Promise<MatchDetail> {
  if (USE_MOCKS) return loadMocks().then((m) => m.getMatch(id));
  return getJson(`/api/matches/${id}`, signal);
}

export function getKills(id: number, round: number, signal?: AbortSignal): Promise<Kill[]> {
  if (USE_MOCKS) return loadMocks().then((m) => m.getKills(id, round));
  return getJson(`/api/matches/${id}/kills?round=${round}`, signal);
}

export interface UploadHandle {
  promise: Promise<UploadResponse>;
  /** Cancel (a resumable upload is also deleted on the server). */
  abort: () => void;
  /** Stop without deleting (resumable uploads only; default: abort). */
  pause?: () => void;
}

/** Multipart upload (field `file`) with progress reporting via XHR. */
export function uploadDemo(file: File, onProgress: (fraction: number) => void): UploadHandle {
  if (USE_MOCKS) {
    const ctl = new AbortController();
    return {
      promise: loadMocks().then((m) => m.uploadDemo(file, onProgress, ctl.signal)),
      abort: () => ctl.abort(),
    };
  }
  const xhr = new XMLHttpRequest();
  const promise = new Promise<UploadResponse>((resolve, reject) => {
    xhr.open("POST", "/api/demos");
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response) {
        onProgress(1);
        resolve(xhr.response as UploadResponse);
      } else {
        const body = xhr.response as { detail?: unknown; error?: unknown } | null;
        const msg =
          (body && typeof body.detail === "string" && body.detail) ||
          (body && typeof body.error === "string" && body.error) ||
          `${xhr.status} ${xhr.statusText || "Yuklashda xatolik"}`;
        reject(new ApiError(xhr.status, msg));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Tarmoq xatosi: yuklash uzildi"));
    xhr.onabort = () => reject(new ApiError(-1, "Yuklash bekor qilindi"));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
  return { promise, abort: () => xhr.abort() };
}

export const isPending = (status: string) => status !== "parsed" && status !== "failed";
