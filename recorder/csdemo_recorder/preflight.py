"""Preflight checks before a batch (like clipforge's preflight.rs): disk, tools, API, encoder."""

from __future__ import annotations

import shutil
from pathlib import Path

from .api import ApiClient, ApiError
from .backends.base import Backend
from .config import RecorderSettings
from .encoders import pick_encoder

GB = 1024**3


def free_gb(path: Path) -> float | None:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / GB
    except OSError:
        return None


def writable(path: Path) -> bool:
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
        probe = Path(path) / ".csdemo-write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
        return True
    except OSError:
        return False


def run_preflight(cfg: RecorderSettings, backend: Backend, api: ApiClient | None = None) -> tuple[list[str], str | None]:
    """Return (problems, encoder). Problems are human-readable; empty means ready."""
    problems = list(backend.preflight())
    for label, d in (("work dir", cfg.work_dir), ("demo cache", cfg.demo_cache_dir), ("clip dir", cfg.clip_dir)):
        if not writable(d):
            problems.append(f"{label} {d} is not writable")
            continue
        free = free_gb(d)
        if free is not None and free < cfg.min_free_gb:
            problems.append(f"{label} {d}: only {free:.1f} GB free (need {cfg.min_free_gb:g} GB)")
    if not cfg.token:
        problems.append("RECORDER_TOKEN is not set")
    if api is not None and cfg.token:
        try:
            api.health()
            api.check_token()
        except ApiError as e:
            problems.append(f"API not usable: {e}")
    encoder = None
    if not any("ffmpeg" in p for p in problems):
        encoder = pick_encoder(cfg)
    return problems, encoder
