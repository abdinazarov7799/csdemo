"""Phase 4 player endpoints: list, profile (aggregates, per-map, records, trend), compare."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo.analytics.metrics import assemble_metrics

from .auth import current_user
from .db import get_db
from .models import Highlight, Kill, Match, MatchPlayer
from .models_analytics import PlayerMatchMetrics

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])

TREND_LEN = 30
RECENT_LEN = 10


def _when(m: Match):
    return m.played_at or m.uploaded_at


def _iso(dt) -> str | None:
    return dt.isoformat() if dt is not None else None


def _result(mp: MatchPlayer, m: Match) -> str:
    mine, theirs = (m.team1_score, m.team2_score) if mp.team == "team1" else (m.team2_score, m.team1_score)
    return "win" if mine > theirs else "loss" if mine < theirs else "draw"


def _rows(db: Session, steamid: str) -> list[tuple[MatchPlayer, Match]]:
    q = (
        select(MatchPlayer, Match)
        .join(Match, Match.id == MatchPlayer.match_id)
        .where(MatchPlayer.steamid == steamid, Match.status == "parsed")
    )
    rows = list(db.execute(q).all())
    rows.sort(key=lambda r: (_when(r[1]), r[1].id))
    return rows


def _aggregate(rows: list[tuple[MatchPlayer, Match]]) -> dict:
    n = len(rows)
    rounds = sum(mp.rounds_played for mp, _ in rows) or 0
    kills = sum(mp.kills for mp, _ in rows)
    deaths = sum(mp.deaths for mp, _ in rows)
    res = Counter(_result(mp, m) for mp, m in rows)
    hs_kills = sum(mp.hs_pct * mp.kills / 100.0 for mp, _ in rows)
    out = {
        "matches": n,
        "wins": res["win"],
        "losses": res["loss"],
        "draws": res["draw"],
        "winrate": round(100.0 * res["win"] / n, 1) if n else None,
        "rounds": rounds,
        "kills": kills,
        "deaths": deaths,
        "assists": sum(mp.assists for mp, _ in rows),
        "kd": round(kills / deaths, 2) if deaths else float(kills),
        "adr": round(sum(mp.damage_total for mp, _ in rows) / rounds, 1) if rounds else None,
        "hs_pct": round(100.0 * hs_kills / kills, 1) if kills else None,
        "kast_pct": round(sum(mp.kast_pct * mp.rounds_played for mp, _ in rows) / rounds, 1) if rounds else None,
        "rating": round(sum(mp.rating for mp, _ in rows) / n, 2) if n else None,
        "kpr": round(kills / rounds, 2) if rounds else None,
        "first_kills": sum(mp.first_kills for mp, _ in rows),
        "first_deaths": sum(mp.first_deaths for mp, _ in rows),
        "mk_2k": sum(mp.mk_2k for mp, _ in rows),
        "mk_3k": sum(mp.mk_3k for mp, _ in rows),
        "mk_4k": sum(mp.mk_4k for mp, _ in rows),
        "mk_5k": sum(mp.mk_5k for mp, _ in rows),
        "clutches_won": sum(mp.clutches_won for mp, _ in rows),
        "clutches_attempted": sum(mp.clutches_attempted for mp, _ in rows),
        "utility_damage": sum(mp.utility_damage for mp, _ in rows),
        "flash_assists": sum(mp.flash_assists for mp, _ in rows),
        "mvps": sum(mp.mvps for mp, _ in rows),
    }
    return out


def _match_brief(mp: MatchPlayer, m: Match) -> dict:
    mine, theirs = (m.team1_score, m.team2_score) if mp.team == "team1" else (m.team2_score, m.team1_score)
    return {
        "match_id": m.id,
        "map": m.map,
        "date": _iso(_when(m)),
        "result": _result(mp, m),
        "score": f"{mine}:{theirs}",
        "team": mp.team,
        "kills": mp.kills,
        "deaths": mp.deaths,
        "assists": mp.assists,
        "adr": mp.adr,
        "hs_pct": mp.hs_pct,
        "kast_pct": mp.kast_pct,
        "rating": mp.rating,
    }


def _deep(db: Session, steamid: str, match_ids: list[int]) -> dict | None:
    if not match_ids:
        return None
    rows = db.scalars(
        select(PlayerMatchMetrics).where(PlayerMatchMetrics.steamid == steamid, PlayerMatchMetrics.match_id.in_(match_ids))
    ).all()
    if not rows:
        return None
    counts: dict[str, float] = defaultdict(float)
    samples: dict[str, list] = defaultdict(list)
    for r in rows:
        for k, v in (r.data.get("_counts") or {}).items():
            counts[k] += v
        for k, v in (r.data.get("_samples") or {}).items():
            samples[k].extend(v)
    out = assemble_metrics(counts, samples)
    out["matches_with_metrics"] = len(rows)
    return out


def _records(db: Session, steamid: str, rows: list[tuple[MatchPlayer, Match]]) -> dict:
    def best(key, fmt=lambda v: v):
        if not rows:
            return None
        mp, m = max(rows, key=lambda r: (getattr(r[0], key), -r[1].id))
        return {"value": fmt(getattr(mp, key)), "match_id": m.id, "map": m.map, "date": _iso(_when(m))}

    mids = [m.id for _, m in rows]
    maps = {m.id: m for _, m in rows}
    rec = {
        "most_kills": best("kills"),
        "highest_adr": best("adr"),
        "highest_rating": best("rating"),
        "most_damage": best("damage_total"),
        "best_hs_pct": None,
        "most_assists": best("assists"),
        "longest_kill": None,
        "best_rounds": [],
        "best_clutch": None,
    }
    hs_rows = [r for r in rows if r[0].kills >= 10]
    if hs_rows:
        mp, m = max(hs_rows, key=lambda r: r[0].hs_pct)
        rec["best_hs_pct"] = {"value": mp.hs_pct, "match_id": m.id, "map": m.map, "date": _iso(_when(m))}
    if not mids:
        return rec
    kills = db.scalars(
        select(Kill).where(Kill.attacker_steamid == steamid, Kill.match_id.in_(mids), Kill.team_kill.is_(False))
    ).all()
    enemy = [k for k in kills if k.victim_steamid != steamid and k.attacker_team and k.attacker_team != k.victim_team]
    with_dist = [k for k in enemy if k.distance_m is not None]
    if with_dist:
        k = max(with_dist, key=lambda k: k.distance_m)
        rec["longest_kill"] = {
            "value": round(k.distance_m, 1), "weapon": k.weapon, "victim": k.victim_name, "round": k.round,
            "match_id": k.match_id, "map": maps[k.match_id].map, "date": _iso(_when(maps[k.match_id])),
        }  # fmt: skip
    per_round = Counter((k.match_id, k.round) for k in enemy)
    hs_round = Counter((k.match_id, k.round) for k in enemy if k.headshot)
    best_rounds = sorted(((n, mid, rn) for (mid, rn), n in per_round.items() if n >= 3), key=lambda t: (-t[0], -t[1], t[2]))
    rec["best_rounds"] = [
        {"kills": n, "headshots": hs_round[(mid, rn)], "match_id": mid, "round": rn, "map": maps[mid].map, "date": _iso(_when(maps[mid]))}
        for n, mid, rn in best_rounds[:10]
    ]
    clutches = db.scalars(
        select(Highlight).where(Highlight.steamid == steamid, Highlight.kind == "clutch", Highlight.match_id.in_(mids))
    ).all()

    def vs(h):
        mm = re.match(r"1v(\d)", h.detail or "")
        return int(mm.group(1)) if mm else 0

    if clutches:
        h = max(clutches, key=lambda h: (vs(h), h.kills))
        rec["best_clutch"] = {"value": h.detail, "kills": h.kills, "match_id": h.match_id, "round": h.round, "map": maps[h.match_id].map}
    return rec


def _per_map(rows) -> list[dict]:
    by_map: dict[str, list] = defaultdict(list)
    for r in rows:
        by_map[r[1].map or "?"].append(r)
    out = []
    for name, rs in by_map.items():
        a = _aggregate(rs)
        out.append({"map": name, **{k: a[k] for k in ("matches", "wins", "losses", "draws", "winrate", "kd", "adr", "rating", "hs_pct", "kast_pct", "kills", "deaths", "rounds")}})
    out.sort(key=lambda x: (-x["matches"], x["map"]))
    return out


def _mates(db: Session, steamid: str, mids: list[int]) -> list[dict]:
    if not mids:
        return []
    mine = {mp.match_id: mp.team for mp in db.scalars(select(MatchPlayer).where(MatchPlayer.steamid == steamid, MatchPlayer.match_id.in_(mids)))}
    others = db.scalars(select(MatchPlayer).where(MatchPlayer.match_id.in_(mids), MatchPlayer.steamid != steamid)).all()
    agg: dict[str, dict] = {}
    for o in others:
        a = agg.setdefault(o.steamid, {"steamid": o.steamid, "name": o.name, "together": 0, "teammate": 0, "opponent": 0})
        a["name"] = o.name
        a["together"] += 1
        a["teammate" if mine.get(o.match_id) == o.team else "opponent"] += 1
    return sorted(agg.values(), key=lambda a: (-a["teammate"], -a["together"], a["name"]))


def build_profile(db: Session, steamid: str, deep: bool = True) -> dict | None:
    rows = _rows(db, steamid)
    if not rows:
        return None
    mids = [m.id for _, m in rows]
    name = rows[-1][0].name
    names = sorted({mp.name for mp, _ in rows} - {name})
    return {
        "steamid": steamid,
        "name": name,
        "aliases": names,
        "is_bot": steamid.startswith("BOT-"),
        "first_seen": _iso(_when(rows[0][1])),
        "last_seen": _iso(_when(rows[-1][1])),
        "aggregates": _aggregate(rows),
        "per_map": _per_map(rows),
        "records": _records(db, steamid, rows),
        "recent": [_match_brief(mp, m) for mp, m in reversed(rows[-RECENT_LEN:])],
        "trend": [
            {"match_id": m.id, "date": _iso(_when(m)), "map": m.map, "rating": mp.rating, "adr": mp.adr, "kd": mp.kd,
             "hs_pct": mp.hs_pct, "result": _result(mp, m)}
            for mp, m in rows[-TREND_LEN:]
        ],  # fmt: skip
        "metrics": _deep(db, steamid, mids) if deep else None,
        "teammates": _mates(db, steamid, mids)[:15],
    }


# --------------------------------------------------------------------------- routes


@router.get("/players")
def list_players(
    with_: str | None = Query(default=None, alias="with", description="only players who shared a match with this steamid"),
    q: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
) -> list[dict]:
    rows = db.execute(
        select(MatchPlayer, Match).join(Match, Match.id == MatchPlayer.match_id).where(Match.status == "parsed")
    ).all()
    shared: dict[str, dict] | None = None
    if with_:
        mids = {mp.match_id for mp, _ in rows if mp.steamid == with_}
        shared = {m["steamid"]: m for m in _mates(db, with_, list(mids))}
    agg: dict[str, dict] = {}
    for mp, m in sorted(rows, key=lambda r: (_when(r[1]), r[1].id)):
        a = agg.setdefault(mp.steamid, {"steamid": mp.steamid, "matches": 0, "wins": 0, "rating_sum": 0.0, "kills": 0, "deaths": 0, "dmg": 0, "rounds": 0})
        a["name"] = mp.name
        a["matches"] += 1
        a["wins"] += _result(mp, m) == "win"
        a["rating_sum"] += mp.rating
        a["kills"] += mp.kills
        a["deaths"] += mp.deaths
        a["dmg"] += mp.damage_total
        a["rounds"] += mp.rounds_played
        a["last_seen"] = _iso(_when(m))
        a["last_map"] = m.map
    out = []
    for sid, a in agg.items():
        if shared is not None and sid not in shared:
            continue
        if q and q.lower() not in a["name"].lower() and q != sid:
            continue
        item = {
            "steamid": sid,
            "name": a["name"],
            "is_bot": sid.startswith("BOT-"),
            "matches": a["matches"],
            "winrate": round(100.0 * a["wins"] / a["matches"], 1),
            "rating": round(a["rating_sum"] / a["matches"], 2),
            "kd": round(a["kills"] / a["deaths"], 2) if a["deaths"] else float(a["kills"]),
            "adr": round(a["dmg"] / a["rounds"], 1) if a["rounds"] else None,
            "last_seen": a["last_seen"],
            "last_map": a["last_map"],
        }
        if shared is not None:
            s = shared[sid]
            item.update({"together": s["together"], "teammate": s["teammate"], "opponent": s["opponent"]})
        out.append(item)
    key = (lambda x: (-x["together"], -x["matches"])) if shared is not None else (lambda x: (-x["matches"], x["name"].lower()))
    out.sort(key=key)
    return out


@router.get("/players/compare")
def compare_players(a: str, b: str, db: Session = Depends(get_db)) -> dict:
    pa, pb = build_profile(db, a), build_profile(db, b)
    if pa is None or pb is None:
        raise HTTPException(404, "player not found")
    ma = {mp.match_id: mp.team for mp in db.scalars(select(MatchPlayer).where(MatchPlayer.steamid == a))}
    mb = {mp.match_id: mp.team for mp in db.scalars(select(MatchPlayer).where(MatchPlayer.steamid == b))}
    common = sorted(set(ma) & set(mb))
    same = [mid for mid in common if ma[mid] == mb[mid]]
    h2h = {"a_killed_b": 0, "b_killed_a": 0}
    if common:
        for k in db.scalars(select(Kill).where(Kill.match_id.in_(common), Kill.team_kill.is_(False))):
            if k.attacker_steamid == a and k.victim_steamid == b:
                h2h["a_killed_b"] += 1
            elif k.attacker_steamid == b and k.victim_steamid == a:
                h2h["b_killed_a"] += 1

    def slim(p):
        return {k: p[k] for k in ("steamid", "name", "aggregates", "per_map", "metrics", "trend")}

    return {
        "a": slim(pa),
        "b": slim(pb),
        "common_matches": len(common),
        "same_team_matches": len(same),
        "opponent_matches": len(common) - len(same),
        "head_to_head": h2h,
    }


@router.get("/players/{steamid}")
def get_player(steamid: str, db: Session = Depends(get_db)) -> dict:
    p = build_profile(db, steamid)
    if p is None:
        raise HTTPException(404, "player not found")
    return p
