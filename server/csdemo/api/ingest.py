"""Upload -> parse -> stats -> highlights -> DB pipeline.

Runs on the ``csdemo:parse`` arq queue (csdemo.worker), or as a FastAPI
background task when no Redis is configured. Since phase 2 a successfully
parsed demo is archived (zstd) for CSDEMO_DEMO_RETENTION_DAYS so that clips can
be recorded; see csdemo.archive.
"""

from __future__ import annotations

import logging
import traceback
import uuid
from pathlib import Path

from sqlalchemy import delete

from csdemo.analytics.pipeline import build_analytics, store_analytics
from csdemo.archive import archive_demo, expiry
from csdemo.decompress import decompress_to
from csdemo.highlights import detect_highlights
from csdemo.parser import TICKRATE, parse_demo
from csdemo.parser.core import SIDE_CT, SIDE_T
from csdemo.stats import compute_player_stats
from csdemo.stats.core import is_enemy_kill

from .config import get_settings
from .db import get_sessionmaker
from .models import Highlight, Kill, Match, MatchPlayer, MatchRaw, Round, utcnow
from .models_clips import DemoArchive

log = logging.getLogger("csdemo.ingest")

PLAYER_FIELDS = [
    "rounds_played", "kills", "deaths", "assists", "kd", "adr", "hs_pct", "kast_pct", "rating",
    "first_kills", "first_deaths", "mk_2k", "mk_3k", "mk_4k", "mk_5k", "clutches_won",
    "clutches_attempted", "utility_damage", "flash_assists", "mvps", "team_kills", "damage_total",
]  # fmt: skip


def _team(side: str | None, team1_side: str) -> str | None:
    if side not in (SIDE_T, SIDE_CT):
        return None
    return "team1" if side == team1_side else "team2"


def store_parsed(session, match: Match, data: dict) -> None:
    """Replace all derived rows of ``match`` with what ``data`` contains."""
    stats = compute_player_stats(data)
    highlights = detect_highlights(data)

    for model in (MatchPlayer, Round, Kill, Highlight):
        session.execute(delete(model).where(model.match_id == match.id))
    session.execute(delete(MatchRaw).where(MatchRaw.match_id == match.id))

    meta = data["meta"]
    t1, t2 = data["teams"]
    rounds = data["rounds"]
    last = rounds[-1]
    match.map = meta.get("map") or ""
    match.server_name = meta.get("server_name")
    match.tickrate = meta.get("tickrate") or TICKRATE
    match.rounds_total = len(rounds)
    match.duration_s = float(meta.get("duration_s") or 0)
    match.team1_name, match.team2_name = t1["name"], t2["name"]
    match.team1_score, match.team2_score = t1["score"], t2["score"]
    match.team1_start_side = t1["start_side"]
    if last["team1_side"] == SIDE_T:
        match.score_t, match.score_ct = t1["score"], t2["score"]
    else:
        match.score_t, match.score_ct = t2["score"], t1["score"]
    match.parser_version = data.get("parser_version")

    for p in stats:
        session.add(MatchPlayer(match_id=match.id, steamid=p["steamid"], name=p["name"], team=p["team"],
                                **{f: p[f] for f in PLAYER_FIELDS}))  # fmt: skip

    rmap = {}
    for r in rounds:
        rmap[r["number"]] = r
        session.add(
            Round(
                match_id=match.id,
                number=r["number"],
                winner=r["winner"],
                winner_team=r["winner_team"],
                reason=r["reason"],
                start_tick=r["start_tick"],
                freeze_end_tick=r["freeze_end_tick"],
                end_tick=r["end_tick"],
                team1_side=r["team1_side"],
                score_team1=r["score_team1"],
                score_team2=r["score_team2"],
            )
        )

    tr = match.tickrate
    kill_rows = []
    for k in data["kills"]:
        r = rmap[k["round"]]
        enemy = is_enemy_kill(k)
        world = not k.get("attacker_steamid")
        kill_rows.append(
            dict(
                match_id=match.id,
                round=k["round"],
                tick=k["tick"],
                time_in_round_s=round(max(k["tick"] - r["freeze_end_tick"], 0) / tr, 2),
                attacker_steamid=k.get("attacker_steamid"),
                attacker_name=k.get("attacker_name") if not world else "world",
                attacker_team=_team(k.get("attacker_side"), r["team1_side"]),
                victim_steamid=k["victim_steamid"],
                victim_name=k.get("victim_name"),
                victim_team=_team(k.get("victim_side"), r["team1_side"]),
                assister_steamid=k.get("assister_steamid"),
                assister_name=k.get("assister_name"),
                assisted_flash=bool(k.get("assisted_flash")),
                weapon=k.get("weapon") or "world",
                headshot=bool(k.get("headshot")),
                wallbang=bool(k.get("penetrated")),
                through_smoke=bool(k.get("through_smoke")),
                noscope=bool(k.get("noscope")),
                attacker_blind=bool(k.get("attacker_blind")),
                distance_m=round(k["distance"], 2) if k.get("distance") is not None else None,
                team_kill=(not enemy and not world and k.get("attacker_steamid") != k["victim_steamid"]),
            )
        )
    if kill_rows:
        session.execute(Kill.__table__.insert(), kill_rows)

    for h in highlights:
        session.add(Highlight(match_id=match.id, **h))

    session.add(MatchRaw(match_id=match.id, data=data))
    match.status = "parsed"
    match.error = None
    match.parsed_at = utcnow()


def _unlink(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover
        log.warning("could not delete %s", path, exc_info=True)


def process_match(match_id: int) -> None:
    """Decompress, parse and store; the upload is always deleted (archived copy kept on success)."""
    from csdemo.parse_lock import ParseLock

    lock = ParseLock(match_id)
    if not lock.acquire():
        # A previous attempt (e.g. one whose arq job timed out: the thread keeps
        # running) is still parsing this match; it sets the final status itself.
        log.warning("match %s is already being parsed by another attempt; not parsing it twice", match_id)
        return
    with lock:
        _process_match_locked(match_id)


def _process_match_locked(match_id: int) -> None:
    settings = get_settings()
    Session = get_sessionmaker()
    with Session() as s:
        match = s.get(Match, match_id)
        if match is None or not match.upload_path:
            return
        upload = Path(match.upload_path)
        match.status = "parsing"
        s.commit()

    # unique per attempt: never share a work file with another (stale) attempt
    work = upload.with_name(f"{upload.name}.{uuid.uuid4().hex[:12]}.work.dem")
    ok = False
    try:
        decompress_to(upload, work, max_bytes=settings.max_demo_mb * 1024 * 1024)
        data = parse_demo(str(work))
        # tick artifacts must be produced now: the demo is deleted below
        analytics = build_analytics(str(work), data, match_id)
        archived = None
        if settings.demo_retention_days > 0:
            try:
                archived = archive_demo(work, upload, settings.archive_dir, match_id, settings.demo_archive_zstd_level)
            except OSError:
                # Parsing succeeded; a full HDD must not fail the match, only recording.
                log.error("match %s: could not archive the demo", match_id, exc_info=True)
        with Session() as s:
            match = s.get(Match, match_id)
            store_parsed(s, match, data)
            store_analytics(s, match_id, analytics)
            match.upload_path = None
            if archived is not None:
                path, size, digest = archived
                row = s.get(DemoArchive, match_id) or DemoArchive(match_id=match_id)
                row.path, row.size, row.sha256 = str(path), size, digest
                row.created_at, row.deleted_at = utcnow(), None
                row.expires_at = expiry(settings.demo_retention_days)
                s.add(row)
            s.commit()
        ok = True
        log.info("match %s parsed: %s rounds", match_id, len(data["rounds"]))
    except Exception as e:  # noqa: BLE001 – any failure marks the match failed
        log.error("match %s failed: %s", match_id, e)
        log.debug("%s", traceback.format_exc())
        with Session() as s:
            match = s.get(Match, match_id)
            if match is not None:
                match.status = "failed"
                match.error = f"{type(e).__name__}: {e}"[:2000]
                if not settings.keep_failed_demos:
                    match.upload_path = None
                s.commit()
    finally:
        _unlink(work)
        # The upload itself is always deleted; on success a compressed copy lives in the archive.
        if ok or not settings.keep_failed_demos:
            _unlink(upload)
