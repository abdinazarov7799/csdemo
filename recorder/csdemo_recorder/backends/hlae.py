"""HLAE + CS2 backend (Windows). Command details: commands.py; background: DESIGN.md.

Lifecycle of one batch:
  1. write the cfg plan into CS2's cfg folder (files prefixed csdemo_rec_),
  2. start HLAE -> it injects AfxHookSource2 and starts CS2 with -insecure +playdemo,
  3. HLAE exits right after starting the game (clipforge note), so the new
     cs2.exe is identified (not present before, created after launch) and
     registered as ours,
  4. tail console.log (-condebug) for the "execing csdemo_rec_*" markers to
     report progress and to know when each clip's FFmpeg output is final,
  5. the last clip schedules "quit"; on crash/timeout only processes in the
     registry are killed (never a CS2 the recorder did not start).
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path

import psutil

from ..commands import GO, PREFIX, cs2_cmdline, cs2_paths, hlae_argv, hook_dll, parse_markers
from ..media import find_wav, mp4_complete
from ..models import Batch
from .base import Backend, BatchOutcome, ProgressFn, Recorded, RecordedFn

log = logging.getLogger("csdemo_recorder.hlae")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FINALIZE_TIMEOUT_S = 90


class ConsoleTail:
    """Reads what CS2 appended to console.log since the launch."""

    def __init__(self, path: Path):
        self.path = path
        self.offset = path.stat().st_size if path.exists() else 0

    def read(self) -> str:
        try:
            size = self.path.stat().st_size
        except OSError:
            return ""
        if size < self.offset:  # truncated / recreated
            self.offset = 0
        if size == self.offset:
            return ""
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            data = f.read(size - self.offset)
        self.offset = size
        return data.decode("utf-8", errors="replace")


class HlaeBackend(Backend):
    name = "hlae"

    @property
    def cfg_dir(self) -> Path:
        return Path(str(cs2_paths(self.cfg.cs2_exe)[0]))

    @property
    def console_log(self) -> Path:
        return Path(str(cs2_paths(self.cfg.cs2_exe)[1]))

    def preflight(self) -> list[str]:
        c, problems = self.cfg, []
        if sys.platform != "win32":
            problems.append("the HLAE backend runs on Windows only (use RECORDER_BACKEND=fake for tests)")
        if not Path(c.cs2_exe).is_file():
            problems.append(f"cs2.exe not found: {c.cs2_exe}")
        if not Path(c.hlae_exe).is_file():
            problems.append(f"HLAE.exe not found: {c.hlae_exe}")
        elif not Path(hook_dll(c.hlae_exe)).is_file():
            problems.append(f"AfxHookSource2.dll not found: {hook_dll(c.hlae_exe)} (HLAE too old for CS2?)")
        if not Path(c.ffmpeg_exe).is_file():
            problems.append(f"ffmpeg.exe not found: {c.ffmpeg_exe} (RECORDER_FFMPEG_EXE must be a full path)")
        if Path(c.cs2_exe).is_file() and not self.cfg_dir.is_dir():
            problems.append(f"CS2 cfg folder not found: {self.cfg_dir}")
        if not any((p.info.get("name") or "").lower() == "steam.exe" for p in psutil.process_iter(["name"])):
            problems.append("Steam is not running (CS2 needs Steam logged into the recorder account)")
        return problems

    # ------------------------------------------------------------------ files
    def _write_cfgs(self, files: dict[str, str]) -> None:
        self._remove_cfgs()
        for name, body in files.items():
            (self.cfg_dir / f"{name}.cfg").write_text(body + "\n", encoding="utf-8", newline="\n")

    def _remove_cfgs(self) -> None:
        for p in self.cfg_dir.glob(f"{PREFIX}*.cfg"):
            try:
                p.unlink()
            except OSError:
                pass

    def _game_pids(self) -> set[int]:
        return {p.pid for p in psutil.process_iter(["name"]) if (p.info.get("name") or "").lower() in self.cfg.game_names}

    # ------------------------------------------------------------------ run
    def record_batch(self, batch: Batch, demo: Path, work_dir: Path, enc: list[str],
                     on_progress: ProgressFn, on_recorded: RecordedFn) -> BatchOutcome:  # fmt: skip
        out = BatchOutcome()
        plan = self.plan(batch, work_dir, enc)
        for cid in plan.order:
            Path(plan.outputs[cid]).parent.mkdir(parents=True, exist_ok=True)
        self._write_cfgs(plan.files)
        tail = ConsoleTail(self.console_log)

        before = self._game_pids()
        launched_at = time.time()
        argv = hlae_argv(self.cfg.hlae_exe, self.cfg.cs2_exe,
                         cs2_cmdline(demo, batch.width, batch.height, self.cfg.extra_launch_args))  # fmt: skip
        log.info("starting HLAE: %s", subprocess.list2cmdline(argv))
        hlae = subprocess.Popen(argv, creationflags=NO_WINDOW)
        self.registry.add(hlae.pid)

        started = time.monotonic()
        deadline = started + self.batch_timeout(batch)
        game: psutil.Process | None = None
        went = False
        current: int | None = None
        ended: list[int] = []  # recorded, waiting for FFmpeg to finalize the file
        ended_at: dict[int, float] = {}
        done: set[int] = set()
        stage_of = {}
        for cid in plan.order:
            for st in ("setup", "spec", "start", "end"):
                stage_of[plan.stage(cid, st)] = (cid, st)

        try:
            while True:
                now = time.monotonic()
                if game is None:
                    for pid in self._game_pids() - before:
                        try:
                            p = psutil.Process(pid)
                            if p.create_time() >= launched_at - 2:
                                game = p
                                self.registry.add(pid)
                                log.info("CS2 started (pid %s)", pid)
                        except psutil.Error:
                            pass
                    if game is None and hlae.poll() not in (None, 0):
                        raise RuntimeError(f"HLAE exited with code {hlae.returncode} before CS2 started")

                for marker in parse_markers(tail.read()):
                    if marker == GO:
                        went = True
                    elif marker.startswith(f"{PREFIX}p_") and current is not None:
                        tick = int(marker.rsplit("_", 1)[1])
                        t = plan.ticks[current]
                        on_progress(current, (tick - t.start) / max(t.end - t.start, 1))
                    elif marker in stage_of:
                        cid, st = stage_of[marker]
                        if st == "start":
                            current = cid
                            on_progress(cid, 0.0)
                        elif st == "end" and cid not in ended and cid not in done:
                            ended.append(cid)
                            ended_at[cid] = now
                            on_progress(cid, 1.0)

                for cid in list(ended):
                    video = Path(plan.outputs[cid])
                    if mp4_complete(video):
                        ended.remove(cid)
                        done.add(cid)
                        out.recorded.append(cid)
                        on_recorded(Recorded(cid, video, find_wav(video.parent) if self.cfg.record_audio else None))
                    elif now - ended_at[cid] > FINALIZE_TIMEOUT_S:
                        ended.remove(cid)
                        done.add(cid)
                        out.failed[cid] = "FFmpeg did not finalize the video (check the HLAE ffmpeg setup)"

                if len(done) == len(plan.order):
                    if game is not None:
                        try:
                            game.wait(timeout=60)  # the plan quits the game after the last clip
                        except psutil.Error:
                            pass
                    return out
                if not went and now - started > self.cfg.launch_timeout_s:
                    raise TimeoutError("CS2 did not start playing the demo in time (no csdemo_rec_go marker)")
                if now > deadline:
                    raise TimeoutError("recording timed out")
                if game is not None and not game.is_running():
                    # give FFmpeg a moment, then treat the rest as crashed
                    if not ended:
                        raise RuntimeError(f"CS2 exited before all clips were recorded (exit code {self._exit_code(game)})")
                time.sleep(0.5)
        except Exception as e:  # noqa: BLE001
            log.error("batch for match %s failed: %s", batch.match_id, e)
            out.retryable = True
            for cid in plan.order:
                if cid not in done:
                    out.failed[cid] = str(e)
            return out
        finally:
            self.registry.kill_owned()  # only what we started; normally nothing is left
            self._remove_cfgs()

    @staticmethod
    def _exit_code(p: psutil.Process) -> str:
        try:
            return str(p.wait(timeout=0))
        except (psutil.Error, psutil.TimeoutExpired):
            return "?"
