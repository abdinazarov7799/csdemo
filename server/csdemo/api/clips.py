"""Clip API (phase 2): request a recording of a highlight, list/stream/delete clips."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.archive import lock_archive
from csdemo.clips.service import archive_of, clip_dict, clip_file_path, iso, prepare_clips

from .auth import User, current_user
from .config import get_settings
from .db import get_db
from .models import Highlight, Kill, Match
from .models_clips import CLIP_ACTIVE, Clip
from .models_montage import SEGMENT_KIND, ClipOption
from .visibility import can_edit, can_see_clip, clip_filter
from csdemo.montage.schemas import Effects, KillRef
from csdemo.montage.service import recorder_options

log = logging.getLogger("csdemo.api.clips")

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)], tags=["clips"])


class ClipRequest(BaseModel):
    resolution: Literal["720p", "1080p", "1440p"] = "1080p"
    fps: Literal[60, 120] = 60
    # "vertical" (9:16) is accepted; phase 2 records it as a centre crop of the
    # horizontal frame. Smart reframing is phase 5.
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    # Phase 5: 9:16 framing (crop on the crosshair + kill feed, or blurred letterbox) and effects.
    framing: Literal["crop", "blur"] = "crop"
    effects: Effects | None = None


def _comparable(options: dict | None) -> dict | None:
    if options is None:
        return None
    o = dict(options)
    o["pov_switches"] = [{k: v for k, v in sw.items() if k != "slot"} for sw in o.get("pov_switches") or []]
    return o


def _with_map(db: Session, clips: list[Clip]) -> list[dict]:
    ids = {c.match_id for c in clips}
    matches = {m.id: m for m in db.scalars(select(Match).where(Match.id.in_(ids))).all()} if ids else {}
    return [clip_dict(c, matches.get(c.match_id)) for c in clips]


@router.post("/highlights/{highlight_id}/clip", status_code=201)
async def request_clip(
    highlight_id: int,
    background: BackgroundTasks,
    body: ClipRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    body = body or ClipRequest()
    h = db.get(Highlight, highlight_id)
    if h is None:
        raise HTTPException(404, "highlight not found")
    match = db.get(Match, h.match_id)
    if match is None or match.status != "parsed":
        raise HTTPException(409, "match is not parsed")
    # row lock until commit: the retention cleanup cannot delete the demo between this check and the insert
    if lock_archive(db, h.match_id) is None:
        raise HTTPException(409, "the demo of this match is not archived any more, clips cannot be recorded")

    effects = body.effects or Effects()
    if effects.enemy_pov == "replay":
        raise HTTPException(400, "enemy_pov=replay needs a montage (it adds a segment); use switch")
    kills = [
        KillRef(kill_id=k.id, tick=k.tick, victim_steamid=k.victim_steamid)  # from the DB, never the client
        for k in db.scalars(
            select(Kill).where(Kill.match_id == h.match_id, Kill.round == h.round, Kill.attacker_steamid == h.steamid,
                               Kill.tick >= h.start_tick, Kill.tick <= h.end_tick).order_by(Kill.tick)
        ).all()
    ]  # fmt: skip
    options = recorder_options(effects, kills=kills, tickrate=float(match.tickrate or 64), framing=body.framing,
                               start_tick=h.start_tick, end_tick=h.end_tick, steamid=h.steamid)  # fmt: skip
    candidates = db.scalars(
        select(Clip)
        .where(
            Clip.highlight_id == h.id,
            # dedupe within the same owner only: every requester owns (and may delete) their own row
            Clip.requested_by == user.steamid if user.steamid else Clip.requested_by.is_(None),
            Clip.resolution == body.resolution,
            Clip.fps == body.fps,
            Clip.orientation == body.orientation,
            Clip.status.in_((*CLIP_ACTIVE, "done")),
        )
        .order_by(Clip.id.desc())
    ).all()
    for existing in candidates:
        o = db.get(ClipOption, existing.id)
        # same options (pov slots are filled in later, compare without them); phase-2 clips have none
        if _comparable(o.options if o else None) == _comparable(options) or (o is None and body.effects is None and body.framing == "crop"):
            return clip_dict(existing, match)

    clip = Clip(
        match_id=h.match_id,
        highlight_id=h.id,
        round=h.round,
        kind=h.kind,
        detail=h.detail,
        steamid=h.steamid,
        player_name=h.player_name,
        start_tick=h.start_tick,
        end_tick=h.end_tick,
        resolution=body.resolution,
        fps=body.fps,
        orientation=body.orientation,
        requested_by=user.steamid,
        status="queued",
    )
    db.add(clip)
    db.flush()
    db.add(ClipOption(clip_id=clip.id, options=options))
    db.commit()
    if queue.enabled():
        await queue.enqueue_prepare(h.match_id, defer_s=get_settings().clip_batch_delay_s)
    else:
        clip.note = "no job queue configured (CSDEMO_REDIS_URL); the clip cannot be recorded"
        db.commit()
        background.add_task(prepare_clips, h.match_id)
    return clip_dict(clip, match)


@router.get("/matches/{match_id}/clip-info")
def match_clip_info(match_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    """Whether clips can be recorded for this match, plus its clips (for the match page)."""
    if db.get(Match, match_id) is None:
        raise HTTPException(404, "match not found")
    a = archive_of(db, match_id)
    q = select(Clip).where(Clip.match_id == match_id, Clip.kind != SEGMENT_KIND)
    if (f := clip_filter(user)) is not None:
        q = q.where(f)
    clips = db.scalars(q.order_by(Clip.id.desc())).all()
    return {
        "demo_available": a is not None,
        "demo_expires_at": iso(a.expires_at) if a is not None else None,
        "queue_enabled": queue.enabled(),
        "clips": _with_map(db, list(clips)),
    }


@router.get("/clips")
def list_clips(
    match_id: int | None = None,
    mine: bool = False,
    status: str | None = None,
    kind: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[dict]:
    q = select(Clip).where(Clip.kind != SEGMENT_KIND)  # montage segments are internal
    if (f := clip_filter(user)) is not None:  # own + shared; the admin sees all
        q = q.where(f)
    if kind:
        q = q.where(Clip.kind == kind)
    if match_id is not None:
        q = q.where(Clip.match_id == match_id)
    if mine:
        q = q.where(Clip.requested_by == user.steamid)
    if status:
        q = q.where(Clip.status == status)
    rows = db.scalars(q.order_by(Clip.created_at.desc(), Clip.id.desc()).limit(limit)).all()
    return _with_map(db, list(rows))


def _get_clip(db: Session, clip_id: int, user: User) -> Clip:
    c = db.get(Clip, clip_id)
    if c is None or not can_see_clip(db, c, user):
        raise HTTPException(404, "clip not found")  # 404, not 403: do not reveal other users' clips
    return c


@router.get("/clips/{clip_id}")
def get_clip(clip_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    c = _get_clip(db, clip_id, user)
    return clip_dict(c, db.get(Match, c.match_id))


class ClipPatch(BaseModel):
    shared: bool | None = None


@router.patch("/clips/{clip_id}")
def patch_clip(clip_id: int, body: ClipPatch, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    """Owner/admin: show the clip to friends (Kliplar gallery, friends feed) or hide it again."""
    c = _get_clip(db, clip_id, user)
    if not can_edit(c.requested_by, user):
        raise HTTPException(403, "only the requester or the admin can change this clip")
    if body.shared is not None:
        c.shared = body.shared
    db.commit()
    return clip_dict(c, db.get(Match, c.match_id))


@router.get("/clips/{clip_id}/file")
def clip_file(clip_id: int, download: bool = False, db: Session = Depends(get_db), user: User = Depends(current_user)):
    c = _get_clip(db, clip_id, user)
    path = clip_file_path(c)
    if c.status != "done" or path is None or not path.is_file():
        raise HTTPException(404, "clip file not available")
    # FileResponse answers Range requests with 206 (seeking in <video>).
    name = f"csdemo_{c.match_id}_r{c.round}_{c.kind}_{c.id}.mp4"
    # A yield dependency keeps its session until the response is finished, and
    # browsers keep <video> range streams open: release the connection now or a
    # gallery of videos exhausts the pool.
    db.close()
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=name,
        content_disposition_type="attachment" if download else "inline",
    )


@router.delete("/clips/{clip_id}")
def delete_clip(clip_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    c = _get_clip(db, clip_id, user)
    if not user.is_admin and c.requested_by != user.steamid:
        raise HTTPException(403, "only the requester or the admin can delete this clip")
    if c.status in ("recording", "encoding"):
        raise HTTPException(409, "the clip is being recorded right now")
    path = clip_file_path(c)
    db.delete(c)
    db.commit()
    if path is not None:
        path.unlink(missing_ok=True)
    return {"ok": True}
