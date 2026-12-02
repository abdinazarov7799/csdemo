"""Demo file -> structured, JSON-serialisable dict.

This module is deliberately free of any DB / web code: it takes a path to a
decompressed CS2 ``.dem`` file and returns plain Python data.  Everything that
is "interpretation" (stats, highlights) lives in other packages and works on the
dict produced here, so stats can be recomputed later from the stored dict even
after the raw demo has been deleted.

Round segmentation rules (see ``_select_rounds``):

* only ``round_end`` events after the *last* match (re)start are kept – the last
  ``round_announce_match_start`` / ``begin_new_match`` event.  This drops warmup
  rounds, knife rounds played before the live restart and every round played
  before an ``mp_restartgame``;
* ``round_end`` events during warmup, without a winner or with reason
  "game commencing" are dropped;
* a first round in which every kill was a knife kill is treated as a knife round
  and dropped (covers servers that do not restart after the knife round).

Team identity: ``team1`` is the team that is CT in the first live round.  Team
membership is tracked by player (steamid), not by side, so the halftime and
overtime side switches do not change identities.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

PARSER_VERSION = 1
TICKRATE = 64  # CS2 demos/servers record at 64 ticks per second.
# Events up to this long after round_end (or until the next round_start, whichever
# is first) still belong to the round ("exit frags").  mp_round_restart_delay is 7 s
# by default; this also cuts off the mass "world" deaths when a match ends.
POST_ROUND_WINDOW_TICKS = 7 * TICKRATE

SIDE_T = "T"
SIDE_CT = "CT"

# CS2 RoundEndReason values (game event `round_end.reason`) -> stable strings.
# Same naming that demoparser2 uses when it emits strings itself.
ROUND_END_REASONS = {
    0: "still_in_progress",
    1: "bomb_exploded",
    2: "vip_escaped",
    3: "vip_killed",
    4: "t_escaped",
    5: "ct_stopped_escape",
    6: "t_stopped",
    7: "bomb_defused",
    8: "t_killed",
    9: "ct_killed",
    10: "draw",
    11: "hostages_rescued",
    12: "time_ran_out",
    13: "hostages_not_rescued",
    14: "t_not_escaped",
    15: "vip_not_escaped",
    16: "game_start",
    17: "t_surrender",
    18: "ct_surrender",
    19: "t_planted",
    20: "ct_reached_hostage",
}
_IGNORED_REASONS = {"game_start", "still_in_progress", "draw"}

KNIFE_WEAPONS_PREFIX = ("knife", "bayonet")
UTILITY_WEAPONS = {"hegrenade", "inferno", "molotov", "incgrenade", "flashbang", "smokegrenade", "decoy"}


class DemoParseError(RuntimeError):
    pass


# --------------------------------------------------------------------------- helpers


def _is_nan(v: Any) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def _clean(v: Any) -> Any:
    """Convert numpy / pandas scalars to plain JSON types, NaN -> None."""
    if _is_nan(v):
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _side(v: Any) -> str | None:
    v = _clean(v)
    if v is None:
        return None
    if isinstance(v, str):
        u = v.upper()
        if u in ("T", "TERRORIST", "TERRORISTS", "2"):
            return SIDE_T
        if u in ("CT", "COUNTERTERRORIST", "COUNTER-TERRORIST", "3"):
            return SIDE_CT
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return {2: SIDE_T, 3: SIDE_CT}.get(n)


def _reason(v: Any) -> str:
    v = _clean(v)
    if v is None:
        return "unknown"
    if isinstance(v, str):
        if v.isdigit():
            return ROUND_END_REASONS.get(int(v), f"reason_{v}")
        return v.lower()
    return ROUND_END_REASONS.get(int(v), f"reason_{int(v)}")


def _sid(steamid: Any, name: Any = None) -> str | None:
    """Normalise a steamid to str. Bots have steamid 0 -> synthetic id from name."""
    steamid = _clean(steamid)
    if steamid is None or steamid == "":
        return None
    s = str(steamid)
    if s in ("0", "0.0"):
        n = _clean(name)
        return f"BOT-{n}" if n else None
    if s.endswith(".0"):
        s = s[:-2]
    return s


def _records(df) -> list[dict]:
    if df is None or len(df) == 0:
        return []
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict("records")]


def is_knife(weapon: str | None) -> bool:
    return bool(weapon) and weapon.lower().startswith(KNIFE_WEAPONS_PREFIX)


def other_side(side: str) -> str:
    return SIDE_CT if side == SIDE_T else SIDE_T


# --------------------------------------------------------------------------- source abstraction


class _DemoSource:
    """Thin wrapper around demoparser2 so the round logic can be fed fake data."""

    def __init__(self, path: str):
        try:
            from demoparser2 import DemoParser
        except ImportError as e:  # pragma: no cover
            raise DemoParseError("demoparser2 is not installed") from e
        try:
            self.p = DemoParser(str(path))
            self.header = dict(self.p.parse_header())
            self.events = set(self.p.list_game_events())
        except Exception as e:  # demoparser2 raises plain Exceptions
            raise DemoParseError(f"not a valid CS2 demo: {e}") from e

    def event(self, name: str, player: list[str] | None = None, other: list[str] | None = None) -> list[dict]:
        # NB: don't filter on list_game_events(): recent CS2 demos no longer
        # contain round_start/round_end game events and demoparser2 synthesises
        # them from entity state, so they are missing from that list.
        try:
            df = self.p.parse_event(name, player=player or [], other=other or [])
        except Exception:
            return []
        return _records(df)

    def ticks(self, props: list[str], ticks: list[int]) -> list[dict]:
        if not ticks:
            return []
        df = self.p.parse_ticks(props, ticks=sorted(set(int(t) for t in ticks)))
        return _records(df)

    def player_info(self) -> list[dict]:
        try:
            return _records(self.p.parse_player_info())
        except Exception:
            return []


# --------------------------------------------------------------------------- round selection


def _select_rounds(
    round_ends: list[dict],
    round_starts: list[int],
    freeze_ends: list[int],
    match_starts: list[int],
) -> list[dict]:
    """Return kept rounds (without numbering) with start/freeze/end/window ticks."""
    round_ends = sorted(round_ends, key=lambda r: r["tick"])
    round_starts = sorted(round_starts)
    freeze_ends = sorted(freeze_ends)
    live_from = max(match_starts) if match_starts else -1

    kept: list[dict] = []
    prev_end = -1
    for re_ in round_ends:
        tick = int(re_["tick"])
        winner = _side(re_.get("winner"))
        reason = _reason(re_.get("reason"))
        this_prev_end = prev_end
        prev_end = tick
        if tick <= live_from:
            continue
        if re_.get("is_warmup_period"):
            continue
        if winner is None or reason in _IGNORED_REASONS:
            continue
        rs = [t for t in round_starts if this_prev_end < t <= tick]
        fe = [t for t in freeze_ends if this_prev_end < t <= tick]
        freeze_end = fe[-1] if fe else None
        start = rs[-1] if rs else None
        if start is None:
            start = freeze_end if freeze_end is not None else max(this_prev_end + 1, 0)
        if freeze_end is None:
            freeze_end = start
        nxt = [t for t in round_starts if t > tick]
        window_end = tick + POST_ROUND_WINDOW_TICKS
        if nxt:
            window_end = min(window_end, nxt[0])
        kept.append(
            {
                "start_tick": int(start),
                "freeze_end_tick": int(freeze_end),
                "end_tick": tick,
                # events in [start_tick, window_end_tick) belong to this round
                # (includes "exit frags" after round_end).
                "window_end_tick": int(window_end),
                "winner": winner,
                "reason": reason,
            }
        )
    return kept


def _assign_round(tick: int, rounds: list[dict]) -> int | None:
    for r in rounds:
        if tick < r["start_tick"]:
            return None
        if tick < r["window_end_tick"]:
            return r["number"]
    return None


# --------------------------------------------------------------------------- team identity


def _resolve_teams(rounds: list[dict], participants: dict[int, dict[str, str]]) -> tuple[dict[int, str], dict[str, str]]:
    """Return (round number -> side of team1, steamid -> team key).

    team1 := the team that is CT in the first live round.  For every later round,
    team1's side is whichever side holds the majority of the players already
    known to be on team1 (and the minority of team2's).  Players first seen later
    (substitutes, reconnects) inherit the team of the side they appear on.
    """
    roster: dict[str, str] = {}
    team1_side: dict[int, str] = {}
    votes: dict[str, Counter] = defaultdict(Counter)
    for r in rounds:
        n = r["number"]
        sides = participants.get(n, {})
        if not roster:
            side1 = SIDE_CT
        else:
            score = Counter()
            for sid, side in sides.items():
                t = roster.get(sid)
                if t == "team1":
                    score[side] += 1
                elif t == "team2":
                    score[other_side(side)] += 1
            if score:
                side1 = SIDE_CT if score[SIDE_CT] >= score[SIDE_T] else SIDE_T
            else:  # nobody known: keep previous assignment
                side1 = team1_side.get(n - 1, SIDE_CT)
        team1_side[n] = side1
        for sid, side in sides.items():
            team = "team1" if side == side1 else "team2"
            votes[sid][team] += 1
            roster.setdefault(sid, team)
    player_team = {sid: c.most_common(1)[0][0] for sid, c in votes.items()}
    return team1_side, player_team


def team_of_side(side: str | None, team1_side: str) -> str | None:
    if side is None:
        return None
    return "team1" if side == team1_side else "team2"


# --------------------------------------------------------------------------- main entry


def parse_demo(path: str) -> dict:
    src = _DemoSource(path)
    return build_match(src)


def build_match(src: _DemoSource) -> dict:
    header = src.header
    round_ends = src.event("round_end", other=["is_warmup_period", "total_rounds_played"])
    round_starts = [int(e["tick"]) for e in src.event("round_start")]
    freeze_ends = [int(e["tick"]) for e in src.event("round_freeze_end")]
    match_starts = [int(e["tick"]) for e in src.event("round_announce_match_start")]
    match_starts += [int(e["tick"]) for e in src.event("begin_new_match")]

    rounds = _select_rounds(round_ends, round_starts, freeze_ends, match_starts)
    if not rounds:
        raise DemoParseError("no live rounds found in demo")

    # participants / sides at freeze end of each round
    def _number(rs):
        for i, r in enumerate(rs, start=1):
            r["number"] = i

    _number(rounds)
    names: dict[str, str] = {}

    def _sides_at(ticks: dict[int, int], require_alive: bool) -> dict[int, dict[str, str]]:
        """round number -> {steamid: side} sampled at the given tick per round."""
        rows = src.ticks(["team_num", "is_alive"], list(ticks.values()))
        by_tick: dict[int, list[dict]] = defaultdict(list)
        for row in rows:
            by_tick[int(row["tick"])].append(row)
        res: dict[int, dict[str, str]] = {}
        for n, t in ticks.items():
            sides: dict[str, str] = {}
            for row in by_tick.get(t, []):
                sid = _sid(row.get("steamid"), row.get("name"))
                side = _side(row.get("team_num"))
                if sid is None or side is None:
                    continue
                if require_alive and row.get("is_alive") is False:
                    continue
                sides[sid] = side
                if row.get("name"):
                    names[sid] = row["name"]
            res[n] = sides
        return res

    participants = _sides_at({r["number"]: r["freeze_end_tick"] + 1 for r in rounds}, require_alive=True)
    # rounds without a proper freeze end (e.g. ended by surrender vote right after
    # round start): fall back to whoever is on a side when the round ends.
    thin = {r["number"]: r["end_tick"] for r in rounds if len(participants.get(r["number"], {})) < 2}
    if thin:
        participants.update(_sides_at(thin, require_alive=False))

    # ---- events
    deaths_raw = src.event("player_death", other=[])
    hurts_raw = src.event("player_hurt", player=["team_num"])
    mvps_raw = src.event("round_mvp")
    planted_raw = src.event("bomb_planted")
    defused_raw = src.event("bomb_defused")
    exploded_raw = src.event("bomb_exploded")
    begindefuse_raw = src.event("bomb_begindefuse")

    # knife-round heuristic: drop first round if all its kills were knife kills
    first = rounds[0]
    first_kills = [
        d
        for d in deaths_raw
        if first["start_tick"] <= int(d["tick"]) < first["window_end_tick"]
    ]
    if len(rounds) > 1 and first_kills and all(is_knife(d.get("weapon")) for d in first_kills):
        rounds = rounds[1:]
        _number(rounds)
        participants = {k - 1: v for k, v in participants.items() if k > 1}

    team1_side, player_team = _resolve_teams(rounds, participants)

    # names from player_info / events as fallback
    for row in src.player_info():
        sid = _sid(row.get("steamid"), row.get("name"))
        if sid and row.get("name") and sid not in names:
            names[sid] = row["name"]

    def _name(sid, fallback=None):
        if sid is None:
            return fallback
        if sid not in names and fallback:
            names[sid] = fallback
        return names.get(sid, fallback)

    # ---- scores per round
    s1 = s2 = 0
    for r in rounds:
        r["team1_side"] = team1_side[r["number"]]
        r["winner_team"] = team_of_side(r["winner"], r["team1_side"])
        if r["winner_team"] == "team1":
            s1 += 1
        else:
            s2 += 1
        r["score_team1"] = s1
        r["score_team2"] = s2
        r["participants"] = participants.get(r["number"], {})

    rmap = {r["number"]: r for r in rounds}

    def _round_of(tick):
        return _assign_round(int(tick), rounds)

    # ---- kills (all deaths, including world/suicide/team kills)
    kills: list[dict] = []
    for d in sorted(deaths_raw, key=lambda x: x["tick"]):
        rn = _round_of(d["tick"])
        if rn is None:
            continue
        r = rmap[rn]
        if int(d["tick"]) < r["freeze_end_tick"]:
            # Freeze time: no combat possible; these are team switches / "kill"
            # console suicides, which the game itself does not count either.
            continue
        vic = _sid(d.get("user_steamid"), d.get("user_name"))
        if vic is None:
            continue
        att = _sid(d.get("attacker_steamid"), d.get("attacker_name"))
        ass = _sid(d.get("assister_steamid"), d.get("assister_name"))
        vside = _side(d.get("user_team_num")) or r["participants"].get(vic)
        aside = _side(d.get("attacker_team_num")) or (r["participants"].get(att) if att else None)
        asside = _side(d.get("assister_team_num")) or (r["participants"].get(ass) if ass else None)
        dist = d.get("distance")
        kills.append(
            {
                "round": rn,
                "tick": int(d["tick"]),
                "attacker_steamid": att,
                "attacker_name": _name(att, d.get("attacker_name")),
                "attacker_side": aside,
                "victim_steamid": vic,
                "victim_name": _name(vic, d.get("user_name")),
                "victim_side": vside,
                "assister_steamid": ass,
                "assister_name": _name(ass, d.get("assister_name")) if ass else None,
                "assister_side": asside,
                "assisted_flash": bool(d.get("assistedflash") or False),
                "weapon": d.get("weapon") or "world",
                "headshot": bool(d.get("headshot") or False),
                "penetrated": int(d.get("penetrated") or 0),
                "through_smoke": bool(d.get("thrusmoke") or False),
                "noscope": bool(d.get("noscope") or False),
                "attacker_blind": bool(d.get("attackerblind") or False),
                "distance": float(dist) if dist is not None else None,
            }
        )

    damages: list[dict] = []
    for h in sorted(hurts_raw, key=lambda x: x["tick"]):
        rn = _round_of(h["tick"])
        if rn is None:
            continue
        r = rmap[rn]
        vic = _sid(h.get("user_steamid"), h.get("user_name"))
        if vic is None:
            continue
        att = _sid(h.get("attacker_steamid"), h.get("attacker_name"))
        damages.append(
            {
                "round": rn,
                "tick": int(h["tick"]),
                "attacker_steamid": att,
                "attacker_side": _side(h.get("attacker_team_num")) or (r["participants"].get(att) if att else None),
                "victim_steamid": vic,
                "victim_side": _side(h.get("user_team_num")) or r["participants"].get(vic),
                "dmg_health": int(h.get("dmg_health") or 0),
                "dmg_armor": int(h.get("dmg_armor") or 0),
                "health": int(h.get("health") or 0),
                "weapon": h.get("weapon") or "world",
                "hitgroup": h.get("hitgroup"),
            }
        )

    bomb: list[dict] = []
    for kind, rows in (
        ("planted", planted_raw),
        ("begindefuse", begindefuse_raw),
        ("defused", defused_raw),
        ("exploded", exploded_raw),
    ):
        for b in rows:
            rn = _round_of(b["tick"])
            if rn is None:
                continue
            sid = _sid(b.get("user_steamid"), b.get("user_name"))
            bomb.append(
                {
                    "round": rn,
                    "tick": int(b["tick"]),
                    "type": kind,
                    "steamid": sid,
                    "name": _name(sid, b.get("user_name")),
                    "site": b.get("site"),
                }
            )
    bomb.sort(key=lambda x: x["tick"])

    mvps: list[dict] = []
    for m in mvps_raw:
        rn = _round_of(m["tick"])
        sid = _sid(m.get("user_steamid"), m.get("user_name"))
        if rn is not None and sid:
            mvps.append({"round": rn, "tick": int(m["tick"]), "steamid": sid, "reason": m.get("reason")})

    # ---- players
    players = []
    for sid, team in sorted(player_team.items(), key=lambda kv: (kv[1], names.get(kv[0], ""))):
        players.append({"steamid": sid, "name": names.get(sid, sid), "team": team})

    # ---- team names (clan tags if the server set them)
    team_names = {"team1": None, "team2": None}
    last = rounds[-1]
    final_rows = src.ticks(
        ["team_num", "team_clan_name", "team_rounds_total", "kills_total", "deaths_total", "assists_total", "mvps", "damage_total"],
        [last["end_tick"] + 1],
    )
    scoreboard = {}
    for row in final_rows:
        sid = _sid(row.get("steamid"), row.get("name"))
        if sid is None:
            continue
        side = _side(row.get("team_num"))
        clan = (row.get("team_clan_name") or "").strip()
        if side and clan:
            team_names[team_of_side(side, last["team1_side"])] = clan
        scoreboard[sid] = {
            "side": side,
            "team_rounds_total": row.get("team_rounds_total"),
            "kills": row.get("kills_total"),
            "deaths": row.get("deaths_total"),
            "assists": row.get("assists_total"),
            "mvps": row.get("mvps"),
            "damage": row.get("damage_total"),
        }
    teams = [
        {
            "key": "team1",
            "name": team_names["team1"] or "Team 1",
            "score": s1,
            "start_side": rounds[0]["team1_side"],
        },
        {
            "key": "team2",
            "name": team_names["team2"] or "Team 2",
            "score": s2,
            "start_side": other_side(rounds[0]["team1_side"]),
        },
    ]

    out_rounds = []
    for r in rounds:
        out_rounds.append(
            {
                "number": r["number"],
                "start_tick": r["start_tick"],
                "freeze_end_tick": r["freeze_end_tick"],
                "end_tick": r["end_tick"],
                "window_end_tick": r["window_end_tick"],
                "winner": r["winner"],
                "winner_team": r["winner_team"],
                "reason": r["reason"],
                "team1_side": r["team1_side"],
                "score_team1": r["score_team1"],
                "score_team2": r["score_team2"],
                "participants": r["participants"],
            }
        )

    return {
        "parser_version": PARSER_VERSION,
        "meta": {
            "map": header.get("map_name"),
            "server_name": header.get("server_name"),
            "client_name": header.get("client_name"),
            "patch_version": header.get("patch_version"),
            "tickrate": TICKRATE,
            "duration_s": round((rounds[-1]["end_tick"] - rounds[0]["start_tick"]) / TICKRATE, 1),
            "match_start_tick": max(match_starts) if match_starts else None,
            # the game's own scoreboard right after the last round, for sanity checks
            "game_scoreboard": scoreboard,
        },
        "teams": teams,
        "players": players,
        "rounds": out_rounds,
        "kills": kills,
        "damages": damages,
        "bomb": bomb,
        "mvps": mvps,
    }
