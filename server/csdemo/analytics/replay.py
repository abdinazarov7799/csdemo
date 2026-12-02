"""Per-round 2D replay payloads (downsampled player frames + positional events).

Payload (one round), all positions in world units (the client applies the radar
transform from /api/maps/<map>):

    {
      "round", "tickrate", "hz", "step",              # step = ticks between frames
      "start_tick", "freeze_end_tick", "end_tick", "window_end_tick",
      "t0", "n",                                      # first frame tick, frame count
      "winner", "reason",
      "weapons": [display names],                     # index table for "w"
      "players": [{"steamid","name","team","side","start_money","equip"}],
      "frames": {"x": [[...] per player], "y", "z", "yaw", "hp", "armor", "w", "flags"},
          # flags bit0 alive, bit1 has defuse kit, bit2 has helmet, bit3 scoped/crouched(duck>0.5)
      "kills": [{"tick","attacker","victim","weapon","headshot","a":[x,y,z]|null,"v":[x,y,z]|null}],
      "shots": [[tick, player_index], ...],
      "blinds": [[tick, victim_index, duration_s, attacker_index|-1], ...],
      "grenades": [{"type","p","throw_tick","det_tick","end_tick","pos","path":[[tick,x,y,z],...]}],
      "bomb": [{"tick","type","p","pos"}],
      "buy": {"team1": "full"|"force"|"eco"|"pistol", "team2": ...}
    }
"""

from __future__ import annotations

import numpy as np

from .extract import TickData

PRE_FREEZE_END_S = 3  # show the last seconds of freeze time


def _ints(a) -> list[int]:
    return [int(v) for v in a]


def build_round_replay(td: TickData, data: dict, events: dict, rnd: dict, hz: int = 8,
                       buy: dict | None = None) -> dict:  # fmt: skip
    tr = td.tickrate
    step = max(1, tr // max(1, hz))
    n = rnd["number"]
    t_from = max(rnd["start_tick"], rnd["freeze_end_tick"] - PRE_FREEZE_END_S * tr)
    t_to = rnd["window_end_tick"]
    sample = np.arange(t_from, t_to, step)
    idx = td.idx_many(sample)
    pmap = td.pidx
    pinfo = {p["steamid"]: p for p in data["players"]}
    parts = rnd.get("participants") or {}
    sids = [s for s in td.players if s in parts]
    # players who joined mid-round (reconnect) but are alive in the window
    for s in td.players:
        if s not in parts and td.a["alive"][idx, pmap[s]].any():
            sids.append(s)
    cols = [pmap[s] for s in sids]
    local = {s: i for i, s in enumerate(sids)}

    a = td.a
    frames: dict[str, list[list[int]]] = {k: [] for k in ("x", "y", "z", "yaw", "hp", "armor", "w", "flags")}
    for j in cols:
        alive = a["alive"][idx, j] & (a["hp"][idx, j] > 0)
        frames["x"].append(_ints(np.nan_to_num(a["x"][idx, j]).round()))
        frames["y"].append(_ints(np.nan_to_num(a["y"][idx, j]).round()))
        frames["z"].append(_ints(np.nan_to_num(a["z"][idx, j]).round()))
        frames["yaw"].append(_ints(np.nan_to_num(a["yaw"][idx, j]).round()))
        frames["hp"].append(_ints(np.where(alive, a["hp"][idx, j], 0)))
        frames["armor"].append(_ints(np.where(alive, a["armor"][idx, j], 0)))
        frames["w"].append(_ints(np.where(alive, a["weapon"][idx, j], 0)))
        flags = (
            alive.astype(int)
            | (a["kit"][idx, j].astype(int) << 1)
            | (a["helmet"][idx, j].astype(int) << 2)
            | ((a["duck"][idx, j] > 0.5).astype(int) << 3)
        )
        frames["flags"].append(_ints(flags))

    fe = td.idx(rnd["start_tick"] + 1)  # money before buying
    eq = td.idx(min(rnd["freeze_end_tick"] + 5 * tr, rnd["end_tick"]))
    players = []
    for s, j in zip(sids, cols, strict=True):
        p = pinfo.get(s, {})
        players.append(
            {
                "steamid": s,
                "name": p.get("name", s),
                "team": p.get("team"),
                "side": parts.get(s) or ("T" if int(a["team"][eq, j]) == 2 else "CT"),
                "start_money": int(a["money"][fe, j]),
                "equip": int(a["equip"][eq, j]),
            }
        )

    def li(s):
        return local.get(s, -1)

    kills = []
    kpos = events.get("kill_positions", [])
    for ki, k in enumerate(data["kills"]):
        if k["round"] != n:
            continue
        kp = kpos[ki] if ki < len(kpos) and kpos[ki].get("tick") == k["tick"] else {}
        kills.append(
            {
                "tick": k["tick"],
                "attacker": li(k.get("attacker_steamid")),
                "victim": li(k["victim_steamid"]),
                "weapon": k.get("weapon"),
                "headshot": bool(k.get("headshot")),
                "a": [round(v) for v in kp["a"]] if kp.get("a") else None,
                "v": [round(v) for v in kp["v"]] if kp.get("v") else None,
            }
        )
    shots = [[s["tick"], li(s["steamid"])] for s in events.get("shots", []) if s["round"] == n]
    blinds = [
        [b["tick"], li(b["victim"]), round(b["duration"], 2), li(b.get("attacker"))]
        for b in events.get("blinds", [])
        if b["round"] == n and b["duration"] > 0.1
    ]
    grenades = []
    for g in events.get("grenades", []):
        if g["round"] != n:
            continue
        grenades.append(
            {
                "type": g["type"],
                "p": li(g.get("steamid")),
                "throw_tick": g["throw_tick"],
                "det_tick": g["det_tick"],
                "end_tick": g.get("end_tick"),
                "pos": [round(v) for v in g["pos"]] if g.get("pos") else None,
                "path": [[int(t), round(x), round(y), round(z)] for t, x, y, z in g.get("path", [])],
            }
        )
    bomb = [
        {"tick": b["tick"], "type": b["type"], "p": li(b.get("steamid")), "pos": [round(v) for v in b["pos"]] if b.get("pos") else None}
        for b in events.get("bomb", [])
        if b["round"] == n
    ]
    return {
        "round": n,
        "tickrate": tr,
        "hz": tr // step,
        "step": step,
        "start_tick": rnd["start_tick"],
        "freeze_end_tick": rnd["freeze_end_tick"],
        "end_tick": rnd["end_tick"],
        "window_end_tick": rnd["window_end_tick"],
        "t0": int(sample[0]) if len(sample) else rnd["start_tick"],
        "n": int(len(sample)),
        "winner": rnd["winner"],
        "reason": rnd["reason"],
        "team1_side": rnd.get("team1_side"),
        "weapons": td.weapons,
        "players": players,
        "frames": frames,
        "kills": kills,
        "shots": shots,
        "blinds": blinds,
        "grenades": grenades,
        "bomb": bomb,
        "buy": buy or {},
    }


def build_replays(td: TickData, data: dict, events: dict, hz: int = 8, economy: dict | None = None) -> dict[int, dict]:
    out = {}
    for r in data["rounds"]:
        buy = (economy or {}).get(r["number"]) or (economy or {}).get(str(r["number"]))
        out[r["number"]] = build_round_replay(td, data, events, r, hz=hz, buy=buy)
    return out
