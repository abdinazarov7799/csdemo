# csdemo recorder: design notes

The recorder turns a highlight (a tick range plus a player) into an MP4. It runs natively on the
owner's Windows PC with CS2, HLAE and FFmpeg. Everything else (API, queues, bot) runs in Docker on
WSL2. This file records how existing tools solve the same problem, which parts we reuse, and what
is still unverified.

## Sources studied (read at these commits)

| Project | Commit | Files |
|---|---|---|
| CS Demo Manager (`akiver/cs-demo-manager`, MIT) | `67f4e293b616176448a26739611f53889b16d4d1` (2026-11-27) | `src/node/video/generation/generate-video.ts`, `create-cs2-video-json-file.ts`, `generate-video-with-ffmpeg.ts`, `src/node/counter-strike/launcher/start-counter-strike-with-hlae.ts`, `src/node/counter-strike/json-actions-file/json-actions-file-generator.ts`, `src/node/database/match/fetch-match-players-slots.ts`, `cs2-server-plugin/cs2-server-plugin/sequences.cpp`, `src/node/counter-strike/launcher/cs2-server-plugin.ts` |
| HLAE (`advancedfx/advancedfx`, latest tag v2.193.2) | `255b5173cca84ff175296938ff55eabc8ef0b612` (2026-12-01) | `AfxHookSource2/main.cpp` (`mirv_cmd`), `shared/CommandSystem.{h,cpp}`, `shared/RecordingSettings.cpp`, `shared/AfxOutStreams.cpp`, `AfxHookSource2/RenderSystemDX11Hooks.cpp` (`mirv_streams`) |
| clipforge (`BeanDx/clipforge`, MIT) | `7b8992d825b9bf660574e8f3e15c2a8c14a0089b` (2026-12-02) | `src-tauri/src/render.rs` (`build_cfg`, launch, progress), `src-tauri/src/ffmpeg.rs` (`hlae_setting`), `src-tauri/src/preflight.rs` |

## How CS Demo Manager records a CS2 video

1. **Launch.** `start-counter-strike-with-hlae.ts` runs
   `HLAE.exe -noGui -autoStart -noConfig -afxDisableSteamStorage -customLoader -hookDllPath "<hlae>\x64\AfxHookSource2.dll" -programPath "<cs2.exe>" -cmdLine "-insecure -novid +playdemo \"<demo>\" -width W -height H -sw"`.
   Before launching it **kills every running CS process** (`killCounterStrikeProcesses`). csdemo
   must not do this, see "Safety" below. CSDM also writes `<hlae>/ffmpeg/ffmpeg.ini` so HLAE can
   find FFmpeg, and it checks that Steam is running (`assertSteamIsRunning`).
2. **Driving the demo.** For CS2, CSDM installs its own *server plugin*: a `server.dll` in
   `game/csgo/csdm`, loaded by patching `gameinfo.gi`. It writes `<demo>.dem.json`, a list of
   "sequences" made of `{tick, cmd}` actions. On every tick the plugin (`sequences.cpp
   ProcessSequences`) runs the actions between the previous tick and the new one. It also knows
   two internal commands: `pause_playback` (pause for 2 s to hide the loading tint) and
   `go_to_next_sequence` (`demo_gototick 0`, then the next sequence).
3. **The sequence** (`create-cs2-video-json-file.ts`):
   - At tick 1 (clamped to tick 96 or later; see the note after this list): `sv_cheats 1`,
     `volume 1`, the `cl_hud_telemetry_* 0` commands, `cl_trueview_show_status 0`,
     `r_show_build_info 0`, `mirv_streams record screen enabled 1`, `cl_demo_predict`,
     `cl_draw_only_deathnotices 0|1`, the `mirv_deathmsg` settings and the voice indices.
   - `setupTick = startTick - tickrate`. At setupTick it runs `mirv_streams record startMovieWav`,
     `mirv_streams record name "<out>/<n>-sequence"`, `spec_show_xray`, `mp_display_kill_assists`,
     `mirv_streams settings add ffmpeg csdmPreset<n> "-c:v <codec> -pix_fmt yuv420p -crf <crf> {QUOTE}<out>\video.mp4{QUOTE}"`,
     `mirv_streams record screen settings csdmPreset<n>` and `mirv_streams record fps <fps>`.
   - `demo_gototick (setupTick - 1)` runs at the first tick. The comment says that since an
     October 2025 CS2 update, a `spec_player` on the same tick as `demo_gototick` can be ignored
     (CSDM issue #1238).
   - Spectating: `spec_mode 1`, then `spec_player <slot>`. The comment says the order matters. The
     slot is `players.index` from the demo, which is user id + 1
     (`fetch-match-players-slots.ts`).
   - Recording: `mirv_streams record start` at startTick and `mirv_streams record end` at
     endTick. With startmovie it uses `startmovie`/`endmovie`.
   - After the last sequence it runs `quit` at `endTick + 64`. Otherwise it runs
     `go_to_next_sequence`.

   The tick note: `getValidTick` never schedules anything before tick 96, because the first ticks
   after `demo_gototick 0` may be skipped (CSDM issue #1343).
4. **Encoding.** With HLAE and FFmpeg output, HLAE pipes the frames straight into FFmpeg (the
   `ffmpeg` setting). CSDM then only muxes the WAV audio with `-c copy`
   (`generate-video-with-ffmpeg.ts`), so no TGA files are written. With the other outputs it
   writes TGA sequences and encodes them afterwards.
5. **Completion.** `startHlae` waits for the HLAE process and then for `cs2.exe` to exit (the
   game quits by itself after the last sequence). It reads the CS2 exit code, and it detects the
   HLAE error window through `tasklist /v` ("Error - AfxHookSource").

## How clipforge does it (no plugin, HLAE only)

- clipforge drives the timeline with **HLAE's own scheduler**, `mirv_cmd addAtTick <tick> "exec <cfg>"`
  (`render.rs build_cfg`). Each stage is a small cfg file: `cf_<i>_s` (`spec_player <slot>` and
  `mirv_streams record start`), `cf_<i>_e` (`record end` plus `demo_gototick` to the next clip),
  and so on. When playback leaves the clip's timeline (a victim replay), it uses
  `mirv_cmd clear` and then schedules the remaining clips again.
- **Progress:** every 32 ticks it runs `exec cfp_<tick>` (an empty cfg). With `-condebug`, CS2
  writes `execing cfp_<tick>` into `game/csgo/console.log` (`echo` output does not land there),
  and the app tails that file. The recording counts as finished when `execing cf_<last>_e`
  appears.
- **FFmpeg:** it uses an `ffmpegEx` setting with an explicit ffmpeg path, sent in several
  `options` and `options+` parts because console commands have a length limit (`ffmpeg.rs
  hlae_setting`). Its NVENC arguments are
  `-c:v h264_nvenc -preset p5 -tune hq -rc vbr -cq <q> -b:v 0 -pix_fmt yuv420p`. It detects a
  working GPU encoder by encoding 0.2 s of black frames (`detect_gpu_encoder`); a listed encoder
  can still fail.
- It launches with `-steam -insecure -novid -console -condebug -windowed -width -height +playdemo
  "<demo>" +exec clipforge` and sets `engine_no_focus_sleep 0` and `snd_mute_losefocus 0` so the
  recording keeps going when the window is not focused. The user starts the schedule with a key
  bind (F10). Later demos start automatically through `mirv_cmd addAtTick 96 "exec cf_<i>_go"`.
- **Preflight** (`preflight.rs`): it checks that cs2.exe exists and estimates free disk space
  against the expected size. It also checks that the folder is writable, whether the PC runs on
  battery, and the GPU driver age.
- Note: clipforge also kills `cs2.exe` by name before rendering. csdemo does not.

## HLAE facts we rely on (verified in the source)

- `mirv_cmd` exists in the CS2 hook (`AfxHookSource2/main.cpp`) and supports `addAtTick`,
  `clear`, `load` and `save`. The tick comes from `IDemoFile::GetDemoTick()`.
  `CommandSystem::OnExecuteCommands` runs every command in the interval `(lastTick, tick]` on each
  frame. A backwards jump gives an empty interval, so nothing fires. `OnLevelInitPreEntity` only
  resets `lastTick`; scheduled commands survive a demo load.
- `ffmpegEx` settings get `{FFMPEG_PATH} {PIXEL_FORMAT} {FRAMERATE} {WIDTH} {HEIGHT} {QUOTE}`
  replaced (`AfxOutStreams.cpp`). The screen stream is `bgr24`, fed through a named pipe as
  FFmpeg's stdin. The built-in `ffmpeg` type prefixes `-f rawvideo -pixel_format ... -i pipe:0
  -vf setsar=sar=1/1`.

## csdemo design

```
web "Klip yozish" -> POST /api/highlights/{id}/clip -> clips row (queued)
   -> csdemo:parse  prepare_clips(match)   resolve spec slots from the archived demo (demoparser2 user_id+1)
   -> csdemo:video  record_clip(clip_id)   one job per clip, job id record:<id>
Windows recorder (arq worker, max_jobs=1):
   guard (owner playing?) -> preflight -> POST /api/internal/recorder/claim
      -> batch = all queued clips of that demo with the same resolution+fps (claimed atomically)
   -> GET /api/internal/demos/{match} (zstd, sha256-checked, cached, decompressed)
   -> one CS2 run for the whole batch (HLAE backend) -> per clip: mux WAV, faststart
   -> PUT /api/internal/clips/{id}/file (or /register when it wrote into the shared clip folder)
API marks the clip done -> csdemo:bot notify_clip -> Telegram sendVideo
```

### The cfg plan (`commands.py build_plan`)

We use clipforge's approach (`mirv_cmd` plus cfg files, no game plugin). It needs nothing beyond
HLAE. CSDM's plugin is not redistributable as a stable interface, and patching `gameinfo.gi` is
more invasive. The tick choices and the command order come from CSDM:

| cfg | when | content |
|---|---|---|
| `csdemo_rec_boot` | `+exec` at launch | `mirv_cmd clear`; `mirv_cmd addAtTick 96 "exec csdemo_rec_go"` (auto-start once the demo plays) |
| `csdemo_rec_go` | tick 96 | `sv_cheats 1`, volume, `engine_no_focus_sleep 0`, `snd_mute_losefocus 0`, CSDM's HUD-telemetry commands, voices, `spec_show_xray 0`, the HUD mode, `mirv_streams record screen enabled 1`, **all ffmpegEx settings**, `record fps`, `startMovieWav`, then `mirv_cmd clear`, the first clip's schedule, `demo_gototick setup-1` |
| `csdemo_rec_c<id>_setup` | `start - 1 s` (CSDM `setupTick`) | HUD, `spec_mode 1`, `spec_player <slot>` |
| `csdemo_rec_c<id>_spec` | setup + 8 | `spec_mode 1`, `spec_player <slot>` again (clipforge spectates twice for reliability) |
| `csdemo_rec_c<id>_start` | start tick | `record name`, `record screen settings csdemo_c<id>`, `startMovieWav`, `spec_player`, `mirv_streams record start`. This stage works on its own, so a seek that lands a few ticks late and skips the setup stage still records correctly. |
| `csdemo_rec_p_<tick>` | every 32 ticks | empty; a progress marker in console.log |
| `csdemo_rec_c<id>_end` | end tick | `mirv_streams record end`; `mirv_cmd clear`; the next clip's schedule plus `demo_gototick`, or `quit` 64 ticks later (CSDM) |

The clips of a batch are sorted by start tick, so the demo plays forwards. Overlapping clips still
work: the cleared schedule and the backward-jump semantics prevent double execution. The unit
test `test_plan_records_every_clip_once_in_one_run` simulates the HLAE scheduler semantics above
and checks that every clip is recorded once, from its start tick to its end tick, while
spectating the right slot. It runs with and without seeks that land late.

### Encoding: no raw frames on disk

Each clip gets an `ffmpegEx` setting:
`"<ffmpeg>" -hide_banner -loglevel warning -y -f rawvideo -pixel_format {PIXEL_FORMAT} -framerate {FRAMERATE} -video_size {WIDTH}x{HEIGHT} -i pipe:0 -vf setsar=sar=1/1[,crop,scale] <encoder> "<work>/c<id>/video.mp4"`.
The encoder is `h264_nvenc` (clipforge's arguments, CQ 19) when a test encode succeeds. Otherwise
it is `libx264 -preset veryfast -crf 18`; `RECORDER_ENCODER` forces either one. HLAE writes only
the WAV audio to disk. Afterwards, FFmpeg muxes the video and audio (video `-c copy`, AAC audio)
with `+faststart`. Phase 5 moved 9:16 out of the pipe: with clip options (every clip a current
server creates) the pipe records the full 16:9 frame and the finalize step reframes it, see
"Phase 5" below. Without options (an older server) the phase-2 centre crop still runs in the pipe.

### Safety: the owner always wins

- **Never kill a CS2 the recorder did not start.** Every process the recorder starts (HLAE, the
  `cs2.exe` that appears after the launch, FFmpeg in the fake backend) is stored with its pid and
  create time in `work_dir/recorder-state.json`. Kills (timeouts, crash recovery at startup) only
  target those processes and their children. A reused pid has a different create time and is
  ignored. Tests cover this.
- **Guard before every claim.** If a `cs2.exe` is running that the recorder did not start, the
  job is postponed (arq `Retry`, `RECORDER_BUSY_RETRY_S`, default 5 min) and the clip shows
  "waiting: ...". Optional extra checks: Steam must be logged into the recorder account
  (registry `HKCU\Software\Valve\Steam\ActiveProcess\ActiveUser`); the owner's main account must
  not be in-game (Steam Web API `GetPlayerSummaries`, `gameid == 730`); the PC must have been idle
  for N minutes (`GetLastInputInfo`).
- **Separate Steam account.** The recorder launches CS2 through whatever account Steam is logged
  into. Setting `RECORDER_STEAM_ACCOUNT_ID` makes the recorder refuse to start CS2 unless Steam is
  logged into that account. This keeps HLAE and `-insecure` (no VAC) away from the main account
  and keeps CS2 settings separate. See README, "Steam account".
- **Crash recovery.** At startup the recorder kills its own leftovers and calls
  `/api/internal/recorder/reset`; unfinished clips are queued again, and fail after 3 attempts.
  If no progress is reported for `CSDEMO_CLIP_STALE_MINUTES`, the server marks the clip failed.
  The batch timeout is launch timeout + sum(clip durations) * `RECORDER_SPEED_FACTOR` + 120 s.

### FakeRecorder (Linux)

`backends/fake.py` stands in for CS2 and HLAE only. An FFmpeg "frame source" renders a test
pattern with the clip id, player, slot and the demo tick burned in, and writes raw `bgr24` frames
to a pipe. On the other end of the pipe runs **the same FFmpeg command line the HLAE backend gives
HLAE** (`render_template`, which mirrors HLAE's placeholder replacement). The fake backend also
writes a WAV into the take folder like `startMovieWav`. Everything after recording is shared:
finalize, ffprobe, upload/register, API state and Telegram delivery. `scripts/e2e_linux.sh` runs
the complete pipeline.

## Phase 5: montage, narezka, full round, effects

### Data flow

```
web Montaj builder -> POST /api/montage/jobs {segments:[{match, steamid, start/end tick, kills, effects}], music, ...}
   -> render_jobs + render_segments; every segment is a hidden Clip (kind "segment") + clip_options
   -> csdemo:parse prepare_clips   slots of the POV player AND of the victims for POV switches
   -> csdemo:video record_clip     the recorder batches ALL queued clips of one demo (montage segments
                                   and highlight clips alike) -> one CS2 launch per demo
recorder: plan per clip (effects below) -> HLAE pipe -> finalize (slow motion, 9:16) -> upload
API: segment done -> csdemo:parse compose_render(job) -> once every segment is done/failed:
   FFmpeg (server/csdemo/montage/compose.py): normalise, concat or xfade+acrossfade, music
   (loop, offset, trim to length, fades, volume, optional sidechain ducking), libx264
   -> a normal, visible Clip (kind montage|narezka|round) -> csdemo:bot notify_clip (Telegram)
```

Segments of several matches are recorded in one CS2 run per demo; the server reassembles them in
the user's order. Failed segments are skipped (the result says so) unless all fail. A finished job
can be re-composed with other music/transitions without recording again.

### Effects (recorder/csdemo_recorder/effects.py)

Every command was checked against the sources at the commits listed at the top. The options
travel as `options` per clip in the claim response; the recorder applies them in the clip's setup
stage and again in its self-sufficient start stage.

| Effect | Console commands / processing | Source |
|---|---|---|
| HUD: full / kill feed only / none | `cl_drawhud 1` + `cl_draw_only_deathnotices 0`, `cl_drawhud 1` + `cl_draw_only_deathnotices 1`, `cl_drawhud 0` | CSDM `create-cs2-video-json-file.ts` (`cl_draw_only_deathnotices`), clipforge `render.rs` (`cl_drawhud`, `cl_draw_only_deathnotices`) |
| X-ray | `spec_show_xray 0/1` | CSDM `create-cs2-video-json-file.ts`, `cs2-server-plugin/playback_overlay.cpp`; clipforge `render.rs` |
| Kill-feed highlight of the POV player | `mirv_deathmsg clear`, `mirv_deathmsg localPlayer x<steamid64>` (`default` to switch off) | HLAE `AfxHookSource2/DeathMsg.cpp` (`localPlayer default\|<userid>\|<xuid>...`, XUID written `x<number>`), `shared/MirvDeathMsgFilter.cpp` `MirvDeathMsg::localPlayer`; CSDM uses `mirv_deathmsg clear` at the setup tick and the filter form `attackerIsLocal=1` for the same highlight |
| Voice chat | `voice_enable 1`, `tv_listen_voice_indices -1`, `tv_listen_voice_indices_h -1` (off: `0`s) | CSDM `json-actions-file-generator.ts` `enablePlayerVoices`/`disablePlayerVoices`; per-player masks: `generate-player-voices-values.ts` (`effects.voice_mask`) |
| Slow motion (whole segment or ±0.5 s around each kill, 0.5x/0.25x) | `mirv_streams record fps <fps/speed>` in the start stage (reset at the end stage), then `setpts`/`atempo` and `fps=<fps>` in finalize | HLAE `RenderSystemDX11Hooks.cpp`: while recording, `host_framerate` = `mirv_streams record fps`, i.e. a fixed 1/fps game-time step per frame, so more frames per game second = real slow-motion frames. clipforge records at `fps*3` when slow-mo is on and retimes with `setpts`/`atempo` (`render.rs` `post_filter`, `stretch`). We do not use `demo_timescale`/`host_timescale`: with HLAE's fixed frame time they are unnecessary, and CSDM only uses `demo_timescale` for interactive playback speed |
| Enemy POV of the death | "switch": at `kill - 2 s` `spec_mode 1` + `spec_player <victim slot>`, back to the POV player at `kill + 0.3 s` (extra `mirv_cmd addAtTick` stages `c<id>_pov<k>`/`_pov<k>b`); "replay": an extra segment from the victim's POV (`kill - 3 s` .. `kill + 0.6 s`) right after | CSDM camera actions (`addSpecPlayer(tick, slot)`, slot = user id + 1, `fetch-match-players-slots.ts`); the victim's slot is resolved like the POV player's (demoparser2, `clips/slots.py`) |
| 9:16 | finalize: `crop` mode = a 9:16 window centred on the screen centre (the crosshair in first-person POV), plus the top-right kill-feed corner (36 % x 30 % of the frame) scaled to 62 % of the width and overlaid at the top; `blur` mode = the whole frame fitted to the width over a blurred, darkened, zoomed copy | FFmpeg filters only (needs a `;` filter graph, which we keep out of the console `options` string) |

Slow motion multiplies the recording time (fps/speed frames per game second), so the batch
timeout weights each clip by `rec_fps/fps` (`Batch.total_seconds`).

### Not feasible in CS2 today (not implemented, not faked)

- **Skin changer**: HLAE for CS2 has no skin/inventory command (its CS2 hook commands:
  `mirv_camio, mirv_campath, mirv_cmd, mirv_colors, mirv_deathmsg, mirv_fov, mirv_glow,
  mirv_noflash, mirv_panorama, mirv_replace_name, mirv_sky, mirv_streams, mirv_viewmodel, ...`);
  `SceneSystem.cpp` only filters skinned materials for render passes. Changing skins needs a
  memory-writing tool that is a VAC risk for the account and outside HLAE.
- **Map swap / custom map**: a demo plays only on the map it was recorded on.
- **"Fun mode"** (big heads, custom models etc.) and **kill-feed icons/custom HUD**: no supported
  command; CSDM and clipforge do not offer it either. Possible later as FFmpeg overlays.
- **Exact damage numbers / hit markers** (clipforge draws them with FFmpeg `drawtext` from parsed
  hurt events): possible future work, not part of phase 5.

## Unverified (needs the Windows PC)

These come from reading the sources above, not from running them:

1. That auto-start through `mirv_cmd addAtTick 96` from `+exec` at launch works on the first
   demo. clipforge uses it for later demos but asks for a key press on the first one. Fallback:
   `RECORDER_EXTRA_LAUNCH_ARGS` and a manual `exec csdemo_rec_go` in the console.
2. The exact console.log line format (`execing <cfg>`). It is taken from clipforge.
3. Whether the CS2 demo UI panel shows up in recordings; `RECORDER_HIDE_DEMOUI` toggles it.
4. NVENC on the RTX 5070 with the FFmpeg build the owner installs (preflight test-encodes).
5. 1440p needs a desktop of at least that size, because the window cannot be larger than the
   screen.
6. Phase 5 effects in a real CS2 session: `mirv_deathmsg localPlayer x<steamid>` highlighting,
   `spec_show_xray`, `voice_enable`/`tv_listen_voice_indices` in GOTV demos (voice is only there if
   the server recorded it), the victim POV switch timing, and that a changed
   `mirv_streams record fps` between `record end` and the next `record start` is honoured
   (HLAE reads it at record start, `RenderSystemDX11Hooks.cpp`).
7. The kill-feed corner coordinates for the 9:16 crop (36 % x 30 % top right) are a guess for
   CS2's default HUD scale; adjust `effects.vertical_graph` after seeing a real recording.
