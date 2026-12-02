"""Phase 5 API: kill search, music uploads and render jobs (montage, narezka, full round).

  GET    /api/montage/kills?steamid=&weapon=&headshot=&map=&match_id=&limit=&offset=
  GET    /api/montage/music                 my uploaded tracks
  POST   /api/montage/music                 multipart "file" (AAC/M4A/MP3/OGG/WAV, <= 30 MiB, checked by ffprobe)
  GET    /api/montage/music/{id}/file       audio (for the preview player)
  DELETE /api/montage/music/{id}
  POST   /api/montage/jobs                  JobIn -> job (segments are recorded, then composed)
  POST   /api/montage/jobs/round            {match_id, round, steamid, ...} -> full-round job
  GET    /api/montage/jobs[?mine=true]      jobs (newest first, without segments)
  GET    /api/montage/jobs/{id}             job with segments and progress
  POST   /api/montage/jobs/{id}/recompose   new music/transition options, no new recording
  PATCH  /api/montage/jobs/{id}             {shared}
  DELETE /api/montage/jobs/{id}             the job and its segment recordings (the result clip stays)
  GET    /api/montage/feed                  shared results (jobs and highlight clips) of allowlisted users (friends feed)
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.clips.service import archive_of, clip_dict
from csdemo.montage import music as music_mod
from csdemo.montage import service
from csdemo.montage.schemas import ComposeOptionsIn, Effects, JobIn, MusicOptions

from .auth import User, current_user
from .config import get_settings
from .db import get_db
from .models import Kill, Match
from .models_clips import Clip, DemoArchive
from .models_montage import MusicTrack, RenderJob
from .visibility import can_see_job, job_filter

log = logging.getLogger("csdemo.api.montage")
router = APIRouter(prefix="/api/montage", dependencies=[Depends(current_user)], tags=["montage"])
CHUNK = 1 << 20


def _err(e: service.JobError) -> HTTPException:
    return HTTPException(e.status, str(e))


# --------------------------------------------------------------------------- kills


@router.get("/kills")
def search_kills(
    steamid: str | None = None,
    match_id: int | None = None,
    weapon: str | None = None,
    headshot: bool | None = None,
    map: str | None = None,
    round: int | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """Kills for the selection UI (profile "my kills", kill feed), newest match first."""
    if not steamid and match_id is None:
        raise HTTPException(400, "steamid or match_id is required")
    q = select(Kill, Match).join(Match, Match.id == Kill.match_id).where(Match.status == "parsed")
    if steamid:
        q = q.where(Kill.attacker_steamid == steamid, Kill.victim_steamid != steamid)
    if match_id is not None:
        q = q.where(Kill.match_id == match_id)
    if weapon:
        q = q.where(func.lower(Kill.weapon) == weapon.lower().removeprefix("weapon_"))
    if headshot is not None:
        q = q.where(Kill.headshot.is_(headshot))
    if map:
        q = q.where(Match.map == map)
    if round is not None:
        q = q.where(Kill.round == round)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.execute(
        q.order_by(Match.played_at.desc().nulls_last(), Match.id.desc(), Kill.tick).limit(limit).offset(offset)
    ).all()
    mids = {m.id for _, m in rows}
    archived = {a.match_id for a in db.scalars(select(DemoArchive).where(DemoArchive.match_id.in_(mids))).all()
                if archive_of(db, a.match_id) is not None}  # fmt: skip
    weapons = sorted({w for (w,) in db.execute(
        select(Kill.weapon).where(Kill.attacker_steamid == steamid).distinct()).all()}) if steamid else []  # fmt: skip
    maps = sorted({m for (m,) in db.execute(
        select(Match.map).join(Kill, Kill.match_id == Match.id).where(Kill.attacker_steamid == steamid).distinct()).all()}) if steamid else []  # fmt: skip
    return {
        "total": total,
        "weapons": weapons,
        "maps": maps,
        "kills": [
            {
                "id": k.id, "match_id": m.id, "map": m.map, "played_at": m.played_at.isoformat() if m.played_at else None,
                "tickrate": m.tickrate or 64, "round": k.round, "tick": k.tick, "time_in_round_s": k.time_in_round_s,
                "attacker_steamid": k.attacker_steamid, "attacker_name": k.attacker_name, "attacker_team": k.attacker_team,
                "victim_steamid": k.victim_steamid, "victim_name": k.victim_name, "victim_team": k.victim_team,
                "weapon": k.weapon, "headshot": k.headshot, "wallbang": k.wallbang, "through_smoke": k.through_smoke,
                "noscope": k.noscope, "distance_m": k.distance_m, "demo_available": m.id in archived,
            }
            for k, m in rows
        ],
    }  # fmt: skip


# --------------------------------------------------------------------------- music


def _music_dict(t: MusicTrack) -> dict:
    return {
        "id": t.id, "name": t.name, "size": t.size, "duration_s": t.duration_s, "format": t.format_name,
        "codec": t.codec, "url": f"/api/montage/music/{t.id}/file", "created_at": t.created_at.isoformat() if t.created_at else None,
    }  # fmt: skip


def _owner(user: User) -> str:
    return user.steamid or "anonymous"


@router.get("/music")
def list_music(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[dict]:
    rows = db.scalars(select(MusicTrack).where(MusicTrack.owner == _owner(user)).order_by(MusicTrack.id.desc())).all()
    return [_music_dict(t) for t in rows]


@router.post("/music", status_code=201)
async def upload_music(file: UploadFile, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    settings = get_settings()
    owner = _owner(user)
    folder = settings.music_dir / owner
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{uuid.uuid4().hex}.upload"
    limit = settings.music_max_mb * 1024 * 1024
    size = 0
    try:
        with open(tmp, "wb") as out:
            while chunk := await file.read(CHUNK):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"music file larger than {settings.music_max_mb} MiB")
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, "empty file")
        try:
            info = await asyncio.to_thread(music_mod.validate, settings.ffprobe_bin, tmp)
        except music_mod.MusicError as e:
            raise HTTPException(400, str(e)) from None
        name = f"{uuid.uuid4().hex}.{info['ext']}"
        os.replace(tmp, folder / name)
    finally:
        tmp.unlink(missing_ok=True)
    t = MusicTrack(owner=owner, name=music_mod.display_name(file.filename), file_name=f"{owner}/{name}", size=size,
                   duration_s=info["duration_s"], format_name=info["format"], codec=info["codec"])  # fmt: skip
    db.add(t)
    db.commit()
    return _music_dict(t)


def _track(db: Session, track_id: int, user: User) -> MusicTrack:
    t = db.get(MusicTrack, track_id)
    if t is None or (t.owner != _owner(user) and not user.is_admin):
        raise HTTPException(404, "music track not found")
    return t


@router.get("/music/{track_id}/file")
def music_file(track_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    t = _track(db, track_id, user)
    path = get_settings().music_dir / t.file_name
    if not path.is_file():
        raise HTTPException(404, "file missing")
    media = {"m4a": "audio/mp4", "mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav", "aac": "audio/aac"}
    db.close()
    return FileResponse(path, media_type=media.get(path.suffix.lstrip("."), "application/octet-stream"))


@router.delete("/music/{track_id}")
def delete_music(track_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    t = _track(db, track_id, user)
    path = get_settings().music_dir / t.file_name
    db.delete(t)
    db.commit()
    path.unlink(missing_ok=True)
    return {"ok": True}


# --------------------------------------------------------------------------- jobs


async def _start(db: Session, job: RenderJob) -> None:
    """Hand the segment clips to the phase-2 pipeline (prepare slots -> video queue)."""
    from csdemo.api.models_montage import RenderSegment
    from csdemo.clips.service import prepare_clips

    mids = sorted({g.match_id for g in db.scalars(select(RenderSegment).where(RenderSegment.job_id == job.id)).all()})
    if queue.enabled():
        for mid in mids:
            await queue.enqueue_prepare(mid, defer_s=get_settings().clip_batch_delay_s)
    else:
        job.note = "no job queue configured (CSDEMO_REDIS_URL); segments cannot be recorded"
        db.commit()
        for mid in mids:
            await asyncio.to_thread(prepare_clips, mid)


@router.post("/jobs", status_code=201)
async def create_job(body: JobIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    try:
        job = service.create_job(db, body, user.steamid)
    except service.JobError as e:
        raise _err(e) from None
    await _start(db, job)
    return service.job_dict(db, job)


class RoundJobIn(BaseModel):
    match_id: int
    round: int = Field(ge=1)
    steamid: str = Field(min_length=1, max_length=32)
    title: str = Field(default="", max_length=128)
    resolution: Literal["720p", "1080p", "1440p"] = "1080p"
    fps: Literal[60, 120] = 60
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    framing: Literal["crop", "blur"] = "crop"
    effects: Effects = Field(default_factory=Effects)
    music: MusicOptions | None = None


@router.post("/jobs/round", status_code=201)
async def create_round_job(body: RoundJobIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    try:
        seg = service.round_segment(db, body.match_id, body.round, body.steamid, body.effects)
        job = service.create_job(db, JobIn(
            kind="round", title=body.title, resolution=body.resolution, fps=body.fps, orientation=body.orientation,
            framing=body.framing, transition="none", music=body.music, merge_overlaps=False, segments=[seg],
        ), user.steamid)  # fmt: skip
    except service.JobError as e:
        raise _err(e) from None
    await _start(db, job)
    return service.job_dict(db, job)


@router.get("/jobs")
def list_jobs(
    mine: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[dict]:
    q = select(RenderJob)
    if (f := job_filter(user)) is not None:  # own + shared; the admin sees all
        q = q.where(f)
    if mine:
        q = q.where(RenderJob.requested_by == user.steamid)
    rows = db.scalars(q.order_by(RenderJob.id.desc()).limit(limit)).all()
    return [service.job_dict(db, j, with_segments=False) for j in rows]


def _job(db: Session, job_id: int, user: User) -> RenderJob:
    j = db.get(RenderJob, job_id)
    if j is None or not can_see_job(j, user):
        raise HTTPException(404, "job not found")
    return j


def _own(job: RenderJob, user: User) -> None:
    if not user.is_admin and job.requested_by != user.steamid:
        raise HTTPException(403, "only the requester or the admin can change this job")


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    return service.job_dict(db, _job(db, job_id, user))


@router.post("/jobs/{job_id}/recompose")
async def recompose(job_id: int, body: ComposeOptionsIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    job = _job(db, job_id, user)
    _own(job, user)
    changes = {k: v for k, v in body.model_dump(exclude={"music", "remove_music"}).items() if v is not None}
    if body.remove_music:
        changes["music"] = None
    elif body.music is not None:
        t = db.get(MusicTrack, body.music.music_id)
        if t is None or (user.steamid and t.owner != user.steamid):
            raise HTTPException(404, "music track not found")
        changes["music"] = body.music.model_dump()
    try:
        service.recompose(db, job, changes)
    except service.JobError as e:
        raise _err(e) from None
    if queue.enabled():
        await queue.enqueue_compose(job.id, defer_s=None)
    else:
        await asyncio.to_thread(service.compose_job, job.id)
    db.refresh(job)
    return service.job_dict(db, job)


class JobPatch(BaseModel):
    shared: bool | None = None
    title: str | None = Field(default=None, max_length=128)


@router.patch("/jobs/{job_id}")
def patch_job(job_id: int, body: JobPatch, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    job = _job(db, job_id, user)
    _own(job, user)
    if body.shared is not None:
        job.shared = body.shared
    if body.title is not None and body.title.strip():
        job.title = body.title.strip()
    db.commit()
    return service.job_dict(db, job)


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    job = _job(db, job_id, user)
    _own(job, user)
    try:
        service.delete_job(db, job)
    except service.JobError as e:
        raise _err(e) from None
    return {"ok": True}


# --------------------------------------------------------------------------- friends feed


@router.get("/feed")
def feed(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)) -> list[dict]:
    """Finished results that their owners marked as shared (montage jobs and highlight clips), newest first.

    Only allowlisted users can log in at all; nothing private appears here.
    """
    from .models_montage import SEGMENT_KIND

    jobs = db.scalars(
        select(RenderJob).where(RenderJob.shared.is_(True), RenderJob.status == "done", RenderJob.output_clip_id.is_not(None))
        .order_by(RenderJob.finished_at.desc(), RenderJob.id.desc()).limit(limit)
    ).all()  # fmt: skip
    shared_clips = db.scalars(
        select(Clip).where(Clip.shared.is_(True), Clip.status == "done", Clip.kind != SEGMENT_KIND)
        .order_by(Clip.finished_at.desc(), Clip.id.desc()).limit(limit)
    ).all()  # fmt: skip
    clips = {c.id: c for c in db.scalars(select(Clip).where(Clip.id.in_([j.output_clip_id for j in jobs]))).all()}
    clips.update({c.id: c for c in shared_clips})
    matches = {m.id: m for m in db.scalars(select(Match).where(Match.id.in_({c.match_id for c in clips.values()}))).all()}
    out, seen = [], set()
    for j in jobs:
        c = clips.get(j.output_clip_id)
        if c is None or c.status != "done":
            continue
        seen.add(c.id)
        out.append({"job_id": j.id, "title": j.title, "kind": j.kind, "requested_by": j.requested_by,
                    "finished_at": j.finished_at.isoformat() if j.finished_at else None,
                    "clip": clip_dict(c, matches.get(c.match_id))})  # fmt: skip
    for c in shared_clips:
        if c.id in seen:
            continue
        out.append({"job_id": None, "title": c.detail or c.kind, "kind": c.kind, "requested_by": c.requested_by,
                    "finished_at": c.finished_at.isoformat() if c.finished_at else None,
                    "clip": clip_dict(c, matches.get(c.match_id))})  # fmt: skip
    out.sort(key=lambda x: x["finished_at"] or "", reverse=True)
    return out[:limit]
