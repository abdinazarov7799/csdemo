# csdemo MVP API contract (v0)

Base: `/api`. JSON. All ids are integers unless noted. Ticks are CS2 demo ticks (64/s).

## POST /api/demos  (multipart, field `file`)
Accepts .dem, .dem.gz, .dem.zst, .dem.bz2. Returns `{ "match_id": int, "status": "queued" | "parsed" | "failed" }`.
For MVP parsing may run inline or in a background task.
The session is checked and the size capped (`CSDEMO_MAX_UPLOAD_MB`) before the body is read (401/413 at once).
Behind nginx this route takes at most 100 MB (Cloudflare's limit); the web UI uses the resumable upload below.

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

## GET /api/health  (public; details for the admin only)
`{ "ok": bool, "status": "ok"|"warn"|"fail", "checks": { "db": {ok}, "redis": {ok}, "disk": {ok}, "backup": {ok} } }`.
HTTP 503 when the database or Redis is down ("fail"); "warn" = a disk below `CSDEMO_HEALTH_MIN_FREE_GB` (20)
or the newest backup older than `CSDEMO_BACKUP_MAX_AGE_HOURS` (36) / missing. For the admin (session cookie) the
checks carry details and a `time`:
`db: {ok, latency_ms | error}`, `redis: {ok, configured, latency_ms | error}`,
`disk: {data|archive|clips|backup: {ok, path, free_gb, total_gb, used_pct}}`,
`backup: {ok, configured, last_at (ISO|null), age_hours, file, size_mb, count}`.

## Resumable uploads: tus 1.0.0 under /api/uploads/ (core + creation + termination + expiration)
Protocol: https://tus.io/protocols/resumable-upload — every request needs `Tus-Resumable: 1.0.0` (else 412) and a session.
- `OPTIONS /api/uploads/` → 204, `Tus-Version`, `Tus-Extension: creation,termination,expiration`, `Tus-Max-Size`
  (= `CSDEMO_MAX_UPLOAD_MB`), `X-Csdemo-Chunk-Max` (bytes per PATCH, `CSDEMO_TUS_CHUNK_MB`, default 50 MB).
- `POST /api/uploads/` with `Upload-Length` and `Upload-Metadata: filename <base64>` (no body) → 201, `Location: /api/uploads/{id}`,
  `Upload-Expires`. Errors: 400 (bad name/length, deferred length, body), 413 (too large), 429 (more than
  `CSDEMO_TUS_MAX_OPEN_PER_USER` = 5 unfinished uploads), 507 (disk would drop below `CSDEMO_UPLOAD_MIN_FREE_MB`).
- `HEAD /api/uploads/{id}` → 200 `Upload-Offset`, `Upload-Length`, `Cache-Control: no-store` (+ the match headers once complete).
- `PATCH /api/uploads/{id}`, `Content-Type: application/offset+octet-stream`, `Upload-Offset` = current offset, body ≤ chunk max
  → 204 `Upload-Offset`. 409 offset mismatch, 415 content type, 413 chunk too large, 400 data beyond `Upload-Length` or
  first bytes are not a (compressed) CS2 demo (the upload is then deleted), 423 another PATCH still running after 15 s.
  A chunk interrupted by a disconnect keeps the bytes that arrived; the client resumes from `HEAD`'s offset.
  The PATCH that completes the upload runs the same intake as `POST /api/demos` (validation, sha256 dedupe, parse queue)
  and answers with `X-Csdemo-Match-Id` and `X-Csdemo-Match-Status`.
- `DELETE /api/uploads/{id}` → 204 (termination).
- `GET /api/uploads/{id}` → `{id, filename, length, offset, match_id|null, status}` (csdemo extension).
- Uploads are owned by their creator (others get 404). Unfinished uploads idle for `CSDEMO_TUS_EXPIRE_HOURS` (24) are
  deleted by the worker (hourly cron).
- `GET /api/uploads/_auth` → 204 with a session, else 401 (used by nginx `auth_request` before it accepts an upload body).

## Request bodies (all /api routes)
Ordinary JSON bodies are capped at 2 MB (nginx: 1 MB). /api/internal/ is not reachable through nginx (404);
the recorder uses the api port directly. FastAPI's /docs, /redoc and /openapi.json exist only with `CSDEMO_DEBUG=true`.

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
- Privacy: clip lists/details/files (also `clip-info`) show only the user's own clips, clips marked `shared`, and results of shared
  montage jobs; the admin sees all. Others' private clips answer 404. `PATCH /api/clips/{id} {shared}` (requester or admin) → clip;
  clips carry `shared` (default false). Requesting the same highlight with the same options is deduplicated per requester only.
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

## Phase 5 (montage, narezka, full round, effects, music) — see server/csdemo/api/montage.py, server/csdemo/montage/
Effects object (per clip/segment, all optional): `{hud: "full"|"deathnotices"|"none"|null, xray: bool, highlight_kills: bool,
  voice: bool|null, slowmo: "off"|"kill"|"all", speed: 1|0.5|0.25, enemy_pov: "off"|"switch"|"replay"}`.
- `POST /api/highlights/{id}/clip` additionally accepts `framing: "crop"|"blur"` (9:16: crop centred on the crosshair with the
  kill feed overlaid, or the full frame over a blurred background) and `effects` (`enemy_pov: "replay"` → 400, needs a montage).
  Identical requests (same options) still return the existing clip.
- `GET /api/clips` hides montage segments (`kind: "segment"`); new filter `kind=`. Clip kinds now also `montage|narezka|round`.
- `GET /api/montage/kills?steamid=&match_id=&weapon=&headshot=&map=&round=&limit=&offset=` → `{total, weapons, maps, kills:[{id, match_id,
  map, played_at, tickrate, round, tick, time_in_round_s, attacker_*, victim_*, weapon, headshot, wallbang, through_smoke, noscope,
  distance_m, demo_available}]}`
- Music: `GET /api/montage/music` → `[{id, name, size, duration_s, format, codec, url, created_at}]` (own tracks);
  `POST /api/montage/music` (multipart `file`, ≤ `CSDEMO_MUSIC_MAX_MB` (30) MiB, container/codec checked with ffprobe:
  AAC/M4A, MP3, OGG (vorbis/opus/flac), WAV (PCM); 400 with a reason otherwise, 413 when too large) → 201 track;
  `GET /api/montage/music/{id}/file`; `DELETE /api/montage/music/{id}`.
- `POST /api/montage/jobs` body `{kind: "montage"|"narezka"|"round", title?, resolution, fps, orientation, framing,
  transition: "none"|"crossfade", transition_s (0.1..2), game_volume (0..2), duck, merge_overlaps (default true),
  music: {music_id, offset_s, volume, fade_in_s, fade_out_s}|null, segments: [{match_id, steamid, start_tick, end_tick, round?, label?,
  kills: [{kill_id} | {tick}], effects}] (1..60)}` → 201 job. Overlapping segments of the same player/match/effects are
  merged; `enemy_pov: "replay"` adds a victim-POV segment after each kill. 409 when a demo is not archived, 400 for players that did not play and for kills that are not kills of the segment's match (victim data always comes from the DB; a kill without kill_id is the POV player's kill at that tick).
- `POST /api/montage/jobs/round {match_id, round, steamid, resolution?, fps?, orientation?, framing?, effects?, music?}` → 201 job with one
  segment: freeze-time end − 2 s … round end + 3 s (capped at the next round's start).
- Job object: `{id, kind, title, status: "recording"|"composing"|"done"|"failed", progress 0..1, note, error, requested_by, resolution,
  fps, orientation, options, shared, segments_total, segments_done, segments_failed, duration_s, output_clip: clip|null, created_at,
  updated_at, finished_at, segments?: [{id, position, match_id, map, round, steamid, player_name, start_tick, end_tick, label, clip_id,
  status, progress, error, duration_s}]}`. `GET /api/montage/jobs[?mine=true]` (without segments), `GET /api/montage/jobs/{id}` (own + shared jobs; admin: all; else 404).
- `POST /api/montage/jobs/{id}/recompose {transition?, transition_s?, game_volume?, duck?, music?, remove_music?}` → compose again
  from the recorded segments (409 while running). `PATCH /api/montage/jobs/{id} {shared?, title?}`. `DELETE /api/montage/jobs/{id}`
  deletes the job and its segment recordings; the result clip stays in the gallery.
- `GET /api/montage/feed` → `[{job_id, title, kind, requested_by, finished_at, clip}]` (results marked shared: montage jobs, and
  highlight clips with `job_id: null`).
- Recorder claim: each clip carries `options` (effects + `framing`, `killfeed_overlay`, `kill_ticks`, `pov_switches:[{from_tick, to_tick,
  steamid, slot}]`) or `null` (phase-2 behaviour). The recorder spectates by slot only, never by name; a switch without a slot is skipped. The result of a job is a normal clip (Telegram via `notify_clip`).
