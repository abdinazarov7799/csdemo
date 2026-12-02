"""Hand a fully received demo file to the ingest pipeline.

Shared by the multipart upload (POST /api/demos) and the resumable tus upload
(/api/uploads/): same validation, sha256 dedupe and parse enqueueing.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.decompress import sniff

from .ingest import process_match
from .models import Match

ALLOWED_SUFFIXES = (".dem", ".dem.gz", ".dem.zst", ".dem.bz2", ".gz", ".zst", ".bz2")


def check_filename(name: str | None) -> str:
    fname = Path(name or "demo.dem").name
    if not fname.lower().endswith(ALLOWED_SUFFIXES):
        raise HTTPException(400, "expected a .dem, .dem.gz, .dem.zst or .dem.bz2 file")
    return fname


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


async def accept_demo(
    db: Session, path: Path, fname: str, digest: str, background: BackgroundTasks | None
) -> dict:
    """Validate ``path`` (owned by the caller until this returns) and queue it for parsing.

    On a duplicate (same sha256, not failed) the file is deleted and the existing
    match is returned. Raises HTTPException(400) for empty / non-demo files.
    """
    if path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        raise HTTPException(400, "empty file")
    if sniff(path) == "unknown":
        path.unlink(missing_ok=True)
        raise HTTPException(400, "not a CS2 demo or a supported compressed demo")
    existing = db.scalars(
        select(Match).where(Match.demo_sha256 == digest, Match.status != "failed").order_by(Match.id)
    ).first()
    if existing is not None:
        path.unlink(missing_ok=True)
        return {"match_id": existing.id, "status": existing.status}

    match = Match(status="queued", original_filename=fname[:255], demo_sha256=digest, upload_path=str(path))
    db.add(match)
    db.commit()
    if queue.enabled():
        await queue.enqueue_parse(match.id)
    elif background is not None:
        background.add_task(process_match, match.id)
    else:  # pragma: no cover - every caller passes BackgroundTasks without a queue
        raise RuntimeError("no queue and no background task runner")
    return {"match_id": match.id, "status": "queued"}
