"""Internal API for the Windows recorder (Authorization: Bearer $RECORDER_TOKEN).

Not used by the web UI. The recorder pulls ``record_clip`` jobs from the
``csdemo:video`` Redis queue and then talks to these endpoints:

  POST /api/internal/recorder/claim        {clip_id, recorder_id} -> batch | {"batch": null}
  GET  /api/internal/demos/{match_id}      archived demo (.dem.zst), Range supported
  POST /api/internal/clips/{id}/status     {status, progress, note, error}
  PUT  /api/internal/clips/{id}/file       raw MP4 body -> stored in the clip dir, done
  POST /api/internal/clips/{id}/register   {file_name, ...} -> file already in the clip dir, done
  POST /api/internal/recorder/reset        {recorder_id} -> re-queue its unfinished clips
"""

from __future__ import annotations

import hmac
import logging
import os
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.api.models import utcnow
from csdemo.clips.service import MAX_CLIP_ATTEMPTS, archive_of, claim_batch, clip_dict
from csdemo.montage.hooks import segment_finished

from .config import get_settings
from .db import get_db
from .models_clips import Clip

log = logging.getLogger("csdemo.api.internal")
MP4_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,200}\.mp4$")


def recorder_auth(authorization: str = Header(default="")) -> None:
    token = get_settings().recorder_token
    if not token:
        raise HTTPException(503, "CSDEMO_RECORDER_TOKEN is not configured")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(value.strip(), token):
        raise HTTPException(401, "invalid recorder token")


router = APIRouter(prefix="/api/internal", dependencies=[Depends(recorder_auth)], tags=["internal"])


class ClaimIn(BaseModel):
    clip_id: int
    recorder_id: str = Field(min_length=1, max_length=64)


@router.post("/recorder/claim")
def claim(body: ClaimIn, db: Session = Depends(get_db)) -> dict:
    return {"batch": claim_batch(db, body.clip_id, body.recorder_id)}


@router.get("/demos/{match_id}")
def demo_file(match_id: int, db: Session = Depends(get_db)):
    a = archive_of(db, match_id)
    if a is None:
        raise HTTPException(404, "demo not archived")
    path = a.path
    db.close()  # release the pooled connection before the (long) download streams
    return FileResponse(path, media_type="application/zstd", filename=Path(path).name)


class StatusIn(BaseModel):
    status: Literal["queued", "recording", "encoding", "failed"]
    progress: float | None = Field(default=None, ge=0, le=1)
    note: str | None = None
    error: str | None = None
    recorder_id: str | None = None


def _clip(db: Session, clip_id: int) -> Clip:
    c = db.get(Clip, clip_id)
    if c is None:
        raise HTTPException(404, "clip not found")
    return c


@router.post("/clips/{clip_id}/status")
async def set_status(clip_id: int, body: StatusIn, db: Session = Depends(get_db)) -> dict:
    c = _clip(db, clip_id)
    if c.status in ("done",):
        raise HTTPException(409, "clip already done")
    requeue = body.status == "queued" and c.status != "queued"
    if requeue and (c.attempts or 0) >= MAX_CLIP_ATTEMPTS:
        # a batch that keeps timing out / crashing must not loop forever
        body = body.model_copy(update={"status": "failed", "error": f"gave up after {c.attempts} attempts: {body.note or ''}".strip()})
        requeue = False
    c.status = body.status
    if body.progress is not None:
        c.progress = body.progress
    c.note = body.note
    if body.status == "failed":
        c.error = (body.error or "recording failed")[:4000]
        c.finished_at = utcnow()
    elif body.error is None:
        c.error = None
    if requeue:
        c.recorder_id = None
        c.progress = 0.0
    c.updated_at = utcnow()
    db.commit()
    if requeue and queue.enabled():
        await queue.enqueue_record(c.id, defer_s=get_settings().clip_batch_delay_s)
    if c.status == "failed":
        await segment_finished(db, c)  # phase 5: a failed segment may complete its montage
    return clip_dict(c)


async def _finish(db: Session, c: Clip, file_name: str, size: int, duration_s, width, height, encoder) -> dict:
    c.status, c.progress, c.note, c.error = "done", 1.0, None, None
    c.file_name, c.file_size = file_name, size
    c.duration_s, c.width, c.height, c.encoder = duration_s, width, height, encoder
    c.finished_at = c.updated_at = utcnow()
    db.commit()
    if await segment_finished(db, c):
        pass  # phase 5: a montage segment is not sent on its own; its job is composed instead
    elif queue.enabled():
        await queue.enqueue_notify(c.id)
    log.info("clip %s done: %s (%s bytes)", c.id, file_name, size)
    return clip_dict(c)


def _check_mp4(path: Path) -> None:
    with open(path, "rb") as f:
        head = f.read(12)
    if len(head) < 12 or head[4:8] != b"ftyp":
        raise HTTPException(400, "not an MP4 file")


@router.put("/clips/{clip_id}/file")
async def upload_file(
    clip_id: int,
    request: Request,
    duration_s: float | None = None,
    width: int | None = None,
    height: int | None = None,
    encoder: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    c = _clip(db, clip_id)
    db.commit()  # release the pooled connection while the body streams in (c stays loaded)
    settings = get_settings()
    settings.clips_dir.mkdir(parents=True, exist_ok=True)
    name = f"clip_{c.id}.mp4"
    dest = settings.clips_dir / name
    tmp = dest.with_name(name + ".part")
    limit = settings.max_clip_upload_mb * 1024 * 1024
    size = 0
    try:
        with open(tmp, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, "clip too large")
                out.write(chunk)
        _check_mp4(tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return await _finish(db, c, name, size, duration_s, width, height, encoder)


class RegisterIn(BaseModel):
    file_name: str
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    encoder: str | None = None


@router.post("/clips/{clip_id}/register")
async def register_file(clip_id: int, body: RegisterIn, db: Session = Depends(get_db)) -> dict:
    """The recorder wrote the MP4 straight into the shared clip dir (same HDD folder)."""
    c = _clip(db, clip_id)
    if not MP4_NAME_RE.match(body.file_name):
        raise HTTPException(400, "invalid file name")
    path = get_settings().clips_dir / body.file_name
    if not path.is_file():
        raise HTTPException(404, f"{body.file_name} not found in the clip dir")
    _check_mp4(path)
    return await _finish(db, c, body.file_name, path.stat().st_size, body.duration_s, body.width, body.height, body.encoder)


class ResetIn(BaseModel):
    recorder_id: str


@router.post("/recorder/reset")
async def reset(body: ResetIn, db: Session = Depends(get_db)) -> dict:
    """Crash recovery: the recorder restarted, its unfinished clips go back to the queue."""
    rows = db.scalars(
        select(Clip).where(Clip.recorder_id == body.recorder_id, Clip.status.in_(("recording", "encoding")))
    ).all()
    ids = []
    for c in rows:
        if (c.attempts or 0) >= MAX_CLIP_ATTEMPTS:
            c.status, c.error = "failed", f"recording was interrupted {MAX_CLIP_ATTEMPTS} times"
            continue
        c.status, c.progress, c.recorder_id = "queued", 0.0, None
        c.note = "re-queued after a recorder restart"
        ids.append(c.id)
    db.commit()
    if queue.enabled():
        for cid in ids:
            await queue.enqueue_record(cid)
    return {"requeued": ids}
