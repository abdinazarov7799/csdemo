// Phase 5: montage / narezka / full-round jobs, music, kill search (server/csdemo/api/montage.py).
import { ApiError } from "./client";
import type { Clip, Fps, Orientation, Resolution } from "./clips";

export type Hud = "full" | "deathnotices" | "none";
export type Slowmo = "off" | "kill" | "all";
export type EnemyPov = "off" | "switch" | "replay";
export type Framing = "crop" | "blur";
export type Transition = "none" | "crossfade";
export type JobKind = "montage" | "narezka" | "round";

export interface Effects {
  hud: Hud | null;
  xray: boolean;
  highlight_kills: boolean;
  voice: boolean | null;
  slowmo: Slowmo;
  speed: 1 | 0.5 | 0.25;
  enemy_pov: EnemyPov;
}

export const DEFAULT_EFFECTS: Effects = {
  hud: "deathnotices",
  xray: false,
  highlight_kills: true,
  voice: false,
  slowmo: "off",
  speed: 0.5,
  enemy_pov: "off",
};

export interface KillRow {
  id: number;
  match_id: number;
  map: string;
  played_at: string | null;
  tickrate: number;
  round: number;
  tick: number;
  time_in_round_s: number;
  attacker_steamid: string | null;
  attacker_name: string | null;
  attacker_team: string | null;
  victim_steamid: string;
  victim_name: string | null;
  victim_team: string | null;
  weapon: string;
  headshot: boolean;
  wallbang: boolean;
  through_smoke: boolean;
  noscope: boolean;
  distance_m: number | null;
  demo_available: boolean;
}

export interface KillSearch {
  total: number;
  weapons: string[];
  maps: string[];
  kills: KillRow[];
}

export interface MusicTrack {
  id: number;
  name: string;
  size: number;
  duration_s: number;
  format: string;
  codec: string;
  url: string;
  created_at: string | null;
}

export interface MusicOptions {
  music_id: number;
  offset_s: number;
  volume: number;
  fade_in_s: number;
  fade_out_s: number;
}

export interface SegmentIn {
  match_id: number;
  steamid: string;
  start_tick: number;
  end_tick: number;
  round?: number | null;
  label?: string | null;
  // The server takes victim data from its own Kill rows; only the kill is named here.
  kills: { kill_id?: number | null; tick: number }[];
  effects: Effects;
}

export interface JobIn {
  kind: JobKind;
  title: string;
  resolution: Resolution;
  fps: Fps;
  orientation: Orientation;
  framing: Framing;
  transition: Transition;
  transition_s: number;
  game_volume: number;
  duck: boolean;
  music: MusicOptions | null;
  merge_overlaps: boolean;
  segments: SegmentIn[];
}

export interface JobSegment {
  id: number;
  position: number;
  match_id: number;
  map: string;
  round: number;
  steamid: string;
  player_name: string;
  start_tick: number;
  end_tick: number;
  label: string | null;
  clip_id: number | null;
  status: string;
  progress: number;
  error: string | null;
  duration_s: number | null;
}

export interface Job {
  id: number;
  kind: JobKind;
  title: string;
  status: "recording" | "composing" | "done" | "failed" | (string & {});
  progress: number;
  note: string | null;
  error: string | null;
  requested_by: string | null;
  resolution: Resolution;
  fps: Fps;
  orientation: Orientation;
  options: Record<string, unknown>;
  shared: boolean;
  segments_total: number;
  segments_done: number;
  segments_failed: number;
  duration_s: number | null;
  output_clip: Clip | null;
  created_at: string | null;
  finished_at: string | null;
  segments?: JobSegment[];
}

export interface FeedItem {
  /** null for a shared highlight clip (no montage job) */
  job_id: number | null;
  title: string;
  kind: JobKind | string; // a highlight kind for shared clips
  requested_by: string | null;
  finished_at: string | null;
  clip: Clip;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  const isForm = body instanceof FormData;
  try {
    res = await fetch(path, {
      method,
      headers: { Accept: "application/json", ...(body !== undefined && !isForm ? { "Content-Type": "application/json" } : {}) },
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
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
      else if (Array.isArray(j?.detail)) msg = j.detail.map((d: { msg?: string }) => d.msg).join("; ");
    } catch {
      /* not JSON */
    }
    if (res.status === 401 && !location.pathname.startsWith("/login")) {
      location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
    }
    throw new ApiError(res.status, msg);
  }
  return (await res.json()) as T;
}

export function searchKills(p: {
  steamid?: string;
  match_id?: number;
  weapon?: string;
  headshot?: boolean | null;
  map?: string;
  round?: number;
  limit?: number;
  offset?: number;
}): Promise<KillSearch> {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  return call("GET", `/api/montage/kills?${q}`);
}

export const listMusic = () => call<MusicTrack[]>("GET", "/api/montage/music");
export function uploadMusic(file: File): Promise<MusicTrack> {
  const fd = new FormData();
  fd.append("file", file);
  return call("POST", "/api/montage/music", fd);
}
export const deleteMusic = (id: number) => call<{ ok: boolean }>("DELETE", `/api/montage/music/${id}`);

export const createJob = (body: JobIn) => call<Job>("POST", "/api/montage/jobs", body);
export const createRoundJob = (body: {
  match_id: number;
  round: number;
  steamid: string;
  resolution: Resolution;
  fps: Fps;
  orientation: Orientation;
  framing: Framing;
  effects: Effects;
}) => call<Job>("POST", "/api/montage/jobs/round", body);
export const listJobs = (mine = false) => call<Job[]>("GET", `/api/montage/jobs${mine ? "?mine=true" : ""}`);
export const getJob = (id: number) => call<Job>("GET", `/api/montage/jobs/${id}`);
export const deleteJob = (id: number) => call<{ ok: boolean }>("DELETE", `/api/montage/jobs/${id}`);
export const patchJob = (id: number, body: { shared?: boolean; title?: string }) => call<Job>("PATCH", `/api/montage/jobs/${id}`, body);
export const getFeed = () => call<FeedItem[]>("GET", "/api/montage/feed");

export const isJobActive = (s: string) => s === "recording" || s === "composing";
export const JOB_STATUS_LABEL: Record<string, string> = {
  recording: "Yozilmoqda",
  composing: "Yig'ilmoqda",
  done: "Tayyor",
  failed: "Xato",
};
export const JOB_KIND_LABEL: Record<string, string> = { montage: "Montaj", narezka: "Narezka", round: "Raund" };
