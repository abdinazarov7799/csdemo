"""Clip state machine, shared by the API routers and the parse worker (sync, SQLAlchemy)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo.api.config import get_settings
from csdemo.api.models import Match, utcnow
from csdemo.api.models_clips import RESOLUTIONS, Clip, DemoArchive

log = logging.getLogger("csdemo.clips")

# A clip is claimed at most this many times (timeouts, crashes, recorder restarts).
MAX_CLIP_ATTEMPTS = 3
# A queued clip whose video job got lost is re-enqueued with a growing interval
# (10 min, 20, 40, ... at most 6 h) and at most this many times.
MAX_CLIP_REQUEUES = 50
MAX_REQUEUE_INTERVAL_S = 6 * 3600


def aware(d: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; everything is stored in UTC."""
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime | None) -> str | None:
    return aware(d).isoformat() if d else None


def clip_dict(c: Clip, match: Match | None = None) -> dict:
    return {
        "id": c.id,
        "match_id": c.match_id,
        "map": match.map if match is not None else None,
        "highlight_id": c.highlight_id,
        "round": c.round,
        "kind": c.kind,
        "detail": c.detail,
        "steamid": c.steamid,
        "player_name": c.player_name,
        "start_tick": c.start_tick,
        "end_tick": c.end_tick,
        "resolution": c.resolution,
        "fps": c.fps,
        "orientation": c.orientation,
        "status": c.status,
        "progress": round(c.progress or 0.0, 4),
        "note": c.note,
        "error": c.error,
        "requested_by": c.requested_by,
        "shared": bool(c.shared),
        "file_url": f"/api/clips/{c.id}/file" if c.status == "done" and c.file_name else None,
        "file_size": c.file_size,
        "duration_s": c.duration_s,
        "width": c.width,
        "height": c.height,
        "encoder": c.encoder,
        "created_at": iso(c.created_at),
        "updated_at": iso(c.updated_at),
        "started_at": iso(c.started_at),
        "finished_at": iso(c.finished_at),
        "notified_at": iso(c.notified_at),
    }


def archive_of(s: Session, match_id: int) -> DemoArchive | None:
    a = s.get(DemoArchive, match_id)
    if a is None or not a.path or not Path(a.path).exists():
        return None
    return a


def prepare_clips(match_id: int) -> list[int]:
    """Resolve spectator slots for unprepared queued clips of a match.

    Returns the ids of clips that are now ready for the video queue. Clips whose
    demo is no longer archived fail.
    """
    from csdemo.api.db import get_sessionmaker
    from csdemo.clips.slots import resolve_slots

    settings = get_settings()
    with get_sessionmaker()() as s:
        clips = s.scalars(
            select(Clip).where(Clip.match_id == match_id, Clip.status == "queued", Clip.prepared.is_(False))
        ).all()
        if not clips:
            return []
        archive = archive_of(s, match_id)
        if archive is None:
            for c in clips:
                c.status, c.error = "failed", "demo is no longer archived (retention expired or never archived)"
            s.commit()
            return []
        archive_path = Path(archive.path)
        wanted = [(c.start_tick, c.steamid) for c in clips]
        # phase 5: players the recorder switches to during a clip (victim POV)
        from csdemo.montage.service import extra_slot_requests

        wanted += extra_slot_requests(s, [c.id for c in clips])

    try:
        slots = resolve_slots(archive_path, wanted, max_bytes=settings.max_demo_mb * 1024 * 1024)
    except Exception as e:  # noqa: BLE001
        log.error("match %s: slot resolution failed: %s", match_id, e)
        slots = {}

    ready = []
    with get_sessionmaker()() as s:
        for c in s.scalars(select(Clip).where(Clip.id.in_([c.id for c in clips]))).all():
            if c.status != "queued":
                continue
            c.spec_slot = slots.get((c.start_tick, c.steamid))
            if c.spec_slot is None:
                c.note = "player slot not found; the clip is recorded without switching to the player (names are never used)"
            c.prepared = True
            ready.append(c.id)
        from csdemo.montage.service import apply_extra_slots

        apply_extra_slots(s, ready, slots)
        s.commit()
    return ready


def claim_batch(s: Session, clip_id: int, recorder_id: str) -> dict | None:
    """Atomically move ``clip_id`` and compatible queued clips of the same demo to recording.

    Compatible = same match, prepared, same resolution and fps (one CS2 launch).
    Returns the batch description for the recorder, or None if there is nothing to do.
    """
    clip = s.scalars(select(Clip).where(Clip.id == clip_id).with_for_update()).first()
    if clip is None or clip.status != "queued" or not clip.prepared:
        return None
    match = s.get(Match, clip.match_id)
    archive = archive_of(s, clip.match_id)
    siblings = s.scalars(
        select(Clip)
        .where(
            Clip.match_id == clip.match_id,
            Clip.status == "queued",
            Clip.prepared.is_(True),
            Clip.resolution == clip.resolution,
            Clip.fps == clip.fps,
        )
        .order_by(Clip.start_tick, Clip.id)
        .with_for_update()
    ).all()
    now = utcnow()
    if archive is None:
        for c in siblings:
            c.status, c.error = "failed", "demo is no longer archived"
        s.commit()
        return None
    for c in siblings:
        c.status, c.recorder_id, c.started_at = "recording", recorder_id, now
        c.progress, c.note, c.error = 0.0, None, None
        c.attempts = (c.attempts or 0) + 1
    s.commit()
    w, h = RESOLUTIONS.get(clip.resolution, RESOLUTIONS["1080p"])
    from csdemo.montage.service import options_for

    options = options_for(s, [c.id for c in siblings])  # phase 5 effects; None = phase-2 behaviour
    return {
        "match_id": clip.match_id,
        "map": match.map if match else "",
        "tickrate": (match.tickrate if match else 64) or 64,
        "demo": {
            "url": f"/api/internal/demos/{clip.match_id}",
            "sha256": archive.sha256,
            "size": archive.size,
            "file_name": Path(archive.path).name,
        },
        "resolution": clip.resolution,
        "width": w,
        "height": h,
        "fps": clip.fps,
        "clips": [
            {
                "id": c.id,
                "round": c.round,
                "kind": c.kind,
                "steamid": c.steamid,
                "player_name": c.player_name,
                "spec_slot": c.spec_slot,
                "start_tick": c.start_tick,
                "end_tick": c.end_tick,
                "orientation": c.orientation,
                "options": options.get(c.id),
            }
            for c in siblings
        ],
    }


def clip_file_path(c: Clip) -> Path | None:
    if not c.file_name:
        return None
    return get_settings().clips_dir / c.file_name


def fail_stale_clips(now: datetime | None = None) -> list[int]:
    """Clips stuck in recording/encoding without updates are marked failed."""
    from csdemo.api.db import get_sessionmaker

    now = now or datetime.now(timezone.utc)
    limit = now - timedelta(minutes=get_settings().clip_stale_minutes)
    failed = []
    with get_sessionmaker()() as s:
        for c in s.scalars(select(Clip).where(Clip.status.in_(("recording", "encoding")))).all():
            if aware(c.updated_at) < limit:
                c.status, c.error = "failed", "recorder stopped reporting progress (timed out)"
                failed.append(c.id)
        s.commit()
    return failed


def unprepared_matches(older_than_s: float = 120) -> list[int]:
    """Matches with queued clips that were never prepared (lost prepare job)."""
    from csdemo.api.db import get_sessionmaker

    limit = datetime.now(timezone.utc) - timedelta(seconds=older_than_s)
    with get_sessionmaker()() as s:
        rows = s.scalars(select(Clip).where(Clip.status == "queued", Clip.prepared.is_(False))).all()
        return sorted({c.match_id for c in rows if aware(c.created_at) < limit})


def fail_overdue_queued_clips(now: datetime | None = None) -> list[int]:
    """Clips still queued after CSDEMO_CLIP_QUEUE_MAX_DAYS fail (their demo archive is then released)."""
    from csdemo.api.db import get_sessionmaker

    days = get_settings().clip_queue_max_days
    if days <= 0:
        return []
    now = now or datetime.now(timezone.utc)
    limit = now - timedelta(days=days)
    failed = []
    with get_sessionmaker()() as s:
        for c in s.scalars(select(Clip).where(Clip.status == "queued", Clip.created_at < limit).with_for_update()).all():
            c.status = "failed"
            c.error = (f"waited more than {days:g} days in the queue without being recorded "
                       "(was the recorder PC off?); request the clip again")  # fmt: skip
            c.finished_at = now
            failed.append(c.id)
        s.commit()
    return failed


def orphaned_queued_clips(older_than_s: float = 600, now: datetime | None = None) -> list[int]:
    """Prepared clips still queued without any update for a while: returns the ids to re-enqueue.

    Their video job may have expired in Redis (arq drops jobs not started within
    a day, e.g. while the recorder PC was off) or been lost; re-enqueueing is
    safe because claims are atomic and the job id is per clip. Each re-enqueue is
    counted (and touches updated_at): the interval doubles up to 6 h and after
    MAX_CLIP_REQUEUES the clip fails instead of being re-queued forever.
    """
    from csdemo.api.db import get_sessionmaker

    now = now or datetime.now(timezone.utc)
    out = []
    with get_sessionmaker()() as s:
        rows = s.scalars(select(Clip).where(Clip.status == "queued", Clip.prepared.is_(True)).with_for_update()).all()
        for c in rows:
            n = c.requeues or 0
            wait = min(older_than_s * (2 ** min(n, 20)), max(MAX_REQUEUE_INTERVAL_S, older_than_s))
            if aware(c.updated_at) >= now - timedelta(seconds=wait):
                continue
            if n >= MAX_CLIP_REQUEUES:
                c.status, c.error = "failed", f"the recorder never picked the clip up ({n} re-queues)"
                c.finished_at = now
                continue
            c.requeues = n + 1
            c.updated_at = now
            out.append(c.id)
        s.commit()
    return out
