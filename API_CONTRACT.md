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

## Phase 4 (analytics) — see server/csdemo/api/{analytics,players}.py, server/docs/metrics.md
- `GET /api/matches/{id}/replay` → index `{available, status, error, hz, map, rounds:[{round,json_bytes,gzip_bytes}]}`
- `GET /api/matches/{id}/replay?round=N` → per-round payload (format documented in server/csdemo/analytics/replay.py; served gzip-encoded)
- `GET /api/matches/{id}/heatmap?type=kills|deaths&steamid=&side=T|CT` → `{map, type, available, points:[{x,y,z,round,steamid,side,weapon,headshot,other}]}`
- `GET /api/matches/{id}/duels` → `{players, kills:{a:{b:n}}, headshots, opening}`
- `GET /api/matches/{id}/metrics` → `{available, status, economy:{round:{team1,team2,equip}}, players:[{steamid,name,team,metrics}]}`
- `GET /api/maps`, `GET /api/maps/{map}` (radar transform + radar_url), `GET /api/maps/{map}/radar?level=lower` (PNG)
- `GET /api/players?with=steamid&q=`, `GET /api/players/{steamid}` (aggregates, per_map, records, recent, trend, metrics, teammates), `GET /api/players/compare?a=&b=`

## Phase 2 (clips, login, Telegram) — see server/csdemo/api/{clips,internal,telegram,auth}.py
Clip object: `{id, match_id, map, highlight_id, round, kind, detail, steamid, player_name, start_tick, end_tick,
  resolution: "720p"|"1080p"|"1440p", fps: 60|120, orientation: "horizontal"|"vertical",
  status: "queued"|"recording"|"encoding"|"done"|"failed", progress: 0..1, note|null, error|null, requested_by,
  file_url|null, file_size|null, duration_s|null, width|null, height|null, encoder|null,
  created_at, updated_at, started_at|null, finished_at|null, notified_at|null}`
- `POST /api/highlights/{id}/clip` body `{resolution?, fps?, orientation?}` → 201 clip. An identical active/done clip is
  returned instead of a new one; 409 when the match's demo is no longer archived. `vertical` = centre crop (TODO phase 5: reframing).
- `GET /api/matches/{id}/clip-info` → `{demo_available, demo_expires_at|null, queue_enabled, clips:[clip]}`
- `GET /api/clips?match_id=&mine=true&status=&limit=` → `[clip]` (newest first)
- `GET /api/clips/{id}` → clip; `GET /api/clips/{id}/file[?download=1]` → `video/mp4` with Range support (206)
- `DELETE /api/clips/{id}` → `{ok:true}` (requester or admin; 409 while recording)
- Auth: `GET /api/auth/steam?next=/path` (→ Steam OpenID), `GET /api/auth/steam/callback`, `GET /api/auth/me` →
  `{authenticated, steamid, is_admin, auth_disabled}`, `POST /api/auth/logout`. Every other `/api/*` route except
  `/api/health` answers 401 without a session cookie (unless `CSDEMO_AUTH_DISABLED=true`).
- Telegram: `GET /api/telegram/status`, `POST /api/telegram/link-code` → one-time code + `t.me` deep link
  (`/start <code>` in the bot links the chat to the SteamID), `DELETE /api/telegram/link`.
- Recorder only (`Authorization: Bearer $RECORDER_TOKEN`; 503 when no token is configured), under `/api/internal`:
  `POST /recorder/claim {clip_id, recorder_id}` → `{batch|null}` (all queued clips of that demo with the same
  resolution+fps, with player spec slots); `GET /demos/{match_id}` (archived `.dem.zst`);
  `POST /clips/{id}/status {status, progress?, note?, error?}` (`queued` = give back; failed after 3 claims);
  `PUT /clips/{id}/file?duration_s&width&height&encoder` (MP4 body) or `POST /clips/{id}/register {file_name,...}`;
  `POST /recorder/reset {recorder_id}` (crash recovery).
- Demo retention: after a successful parse the demo is kept zstd-compressed in `CSDEMO_DEMO_ARCHIVE_DIR`
  (`match_<id>.dem.zst`) for `CSDEMO_DEMO_RETENTION_DAYS` (default 30, 0 = phase-1 behaviour: deleted right away),
  then deleted by the worker (daily 04:15, never while a clip of that match is queued/recording). Clips stay.
