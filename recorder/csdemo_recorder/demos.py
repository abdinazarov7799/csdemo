"""Demo cache: download the archived demo once per batch, verify, decompress for CS2."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import zstandard

from .api import ApiClient

log = logging.getLogger("csdemo_recorder.demos")
DEMO_MAGIC = b"PBDEMS2\x00"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def ensure_demo(api: ApiClient, cache_dir: Path, match_id: int, url: str, sha256: str | None, keep: int = 3) -> Path:
    """Return a local plain .dem for the match (cached by archive hash)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = (sha256 or f"match{match_id}")[:16]
    dem = cache_dir / f"match_{match_id}_{key}.dem"
    if dem.is_file():
        dem.touch()
        return dem
    zst = cache_dir / f"match_{match_id}_{key}.dem.zst"
    log.info("downloading demo of match %s", match_id)
    api.download_demo(url, zst)
    try:
        if sha256 and _sha256(zst) != sha256:
            raise RuntimeError("downloaded demo does not match its sha256")
        tmp = dem.with_name(dem.name + ".part")
        with open(zst, "rb") as fin, open(tmp, "wb") as fout:
            zstandard.ZstdDecompressor().copy_stream(fin, fout, read_size=1 << 20, write_size=1 << 20)
        with open(tmp, "rb") as f:
            if not f.read(8).startswith(DEMO_MAGIC):
                tmp.unlink(missing_ok=True)
                raise RuntimeError("archived file is not a CS2 demo")
        tmp.replace(dem)
    finally:
        zst.unlink(missing_ok=True)
    _evict(cache_dir, keep)
    return dem


def _evict(cache_dir: Path, keep: int) -> None:
    demos = sorted(cache_dir.glob("match_*.dem"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in demos[keep:]:
        try:
            old.unlink()
        except OSError:  # in use by CS2
            pass
