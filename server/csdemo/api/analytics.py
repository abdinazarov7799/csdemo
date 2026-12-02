"""Phase 4 match analytics endpoints: replay, heatmap, duels, metrics, radar maps."""

from __future__ import annotations

import gzip
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo.analytics.store import get_analytics_settings, load_json_zst, match_dir
from csdemo.maps import all_maps, map_info

from .auth import current_user
from .db import get_db
from .models import Kill, Match, MatchPlayer, Round
from .models_analytics import MatchAnalytics, PlayerMatchMetrics

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


def _parsed_match(db: Session, match_id: int) -> Match:
    m = db.get(Match, match_id)
    if m is None:
        raise HTTPException(404, "match not found")
    if m.status != "parsed":
        raise HTTPException(409, f"match is {m.status}")
    return m


def _radar_dir() -> Path:
    return get_analytics_settings().data_dir / "radars"


def map_payload(name: str | None) -> dict | None:
    info = map_info(name)
    if info is None:
        return None
    rd = _radar_dir()
    out = {
        "name": name,
        "display_name": info.get("display_name") or name,
        "pos_x": info["pos_x"],
        "pos_y": info["pos_y"],
        "scale": info["scale"],
        "lower_max_z": info.get("lower_max_z"),
        "radar_size": 1024,
        "radar_url": f"/api/maps/{name}/radar" if info.get("radar") and (rd / info["radar"]).exists() else None,
        "radar_lower_url": (
            f"/api/maps/{name}/radar?level=lower"
            if info.get("radar_lower") and (rd / info["radar_lower"]).exists()
            else None
        ),
    }
    return out


# --------------------------------------------------------------------------- maps


@router.get("/maps")
def list_maps() -> list[dict]:
    return [map_payload(m) for m in sorted(all_maps())]


@router.get("/maps/{name}")
def get_map(name: str) -> dict:
    p = map_payload(name)
    if p is None:
        raise HTTPException(404, "unknown map")
    return p


@router.get("/maps/{name}/radar")
def get_radar(name: str, level: str = Query(default="default", pattern="^(default|lower)$")):
    info = map_info(name)  # whitelist: only names from map_data.json reach the filesystem
    if info is None:
        raise HTTPException(404, "unknown map")
    fname = info.get("radar_lower" if level == "lower" else "radar")
    path = _radar_dir() / fname if fname else None
    if path is None or not path.is_file():
        raise HTTPException(404, "radar image not installed (run: python -m csdemo.maps fetch)")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


# --------------------------------------------------------------------------- replay


@router.get("/matches/{match_id}/replay")
def get_replay(match_id: int, request: Request, round: int | None = Query(default=None, ge=1), db: Session = Depends(get_db)):
    m = _parsed_match(db, match_id)
    ma = db.get(MatchAnalytics, match_id)
    d = match_dir(match_id)
    if round is None:
        rounds = []
        if ma is not None and ma.info:
            rounds = [{"round": int(k), **v} for k, v in sorted(ma.info.get("rounds", {}).items(), key=lambda kv: int(kv[0]))]
        return {
            "match_id": match_id,
            "available": bool(ma and ma.status == "ok" and (d / "replay").is_dir()),
            "status": ma.status if ma else "missing",
            "error": ma.error if ma else None,
            "hz": ma.replay_hz if ma else None,
            "map": map_payload(m.map),
            "rounds": rounds,
        }
    path = d / "replay" / f"{round}.json.gz"
    if not path.is_file():
        raise HTTPException(404, "no replay data for this round (match parsed before tick analytics existed?)")
    body = path.read_bytes()
    headers = {"Cache-Control": "private, max-age=3600", "Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", "").lower():
        headers["Content-Encoding"] = "gzip"
        return Response(content=body, media_type="application/json", headers=headers)
    return Response(content=gzip.decompress(body), media_type="application/json", headers=headers)


@lru_cache(maxsize=16)
def _events_cached(match_id: int, mtime: float) -> dict:
    return load_json_zst(match_dir(match_id) / "events.json.zst")


def load_events(match_id: int) -> dict | None:
    p = match_dir(match_id) / "events.json.zst"
    if not p.is_file():
        return None
    return _events_cached(match_id, p.stat().st_mtime)


# --------------------------------------------------------------------------- heatmap


@router.get("/matches/{match_id}/heatmap")
def get_heatmap(
    match_id: int,
    type: str = Query(default="kills", pattern="^(kills|deaths)$"),
    steamid: str | None = None,
    side: str | None = Query(default=None, pattern="^(T|CT)$"),
    db: Session = Depends(get_db),
) -> dict:
    m = _parsed_match(db, match_id)
    ev = load_events(match_id)
    if ev is None:
        return {"map": map_payload(m.map), "type": type, "available": False, "points": []}
    kills = db.scalars(select(Kill).where(Kill.match_id == match_id)).all()
    by_key = {(k.tick, k.victim_steamid): k for k in kills}
    side_of_team = {}
    for r in db.scalars(select(Round).where(Round.match_id == match_id)).all():
        side_of_team[(r.number, "team1")] = r.team1_side
        side_of_team[(r.number, "team2")] = "T" if r.team1_side == "CT" else "CT"
    points = []
    for kp in ev.get("kill_positions", []):
        k = by_key.get((kp["tick"], kp["victim"]))
        if k is None:
            continue
        if type == "kills":
            if k.team_kill or not k.attacker_steamid or k.attacker_steamid == k.victim_steamid:
                continue
            who, pos, team = k.attacker_steamid, kp.get("a"), k.attacker_team
        else:
            who, pos, team = k.victim_steamid, kp.get("v"), k.victim_team
        if pos is None or (steamid and who != steamid):
            continue
        sd = side_of_team.get((k.round, team)) if team else None
        if side and sd != side:
            continue
        points.append(
            {
                "x": pos[0], "y": pos[1], "z": pos[2], "round": k.round, "steamid": who, "side": sd,
                "weapon": k.weapon, "headshot": k.headshot,
                "other": k.victim_name if type == "kills" else k.attacker_name,
            }
        )  # fmt: skip
    return {"map": map_payload(m.map), "type": type, "available": True, "points": points}


# --------------------------------------------------------------------------- duels


@router.get("/matches/{match_id}/duels")
def get_duels(match_id: int, db: Session = Depends(get_db)) -> dict:
    _parsed_match(db, match_id)
    players = db.scalars(select(MatchPlayer).where(MatchPlayer.match_id == match_id).order_by(MatchPlayer.team, MatchPlayer.rating.desc())).all()
    kills = db.scalars(select(Kill).where(Kill.match_id == match_id).order_by(Kill.tick, Kill.id)).all()
    matrix: dict[str, dict[str, int]] = {}
    opening: dict[str, dict[str, int]] = {}
    hs: dict[str, dict[str, int]] = {}
    first_seen: set[int] = set()
    for k in kills:
        if not k.attacker_steamid or k.team_kill or k.attacker_steamid == k.victim_steamid:
            continue
        if k.attacker_team is None or k.attacker_team == k.victim_team:
            continue
        matrix.setdefault(k.attacker_steamid, {}).setdefault(k.victim_steamid, 0)
        matrix[k.attacker_steamid][k.victim_steamid] += 1
        if k.headshot:
            hs.setdefault(k.attacker_steamid, {}).setdefault(k.victim_steamid, 0)
            hs[k.attacker_steamid][k.victim_steamid] += 1
        if k.round not in first_seen:
            first_seen.add(k.round)
            opening.setdefault(k.attacker_steamid, {}).setdefault(k.victim_steamid, 0)
            opening[k.attacker_steamid][k.victim_steamid] += 1
    return {
        "players": [{"steamid": p.steamid, "name": p.name, "team": p.team} for p in players],
        "kills": matrix,
        "headshots": hs,
        "opening": opening,
    }


# --------------------------------------------------------------------------- metrics


def public_metrics(data: dict) -> dict:
    return {k: v for k, v in data.items() if not k.startswith("_")}


@router.get("/matches/{match_id}/metrics")
def get_metrics(match_id: int, db: Session = Depends(get_db)) -> dict:
    _parsed_match(db, match_id)
    ma = db.get(MatchAnalytics, match_id)
    players = db.scalars(select(MatchPlayer).where(MatchPlayer.match_id == match_id).order_by(MatchPlayer.team, MatchPlayer.rating.desc())).all()
    rows = {r.steamid: r for r in db.scalars(select(PlayerMatchMetrics).where(PlayerMatchMetrics.match_id == match_id)).all()}
    return {
        "available": bool(ma and ma.status == "ok"),
        "status": ma.status if ma else "missing",
        "error": ma.error if ma else None,
        "version": ma.metrics_version if ma else None,
        "economy": ma.economy if ma and ma.economy else {},
        "players": [
            {
                "steamid": p.steamid,
                "name": p.name,
                "team": p.team,
                "metrics": public_metrics(rows[p.steamid].data) if p.steamid in rows else None,
            }
            for p in players
        ],
    }
