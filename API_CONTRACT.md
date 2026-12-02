# csdemo MVP API contract (v0)

Base: `/api`. JSON. All ids are integers unless noted. Ticks are CS2 demo ticks (64/s).

## POST /api/demos  (multipart, field `file`)
Accepts .dem, .dem.gz, .dem.zst, .dem.bz2. Returns `{ "match_id": int, "status": "queued" | "parsed" | "failed" }`.
For MVP parsing may run inline or in a background task.

## GET /api/matches
`[{ "id", "map", "played_at" (ISO or null), "uploaded_at", "score_t", "score_ct", "team1_name", "team2_name", "team1_score", "team2_score", "rounds", "status", "duration_s" }]`  newest first.

## GET /api/matches/{id}
```
{
  "id", "map", "status", "error", "tickrate", "rounds_total",
  "teams": [{ "key": "team1"|"team2", "name", "score", "start_side": "CT"|"T" }],
  "players": [{
     "steamid": str, "name", "team": "team1"|"team2",
     "kills", "deaths", "assists", "kd", "adr", "hs_pct", "kast_pct",
     "rating" (float, HLTV-2.0-style approximation), "first_kills", "first_deaths",
     "mk_2k", "mk_3k", "mk_4k", "mk_5k", "clutches_won", "clutches_attempted",
     "utility_damage", "flash_assists", "mvps"
  }],
  "rounds": [{ "number", "winner": "CT"|"T", "winner_team": "team1"|"team2", "reason" (str, e.g. "t_killed","ct_killed","bomb_exploded","bomb_defused","time_ran_out"),
               "start_tick", "end_tick", "score_team1", "score_team2" }],
  "highlights": [{ "id", "round", "steamid", "player_name", "kind": "ace"|"4k"|"3k"|"clutch"|"ninja_defuse",
                   "detail" (e.g. "1v3"), "start_tick", "end_tick", "kills": int }]
}
```

## GET /api/matches/{id}/kills?round=N
`[{ "round", "tick", "time_in_round_s", "attacker_steamid", "attacker_name", "attacker_team", "victim_steamid", "victim_name", "victim_team",
    "assister_name"|null, "weapon", "headshot": bool, "wallbang": bool, "through_smoke": bool, "noscope": bool, "attacker_blind": bool,
    "distance_m": float|null }]`

## GET /api/health -> {"ok": true}
