// Phase 4 endpoints: replay, heatmap, duels, metrics, maps, players.
import { ApiError, USE_MOCKS, getJson } from "./client";
import type { Side, TeamKey } from "./types";

export interface MapInfo {
  name: string;
  display_name: string;
  pos_x: number;
  pos_y: number;
  scale: number;
  /** Multi-level maps: z below this is drawn on the lower radar. */
  lower_max_z: number | null;
  radar_size: number;
  radar_url: string | null;
  radar_lower_url: string | null;
}

export interface ReplayIndex {
  match_id: number;
  available: boolean;
  status: "ok" | "failed" | "missing" | (string & {});
  error: string | null;
  hz: number | null;
  map: MapInfo | null;
  rounds: { round: number; json_bytes: number; gzip_bytes: number }[];
}

export type BuyType = "pistol" | "eco" | "force" | "full";

export interface ReplayPlayer {
  steamid: string;
  name: string;
  team: TeamKey | null;
  side: Side;
  start_money: number;
  equip: number;
}

export interface ReplayGrenade {
  type: "smoke" | "flash" | "he" | "molotov" | "decoy";
  p: number;
  throw_tick: number;
  det_tick: number;
  end_tick: number | null;
  pos: [number, number, number] | null;
  path: [number, number, number, number][];
}

export interface ReplayRound {
  round: number;
  tickrate: number;
  hz: number;
  step: number;
  start_tick: number;
  freeze_end_tick: number;
  end_tick: number;
  window_end_tick: number;
  t0: number;
  n: number;
  winner: Side;
  reason: string;
  team1_side: Side;
  weapons: string[];
  players: ReplayPlayer[];
  /** Per field, one array per player (same order as players), n samples each. */
  frames: Record<"x" | "y" | "z" | "yaw" | "hp" | "armor" | "w" | "flags", number[][]>;
  kills: {
    tick: number;
    attacker: number;
    victim: number;
    weapon: string;
    headshot: boolean;
    a: [number, number, number] | null;
    v: [number, number, number] | null;
  }[];
  shots: [number, number][];
  blinds: [number, number, number, number][];
  grenades: ReplayGrenade[];
  bomb: { tick: number; type: string; p: number; pos: [number, number, number] | null }[];
  buy: Partial<Record<TeamKey, BuyType>> & { equip?: Partial<Record<TeamKey, number>> };
}

export interface HeatPoint {
  x: number;
  y: number;
  z: number;
  round: number;
  steamid: string;
  side: Side | null;
  weapon: string;
  headshot: boolean;
  other: string | null;
}

export interface Heatmap {
  map: MapInfo | null;
  type: "kills" | "deaths";
  available: boolean;
  points: HeatPoint[];
}

export interface Duels {
  players: { steamid: string; name: string; team: TeamKey }[];
  kills: Record<string, Record<string, number>>;
  headshots: Record<string, Record<string, number>>;
  opening: Record<string, Record<string, number>>;
}

export type MetricValues = Record<string, number | null>;

export interface MatchMetrics {
  available: boolean;
  status: string;
  error: string | null;
  version: number | null;
  economy: Record<string, { team1: BuyType; team2: BuyType; equip: Record<TeamKey, number> }>;
  players: { steamid: string; name: string; team: TeamKey; metrics: MetricValues | null }[];
}

export interface PlayerListItem {
  steamid: string;
  name: string;
  is_bot: boolean;
  matches: number;
  winrate: number;
  rating: number;
  kd: number;
  adr: number | null;
  last_seen: string | null;
  last_map: string | null;
  together?: number;
  teammate?: number;
  opponent?: number;
}

export interface Aggregates {
  matches: number;
  wins: number;
  losses: number;
  draws: number;
  winrate: number | null;
  rounds: number;
  kills: number;
  deaths: number;
  assists: number;
  kd: number;
  adr: number | null;
  hs_pct: number | null;
  kast_pct: number | null;
  rating: number | null;
  kpr: number | null;
  first_kills: number;
  first_deaths: number;
  mk_2k: number;
  mk_3k: number;
  mk_4k: number;
  mk_5k: number;
  clutches_won: number;
  clutches_attempted: number;
  utility_damage: number;
  flash_assists: number;
  mvps: number;
}

export interface MapRow {
  map: string;
  matches: number;
  wins: number;
  losses: number;
  draws: number;
  winrate: number | null;
  kd: number;
  adr: number | null;
  rating: number | null;
  hs_pct: number | null;
  kast_pct: number | null;
}

export interface RecordRef {
  value: number | string;
  match_id: number;
  map: string;
  date?: string | null;
  weapon?: string;
  victim?: string;
  round?: number;
  kills?: number;
}

export interface TrendPoint {
  match_id: number;
  date: string | null;
  map: string;
  rating: number;
  adr: number;
  kd: number;
  hs_pct: number;
  result: "win" | "loss" | "draw";
}

export interface Profile {
  steamid: string;
  name: string;
  aliases: string[];
  is_bot: boolean;
  first_seen: string | null;
  last_seen: string | null;
  aggregates: Aggregates;
  per_map: MapRow[];
  records: {
    most_kills: RecordRef | null;
    highest_adr: RecordRef | null;
    highest_rating: RecordRef | null;
    most_damage: RecordRef | null;
    best_hs_pct: RecordRef | null;
    most_assists: RecordRef | null;
    longest_kill: RecordRef | null;
    best_clutch: RecordRef | null;
    best_rounds: { kills: number; headshots: number; match_id: number; round: number; map: string; date: string | null }[];
  };
  recent: {
    match_id: number;
    map: string;
    date: string | null;
    result: "win" | "loss" | "draw";
    score: string;
    kills: number;
    deaths: number;
    assists: number;
    adr: number;
    hs_pct: number;
    kast_pct: number;
    rating: number;
  }[];
  trend: TrendPoint[];
  metrics: (MetricValues & { matches_with_metrics?: number }) | null;
  teammates: { steamid: string; name: string; together: number; teammate: number; opponent: number }[];
}

export interface Compare {
  a: Pick<Profile, "steamid" | "name" | "aggregates" | "per_map" | "metrics" | "trend">;
  b: Pick<Profile, "steamid" | "name" | "aggregates" | "per_map" | "metrics" | "trend">;
  common_matches: number;
  same_team_matches: number;
  opponent_matches: number;
  head_to_head: { a_killed_b: number; b_killed_a: number };
}

const noMocks = <T,>(): Promise<T> =>
  Promise.reject(new ApiError(501, "Mock rejimida chuqur tahlil mavjud emas"));

const enc = encodeURIComponent;

export const getReplayIndex = (id: number, s?: AbortSignal) =>
  USE_MOCKS ? noMocks<ReplayIndex>() : getJson<ReplayIndex>(`/api/matches/${id}/replay`, s);
export const getReplayRound = (id: number, round: number, s?: AbortSignal) =>
  USE_MOCKS ? noMocks<ReplayRound>() : getJson<ReplayRound>(`/api/matches/${id}/replay?round=${round}`, s);
export const getHeatmap = (id: number, type: "kills" | "deaths", steamid: string | null, s?: AbortSignal) =>
  USE_MOCKS
    ? noMocks<Heatmap>()
    : getJson<Heatmap>(`/api/matches/${id}/heatmap?type=${type}${steamid ? `&steamid=${enc(steamid)}` : ""}`, s);
export const getDuels = (id: number, s?: AbortSignal) =>
  USE_MOCKS ? noMocks<Duels>() : getJson<Duels>(`/api/matches/${id}/duels`, s);
export const getMatchMetrics = (id: number, s?: AbortSignal) =>
  USE_MOCKS ? noMocks<MatchMetrics>() : getJson<MatchMetrics>(`/api/matches/${id}/metrics`, s);
export const listPlayers = (opts: { with?: string; q?: string } = {}, s?: AbortSignal) => {
  const qs = new URLSearchParams();
  if (opts.with) qs.set("with", opts.with);
  if (opts.q) qs.set("q", opts.q);
  const q = qs.toString();
  return USE_MOCKS ? noMocks<PlayerListItem[]>() : getJson<PlayerListItem[]>(`/api/players${q ? `?${q}` : ""}`, s);
};
export const getProfile = (steamid: string, s?: AbortSignal) =>
  USE_MOCKS ? noMocks<Profile>() : getJson<Profile>(`/api/players/${enc(steamid)}`, s);
export const getCompare = (a: string, b: string, s?: AbortSignal) =>
  USE_MOCKS ? noMocks<Compare>() : getJson<Compare>(`/api/players/compare?a=${enc(a)}&b=${enc(b)}`, s);
