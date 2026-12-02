"""FakeRecorder: the whole pipeline without Windows/CS2/HLAE (Linux tests, CI).

It stands in for CS2+HLAE only: a "frame source" ffmpeg renders a test pattern
with the clip id / player / demo tick burnt in and writes raw bgr24 frames to a
pipe, exactly what HLAE feeds FFmpeg. The receiving side is the *same* FFmpeg
command line the HLAE backend gives HLAE (commands.ffmpeg_template_parts,
rendered like HLAE does), so the encoder settings, the vertical crop and the
"no raw frames on disk" property are exercised for real. A WAV is written into
the take folder like HLAE's startMovieWav, so the audio mux runs too.
The cfg plan for CS2 is written to <work>/plan for inspection.
"""

from __future__ import annotations

import logging
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ..commands import HLAE_PIXEL_FORMAT, ffmpeg_template_parts, render_template, video_filter
from ..media import mp4_complete
from ..models import Batch, ClipSpec
from .base import Backend, BatchOutcome, ProgressFn, Recorded, RecordedFn

log = logging.getLogger("csdemo_recorder.fake")
FRAME_RE = re.compile(r"^frame=(\d+)", re.M)


def _drawtext_escape(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _#.-]", "", s)[:40] or "player"


class FakeBackend(Backend):
    name = "fake"

    def preflight(self) -> list[str]:
        problems = []
        for exe in (self.cfg.ffmpeg_exe, self.cfg.ffprobe_exe):
            if shutil.which(str(exe)) is None and not Path(exe).is_file():
                problems.append(f"{exe} not found")
        return problems

    def _duration(self, batch: Batch, c: ClipSpec) -> float:
        d = c.duration_s(batch.tickrate)
        if self.cfg.fake_max_seconds:
            d = min(d, self.cfg.fake_max_seconds)
        return max(d, 0.5)

    def record_batch(self, batch: Batch, demo: Path, work_dir: Path, enc: list[str],
                     on_progress: ProgressFn, on_recorded: RecordedFn) -> BatchOutcome:  # fmt: skip
        out = BatchOutcome()
        plan = self.plan(batch, work_dir, enc)
        plan_dir = work_dir / "plan"
        plan_dir.mkdir(parents=True, exist_ok=True)
        for name, body in plan.files.items():
            (plan_dir / f"{name}.cfg").write_text(body + "\n", encoding="utf-8")
        if not demo.is_file():
            for c in batch.clips:
                out.failed[c.id] = f"demo {demo} missing"
            return out

        by_id = {c.id: c for c in batch.clips}
        for cid in plan.order:
            c = by_id[cid]
            video = Path(plan.outputs[cid])
            take = video.parent
            take.mkdir(parents=True, exist_ok=True)
            try:
                self._record_clip(batch, c, video, take, enc, on_progress)
            except Exception as e:  # noqa: BLE001
                log.error("fake recording of clip %s failed: %s", cid, e)
                out.failed[cid] = str(e)
                continue
            out.recorded.append(cid)
            wav = take / "take0000" / "audio.wav"
            on_recorded(Recorded(cid, video, wav if wav.is_file() else None))
        return out

    def _record_clip(self, batch: Batch, c: ClipSpec, video: Path, take: Path, enc: list[str], on_progress: ProgressFn) -> None:
        fps, w, h = batch.fps, batch.width, batch.height
        dur = self._duration(batch, c)
        total_frames = max(int(dur * fps), 1)
        ffmpeg = str(self.cfg.ffmpeg_exe)
        label = _drawtext_escape(f"clip {c.id} {c.player_name} R{c.round} {c.kind}")
        tick_expr = f"%{{eif\\:{c.start_tick}+n*{batch.tickrate}/{fps}\\:d}}"
        fsize = max(h // 20, 16)
        draw = (
            f"drawtext=text='csdemo FAKE {label}':x=40:y=40:fontsize={fsize}:fontcolor=white:box=1:boxcolor=black@0.6,"
            f"drawtext=text='tick {tick_expr} / {c.end_tick}  slot {c.spec_slot}':x=40:y={40 + fsize * 2}:"
            f"fontsize={fsize}:fontcolor=yellow:box=1:boxcolor=black@0.6"
        )
        source = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostats", "-stats_period", "0.2", "-progress", "pipe:2",
                  "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={fps}", "-t", f"{dur:.3f}",
                  "-vf", draw, "-f", "rawvideo", "-pix_fmt", HLAE_PIXEL_FORMAT, "pipe:1"]  # fmt: skip
        parts = ffmpeg_template_parts(ffmpeg, video, enc, video_filter(c.orientation, w, h))
        encoder = shlex.split(render_template(parts, ffmpeg_exe=ffmpeg, width=w, height=h, fps=fps))

        if self.cfg.record_audio:
            wav = take / "take0000" / "audio.wav"
            wav.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                            "-i", f"sine=frequency=440:sample_rate=48000:duration={dur:.3f}", str(wav)],
                           check=True, timeout=120)  # fmt: skip

        src = subprocess.Popen(source, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.registry.add(src.pid)
        enc_p = subprocess.Popen(encoder, stdin=src.stdout, stderr=subprocess.PIPE)
        self.registry.add(enc_p.pid)
        src.stdout.close()  # the encoder owns the read end now

        def pump():
            buf = ""
            for line in iter(src.stderr.readline, b""):
                buf = line.decode(errors="replace")
                m = FRAME_RE.match(buf)
                if m:
                    on_progress(c.id, min(int(m.group(1)) / total_frames, 1.0))

        t = threading.Thread(target=pump, daemon=True)
        t.start()
        deadline = time.monotonic() + dur * self.cfg.speed_factor * 10 + 120
        try:
            while enc_p.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError("fake recording timed out")
                time.sleep(0.2)
            src.wait(timeout=30)
            t.join(timeout=5)
            if src.returncode != 0 or enc_p.returncode != 0:
                err = enc_p.stderr.read().decode(errors="replace")[-400:]
                raise RuntimeError(f"ffmpeg failed (source {src.returncode}, encoder {enc_p.returncode}): {err}")
        finally:
            for p in (src, enc_p):
                if p.poll() is None:
                    p.kill()
                    p.wait()
                self.registry.discard(p.pid)
        if not mp4_complete(video):
            raise RuntimeError("encoder did not produce a complete MP4")
        on_progress(c.id, 1.0)
