# csdemo recorder (Windows)

Turns highlights into MP4 clips. It takes jobs from the `csdemo:video` Redis queue, starts CS2
through HLAE, plays the demo once per batch of clips, and pipes the frames straight into FFmpeg
(NVENC, or libx264 as a fallback). It then hands the MP4 to the API, which sends it to Telegram.
How it works and where each idea comes from: [DESIGN.md](DESIGN.md).

The recorder **never kills a CS2 it did not start**. While you play, it waits.

## 1. Install (once)

1. **Python 3.12** (python.org installer, tick "Add to PATH").
2. **HLAE**: install the latest release from <https://github.com/advancedfx/advancedfx/releases>
   (written against v2.193.2), e.g. to `C:\HLAE`. HLAE needs the
   [Visual C++ redistributable](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist).
3. **FFmpeg** with NVENC: a current "full" build from <https://www.gyan.dev/ffmpeg/builds/> or
   <https://github.com/BtbN/FFmpeg-Builds/releases>, unpacked to e.g. `C:\ffmpeg`. A recent NVIDIA
   driver is needed for NVENC on the RTX 5070.
4. In this folder (PowerShell):

   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   copy .env.example .env   # then edit .env
   ```

5. In the server `.env` (repo root), set `RECORDER_TOKEN` (long random string), `REDIS_PASSWORD`,
   and the HDD folders `CSDEMO_ARCHIVE_PATH` / `CSDEMO_CLIPS_PATH` (e.g. `/mnt/d/csdemo/...`).
   Then run `docker compose up -d`. Put the same token and the Redis password into `recorder\.env`.

### How Windows reaches the Docker ports

The compose stack runs in WSL2. Its published ports (`api` 8000, `redis` 6379 on 127.0.0.1) show
up on Windows as `localhost:<port>`:

- **Docker Desktop (WSL2 backend):** it forwards published ports to Windows automatically.
- **Docker Engine installed inside the WSL distro:** WSL2 forwards ports that listen on localhost
  to Windows (`localhostForwarding`, on by default; or `networkingMode=mirrored` in
  `%UserProfile%\.wslconfig`).

Check from PowerShell:
`Test-NetConnection localhost -Port 8000` and `Test-NetConnection localhost -Port 6379`. Both should
print `TcpTestSucceeded : True`. Redis is published on 127.0.0.1 only and needs its password, so
the LAN cannot reach it.

### A separate Steam account (recommended)

HLAE injects into CS2, and the recorder starts CS2 with `-insecure`, so VAC is off and you cannot
join secure servers in that session. That is fine for demos. Still, use a **second Steam account**
that owns CS2 (free to play) for recording:

- your main account is never in-game with HLAE;
- the recorder's CS2 settings (resolution, HUD) stay separate from yours;
- you can stay signed in on your main account on another PC.

Steam allows only one signed-in account per PC. Before leaving the PC to record, switch Steam to
the recording account. Set `RECORDER_STEAM_ACCOUNT_ID` to its SteamID64: the recorder then refuses
to start CS2 under any other account, and the clip shows "waiting: …" instead. Optionally set
`RECORDER_OWNER_STEAMID` plus `RECORDER_STEAM_WEB_API_KEY` so it also waits while your main
account is in a game anywhere.

Before the first recording, start CS2 once on the recording account. Accept any first-run dialogs
and set the display mode to **windowed** with a resolution at least as large as the clips. The
recorder passes `-sw -width -height` itself. 1440p clips need a desktop of at least 2560x1440.

## 2. Check

```powershell
.venv\Scripts\python -m csdemo_recorder preflight
```

This checks the paths to cs2.exe, HLAE.exe, AfxHookSource2.dll and ffmpeg, that Steam is running,
the free space on the HDD, the API token, and whether NVENC works (a real test encode). It prints
`preflight OK (encoder h264_nvenc)` or a list of problems.

`python -m csdemo_recorder plan batch.json` prints the CS2 cfg files for a batch (as returned by
`/api/internal/recorder/claim`) without starting anything. It is useful for debugging.

## 3. Run

```powershell
.venv\Scripts\python -m csdemo_recorder run --log-file D:\csdemo\recorder\recorder.log
```

Leave it running. Clips queue up in the web UI ("Klip yozish"), and the recorder handles them one
CS2 session per demo.

**Do not touch the PC while CS2 records.** The window must stay on screen; focus loss and
minimizing are handled by `engine_no_focus_sleep 0`, but a fullscreen game on top is not. If you
start playing CS2 yourself (your own cs2.exe), the recorder sees it before the next batch and waits.
It does not stop a batch that is already recording, so start your game after the CS2 window it
opened closes, or close that window: the recorder notices the crash and re-queues the clips.

### Start on login (Task Scheduler)

1. Task Scheduler → *Create Task…*
2. **General:** name `csdemo recorder`; select "Run only when user is logged on". CS2 needs your
   desktop session, so do **not** pick "whether user is logged on or not".
3. **Triggers:** *At log on* of your user (optionally delayed by 1 minute so Docker and Steam start
   first).
4. **Actions:** *Start a program*
   - Program: `D:\path\to\csdemo\recorder\.venv\Scripts\pythonw.exe`
   - Arguments: `-m csdemo_recorder run --log-file D:\csdemo\recorder\recorder.log`
   - Start in: `D:\path\to\csdemo\recorder` (so `.env` is found)
5. **Settings:** untick "Stop the task if it runs longer than …"; "If the task is already running:
   Do not start a new instance".

`pythonw.exe` runs without a console window. Watch the log file, or use `python.exe` to keep a
window open.

## Montages and effects (phase 5)

Nothing extra to install. Montage segments arrive as ordinary clips (one CS2 run per demo); the
recorder applies per-clip effects (HUD mode, X-ray, kill-feed highlight, voice chat, victim POV,
slow motion) and the 9:16 framing, then uploads. The server joins the segments and mixes the music.
Slow motion records `fps / speed` frames per game second, so a 0.25x segment takes about four
times longer to record. Details and sources: [DESIGN.md](DESIGN.md), "Phase 5".

## 4. Troubleshooting

- **Clip stays "Navbatda" (queued):** the recorder is not running, or it cannot reach Redis. Check
  `RECORDER_REDIS_URL` and the password.
- **"waiting: cs2.exe is running (pid …)":** a CS2 the recorder did not start is open. That is the
  safety guard working.
- **CS2 opens but nothing records:**
  - open the console (`~`) and type `exec csdemo_rec_go`;
  - look at `game\csgo\console.log`: lines `execing csdemo_rec_…` should appear.
  - If the batch times out, the clips are re-queued and fail after the third attempt with the
    error shown in the web UI.
- **NVENC fails:** update the NVIDIA driver, or set `RECORDER_ENCODER=libx264`.

## Development (Linux)

`RECORDER_BACKEND=fake` replaces CS2+HLAE with an FFmpeg test pattern. The rest of the pipeline
stays real: same FFmpeg command line, upload, API state, Telegram. To run it:

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
# whole stack (redis, API, worker, bot, recorder, fake Telegram) with a real demo:
E2E_DEMO=/path/to/demo.dem E2E_CLIPS=5 E2E_FAKE_MAX_SECONDS=8 scripts/e2e_linux.sh
# phase 5: 5 kills -> vertical montage with music, a full round, slow motion, Telegram
E2E_DRIVER=e2e_montage.py E2E_DEMO=/path/to/demo.dem scripts/e2e_linux.sh
```
