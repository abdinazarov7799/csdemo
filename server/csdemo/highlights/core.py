"""Rule-based highlight detection.

Rules (per round, per player):

* ``3k`` / ``4k`` / ``ace`` – 3, 4 or 5 enemy kills by one player in one round
  (kills after the round ended – "exit frags" – are included, like on HLTV;
  kills made while controlling a bot are not).
* ``clutch``       – a 1vX (X ≥ 1) that the clutcher's side won; ``detail`` is "1vX".
* ``ninja_defuse`` – bomb defused while at least one terrorist was still alive.

Tick windows (for the phase-2 video recorder): ``start_tick`` is
``PRE_ROLL_S`` before the first relevant event (first kill / clutch start /
defuse start), clamped to the round's freeze-end; ``end_tick`` is
``POST_ROLL_S`` after the last relevant event.
"""

from __future__ import annotations

from collections import defaultdict

from csdemo.parser.core import SIDE_T, TICKRATE
from csdemo.stats.core import find_clutches, is_credited_kill

PRE_ROLL_S = 4.0
POST_ROLL_S = 3.0
MULTIKILL_KIND = {3: "3k", 4: "4k", 5: "ace"}


def _window(first_tick: int, last_tick: int, rnd: dict) -> tuple[int, int]:
    start = max(int(first_tick - PRE_ROLL_S * TICKRATE), rnd.get("freeze_end_tick", rnd["start_tick"]))
    end = int(last_tick + POST_ROLL_S * TICKRATE)
    return start, end


def detect_highlights(data: dict) -> list[dict]:
    rounds = {r["number"]: r for r in data["rounds"]}
    names = {p["steamid"]: p["name"] for p in data["players"]}
    kills = sorted(data["kills"], key=lambda k: k["tick"])
    out: list[dict] = []

    # --- multi-kills
    per: dict[tuple[int, str], list[dict]] = defaultdict(list)
    for k in kills:
        if is_credited_kill(k):
            per[(k["round"], k["attacker_steamid"])].append(k)
    for (rn, sid), ks in per.items():
        n = len(ks)
        if n < 3:
            continue
        start, end = _window(ks[0]["tick"], ks[-1]["tick"], rounds[rn])
        out.append(
            {
                "round": rn,
                "steamid": sid,
                "player_name": names.get(sid, ks[0].get("attacker_name")),
                "kind": MULTIKILL_KIND[min(n, 5)],
                "detail": f"{min(n, 5)}k" if n < 5 else "ace",
                "start_tick": start,
                "end_tick": end,
                "kills": n,
            }
        )

    # --- clutches won
    for c in find_clutches(data["rounds"], kills, data):
        if not c["won"]:
            continue
        rnd = rounds[c["round"]]
        last_tick = c["start_tick"]
        for k in kills:
            if k["round"] == c["round"] and k["tick"] >= c["start_tick"] and k["tick"] <= rnd["end_tick"]:
                last_tick = max(last_tick, k["tick"])
        for b in data.get("bomb", []):
            if b["round"] == c["round"] and b["type"] in ("defused", "exploded"):
                last_tick = max(last_tick, b["tick"])
        start, end = _window(c["start_tick"], last_tick, rnd)
        out.append(
            {
                "round": c["round"],
                "steamid": c["steamid"],
                "player_name": names.get(c["steamid"], c["steamid"]),
                "kind": "clutch",
                "detail": f"1v{c['vs']}",
                "start_tick": start,
                "end_tick": end,
                "kills": c["kills"],
            }
        )

    # --- ninja defuses
    for b in data.get("bomb", []):
        if b["type"] != "defused":
            continue
        rnd = rounds[b["round"]]
        alive_t = {sid for sid, side in (rnd.get("participants") or {}).items() if side == SIDE_T}
        for k in kills:
            if k["round"] == b["round"] and k["tick"] <= b["tick"]:
                alive_t.discard(k["victim_steamid"])
        if not alive_t:
            continue
        begin = [
            x["tick"]
            for x in data.get("bomb", [])
            if x["round"] == b["round"] and x["type"] == "begindefuse" and x["steamid"] == b["steamid"] and x["tick"] <= b["tick"]
        ]
        first = begin[-1] if begin else b["tick"] - 10 * TICKRATE
        start, end = _window(first, b["tick"], rnd)
        sid = b["steamid"]
        out.append(
            {
                "round": b["round"],
                "steamid": sid,
                "player_name": names.get(sid, b.get("name") or sid),
                "kind": "ninja_defuse",
                "detail": f"{len(alive_t)} T alive",
                "start_tick": start,
                "end_tick": end,
                "kills": 0,
            }
        )

    return sorted(out, key=lambda h: (h["round"], h["start_tick"]))
