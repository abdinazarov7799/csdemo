"""Encoder selection: NVENC when it actually works on this GPU, else libx264 (clipforge detect_gpu_encoder)."""

from __future__ import annotations

import functools
import logging
import subprocess

from .commands import encoder_args
from .config import RecorderSettings

log = logging.getLogger("csdemo_recorder.encoders")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def args_for(cfg: RecorderSettings, encoder: str) -> list[str]:
    return encoder_args(encoder, nvenc_preset=cfg.nvenc_preset, nvenc_cq=cfg.nvenc_cq,
                        x264_preset=cfg.x264_preset, x264_crf=cfg.x264_crf)  # fmt: skip


def encoder_works(ffmpeg: str, enc_args: list[str]) -> bool:
    # A listed encoder (ffmpeg -encoders) may still fail without a suitable GPU/driver:
    # encode a few frames to be sure.
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.2",
           *enc_args, "-f", "null", "-"]  # fmt: skip
    try:
        return subprocess.run(cmd, capture_output=True, timeout=60, creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@functools.lru_cache(maxsize=8)
def _detect(ffmpeg: str, nvenc_args: tuple[str, ...]) -> str:
    if encoder_works(ffmpeg, list(nvenc_args)):
        return "h264_nvenc"
    log.warning("h264_nvenc is not usable here, falling back to libx264")
    return "libx264"


def pick_encoder(cfg: RecorderSettings) -> str:
    if cfg.encoder != "auto":
        return cfg.encoder
    return _detect(str(cfg.ffmpeg_exe), tuple(args_for(cfg, "h264_nvenc")))
