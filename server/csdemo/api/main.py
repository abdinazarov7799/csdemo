"""FastAPI application implementing API_CONTRACT.md (v0)."""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.decompress import sniff
from csdemo.importer.api import router as imports_router

from . import clips as clips_api
from . import internal as internal_api
from . import montage as montage_api
from . import telegram as telegram_api
from .analytics import router as analytics_router
from .auth import current_user
from .auth import router as auth_router
from .config import get_settings
from .db import get_db, get_sessionmaker, init_db
from .ingest import process_match
from .models import Highlight, Kill, Match, MatchPlayer, Round
from .players import router as players_router

log = logging.getLogger("csdemo.api")

ALLOWED_SUFFIXES = (".dem", ".dem.gz", ".dem.zst", ".dem.bz2", ".gz", ".zst", ".bz2")
UPLOAD_CHUNK = 1 << 20


def _resume_pending() -> list[int]:
    """Matches left queued/parsing by a restart: re-parse if the file still exists.

    Without a queue they are parsed here; with the arq queue the ids are returned
    and re-enqueued (the job id ``parse:<id>`` makes this idempotent).
    """
    Session = get_sessionmaker()
    with Session() as s:
        pending = s.scalars(select(Match).where(Match.status.in_(("queued", "parsing")))).all()
        todo = []
        for m in pending:
            if m.upload_path and Path(m.upload_path).exists():
                m.status = "queued"
                todo.append(m.id)
            else:
                m.status, m.error = "failed", "interrupted: demo file no longer available"
        s.commit()
    if queue.enabled():
        return todo
    for mid in todo:
        process_match(mid)
    return todo


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    pkg_log = logging.getLogger("csdemo")
    if not pkg_log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        pkg_log.addHandler(h)
        pkg_log.setLevel(logging.INFO)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    init_db()
    if queue.enabled():
        for mid in _resume_pending():
            await queue.enqueue_parse(mid)
    else:
        threading.Thread(target=_resume_pending, name="resume-pending", daemon=True).start()
    yield
    await queue.close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="csdemo", version="0.1.0", lifespan=lifespan)
    if settings.cors_origins.strip():
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.include_router(router)
    app.include_router(auth_router)
    app.include_router(clips_api.router)
    app.include_router(telegram_api.router)
    app.include_router(internal_api.router)
    app.include_router(imports_router)
    app.include_router(analytics_router)  # phase 4: replay / heatmap / duels / metrics / maps
    app.include_router(players_router)  # phase 4: player profiles
    app.include_router(montage_api.router)  # phase 5: montage / narezka / full round, music
    return app


router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


@router.get("/health")
def health() -> dict:
    return {"ok": True}


# --------------------------------------------------------------------------- upload
# Match status values: "queued" -> "parsing" -> "parsed" | "failed".


@router.post("/demos")
async def upload_demo(file: UploadFile, background: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    fname = Path(file.filename or "demo.dem").name
    if not fname.lower().endswith(ALLOWED_SUFFIXES):
        raise HTTPException(400, "expected a .dem, .dem.gz, .dem.zst or .dem.bz2 file")

    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    dest = settings.upload_dir / f"{uuid.uuid4().hex}.upload"
    limit = settings.max_upload_mb * 1024 * 1024
    sha = hashlib.sha256()
    size = 0
    try:
        with open(dest, "wb") as out:
            while chunk := await file.read(UPLOAD_CHUNK):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"file larger than {settings.max_upload_mb} MB")
                sha.update(chunk)
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, "empty file")
        if sniff(dest) == "unknown":
            raise HTTPException(400, "not a CS2 demo or a supported compressed demo")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise

    digest = sha.hexdigest()
    existing = db.scalars(
        select(Match).where(Match.demo_sha256 == digest, Match.status != "failed").order_by(Match.id)
    ).first()
    if existing is not None:
        dest.unlink(missing_ok=True)
        return {"match_id": existing.id, "status": existing.status}

    match = Match(status="queued", original_filename=fname[:255], demo_sha256=digest, upload_path=str(dest))
    db.add(match)
    db.commit()
    if queue.enabled():
        await queue.enqueue_parse(match.id)
    else:
        background.add_task(process_match, match.id)
    return {"match_id": match.id, "status": "queued"}


# --------------------------------------------------------------------------- matches


def _iso(dt) -> str | None:
    return dt.isoformat() if dt is not None else None


@router.get("/matches")
def list_matches(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Match).order_by(Match.uploaded_at.desc(), Match.id.desc())).all()
    return [
        {
            "id": m.id,
            "map": m.map or "",
            "played_at": _iso(m.played_at),
            "uploaded_at": _iso(m.uploaded_at),
            "score_t": m.score_t,
            "score_ct": m.score_ct,
            "team1_name": m.team1_name,
            "team2_name": m.team2_name,
            "team1_score": m.team1_score,
            "team2_score": m.team2_score,
            "rounds": m.rounds_total,
            "status": m.status,
            "duration_s": m.duration_s,
        }
        for m in rows
    ]


def _get_match(db: Session, match_id: int) -> Match:
    m = db.get(Match, match_id)
    if m is None:
        raise HTTPException(404, "match not found")
    return m


PLAYER_OUT = [
    "kills", "deaths", "assists", "kd", "adr", "hs_pct", "kast_pct", "rating", "first_kills",
    "first_deaths", "mk_2k", "mk_3k", "mk_4k", "mk_5k", "clutches_won", "clutches_attempted",
    "utility_damage", "flash_assists", "mvps",
]  # fmt: skip


@router.get("/matches/{match_id}")
def get_match(match_id: int, db: Session = Depends(get_db)) -> dict:
    m = _get_match(db, match_id)
    teams = []
    if m.status == "parsed":
        s1 = m.team1_start_side or "CT"
        teams = [
            {"key": "team1", "name": m.team1_name, "score": m.team1_score, "start_side": s1},
            {"key": "team2", "name": m.team2_name, "score": m.team2_score, "start_side": "T" if s1 == "CT" else "CT"},
        ]
    players = db.scalars(
        select(MatchPlayer).where(MatchPlayer.match_id == m.id).order_by(MatchPlayer.team, MatchPlayer.rating.desc())
    ).all()
    rounds = db.scalars(select(Round).where(Round.match_id == m.id).order_by(Round.number)).all()
    highlights = db.scalars(
        select(Highlight).where(Highlight.match_id == m.id).order_by(Highlight.round, Highlight.start_tick)
    ).all()
    return {
        "id": m.id,
        "map": m.map or "",
        "status": m.status,
        "error": m.error,
        "tickrate": m.tickrate,
        "rounds_total": m.rounds_total,
        "teams": teams,
        "players": [
            {"steamid": p.steamid, "name": p.name, "team": p.team, **{f: getattr(p, f) for f in PLAYER_OUT}}
            for p in players
        ],
        "rounds": [
            {
                "number": r.number,
                "winner": r.winner,
                "winner_team": r.winner_team,
                "reason": r.reason,
                "start_tick": r.start_tick,
                "end_tick": r.end_tick,
                "score_team1": r.score_team1,
                "score_team2": r.score_team2,
            }
            for r in rounds
        ],
        "highlights": [
            {
                "id": h.id,
                "round": h.round,
                "steamid": h.steamid,
                "player_name": h.player_name,
                "kind": h.kind,
                "detail": h.detail,
                "start_tick": h.start_tick,
                "end_tick": h.end_tick,
                "kills": h.kills,
            }
            for h in highlights
        ],
    }


@router.get("/matches/{match_id}/kills")
def get_kills(match_id: int, round: int | None = Query(default=None, ge=1), db: Session = Depends(get_db)) -> list[dict]:
    m = _get_match(db, match_id)
    q = select(Kill).where(Kill.match_id == m.id)
    if round is not None:
        q = q.where(Kill.round == round)
    rows = db.scalars(q.order_by(Kill.tick, Kill.id)).all()
    return [
        {
            "round": k.round,
            "tick": k.tick,
            "time_in_round_s": k.time_in_round_s,
            "attacker_steamid": k.attacker_steamid,
            "attacker_name": k.attacker_name,
            "attacker_team": k.attacker_team,
            "victim_steamid": k.victim_steamid,
            "victim_name": k.victim_name,
            "victim_team": k.victim_team,
            "assister_name": k.assister_name,
            "weapon": k.weapon,
            "headshot": k.headshot,
            "wallbang": k.wallbang,
            "through_smoke": k.through_smoke,
            "noscope": k.noscope,
            "attacker_blind": k.attacker_blind,
            "distance_m": k.distance_m,
        }
        for k in rows
    ]


app = create_app()
