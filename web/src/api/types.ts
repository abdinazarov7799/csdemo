// Types mirror /API_CONTRACT.md (v0).

export type Side = "CT" | "T";
export type TeamKey = "team1" | "team2";
/** Backend lifecycle: queued -> parsing -> parsed | failed. Unknown values are treated as in-progress. */
export type MatchStatus = "queued" | "parsing" | "parsed" | "failed" | (string & {});

export interface UploadResponse {
  match_id: number;
  status: MatchStatus;
}

export interface MatchSummary {
  id: number;
  map: string;
  /** Currently always null (CS2 demos carry no reliable timestamp). */
  played_at: string | null;
  uploaded_at: string;
  /** Final score of the team that finished the match on T / on CT. */
  score_t: number;
  score_ct: number;
  team1_name: string;
  team2_name: string;
  team1_score: number;
  team2_score: number;
  rounds: number;
  status: MatchStatus;
  duration_s: number;
}

export interface Team {
  key: TeamKey;
  name: string;
  score: number;
  start_side: Side;
}

export interface Player {
  steamid: string;
  name: string;
  team: TeamKey;
  kills: number;
  deaths: number;
  assists: number;
  kd: number;
  adr: number;
  hs_pct: number;
  kast_pct: number;
  rating: number;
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

export type RoundReason =
  | "t_killed"
  | "ct_killed"
  | "bomb_exploded"
  | "bomb_defused"
  | "time_ran_out"
  | (string & {});

export interface Round {
  number: number;
  winner: Side;
  winner_team: TeamKey;
  reason: RoundReason;
  start_tick: number;
  end_tick: number;
  score_team1: number;
  score_team2: number;
}

export type HighlightKind = "ace" | "4k" | "3k" | "clutch" | "ninja_defuse" | (string & {});

export interface Highlight {
  id: number;
  round: number;
  steamid: string;
  player_name: string;
  kind: HighlightKind;
  /** "3k" | "4k" | "ace" for multi-kills, "1vX" for clutches, "N T alive" for ninja defuses. */
  detail: string | null;
  start_tick: number;
  end_tick: number;
  kills: number;
}

export interface MatchDetail {
  id: number;
  map: string;
  status: MatchStatus;
  error: string | null;
  tickrate: number;
  rounds_total: number;
  teams: Team[];
  players: Player[];
  rounds: Round[];
  highlights: Highlight[];
}

export interface Kill {
  round: number;
  tick: number;
  time_in_round_s: number;
  /** null for world deaths (fall damage, bomb, ...); attacker_name is then "world". */
  attacker_steamid: string | null;
  attacker_name: string | null;
  attacker_team: TeamKey | null;
  victim_steamid: string;
  victim_name: string | null;
  victim_team: TeamKey | null;
  assister_name: string | null;
  /** "world" when the server reports no weapon. */
  weapon: string;
  headshot: boolean;
  wallbang: boolean;
  through_smoke: boolean;
  noscope: boolean;
  attacker_blind: boolean;
  distance_m: number | null;
}
