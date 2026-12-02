# Auto-import: Steam Premier / matchmaking and FACEIT

Status: implemented in phase 3. Research done 2026-12-02; facts below were checked against
the sources listed at the end (current code, docs, and recent field reports).

Owner's done criterion: *a new Premier match is found and parsed automatically; a FACEIT demo
arrives with one button.*

## 1. How Valve matchmaking demos can be fetched today (CS2)

The mechanism that Leetify, csstats, CS Demo Manager and cs-demo-downloader use still works for CS2:

1. **Game authentication code** (a.k.a. match-history auth code, `steamidkey`). The player creates it once at
   <https://help.steampowered.com/en/wizard/HelpWithGameIssue/?appid=730&issueid=128> → *Access to Your
   Match History* → *Create Authentication Code*. Format `XXXX-XXXXX-XXXX`. The same page also shows
   *"Your most recently completed match token"* — a share code to start from. The player can revoke the
   code at any time.
2. **Share-code chain** — Steam Web API
   `GET https://api.steampowered.com/ICSGOPlayers_730/GetNextMatchSharingCode/v1?key=…&steamid=…&steamidkey=…&knowncode=…`
   returns the share code of the *next* match after `knowncode`.
   Status codes (Valve wiki): `200` + `result.nextcode` → next match; `202` (`nextcode: "n/a"`) → no newer match
   yet; `403` → wrong auth code (or key); `412` → `knowncode` invalid / not this user's / too old (the app must
   stop until the user gives a fresh code — untraded's 2026 spike saw 412 for a code older than a month);
   `429`/`503` → rate limited (strict, unpublished limits; repeated bad `steamidkey`s can cause 503 even for good
   ones); `500`/`504` → retry later. Needs a Steam Web API key (<https://steamcommunity.com/dev/apikey>).
3. **Share code → match info** — a share code `CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx` is an 18-byte record in base 57
   (`matchid` u64, `outcomeid`/reservationid u64, `token`/tv port u16, little endian). Decoder:
   `server/csdemo/importer/sharecode.py` (tested against the vectors published by csgo-sharecode and
   globaloffensive-sharecode). There is **no Web API** that turns it into a demo URL: you must be logged into
   Steam with an account that "plays" CS2 and send `CMsgGCCStrike15_v2_MatchListRequestFullGameInfo
   {matchid, outcomeid, token}` to the **CS2 Game Coordinator** (GC). The GC answers with
   `CMsgGCCStrike15_v2_MatchList` containing a `CDataGCCStrike15_v2_MatchInfo`; the demo URL is in the
   `map` field of the last `roundstatsall` entry: `http://replay<N>.valve.net/730/<matchid>_<reservationid>.dem.bz2`.
   Any Steam account works (it doesn't need to have played the match) — so one **bot account** serves all users.
4. **Download** the `.dem.bz2` promptly. Valve deletes demos after ~30 days: the GCS object carries
   `x-goog-custom-time` = upload + 30 days (untraded S0.1), CS Demo Manager states "the download link
   expires 1 month after the match ends". Demos appear ~1–4 minutes after the match ends.
   **Throttling:** `replay*.valve.net` (Google Cloud Storage behind) throttles each connection and drops it
   roughly every 8.4 MB; HTTP `Range` resume fixes it (untraded measured 7/18 demos needing 2–5 attempts, 0 failures).

### Alternatives considered
* **GCPD scraping** (`steamcommunity.com/my/gcpd/730`, cs-demo-downloader "GCPD mode", Leetify extension):
  needs each user's own Steam *web* login (password + Steam Guard secret) — unacceptable for friends.
* **CS Demo Manager** uses the logged-in local Steam client (only the last 8 matches; desktop only).

## 2. claabs/cs-demo-downloader (studied in depth, MIT)

Commit studied: `4dc56e5` (2026-10-25). TypeScript, Docker, cron (supercronic).
* `match-history.ts`: walks `GetNextMatchSharingCode` until `n/a`; requests go through a `p-queue`
  with `interval: 1500, intervalCap: 1` → **≤1 Web API call per 1.5 s** (we copy this: `CSDEMO_STEAM_API_DELAY_S=1.5`).
* `steam.ts`: `steam-user` logon. First logon with username + password + TOTP from the Steam Guard
  `shared_secret` (`steam-totp`), then stores the **refresh token** (`refreshToken` event) and logs on with
  it next time (no Steam Guard prompt). Logon timeout 30 s.
* `steam-gc.ts` (auth-code mode): dedupes share codes of all users with a `Set`; logs in the bot **only if
  there are new codes**; `gamesPlayed(730)`, waits for `appLaunched`; creates `GlobalOffensive(steamUser)`;
  keeps a map `matchid → resolver` and resolves from the `matchList` event (robust against out-of-order/
  unrelated `matchList` messages); requests **one at a time** (`PQueue({concurrency: 1})`) with a 30 s
  timeout per match; afterwards `gamesPlayed([])`, waits for `appQuit`, `logOff()`.
  Game type heuristic: ≤4 players → wingman; `roundstatsall[0].b_switched_teams` → premier; else competitive.
* `download.ts`: axios stream → `unbzip2-stream` → file; **no resume** (we added Range resume).
* Per-user state: it stores the **last share code that was fully processed** and stops advancing at the
  first failed download, so failures are retried next run (we do the same).
* No explicit 429 handling beyond pacing; Steam Guard via TOTP only (no email codes).

Library versions (npm, checked 2026-12-02): `steam-user@5.3.0` (2025-12-04), `globaloffensive@3.3.0`
(2026-03-17, includes CS2 protobufs and `requestGame(shareCode)`), `steam-totp@2.1.2`.
The untraded project (AGPL, not copied) ran the same chain on Windows in Oct 2026 with exactly these
versions: 18/18 matches, GC connect 1.7 s with refresh token, GC request median 0.29 s, a brand-new free bot
account works after `requestFreeLicense([730])`. It also notes node-globaloffensive issue #121 (occasional
empty `matchList`) — we time out after 30 s and report `match_not_found`.

## 3. Architecture decision

```
 web (Import page) ──► api (FastAPI) ──► steam-gc (Node, internal)  ──► Steam CM + CS2 GC
                        │  poller thread every N min                     (bot account)
                        ├─► Steam Web API (GetNextMatchSharingCode)
                        ├─► replay*.valve.net / FACEIT B2  (download, Range resume, allowlist)
                        └─► enqueue_parse(match_id) → existing parser
 browser extension ──► POST /api/imports/url (Bearer token)
```

* **`steam-gc` is a separate Node 22 compose service** (`steam-gc/`): Python has no maintained Steam
  client + CS2 GC implementation (the `steam`/`csgo` PyPI packages by ValvePython: last releases 1.4.4 on 2022-12-10 and 1.0.0 on
  2020-05-02 — CS:GO era, no CS2 protobufs, predating Steam's 2023 refresh-token login), while `steam-user` + `globaloffensive`
  (DoctorMcKay) are the de-facto standard, actively maintained, and proven by cs-demo-downloader, CS Demo
  Manager and untraded. Isolating it in its own container keeps Node out of the API image, keeps the bot
  credentials out of the API, and lets it fail independently. It exposes only an internal HTTP API:
  * `GET /health` → `{ok, configured, state, error}` (`state`: `not_configured | idle | connecting | ready |
    steam_guard_required | error`);
  * `POST /v1/resolve {share_code}` → `{match_id, match_time, demo_url, game_type, team_scores, match_duration, …}`;
    errors `503 not_configured`, `400 invalid_share_code`, `504 match_not_found`, `502 steam_logon_failed`;
  * `POST /v1/steam-guard {code}` → submit an e-mail/app Steam Guard code when asked.
  Optional `Authorization: Bearer $STEAM_GC_TOKEN`. No published ports.
* The bot logs on **lazily** (only when something must be resolved) and logs off after 5 idle minutes, so it
  is not "in game" 24/7. GC requests are serialized, ≥2 s apart, 30 s timeout. Refresh token stored in the
  `steam-gc-state` volume (mode 600).
* The **poller** runs inside the API process (thread started from the import router's lifespan;
  `CSDEMO_STEAM_POLL_MINUTES`, default 10, 0 = off). Phase 2 adds Redis/arq: then `service.poll_once` should
  become an arq cron job and `csdemo.api.parse_queue.enqueue_parse` should enqueue (single function to repoint).
* **Per user** (`steam_import_settings`): SteamID64, auth code **encrypted with Fernet** (key derived from
  `CSDEMO_SECRET_KEY` via SHA-256; only a hint like `ABCD-…-WXYZ` is ever returned), last known share code,
  enabled flag, last check/error. The user-supplied share code itself is imported on the first run.
* **Dedupe**: every import job has a unique key `valve:<matchid>` (or `faceit:<id>` / `url:<host+path>`), so a
  match shared by several friends is downloaded once; the demo file is also deduped by SHA-256 like uploads.
* Downloads start immediately in a 2-thread pool (never behind a parse), Range-resume up to 8 attempts without
  progress, 60 s stall timeout, size cap = `CSDEMO_MAX_UPLOAD_MB`, file must sniff as a demo.

### Failure handling
| Situation | Result |
|---|---|
| steam-gc not configured / unreachable / GC timeout | job `failed`, user's share code **not advanced**, `last_error` shown; retried next run |
| Web API 403 / 412 | `last_error` asks the user to fix the auth code / enter a fresh share code |
| Web API 429 / 503 / 5xx | stop this run, retry next interval |
| GC has no demo URL / Valve 404 (expired) | job `failed` with reason; chain advances (cannot recover) |
| Download interrupted | Range resume; if it still fails the chain stops there and retries next run |

## 4. FACEIT

* **FACEIT Downloads API** (`POST https://open.faceit.com/download/v2/demos/download` with `resource_url`,
  returns `payload.download_url`, a signed URL): requires a separate application
  (<https://fce.gg/downloads-api-application>, answer "within 30 days") and an exclusive token with the
  Downloads scope. The public Data API's `demo_url` alone is not downloadable. CS Demo Manager disabled in-app
  FACEIT downloads for this reason. Not usable for a private hobby instance today.
* **What the web page does**: "Watch demo" → Cloudflare **Turnstile** check →
  `POST https://www.faceit.com/api/download/v2/demos/download-url {resource_url}` → `payload.download_url` =
  presigned **Backblaze B2** URL valid **~299 s** for `demos-*.backblaze.faceit-cdn.net/cs2/<id>.dem.zst`
  (untraded spike S0.3, Oct 2026). Without Turnstile the endpoint can't be called.
* **Our extension** (`extension/`, MV3): adds "csdemo'ga import" to the match room, arms the service worker
  and clicks FACEIT's own "Watch demo"; the service worker catches the download (`downloads.onCreated`),
  optionally cancels it, and posts the signed URL to `POST /api/imports/url` with a per-user API token. It never
  calls FACEIT's internal API and never touches Turnstile (lowest ToS risk; FACEIT ToS §34.2 personal use,
  §37.1 no circumvention). Server downloads immediately (5-minute window).
* **SSRF guard** (`csdemo/importer/download.py`): http(s) only, no credentials in URL, default ports only,
  hosts must match `replay\d+\.valve\.net`, `*.faceit-cdn.net` or `*.backblazeb2.com` (plus
  `CSDEMO_IMPORT_EXTRA_HOSTS` for LAN mirrors/tests), hostnames must resolve to public IPs, every redirect is
  re-checked. Residual risk: DNS rebinding between check and connect (accepted: hosts are fixed CDN names), and
  `*.backblazeb2.com` is a shared host anyone can upload to (bounded by size cap + demo magic check).

## 5. Owner: set up and test at home (Windows 11 + Docker Desktop/WSL2)

1. **Bot account** — create a *new* Steam account (never your main: while resolving, it "launches" CS2 and would
   kick your main account out of the game). A free account without purchases works; the service requests the
   free CS2 license itself. Optional but recommended: enable the mobile authenticator with
   [Steam Desktop Authenticator](https://github.com/Jessecar96/SteamDesktopAuthenticator) or similar and copy
   `shared_secret` from the `.maFile` (fully unattended logons). Otherwise e-mail Steam Guard works once.
2. **Steam Web API key** — log in as the bot at <https://steamcommunity.com/dev/apikey> (domain: anything, e.g.
   `localhost`). A limited (no-purchase) account may be refused a key; then create the key on your main account —
   the key is not tied to who resolves demos.
3. `.env` (repo root):
   ```
   CSDEMO_SECRET_KEY=<python -c "import secrets; print(secrets.token_urlsafe(32))">
   STEAM_WEB_API_KEY=<key>
   STEAM_BOT_USERNAME=<bot login>
   STEAM_BOT_PASSWORD=<bot password>
   STEAM_BOT_SHARED_SECRET=<optional>
   STEAM_GC_TOKEN=<optional random string>
   CSDEMO_STEAM_POLL_MINUTES=10
   ```
4. `docker compose up -d --build` → `docker compose logs -f steam-gc` shows
   `steam-gc listening on :8090 (configured=true, state=idle)`.
5. First logon test (also stores the refresh token):
   `docker compose exec steam-gc node src/cli.js resolve <a share code of one of your recent matches>`.
   Without `shared_secret`, Steam e-mails a code; the log says `Steam Guard code required`; run
   `docker compose exec steam-gc node src/cli.js guard <CODE>` (the resolve call waits). Expect JSON with
   `"demo_url": "http://replayNNN.valve.net/730/…dem.bz2"`.
6. In the web UI → **Import**: SteamID64, auth code, and the *most recently completed match token* from the help
   page → **Saqlash** → **Hozir tekshirish**. The history shows the job `Yuklab olinmoqda` → `Tahlilga yuborildi`;
   the match appears under O'yinlar.
7. Play a Premier match; within ~10 minutes (+ 1–4 min for Valve to publish) it appears automatically.
8. FACEIT: install the extension (`extension/README.md`), create a token on the Import page, open a finished
   match room, press **csdemo'ga import**.

Troubleshooting: `docker compose exec steam-gc node src/cli.js status`; `last_error` on the Import page;
`403` → regenerate the auth code; `412` → paste the newest share code; `steam_guard_required` → step 5.

## Sources
* Valve: <https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Access_Match_History>
* Auth code page: <https://help.steampowered.com/en/wizard/HelpWithGameIssue/?appid=730&issueid=128>
* claabs/cs-demo-downloader (MIT): <https://github.com/claabs/cs-demo-downloader> (`src/steam-gc.ts`,
  `src/match-history.ts`, `src/steam.ts`, `src/download.ts`)
* akiver/cs-demo-manager (MIT): `src/node/faceit/fetch-faceit-match.ts` (FACEIT demo links private);
  docs <https://cs-demo-manager.com/docs/guides/downloads>
* csgo-sharecode 7.0.1 (MIT, akiver) — share code algorithm and test vector; globaloffensive-sharecode README vector
* node-globaloffensive 3.3.0 `index.js` (`requestGame`), `handlers.js` (`matchList`),
  `protobufs/cstrike15_gcmessages.proto` (`CDataGCCStrike15_v2_MatchInfo`)
* FACEIT Downloads API: <https://docs.faceit.com/getting-started/Guides/download-api>
* untraded/untraded spikes (field reports, Oct 2026; AGPL — read, not copied):
  `spikes/S0.1-valve/RAPPORT.md`, `spikes/S0.3-faceit-extension/RAPPORT.md`
