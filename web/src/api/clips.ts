// Phase 2: clips, Steam login and Telegram linking (see /API_CONTRACT.md "Phase 2").
import { ApiError, USE_MOCKS } from "./client";

export type ClipStatus = "queued" | "recording" | "encoding" | "done" | "failed" | (string & {});
export type Resolution = "720p" | "1080p" | "1440p";
export type Fps = 60 | 120;
export type Orientation = "horizontal" | "vertical";

export interface ClipOptions {
  resolution: Resolution;
  fps: Fps;
  orientation: Orientation;
  /** Phase 5: 9:16 framing and recording effects (see api/montage.ts Effects). */
  framing?: "crop" | "blur";
  effects?: import("./montage").Effects;
}

export interface Clip {
  id: number;
  match_id: number;
  map: string | null;
  highlight_id: number | null;
  round: number;
  kind: string;
  detail: string | null;
  steamid: string;
  player_name: string;
  start_tick: number;
  end_tick: number;
  resolution: Resolution;
  fps: Fps;
  orientation: Orientation;
  status: ClipStatus;
  /** 0..1 */
  progress: number;
  note: string | null;
  error: string | null;
  requested_by: string | null;
  /** Visible to friends (Kliplar gallery, friends feed); private by default. */
  shared?: boolean;
  file_url: string | null;
  file_size: number | null;
  duration_s: number | null;
  width: number | null;
  height: number | null;
  created_at: string | null;
  finished_at: string | null;
}

export interface ClipInfo {
  demo_available: boolean;
  demo_expires_at: string | null;
  queue_enabled: boolean;
  clips: Clip[];
}

export interface Me {
  authenticated: boolean;
  steamid: string | null;
  is_admin: boolean;
  auth_disabled: boolean;
}

export interface TelegramStatus {
  linked: boolean;
  username: string | null;
  bot_username: string | null;
}

export interface LinkCode {
  code: string;
  expires_at: string;
  bot_username: string | null;
  deep_link: string | null;
}

const loadMocks = () => import("../mocks/clips");

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: { Accept: "application/json", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "Serverga ulanib bo'lmadi");
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      if (typeof j?.detail === "string") msg = j.detail;
    } catch {
      /* not JSON */
    }
    if (res.status === 401) onUnauthorized();
    throw new ApiError(res.status, msg);
  }
  return (await res.json()) as T;
}

/** Any 401 from the API sends the user to the login page. */
function onUnauthorized() {
  if (!location.pathname.startsWith("/login")) {
    location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
  }
}

export function requestClip(highlightId: number, opts: ClipOptions): Promise<Clip> {
  if (USE_MOCKS) return loadMocks().then((m) => m.requestClip(highlightId, opts));
  return call("POST", `/api/highlights/${highlightId}/clip`, opts);
}

export function listClips(params: { mine?: boolean; match_id?: number } = {}): Promise<Clip[]> {
  if (USE_MOCKS) return loadMocks().then((m) => m.listClips(params));
  const q = new URLSearchParams();
  if (params.mine) q.set("mine", "true");
  if (params.match_id) q.set("match_id", String(params.match_id));
  const qs = q.toString();
  return call("GET", `/api/clips${qs ? `?${qs}` : ""}`);
}

export function getClip(id: number): Promise<Clip> {
  if (USE_MOCKS) return loadMocks().then((m) => m.getClip(id));
  return call("GET", `/api/clips/${id}`);
}

export function setClipShared(id: number, shared: boolean): Promise<Clip> {
  if (USE_MOCKS) return loadMocks().then((m) => m.setClipShared(id, shared));
  return call("PATCH", `/api/clips/${id}`, { shared });
}

export function deleteClip(id: number): Promise<{ ok: boolean }> {
  if (USE_MOCKS) return loadMocks().then((m) => m.deleteClip(id));
  return call("DELETE", `/api/clips/${id}`);
}

export function getClipInfo(matchId: number): Promise<ClipInfo> {
  if (USE_MOCKS) return loadMocks().then((m) => m.getClipInfo(matchId));
  return call("GET", `/api/matches/${matchId}/clip-info`);
}

export function getMe(): Promise<Me> {
  if (USE_MOCKS) return Promise.resolve({ authenticated: true, steamid: "76561198000000001", is_admin: true, auth_disabled: true });
  return call("GET", "/api/auth/me");
}

export function logout(): Promise<unknown> {
  return call("POST", "/api/auth/logout");
}

export function telegramStatus(): Promise<TelegramStatus> {
  if (USE_MOCKS) return Promise.resolve({ linked: false, username: null, bot_username: "csdemo_bot" });
  return call("GET", "/api/telegram/status");
}

export function telegramLinkCode(): Promise<LinkCode> {
  if (USE_MOCKS)
    return Promise.resolve({ code: "ABCD2345", expires_at: new Date(Date.now() + 900_000).toISOString(), bot_username: "csdemo_bot", deep_link: "https://t.me/csdemo_bot?start=ABCD2345" });
  return call("POST", "/api/telegram/link-code");
}

export const isClipActive = (s: ClipStatus) => s === "queued" || s === "recording" || s === "encoding";

export const CLIP_STATUS_LABEL: Record<string, string> = {
  queued: "Navbatda",
  recording: "Yozilmoqda",
  encoding: "Kodlanmoqda",
  done: "Tayyor",
  failed: "Xato",
};
export const clipStatusLabel = (s: ClipStatus) => CLIP_STATUS_LABEL[s] ?? s;

export function formatBytes(n: number | null | undefined): string {
  if (!n) return "—";
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
