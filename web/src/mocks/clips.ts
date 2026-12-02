// Mock clip backend for VITE_USE_MOCKS=1: clips advance queued -> recording -> encoding -> done on polls.
import { ApiError } from "../api/client";
import type { Clip, ClipInfo, ClipOptions } from "../api/clips";
import { getMatch } from "./handlers";

const clips: Clip[] = [];
let nextId = 1;
const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));

function advance(c: Clip) {
  if (c.status === "queued") c.status = "recording";
  else if (c.status === "recording") {
    c.progress = Math.min(0.9, c.progress + 0.15);
    if (c.progress >= 0.9) c.status = "encoding";
  } else if (c.status === "encoding") {
    Object.assign(c, { status: "done", progress: 1, file_url: "/mock-clip.mp4", file_size: 31_700_000, duration_s: 19 });
  }
}

export async function requestClip(highlightId: number, opts: ClipOptions): Promise<Clip> {
  await delay(200);
  for (const id of [1, 2, 3]) {
    const m = await getMatch(id).catch(() => null);
    const h = m?.highlights.find((x) => x.id === highlightId);
    if (m && h) {
      const c: Clip = {
        id: nextId++, match_id: m.id, map: m.map, highlight_id: h.id, round: h.round, kind: h.kind, detail: h.detail,
        steamid: h.steamid, player_name: h.player_name, start_tick: h.start_tick, end_tick: h.end_tick, ...opts,
        status: "queued", progress: 0, note: null, error: null, requested_by: "76561198000000001", shared: false, file_url: null,
        file_size: null, duration_s: null, width: null, height: null, created_at: new Date().toISOString(), finished_at: null,
      };
      clips.unshift(c);
      return { ...c };
    }
  }
  throw new ApiError(404, "highlight not found");
}

export async function listClips(params: { match_id?: number }): Promise<Clip[]> {
  await delay(150);
  clips.forEach(advance);
  return clips.filter((c) => !params.match_id || c.match_id === params.match_id).map((c) => ({ ...c }));
}

export async function getClip(id: number): Promise<Clip> {
  await delay(150);
  const c = clips.find((x) => x.id === id);
  if (!c) throw new ApiError(404, "clip not found");
  advance(c);
  return { ...c };
}

export async function setClipShared(id: number, shared: boolean): Promise<Clip> {
  const c = clips.find((x) => x.id === id);
  if (!c) throw new ApiError(404, "clip not found");
  c.shared = shared;
  return { ...c };
}

export async function deleteClip(id: number): Promise<{ ok: boolean }> {
  const i = clips.findIndex((x) => x.id === id);
  if (i >= 0) clips.splice(i, 1);
  return { ok: true };
}

export async function getClipInfo(matchId: number): Promise<ClipInfo> {
  const list = await listClips({ match_id: matchId });
  return { demo_available: matchId !== 3, demo_expires_at: null, queue_enabled: true, clips: list };
}
