// Client for the import API (server/csdemo/importer/api.py).
import { ApiError, USE_MOCKS, errorFromResponse } from "./client";

export interface SteamImportSettings {
  steamid: string | null;
  auth_code_set: boolean;
  auth_code_hint: string | null;
  last_share_code: string | null;
  enabled: boolean;
  last_checked_at: string | null;
  last_error: string | null;
  poll_minutes: number;
  server: { steam_web_api_key: boolean; secret_key: boolean };
}

export interface SteamGcStatus {
  ok: boolean;
  configured: boolean;
  state: string;
  error: string | null;
}

export type ImportStatus = "pending" | "resolving" | "downloading" | "queued" | "failed" | (string & {});

export interface ImportJob {
  id: number;
  source: "steam" | "sharecode" | "faceit" | "url" | (string & {});
  status: ImportStatus;
  error: string | null;
  share_code: string | null;
  external_id: string | null;
  url: string | null;
  bytes_downloaded: number | null;
  meta: { game_type?: string; match_time?: number; team_scores?: number[] };
  match_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface ApiToken {
  id: number;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  token?: string;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: { Accept: "application/json", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Serverga ulanib bo'lmadi");
  }
  if (!res.ok) {
    if (res.status === 401) throw await errorFromResponse(res); // -> login page
    let msg = `${res.status} ${res.statusText}`;
    try {
      const b = await res.json();
      if (typeof b?.detail === "string") msg = b.detail;
      else if (Array.isArray(b?.detail) && b.detail[0]?.msg) msg = b.detail[0].msg;
    } catch {
      /* non-JSON */
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ---- tiny in-memory mock (VITE_USE_MOCKS=1) --------------------------------------
const mock = {
  settings: {
    steamid: null,
    auth_code_set: false,
    auth_code_hint: null,
    last_share_code: null,
    enabled: true,
    last_checked_at: null,
    last_error: null,
    poll_minutes: 10,
    server: { steam_web_api_key: true, secret_key: true },
  } as SteamImportSettings,
  jobs: [] as ImportJob[],
  tokens: [] as ApiToken[],
};
const now = () => new Date().toISOString();
function mockJob(source: ImportJob["source"], extra: Partial<ImportJob>): ImportJob {
  const j: ImportJob = {
    id: mock.jobs.length + 1, source, status: "queued", error: null, share_code: null, external_id: null,
    url: null, bytes_downloaded: 123456789, meta: {}, match_id: 1, created_at: now(), updated_at: now(), ...extra,
  };
  mock.jobs.unshift(j);
  return j;
}

export const getSteamImport = (): Promise<SteamImportSettings> =>
  USE_MOCKS ? Promise.resolve(mock.settings) : call("GET", "/api/me/steam-import");

export const getSteamGcStatus = (): Promise<SteamGcStatus> =>
  USE_MOCKS
    ? Promise.resolve({ ok: true, configured: false, state: "not_configured", error: null })
    : call("GET", "/api/me/steam-import/status");

export interface SteamImportInput {
  steamid?: string;
  auth_code?: string;
  share_code?: string;
  enabled?: boolean;
}

export function putSteamImport(body: SteamImportInput): Promise<SteamImportSettings> {
  if (USE_MOCKS) {
    const s = mock.settings;
    if (body.steamid !== undefined) s.steamid = body.steamid || null;
    if (body.auth_code) {
      s.auth_code_set = true;
      s.auth_code_hint = `${body.auth_code.slice(0, 4)}-…-${body.auth_code.slice(-4)}`;
    }
    if (body.share_code !== undefined) s.last_share_code = body.share_code || null;
    if (body.enabled !== undefined) s.enabled = body.enabled;
    return Promise.resolve({ ...s });
  }
  return call("PUT", "/api/me/steam-import", body);
}

export function checkSteamNow(): Promise<{ started: boolean }> {
  if (USE_MOCKS) {
    mock.settings.last_checked_at = now();
    return Promise.resolve({ started: true });
  }
  return call("POST", "/api/me/steam-import/check");
}

export const listImports = (): Promise<ImportJob[]> =>
  USE_MOCKS ? Promise.resolve([...mock.jobs]) : call("GET", "/api/imports?limit=50");

export function importShareCode(share_code: string): Promise<{ created: boolean; job: ImportJob }> {
  if (USE_MOCKS) return Promise.resolve({ created: true, job: mockJob("sharecode", { share_code }) });
  return call("POST", "/api/imports/sharecode", { share_code });
}

export function importUrl(url: string): Promise<{ created: boolean; job: ImportJob }> {
  if (USE_MOCKS) return Promise.resolve({ created: true, job: mockJob("url", { url }) });
  return call("POST", "/api/imports/url", { url });
}

export const listTokens = (): Promise<ApiToken[]> =>
  USE_MOCKS ? Promise.resolve([...mock.tokens]) : call("GET", "/api/me/tokens");

export function createToken(name: string): Promise<ApiToken> {
  if (USE_MOCKS) {
    const t: ApiToken = { id: mock.tokens.length + 1, name, prefix: "csd_mock12", created_at: now(), last_used_at: null };
    mock.tokens.push(t);
    return Promise.resolve({ ...t, token: "csd_mock1234567890" });
  }
  return call("POST", "/api/me/tokens", { name });
}

export function deleteToken(id: number): Promise<void> {
  if (USE_MOCKS) {
    mock.tokens = mock.tokens.filter((t) => t.id !== id);
    return Promise.resolve();
  }
  return call("DELETE", `/api/me/tokens/${id}`);
}
