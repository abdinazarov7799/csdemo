"""Demo archive: parsed demos are kept zstd-compressed for the recorder.

Phase 1 deleted every demo right after parsing. Recording a clip needs the demo,
so since phase 2 a parsed demo is compressed into the archive directory (meant
to live on the HDD) and deleted after ``CSDEMO_DEMO_RETENTION_DAYS`` days by a
cron job of the parse worker. Clips that were already recorded stay.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import zstandard

from csdemo.decompress import sniff

log = logging.getLogger("csdemo.archive")
CHUNK = 1 << 20


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def archive_demo(plain_demo: Path, original_upload: Path, dest_dir: Path, match_id: int, level: int = 10) -> tuple[Path, int, str]:
    """Write ``<dest_dir>/match_<id>.dem.zst`` and return (path, size, sha256).

    If the upload already is a zstd file it is copied as is (no recompression);
    otherwise the decompressed ``plain_demo`` is compressed. The file is written
    under a temporary name and renamed, so a crash never leaves a partial archive.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"match_{match_id}.dem.zst"
    tmp = dest.with_name(dest.name + ".part")
    try:
        if sniff(original_upload) == "zst":
            shutil.copyfile(original_upload, tmp)
        else:
            cctx = zstandard.ZstdCompressor(level=level, threads=-1)
            with open(plain_demo, "rb") as fin, open(tmp, "wb") as fout:
                cctx.copy_stream(fin, fout, read_size=CHUNK, write_size=CHUNK)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest, dest.stat().st_size, _sha256(dest)


def expiry(days: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) + timedelta(days=days)


# A demo whose clips were requested this recently is kept even past its expiry
# (belt and braces next to the row lock below).
RECENT_CLIP_GRACE = timedelta(minutes=30)


def cleanup_expired_archives(now: datetime | None = None) -> int:
    """Delete archived demos past their expiry (skips demos with active or very recent clips).

    Race with a clip request (security review): the archive row is locked
    (SELECT ... FOR UPDATE) while it is checked and deleted, and clip requests
    lock the same row while they check the archive and insert the clip
    (:func:`lock_archive`), so a clip can never be queued for a demo that is
    being deleted.
    """
    from sqlalchemy import select

    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models_clips import CLIP_ACTIVE, Clip, DemoArchive

    now = now or datetime.now(timezone.utc)
    deleted = 0
    with get_sessionmaker()() as s:
        ids = s.scalars(select(DemoArchive.match_id).where(DemoArchive.path.is_not(None))).all()
    for mid in ids:
        with get_sessionmaker()() as s:
            a = s.scalars(select(DemoArchive).where(DemoArchive.match_id == mid).with_for_update()).first()
            if a is None or a.path is None:
                continue
            exp = a.expires_at
            if exp is None or (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) > now:
                continue
            busy = s.scalars(
                select(Clip.id).where(Clip.match_id == mid, Clip.status.in_(CLIP_ACTIVE)).limit(1)
            ).first()
            recent = s.scalars(
                select(Clip.id).where(Clip.match_id == mid, Clip.created_at > now - RECENT_CLIP_GRACE).limit(1)
            ).first()
            if busy is not None or recent is not None:
                continue
            try:
                Path(a.path).unlink(missing_ok=True)
            except OSError:  # pragma: no cover
                log.warning("could not delete archived demo %s", a.path, exc_info=True)
                continue
            log.info("archived demo of match %s expired, deleted %s", mid, a.path)
            a.path, a.deleted_at = None, now
            deleted += 1
            s.commit()
    return deleted


def lock_archive(s, match_id: int):
    """Lock the archive row of ``match_id`` for the rest of the transaction and return the
    archive if its file still exists (else None). Call before inserting clips for it."""
    from sqlalchemy import select

    from csdemo.api.models_clips import DemoArchive

    a = s.scalars(select(DemoArchive).where(DemoArchive.match_id == match_id).with_for_update()).first()
    if a is None or not a.path or not Path(a.path).exists():
        return None
    return a
