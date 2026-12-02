"""Backend interface: turn a batch of clips of one demo into raw MP4 files (one CS2 run)."""

from __future__ import annotations

import abc
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..commands import CfgPlan, GameOptions, build_plan
from ..config import RecorderSettings
from ..models import Batch
from ..procs import ProcessRegistry


@dataclass
class Recorded:
    clip_id: int
    video: Path  # encoded by FFmpeg from the frame pipe (no audio yet)
    wav: Path | None  # game audio, if recorded


@dataclass
class BatchOutcome:
    recorded: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)  # clip id -> error
    retryable: bool = False  # failure was environmental (crash/timeout/owner): requeue


ProgressFn = Callable[[int, float], None]  # (clip id, 0..1)
RecordedFn = Callable[[Recorded], None]


class Backend(abc.ABC):
    name = "base"

    def __init__(self, cfg: RecorderSettings, registry: ProcessRegistry):
        self.cfg = cfg
        self.registry = registry

    @abc.abstractmethod
    def preflight(self) -> list[str]:
        """Problems that prevent recording (empty = ready)."""

    @abc.abstractmethod
    def record_batch(self, batch: Batch, demo: Path, work_dir: Path, enc: list[str],
                     on_progress: ProgressFn, on_recorded: RecordedFn) -> BatchOutcome:  # fmt: skip
        """Record every clip of the batch; call on_recorded as soon as a clip's video is final."""

    def game_options(self) -> GameOptions:
        c = self.cfg
        return GameOptions(hud=c.hud, player_voices=c.player_voices, volume=c.volume,
                           record_audio=c.record_audio, setup_lead_s=c.setup_lead_s, hide_demoui=c.hide_demoui)  # fmt: skip

    def plan(self, batch: Batch, work_dir: Path, enc: list[str]) -> CfgPlan:
        return build_plan(batch, work_dir=work_dir, ffmpeg_exe=self.cfg.ffmpeg_exe, enc=enc, opts=self.game_options())

    def batch_timeout(self, batch: Batch) -> float:
        return self.cfg.launch_timeout_s + batch.total_seconds() * self.cfg.speed_factor + 120
