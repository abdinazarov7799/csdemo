"""Tick-level extraction: demo -> dense per-tick player arrays + positional events.

Runs right after ``csdemo.parser.parse_demo`` on the same (decompressed) demo,
because the upload pipeline deletes the demo afterwards.  Everything tick-based
(2D replay, heatmaps, aim / utility metrics) is derived from the
:class:`TickData` produced here.

Only ticks inside a kept round (``start_tick`` .. ``window_end_tick``) are kept.
Player state is stored as dense ``[T, P]`` numpy arrays (T = kept ticks, P =
players of the match in ``data["players"]`` order), so lookups are O(1) and the
metric code stays vectorisable.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from csdemo.parser.core import _clean, _sid

log = logging.getLogger("csdemo.analytics")

PROPS = [
    "X", "Y", "Z", "yaw", "pitch", "velocity_X", "velocity_Y", "velocity_Z", "health", "armor_value",
    "active_weapon_name", "is_alive", "team_num", "approximate_spotted_by", "duck_amount",
    "is_airborne", "current_equip_value", "balance", "has_defuser", "has_helmet",
]  # fmt: skip

# array name -> (source prop, dtype, fill value for "player not present")
ARRAYS: dict[str, tuple[str, Any, Any]] = {
    "x": ("X", np.float32, np.nan),
    "y": ("Y", np.float32, np.nan),
    "z": ("Z", np.float32, np.nan),
    "yaw": ("yaw", np.float32, np.nan),
    "pitch": ("pitch", np.float32, np.nan),
    "vx": ("velocity_X", np.float32, 0.0),
    "vy": ("velocity_Y", np.float32, 0.0),
    "vz": ("velocity_Z", np.float32, 0.0),
    "hp": ("health", np.int16, 0),
    "armor": ("armor_value", np.int16, 0),
    "alive": ("is_alive", np.bool_, False),
    "team": ("team_num", np.int8, 0),
    "duck": ("duck_amount", np.float32, 0.0),
    "air": ("is_airborne", np.bool_, False),
    "equip": ("current_equip_value", np.int32, 0),
    "money": ("balance", np.int32, 0),
    "kit": ("has_defuser", np.bool_, False),
    "helmet": ("has_helmet", np.bool_, False),
}

GRENADE_TYPES = {
    "CSmokeGrenadeProjectile": "smoke",
    "CFlashbangProjectile": "flash",
    "CHEGrenadeProjectile": "he",
    "CMolotovProjectile": "molotov",
    "CIncendiaryGrenadeProjectile": "molotov",
    "CDecoyProjectile": "decoy",
}
# Upper bound of an effect's lifetime (smoke ~20 s, fire ~7 s, decoy ~15 s), in ticks.
MAX_EFFECT_TICKS = {"smoke": 25 * 64, "molotov": 12 * 64, "decoy": 20 * 64}
# A projectile entity id is reused by the engine; a gap this long starts a new throw.
GRENADE_GAP_TICKS = 16


def canon_weapon(w: Any) -> str:
    w = (_clean(w) or "").lower()
    return w[7:] if w.startswith("weapon_") else w


@dataclass
class TickData:
    ticks: np.ndarray  # int32 [T], sorted
    players: list[str]  # steamids [P]
    a: dict[str, np.ndarray]  # name -> [T, P]
    weapons: list[str]  # index -> active weapon display name ("" = none)
    events: dict[str, list[dict]] = field(default_factory=dict)
    tickrate: int = 64

    @property
    def pidx(self) -> dict[str, int]:
        return {s: i for i, s in enumerate(self.players)}

    def idx(self, tick: int) -> int:
        """Index of the last kept tick <= ``tick`` (clamped to 0)."""
        i = int(np.searchsorted(self.ticks, tick, side="right")) - 1
        return max(i, 0)

    def idx_many(self, ticks) -> np.ndarray:
        i = np.searchsorted(self.ticks, np.asarray(ticks), side="right") - 1
        return np.clip(i, 0, max(len(self.ticks) - 1, 0))

    def has_tick(self, tick: int) -> bool:
        i = int(np.searchsorted(self.ticks, tick))
        return i < len(self.ticks) and int(self.ticks[i]) == tick


def _round_mask(ticks: np.ndarray, rounds: list[dict]) -> np.ndarray:
    starts = np.array([r["start_tick"] for r in rounds], dtype=np.int64)
    ends = np.array([r["window_end_tick"] for r in rounds], dtype=np.int64)
    r = np.searchsorted(starts, ticks, side="right") - 1
    ok = r >= 0
    rr = np.clip(r, 0, len(rounds) - 1)
    return ok & (ticks < ends[rr])


def _round_of(tick: int, rounds: list[dict]) -> int | None:
    for r in rounds:
        if tick < r["start_tick"]:
            return None
        if tick < r["window_end_tick"]:
            return r["number"]
    return None


def extract_ticks(path: str, data: dict) -> TickData:
    from demoparser2 import DemoParser

    p = DemoParser(str(path))
    rounds = data["rounds"]
    players = [pl["steamid"] for pl in data["players"]]
    pmap = {s: i for i, s in enumerate(players)}

    df = p.parse_ticks(PROPS)
    tick_col = df["tick"].to_numpy().astype(np.int64)
    keep = _round_mask(tick_col, rounds)
    # steamid -> player index; bots (steamid 0) are identified by name
    steam = df["steamid"].to_numpy()
    names = df["name"].to_numpy()
    pcol = np.full(len(df), -1, dtype=np.int64)
    for st in np.unique(steam[keep]):
        if int(st) == 0:
            continue
        pcol[steam == st] = pmap.get(str(int(st)), -1)
    bot_rows = np.flatnonzero(keep & (steam == 0))
    if len(bot_rows):
        for nm in set(names[bot_rows]):
            j = pmap.get(_sid(0, nm) or "", -1)
            pcol[bot_rows[names[bot_rows] == nm]] = j
    rows = np.flatnonzero(keep & (pcol >= 0))
    pcol = pcol[rows]
    ticks = np.unique(tick_col[rows]).astype(np.int32)
    tcol = np.searchsorted(ticks, tick_col[rows])
    T, P = len(ticks), len(players)

    a: dict[str, np.ndarray] = {}
    for name, (prop, dtype, fill) in ARRAYS.items():
        arr = np.full((T, P), fill, dtype=dtype)
        if prop in df.columns:
            src = df[prop].to_numpy()[rows]
            if dtype == np.bool_:
                src = np.asarray(df[prop].fillna(False).to_numpy()[rows], dtype=bool)
            else:
                src = np.asarray(src, dtype=np.float64)
                if np.issubdtype(np.dtype(dtype), np.integer):
                    src = np.nan_to_num(src, nan=fill)
            arr[tcol, pcol] = src.astype(dtype)
        a[name] = arr

    # active weapon -> small int table
    wtable = [""]
    widx = np.zeros(len(rows), dtype=np.int16)
    if "active_weapon_name" in df.columns:
        import pandas as pd

        ws = pd.Series(df["active_weapon_name"].to_numpy()[rows], dtype=object).fillna("").astype(str)
        codes, uniques = pd.factorize(ws)
        names_u = [str(u) for u in uniques]
        remap = np.array([0 if u == "" else names_u.index(u) + 1 for u in names_u] or [0], dtype=np.int16)
        widx = remap[codes] if len(codes) else widx
        wtable += names_u
    weapon = np.zeros((T, P), dtype=np.int16)
    weapon[tcol, pcol] = widx
    a["weapon"] = weapon

    # spotted-by list -> bitmask over player indices (bit j: player j sees this player)
    by_u64 = {}
    for s, i in pmap.items():
        if s.isdigit() and i < 64:
            by_u64[int(s)] = i
    spotted = np.zeros((T, P), dtype=np.uint64)
    if "approximate_spotted_by" in df.columns:
        col = df["approximate_spotted_by"].to_numpy()[rows]
        vals = np.zeros(len(rows), dtype=np.uint64)
        for i, lst in enumerate(col):
            if lst is None or len(lst) == 0:
                continue
            m = 0
            for s in lst:
                j = by_u64.get(int(s))
                if j is not None:
                    m |= 1 << j
            vals[i] = m
        spotted[tcol, pcol] = vals
    a["spotted_by"] = spotted

    td = TickData(ticks=ticks, players=players, a=a, weapons=wtable, tickrate=int(data["meta"].get("tickrate") or 64))
    td.events = _extract_events(p, data, td)
    return td


# --------------------------------------------------------------------------- events


EVENT_NAMES = [
    "weapon_fire", "player_blind", "smokegrenade_detonate", "smokegrenade_expired", "flashbang_detonate",
    "hegrenade_detonate", "inferno_startburn", "inferno_expire", "decoy_started", "decoy_detonate",
    "bomb_beginplant", "bomb_planted", "bomb_begindefuse", "bomb_defused", "bomb_exploded", "bomb_dropped",
    "bomb_pickup",
]  # fmt: skip


class _Events:
    """All needed game events, parsed in one pass over the demo."""

    def __init__(self, p):
        self.by_name: dict[str, list[dict]] = {}
        try:
            res = p.parse_events(EVENT_NAMES, player=["X", "Y", "Z"])
        except Exception:  # noqa: BLE001
            res = []
        for name, df in res:
            if hasattr(df, "to_dict") and len(df):
                self.by_name[name] = [{k: _clean(v) for k, v in r.items()} for r in df.to_dict("records")]

    def __call__(self, name: str | None) -> list[dict]:
        return self.by_name.get(name, []) if name else []


def _pos(r: dict, prefix: str = "") -> list[float] | None:
    x, y, z = r.get(f"{prefix}x"), r.get(f"{prefix}y"), r.get(f"{prefix}z")
    if x is None or y is None:
        return None
    return [round(float(x), 1), round(float(y), 1), round(float(z or 0), 1)]


def _extract_events(p, data: dict, td: TickData) -> dict[str, list[dict]]:
    rounds = data["rounds"]
    _event = _Events(p)
    pmap = td.pidx
    ev: dict[str, list[dict]] = {}

    def rn(tick):
        return _round_of(int(tick), rounds)

    # ---- shots
    shots = []
    for r in _event("weapon_fire"):
        sid = _sid(r.get("user_steamid"), r.get("user_name"))
        n = rn(r["tick"])
        if n is None or sid not in pmap:
            continue
        shots.append({"tick": int(r["tick"]), "round": n, "steamid": sid, "weapon": canon_weapon(r.get("weapon"))})
    ev["shots"] = shots

    # ---- blinds
    blinds = []
    for r in _event("player_blind"):
        n = rn(r["tick"])
        vic = _sid(r.get("user_steamid"), r.get("user_name"))
        att = _sid(r.get("attacker_steamid"), r.get("attacker_name"))
        if n is None or vic is None:
            continue
        blinds.append(
            {
                "tick": int(r["tick"]),
                "round": n,
                "attacker": att,
                "victim": vic,
                "duration": round(float(r.get("blind_duration") or 0), 3),
                "entityid": r.get("entityid"),
            }
        )
    ev["blinds"] = blinds

    ev["grenades"] = _extract_grenades(p, _event, rounds)

    # ---- bomb
    bomb = []
    for kind, name in (
        ("plant_start", "bomb_beginplant"),
        ("planted", "bomb_planted"),
        ("defuse_start", "bomb_begindefuse"),
        ("defused", "bomb_defused"),
        ("exploded", "bomb_exploded"),
        ("dropped", "bomb_dropped"),
        ("pickup", "bomb_pickup"),
    ):
        for r in _event(name):
            n = rn(r["tick"])
            if n is None:
                continue
            bomb.append(
                {
                    "tick": int(r["tick"]),
                    "round": n,
                    "type": kind,
                    "steamid": _sid(r.get("user_steamid"), r.get("user_name")),
                    "pos": _pos({"x": r.get("user_X"), "y": r.get("user_Y"), "z": r.get("user_Z")}),
                    "site": r.get("site"),
                }
            )
    bomb.sort(key=lambda b: b["tick"])
    # Some demos (e.g. MatchZy 2024) have no bomb_planted events: the bomb was
    # planted where the last plant started (the planter can't move meanwhile).
    for n in sorted({b["round"] for b in bomb if b["type"] in ("exploded", "defused", "defuse_start")}):
        if any(b["type"] == "planted" and b["round"] == n for b in bomb):
            continue
        starts = [b for b in bomb if b["type"] == "plant_start" and b["round"] == n]
        if starts:
            bomb.append({**starts[-1], "type": "planted", "synthetic": True})
    bomb.sort(key=lambda b: b["tick"])
    # plant position = planter's position; exploded/defused happen at the plant spot
    for b in bomb:
        if b["pos"] is None and b["type"] in ("exploded", "defused"):
            pl = [x for x in bomb if x["type"] == "planted" and x["round"] == b["round"] and x["pos"]]
            if pl:
                b["pos"] = pl[-1]["pos"]
    ev["bomb"] = bomb

    # ---- kill positions (attacker + victim) from the tick arrays
    kpos = []
    x, y, z = td.a["x"], td.a["y"], td.a["z"]
    for k in data["kills"]:
        i = td.idx(k["tick"] - 1)
        row = {"tick": k["tick"], "round": k["round"], "attacker": k.get("attacker_steamid"), "victim": k["victim_steamid"]}
        for who, key in (("a", "attacker_steamid"), ("v", "victim_steamid")):
            j = pmap.get(k.get(key))
            if j is not None and not np.isnan(x[i, j]):
                row[who] = [round(float(x[i, j]), 1), round(float(y[i, j]), 1), round(float(z[i, j]), 1)]
            else:
                row[who] = None
        kpos.append(row)
    ev["kill_positions"] = kpos

    # ---- victim inventory just before death (for "unused utility on death")
    death_ticks = sorted({int(k["tick"]) - 1 for k in data["kills"]})
    inv: dict[tuple[int, str], list[str]] = {}
    if death_ticks:
        try:
            idf = p.parse_ticks(["inventory"], ticks=death_ticks)
            for t, st, nm, items in zip(idf["tick"], idf["steamid"], idf["name"], idf["inventory"], strict=True):
                inv[(int(t), _sid(st, nm))] = [str(i) for i in (items if items is not None else [])]
        except Exception:  # noqa: BLE001
            log.warning("inventory at death could not be parsed", exc_info=True)
    ev["death_inventory"] = [
        {"tick": k["tick"], "victim": k["victim_steamid"], "items": inv.get((int(k["tick"]) - 1, k["victim_steamid"]), [])}
        for k in data["kills"]
    ]
    return ev


def _extract_grenades(p, _event, rounds: list[dict]) -> list[dict]:
    try:
        g = p.parse_grenades()
    except Exception:  # noqa: BLE001
        g = None
    segments: list[dict] = []
    if g is not None and len(g):
        g = g[g["grenade_type"].isin(list(GRENADE_TYPES))]
        g = g[g["x"].notna()]
        g = g.sort_values(["grenade_entity_id", "tick"])
        for (eid, gtype), grp in g.groupby(["grenade_entity_id", "grenade_type"], sort=False):
            t = grp["tick"].to_numpy()
            cut = np.flatnonzero(np.diff(t) > GRENADE_GAP_TICKS) + 1
            for part in np.split(np.arange(len(t)), cut):
                sub = grp.iloc[part]
                st = sub["steamid"].iloc[0]
                nm = sub["name"].iloc[0]
                segments.append(
                    {
                        "entityid": int(eid),
                        "type": GRENADE_TYPES[gtype],
                        "steamid": _sid(st, nm),
                        "t": sub["tick"].to_numpy().astype(int),
                        "xyz": sub[["x", "y", "z"]].to_numpy(dtype=float),
                    }
                )

    def find_seg(eid, tick, gtype, thrower):
        best, best_d = None, None
        for s in segments:
            if s["type"] != gtype or s.get("used"):
                continue
            if eid is not None and gtype != "molotov" and s["entityid"] != eid:
                continue
            if gtype == "molotov" and thrower and s["steamid"] != thrower:
                continue
            if not (s["t"][0] - 2 <= tick <= s["t"][-1] + 64):
                continue
            d = abs(int(s["t"][-1]) - tick)
            if best is None or d < best_d:
                best, best_d = s, d
        return best

    out: list[dict] = []
    det_events = [
        ("smoke", "smokegrenade_detonate", "smokegrenade_expired"),
        ("flash", "flashbang_detonate", None),
        ("he", "hegrenade_detonate", None),
        ("molotov", "inferno_startburn", "inferno_expire"),
        ("decoy", "decoy_started", "decoy_detonate"),
    ]
    for gtype, start_ev, end_ev in det_events:
        ends = _event(end_ev)
        for r in _event(start_ev):
            tick = int(r["tick"])
            n = _round_of(tick, rounds)
            if n is None:
                continue
            thrower = _sid(r.get("user_steamid"), r.get("user_name"))
            eid = r.get("entityid")
            seg = find_seg(eid, tick, gtype, thrower)
            end_tick = None
            limit = tick + MAX_EFFECT_TICKS.get(gtype, 0)
            for e in ends:
                # entity ids are reused: only an end event within the effect's max lifetime counts
                if e.get("entityid") == eid and tick <= int(e["tick"]) <= limit:
                    end_tick = int(e["tick"]) if end_tick is None else min(end_tick, int(e["tick"]))
            path = []
            throw_tick = tick
            if seg is not None:
                seg["used"] = True
                throw_tick = int(seg["t"][0])
                m = seg["t"] <= tick
                ts, xyz = seg["t"][m], seg["xyz"][m]
                # 16 Hz is plenty for a projectile arc
                keep = np.flatnonzero((ts - ts[0]) % 4 == 0) if len(ts) else []
                path = [[int(ts[i]), *(round(float(v), 1) for v in xyz[i])] for i in keep]
                if len(ts) and (not path or path[-1][0] != int(ts[-1])):
                    path.append([int(ts[-1]), *(round(float(v), 1) for v in xyz[-1])])
                if thrower is None:
                    thrower = seg["steamid"]
            out.append(
                {
                    "type": gtype,
                    "round": n,
                    "steamid": thrower,
                    "throw_tick": throw_tick,
                    "det_tick": tick,
                    "end_tick": end_tick,
                    "pos": _pos(r),
                    "entityid": eid,
                    "path": path,
                }
            )
    # projectiles that never detonated inside a round (e.g. thrown at round end)
    out.sort(key=lambda g_: g_["det_tick"])
    return out
