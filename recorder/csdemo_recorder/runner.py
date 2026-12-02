"""Recorder orchestration: guard -> preflight -> claim -> demo -> backend -> finalize -> upload."""

from __future__ import annotations

import logging
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .api import ApiClient, ApiError
from .backends import make_backend
from .backends.base import Recorded
from .config import RecorderSettings
from .demos import ensure_demo
from .encoders import args_for
from .guard import busy_reason
from .commands import output_size
from .effects import post_plan
from .media import finalize, finalize_post, probe
from .models import Batch
from .preflight import run_preflight
from .procs import ProcessRegistry

log = logging.getLogger("csdemo_recorder")


class NotNow(Exception):
    """Recording must wait (owner playing, preflight failed). Carries the retry delay."""

    def __init__(self, reason: str, defer_s: int):
        super().__init__(reason)
        self.reason, self.defer_s = reason, defer_s


class Recorder:
    def __init__(self, cfg: RecorderSettings, api: ApiClient | None = None):
        self.cfg = cfg
        cfg.work_dir.mkdir(parents=True, exist_ok=True)
        self.registry = ProcessRegistry(cfg.state_file)
        self.api = api or ApiClient(cfg.api_url, cfg.token, cfg.id)
        self.backend = make_backend(cfg, self.registry)
        self._preflight_ok_until = 0.0
        self.encoder: str | None = None

    # ------------------------------------------------------------------ lifecycle
    def recover(self) -> None:
        """After a crash/restart: kill our own leftovers, give unfinished clips back to the queue."""
        killed = self.registry.kill_owned()
        if killed:
            log.warning("cleaned up %s leftover processes from a previous run", len(killed))
        try:
            requeued = self.api.reset()
            if requeued:
                log.warning("re-queued unfinished clips: %s", requeued)
        except ApiError as e:
            log.error("could not reset unfinished clips: %s", e)

    def preflight(self, force: bool = False) -> list[str]:
        if not force and time.monotonic() < self._preflight_ok_until:
            return []
        problems, encoder = run_preflight(self.cfg, self.backend, self.api)
        if not problems:
            self.encoder = encoder
            self._preflight_ok_until = time.monotonic() + 600
        return problems

    # ------------------------------------------------------------------ job
    def handle(self, clip_id: int) -> str:
        reason = busy_reason(self.cfg, self.registry)
        if reason:
            self.api.status(clip_id, "queued", note=f"waiting: {reason}")
            raise NotNow(reason, self.cfg.busy_retry_s)
        problems = self.preflight()
        if problems:
            msg = "recorder preflight failed: " + "; ".join(problems)
            self.api.status(clip_id, "queued", note=msg[:1000])
            raise NotNow(msg, self.cfg.preflight_retry_s)

        raw = self.api.claim(clip_id)
        if raw is None:
            return "nothing to do (already recorded, deleted or claimed with another batch)"
        batch = Batch.from_api(raw)
        ids = [c.id for c in batch.clips]
        log.info("batch for match %s: clips %s at %sx%s@%s", batch.match_id, ids, batch.width, batch.height, batch.fps)
        try:
            demo = ensure_demo(self.api, self.cfg.demo_cache_dir, batch.match_id, batch.demo_url,
                               batch.demo_sha256, self.cfg.demo_cache_max)  # fmt: skip
        except Exception as e:  # noqa: BLE001
            for cid in ids:
                self.api.status(cid, "failed", error=f"demo download failed: {e}")
            return "demo download failed"
        return self.record(batch, demo)

    def record(self, batch: Batch, demo: Path) -> str:
        work = self.cfg.work_dir / f"match_{batch.match_id}_{int(time.time())}"
        work.mkdir(parents=True, exist_ok=True)
        enc_name = self.encoder or "libx264"
        enc = args_for(self.cfg, enc_name)
        finished: dict[int, str] = {}
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="finalize")
        futures = []

        def on_progress(cid: int, frac: float) -> None:
            # recording is 90 % of the bar, finalize/upload the rest
            self.api.progress(cid, "recording", 0.9 * frac)

        def on_recorded(r: Recorded) -> None:
            self.api.status(r.clip_id, "encoding", progress=0.92)
            futures.append(pool.submit(self._deliver, r, enc_name, finished, batch, enc))

        try:
            outcome = self.backend.record_batch(batch, demo, work, enc, on_progress, on_recorded)
        finally:
            pool.shutdown(wait=True)
        for f in futures:
            f.result()
        for cid, err in outcome.failed.items():
            if outcome.retryable:
                self.api.status(cid, "queued", note=f"retrying after: {err}"[:1000])
            else:
                self.api.status(cid, "failed", error=err)
        shutil.rmtree(work, ignore_errors=True)
        ok = [cid for cid, st in finished.items() if st == "done"]
        return f"match {batch.match_id}: {len(ok)}/{len(batch.clips)} clips done"

    def _deliver(self, r: Recorded, encoder: str, finished: dict[int, str], batch: Batch | None = None,
                 enc: list[str] | None = None) -> None:  # fmt: skip
        cfg = self.cfg
        try:
            if cfg.result_mode == "register":
                # written straight into the clip folder the API serves (same HDD folder)
                target = cfg.clip_dir / f"rec_{r.clip_id}_{int(time.time())}.mp4"
            else:
                # uploaded to the API; the local file is temporary (next to the raw video)
                target = r.video.with_name(f"final_{r.clip_id}.mp4")
            spec = next((c for c in batch.clips if c.id == r.clip_id), None) if batch is not None else None
            post = None
            if spec is not None and spec.effects is not None:
                ow, oh = output_size(spec.orientation, batch.width, batch.height)
                post = post_plan(spec.effects, orientation=spec.orientation, in_w=batch.width, in_h=batch.height,
                                 out_w=ow, out_h=oh, fps=batch.fps, start_tick=spec.start_tick, end_tick=spec.end_tick,
                                 tickrate=batch.tickrate, has_audio=r.wav is not None)  # fmt: skip
            if post is not None and post.graph:
                dest = finalize_post(str(cfg.ffmpeg_exe), r.video, r.wav, target, post.graph, enc or [], cfg.audio_bitrate)
            else:
                dest = finalize(str(cfg.ffmpeg_exe), r.video, r.wav, target, cfg.audio_bitrate)
            info = probe(str(cfg.ffprobe_exe), dest)
            meta = {"duration_s": info["duration_s"], "width": info["width"], "height": info["height"], "encoder": encoder}
            self.api.status(r.clip_id, "encoding", progress=0.96)
            if cfg.result_mode == "register":
                self.api.register(r.clip_id, dest.name, meta)
            else:
                self.api.upload(r.clip_id, dest, meta)
                if cfg.keep_local_copy:
                    cfg.clip_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dest), str(cfg.clip_dir / f"clip_{r.clip_id}.mp4"))
                else:
                    dest.unlink(missing_ok=True)
            finished[r.clip_id] = "done"
            log.info("clip %s delivered (%s, %.1fs, %sx%s)", r.clip_id, encoder, info["duration_s"] or 0, info["width"], info["height"])
        except Exception as e:  # noqa: BLE001
            log.error("clip %s: finalize/upload failed: %s", r.clip_id, e)
            finished[r.clip_id] = "failed"
            self.api.status(r.clip_id, "failed", error=f"finalize/upload failed: {e}"[:1000])
        finally:
            for p in (r.video, r.wav):
                if p is not None:
                    Path(p).unlink(missing_ok=True)
