"""Deep per-player metrics from tick data.  Definitions: server/docs/metrics.md.

The small helpers at the top are pure functions over numpy arrays / plain
lists, unit-tested on synthetic data in tests/test_metrics.py.  The
``compute_match_metrics`` driver wires them to a :class:`TickData`.
"""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import median
from typing import Any

import numpy as np

from csdemo.parser.core import SIDE_CT, SIDE_T, other_side
from csdemo.stats.core import TRADE_WINDOW_S, capped_damages
from csdemo.stats.core import is_credited_kill as is_enemy_kill  # bot-controlled kills credit nobody

from .extract import TickData

METRICS_VERSION = 1

# --------------------------------------------------------------------------- constants

TTD_MAX_S = 1.0  # Leetify: engagements with time-to-damage >= 1 s are ignored
SIGHT_GAP_TICKS = 8  # spotted flag flicker shorter than this does not end a sighting
SIGHT_LOOKBACK_TICKS = 16  # damage up to 0.25 s after the sighting ended still belongs to it
PREAIM_DEG = 5.0  # own definition: crosshair within 5 deg at first sight = pre-aimed
REACTION_MOVE_DEG = 2.0  # own definition: crosshair moved 2 deg towards the enemy
FIRST_SHOT_GAP_S = 0.4  # own definition: a shot >= 0.4 s after the previous one starts a burst
SPRAY_GAP_TICKS = 10  # consecutive shots: <= 156 ms apart
SPRAY_MIN_SHOTS = 3  # Leetify: a spray is 3+ consecutive shots
COUNTER_STRAFE_RATIO = 0.34  # Leetify: speed < 34 % of the weapon's max speed
DUCK_THRESHOLD = 0.5
FLASH_MIN_BLIND_S = 1.1  # Leetify: blinds shorter than 1.1 s are ignored
TRADE_RANGE_UNITS = 1500.0  # own definition: a teammate this close can trade
SMOKE_PUSH_RANGE = 800.0  # Leetify: enemy within 800 units of a CT smoke
SMOKE_DEFAULT_S = 20.0
EYE_HEIGHT = 64.0  # standing eye height (CS2), crouched ~46
CROUCH_EYE_DROP = 18.0
HIT_MATCH_TICKS = 2  # a player_hurt belongs to a shot fired at most 2 ticks earlier

# CS2 max running speed per weapon (units/s), Valve weapon data.
RIFLE_MAX_SPEED = {
    "ak47": 215.0, "m4a1": 225.0, "m4a1_silencer": 225.0, "m4a4": 225.0, "galilar": 215.0,
    "famas": 220.0, "aug": 220.0, "sg556": 210.0,
}  # fmt: skip
NON_GUN_PREFIX = ("knife", "bayonet")
NON_GUNS = {
    "hegrenade", "flashbang", "smokegrenade", "molotov", "incgrenade", "decoy", "c4", "taser",
    "inferno", "world", "", "planted_c4",
}  # fmt: skip
SHOTGUNS = {"nova", "xm1014", "mag7", "sawedoff"}
UTILITY_PRICE = {
    "flashbang": 200, "smoke grenade": 300, "high explosive grenade": 300, "molotov": 400,
    "incendiary grenade": 500, "decoy grenade": 50,
}  # fmt: skip
MOLOTOV_WEAPONS = {"inferno", "molotov", "incgrenade"}


def is_gun(w: str | None) -> bool:
    w = (w or "").lower()
    return w not in NON_GUNS and not w.startswith(NON_GUN_PREFIX)


# --------------------------------------------------------------------------- geometry


def view_vector(yaw_deg, pitch_deg):
    """Unit view vector(s) from CS yaw/pitch (pitch > 0 looks down)."""
    yaw = np.radians(yaw_deg)
    pitch = np.radians(pitch_deg)
    cp = np.cos(pitch)
    return np.stack([cp * np.cos(yaw), cp * np.sin(yaw), -np.sin(pitch)], axis=-1)


def angle_to_target(yaw_deg, pitch_deg, eye, target) -> np.ndarray:
    """Angle (degrees) between the view direction and the eye->target direction."""
    v = view_vector(np.asarray(yaw_deg, float), np.asarray(pitch_deg, float))
    d = np.asarray(target, float) - np.asarray(eye, float)
    n = np.linalg.norm(d, axis=-1, keepdims=True)
    n = np.where(n == 0, 1, n)
    cos = np.clip(np.sum(v * (d / n), axis=-1), -1.0, 1.0)
    return np.degrees(np.arccos(cos))


# --------------------------------------------------------------------------- sightings


def sight_starts(visible: np.ndarray, gap: int = SIGHT_GAP_TICKS) -> np.ndarray:
    """For a boolean visibility series return, per index, the index where the
    current sighting began (-1 where not visible).  Gaps of < ``gap`` samples
    do not end a sighting."""
    visible = np.asarray(visible, dtype=bool)
    out = np.full(len(visible), -1, dtype=np.int64)
    idx = np.flatnonzero(visible)
    if len(idx) == 0:
        return out
    new = np.ones(len(idx), dtype=bool)
    new[1:] = np.diff(idx) > gap
    run_id = np.cumsum(new) - 1
    out[idx] = idx[new][run_id]
    return out


def sighting_for_damage(starts: np.ndarray, i: int, lookback: int = SIGHT_LOOKBACK_TICKS) -> int:
    """Start index of the sighting active at index ``i`` (or that ended at most
    ``lookback`` samples before ``i``); -1 if none."""
    lo = max(0, i - lookback)
    for k in range(i, lo - 1, -1):
        if starts[k] >= 0:
            return int(starts[k])
    return -1


def spotted_update_interval(spotted: np.ndarray, default: int = 1) -> int:
    """The game refreshes the spotted mask only every N ticks (~32 in the test
    demos).  Estimate N as the most common gap between mask changes."""
    gaps: list[int] = []
    for j in range(spotted.shape[1]):
        ch = np.flatnonzero(np.diff(spotted[:, j].astype(np.int64)) != 0)
        if len(ch) > 1:
            gaps.extend(np.diff(ch).tolist())
    if not gaps:
        return default
    vals, counts = np.unique(np.asarray(gaps), return_counts=True)
    return int(max(1, vals[np.argmax(counts)]))


def estimate_first_sight(starts: np.ndarray, k: int, interval: int, lookback: int = SIGHT_LOOKBACK_TICKS) -> tuple[int, int]:
    """(onset index, estimated first-sight index) for damage at index ``k``.

    ``onset`` is where the spotted flag turned on.  Because the flag is only
    refreshed every ``interval`` ticks, the enemy really became visible
    somewhere in the ``interval`` ticks before it; we take the middle of that
    gap.  If the flag turned on only after the damage (within one refresh), the
    sighting is placed halfway between the previous refresh and the damage.
    Returns (-1, -1) when no sighting is related to the damage.
    """
    onset = sighting_for_damage(starts, k, lookback)
    if onset >= 0:
        return onset, max(0, onset - interval // 2)
    hi = min(len(starts) - 1, k + interval)
    for q in range(k + 1, hi + 1):
        if starts[q] >= 0:
            onset = int(starts[q])
            earliest = max(0, onset - interval)
            return onset, min(k, (earliest + k) // 2)
    return -1, -1


def reaction_index(errors: np.ndarray, shot_mask: np.ndarray, move_deg: float = REACTION_MOVE_DEG) -> int | None:
    """First offset at which the crosshair moved ``move_deg`` towards the target
    (error dropped by that much versus offset 0) or a shot was fired."""
    if len(errors) == 0:
        return None
    e0 = errors[0]
    for k in range(1, len(errors)):
        if shot_mask[k] or (e0 - errors[k]) >= move_deg:
            return k
    return None


# --------------------------------------------------------------------------- shots


def match_hits(shots: list[dict], hurts: list[dict], window: int = HIT_MATCH_TICKS) -> list[dict | None]:
    """Assign each hurt (bullet damage) to the latest unmatched shot of the same
    attacker fired at most ``window`` ticks earlier.  Returns, per shot, the
    first matching hurt or None.  Shotgun pellets of one shot map to that shot."""
    by_player: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(shots):
        by_player[s["steamid"]].append(i)
    result: list[dict | None] = [None] * len(shots)
    for h in sorted(hurts, key=lambda x: x["tick"]):
        idxs = by_player.get(h.get("attacker_steamid"))
        if not idxs:
            continue
        best = None
        for i in reversed(idxs):
            t = shots[i]["tick"]
            if t > h["tick"]:
                continue
            if h["tick"] - t > window:
                break
            best = i
            if result[i] is None:
                break
        if best is not None and result[best] is None:
            result[best] = h
    return result


def burst_positions(ticks: list[int], gap_first: int, gap_spray: int) -> tuple[list[bool], list[int]]:
    """Per shot: is it a first shot (>= gap_first ticks after the previous), and
    its 0-based position within its run of consecutive (<= gap_spray) shots and
    the run length (returned as run lengths per shot)."""
    first, pos, run_len = [], [], []
    run_start = 0
    for i, t in enumerate(ticks):
        prev = ticks[i - 1] if i else None
        first.append(prev is None or t - prev >= gap_first)
        if prev is None or t - prev > gap_spray:
            run_start = i
        pos.append(i - run_start)
    # run lengths
    n = len(ticks)
    lengths = [0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and pos[j + 1] == pos[j] + 1:
            j += 1
        for k in range(i, j + 1):
            lengths[k] = j - i + 1
        i = j + 1
    return first, [p for p in pos], lengths


# --------------------------------------------------------------------------- economy


def buy_type(avg_equip: float, pistol: bool) -> str:
    """Own definition, team average equipment value 5 s after freeze end."""
    if pistol:
        return "pistol"
    if avg_equip < 1500:
        return "eco"
    if avg_equip < 3500:
        return "force"
    return "full"


def pistol_rounds(rounds: list[dict]) -> set[int]:
    """Round 1 and the first round after halftime (first side switch)."""
    out = {rounds[0]["number"]} if rounds else set()
    for prev, cur in zip(rounds, rounds[1:]):
        if cur["team1_side"] != prev["team1_side"]:
            out.add(cur["number"])
            break
    return out


# --------------------------------------------------------------------------- helpers


def _med(xs: list[float]) -> float | None:
    return round(float(median(xs)), 3) if xs else None


def _pct(a: float, b: float) -> float | None:
    return round(100.0 * a / b, 1) if b else None


def _ratio(a: float, b: float, nd: int = 2) -> float | None:
    return round(a / b, nd) if b else None


# --------------------------------------------------------------------------- driver


def assemble_metrics(A: dict, S: dict) -> dict:
    """Final metric values from raw counters ``A`` and samples ``S``.

    Also used to aggregate several matches: sum the counters, concatenate the
    samples, call this again.
    """
    A = defaultdict(float, A)
    S = defaultdict(list, S)
    rounds_n = A["rounds"] or 1
    m = {
        # aim
        "ttd_ms": _med(S["ttd_ms"]),
        "crosshair_placement_deg": _med(S["cp_deg"]),
        "preaim_pct": _pct(sum(1 for x in S["cp_deg"] if x <= PREAIM_DEG), len(S["cp_deg"])),
        "reaction_ms": _med(S["reaction_ms"]),
        "engagements": len(S["ttd_ms"]),
        "counter_strafe_pct": _pct(A["cs_good"], A["cs_shots"]),
        "first_shot_acc_pct": _pct(A["first_shot_hits"], A["first_shots"]),
        "spray_acc_pct": _pct(A["spray_hits"], A["spray_shots"]),
        "accuracy_spotted_pct": _pct(A["hits_spotted"], A["shots_spotted"]),
        "accuracy_pct": _pct(A["hits"], A["shots"]),
        "head_acc_pct": _pct(A["head_hits"], A["hits_nonawp"]),
        "shots": int(A["shots"]),
        # utility
        "flashes_thrown": int(A["flash_thrown"]),
        "enemies_flashed": int(A["enemies_flashed"]),
        "enemies_flashed_per_flash": _ratio(A["enemies_flashed"], A["flash_thrown"]),
        "teammates_flashed_per_flash": _ratio(A["teammates_flashed"], A["flash_thrown"]),
        "avg_blind_time_s": _ratio(A["flash_longest_blind_s"], A["flashes_blinding"]),
        "enemy_blind_time_s": round(A["enemy_blind_s"], 1),
        "flash_kills": int(A["flash_kills"]),
        "flash_kills_per_flash": _ratio(A["flash_kills"], A["flash_thrown"]),
        "he_thrown": int(A["he_thrown"]),
        "he_damage": int(A["he_damage"]),
        "he_damage_per_he": _ratio(A["he_damage"], A["he_thrown"], 1),
        "he_team_damage": int(A["he_team_damage"]),
        "molotovs_thrown": int(A["molotov_thrown"]),
        "molotov_damage": int(A["molotov_damage"]),
        "molotov_damage_per_molotov": _ratio(A["molotov_damage"], A["molotov_thrown"], 1),
        "smokes_thrown": int(A["smoke_thrown"]),
        "decoys_thrown": int(A["decoy_thrown"]),
        "ct_smokes_stopped_push_pct": _pct(A["ct_smokes_stopped_push"], A["ct_smokes"]),
        "unused_util_on_death": _ratio(A["unused_util_value"], A["deaths_tracked"], 0),
        "utility_thrown_per_round": _ratio(
            A["flash_thrown"] + A["he_thrown"] + A["molotov_thrown"] + A["smoke_thrown"] + A["decoy_thrown"], rounds_n
        ),
        # trading / duels
        "trade_kill_opps": int(A["trade_kill_opps"]),
        "trade_kill_attempts_pct": _pct(A["trade_kill_attempts"], A["trade_kill_opps"]),
        "trade_kill_pct": _pct(A["trade_kills"], A["trade_kill_opps"]),
        "trade_kills": int(A["trade_kills"]),
        "traded_death_opps": int(A["traded_death_opps"]),
        "traded_death_pct": _pct(A["traded_deaths"], A["traded_death_opps"]),
        "opening_attempts": int(A["opening_attempts"]),
        "opening_win_pct": _pct(A["opening_wins"], A["opening_attempts"]),
        "opening_win_pct_t": _pct(A[f"opening_wins_{SIDE_T}"], A[f"opening_attempts_{SIDE_T}"]),
        "opening_win_pct_ct": _pct(A[f"opening_wins_{SIDE_CT}"], A[f"opening_attempts_{SIDE_CT}"]),
        "entry_attempts": int(A[f"opening_attempts_{SIDE_T}"]),
        "entry_success_pct": _pct(A[f"opening_wins_{SIDE_T}"], A[f"opening_attempts_{SIDE_T}"]),
        "opening_kill_round_win_pct": _pct(A["opening_kill_round_wins"], A["opening_kill_rounds"]),
        # misc
        "avg_kill_distance_m": _ratio(A["kill_distance_sum"], A["kill_distance_n"], 1),
        "wallbang_kills": int(A["wallbang_kills"]),
        "smoke_kills": int(A["smoke_kills"]),
        "blind_kills": int(A["blind_kills"]),
        "noscope_kills": int(A["noscope_kills"]),
        "damage_taken_per_round": _ratio(A["damage_taken"], rounds_n, 1),
        "time_alive_per_round_s": _ratio(A["time_alive_s"], rounds_n, 1),
        # economy
        "avg_equip_value": _ratio(A["equip_sum"], rounds_n, 0),
        "rounds_pistol": int(A["rounds_pistol"]),
        "rounds_eco": int(A["rounds_eco"]),
        "rounds_force": int(A["rounds_force"]),
        "rounds_full": int(A["rounds_full"]),
        "win_pct_pistol": _pct(A["wins_pistol"], A["rounds_pistol"]),
        "win_pct_eco": _pct(A["wins_eco"], A["rounds_eco"]),
        "win_pct_force": _pct(A["wins_force"], A["rounds_force"]),
        "win_pct_full": _pct(A["wins_full"], A["rounds_full"]),
    }
    return m




def compute_match_metrics(data: dict, td: TickData, events: dict) -> dict[str, Any]:
    """Returns {"players": {steamid: metrics}, "economy": {round: {team: type}}}."""
    tr = td.tickrate
    rounds = data["rounds"]
    rmap = {r["number"]: r for r in rounds}
    pmap = td.pidx
    P = len(td.players)
    a = td.a
    team_of = {p["steamid"]: p["team"] for p in data["players"]}

    def side_of(sid: str | None, rn: int) -> str | None:
        if not sid:
            return None
        s = (rmap[rn].get("participants") or {}).get(sid)
        if s:
            return s
        t = team_of.get(sid)
        if t is None:
            return None
        return rmap[rn]["team1_side"] if t == "team1" else other_side(rmap[rn]["team1_side"])

    acc: dict[str, dict] = {s: defaultdict(float) for s in td.players}
    samples: dict[str, dict[str, list]] = {s: defaultdict(list) for s in td.players}

    # per-tick enemy relation, alive
    alive = a["alive"] & (a["hp"] > 0)
    teamn = a["team"]
    eye_z = a["z"] + EYE_HEIGHT - CROUCH_EYE_DROP * np.clip(a["duck"], 0, 1)
    pos3 = np.stack([a["x"], a["y"], eye_z], axis=-1)  # [T, P, 3]
    spotted = a["spotted_by"]

    # ---------------------------------------------------------------- engagements
    damages = capped_damages(data.get("damages", []))
    bullet_hurts = [
        d
        for d in damages
        if d.get("attacker_steamid") in pmap
        and d["victim_steamid"] in pmap
        and d.get("attacker_side") is not None
        and d.get("attacker_side") != d.get("victim_side")
        and is_gun(d.get("weapon"))
    ]
    shots_all = sorted(events.get("shots", []), key=lambda s: s["tick"])
    shot_ticks_by_player: dict[str, set[int]] = defaultdict(set)
    for s in shots_all:
        shot_ticks_by_player[s["steamid"]].add(td.idx(s["tick"]))

    starts_cache: dict[tuple[int, int], np.ndarray] = {}

    def starts_for(i: int, j: int) -> np.ndarray:
        key = (i, j)
        if key not in starts_cache:
            vis = ((spotted[:, j] >> np.uint64(i)) & np.uint64(1)).astype(bool) & alive[:, i] & alive[:, j]
            starts_cache[key] = sight_starts(vis)
        return starts_cache[key]

    used_sightings: set[tuple[int, int, int]] = set()
    max_k = int(TTD_MAX_S * tr)
    interval = spotted_update_interval(spotted) if len(td.ticks) else 1
    for d in bullet_hurts:
        i, j = pmap[d["attacker_steamid"]], pmap[d["victim_steamid"]]
        if i >= 64:
            continue
        k = td.idx(d["tick"])
        onset, s = estimate_first_sight(starts_for(i, j), k, interval)
        if onset < 0 or (i, j, onset) in used_sightings:
            continue
        used_sightings.add((i, j, onset))
        # never reach back into another round / before freeze end
        rn = d["round"]
        s = max(s, td.idx(rmap[rn]["freeze_end_tick"]))
        ttd_ticks = int(td.ticks[k]) - int(td.ticks[s])
        if ttd_ticks < 0 or ttd_ticks >= max_k:
            continue
        sid = d["attacker_steamid"]
        samples[sid]["ttd_ms"].append(round(1000.0 * ttd_ticks / tr))
        err = angle_to_target(a["yaw"][s, i], a["pitch"][s, i], pos3[s, i], pos3[s, j])
        if np.isfinite(err):
            samples[sid]["cp_deg"].append(round(float(err), 2))
            # reaction time
            seg = slice(s, k + 1)
            errs = angle_to_target(a["yaw"][seg, i], a["pitch"][seg, i], pos3[seg, i], pos3[seg, j])
            sm = np.array([t in shot_ticks_by_player[sid] for t in range(s, k + 1)])
            r = reaction_index(np.nan_to_num(errs, nan=180.0), sm)
            if r is not None:
                samples[sid]["reaction_ms"].append(round(1000.0 * (int(td.ticks[s + r]) - int(td.ticks[s])) / tr))

    # ---------------------------------------------------------------- shots / accuracy
    gun_shots = [s for s in shots_all if is_gun(s["weapon"]) and s["steamid"] in pmap]
    hit_of = match_hits(gun_shots, bullet_hurts)
    by_player_shots: dict[str, list[int]] = defaultdict(list)
    for n_, s in enumerate(gun_shots):
        by_player_shots[s["steamid"]].append(n_)
    for sid, idxs in by_player_shots.items():
        i = pmap[sid]
        ticks = [gun_shots[n_]["tick"] for n_ in idxs]
        first, pos, lengths = burst_positions(ticks, int(FIRST_SHOT_GAP_S * tr), SPRAY_GAP_TICKS)
        A = acc[sid]
        for q, n_ in enumerate(idxs):
            s = gun_shots[n_]
            k = td.idx(s["tick"])
            h = hit_of[n_]
            hit = h is not None
            A["shots"] += 1
            A["hits"] += hit
            # enemy spotted by the shooter at the shot
            sp = False
            if i < 64:
                for j in range(P):
                    if j != i and alive[k, j] and teamn[k, j] not in (0, teamn[k, i]):
                        if (int(spotted[k, j]) >> i) & 1:
                            sp = True
                            break
            w = s["weapon"]
            if hit:
                if w != "awp":
                    A["hits_nonawp"] += 1
                    if str(h.get("hitgroup") or "").lower() in ("head", "1"):
                        A["head_hits"] += 1
            if not sp:
                continue
            A["shots_spotted"] += 1
            A["hits_spotted"] += hit
            if first[q] and w not in SHOTGUNS:
                A["first_shots"] += 1
                A["first_shot_hits"] += hit
            if w in RIFLE_MAX_SPEED:
                if lengths[q] >= SPRAY_MIN_SHOTS and pos[q] >= 1:
                    A["spray_shots"] += 1
                    A["spray_hits"] += hit
                if a["duck"][k, i] < DUCK_THRESHOLD and not a["air"][k, i]:
                    speed = math.hypot(float(a["vx"][k, i]), float(a["vy"][k, i]))
                    A["cs_shots"] += 1
                    A["cs_good"] += speed < COUNTER_STRAFE_RATIO * RIFLE_MAX_SPEED[w]

    # ---------------------------------------------------------------- utility
    grenades = events.get("grenades", [])
    blinds = events.get("blinds", [])
    kills = sorted(data["kills"], key=lambda k: k["tick"])
    enemy_kills = [k for k in kills if is_enemy_kill(k)]
    for g in grenades:
        sid = g.get("steamid")
        if sid not in acc:
            continue
        acc[sid][f"{g['type']}_thrown"] += 1
    for g in grenades:
        sid = g.get("steamid")
        if sid not in acc or g["type"] != "flash":
            continue
        rn = g["round"]
        my_side = side_of(sid, rn)
        fb = [
            b
            for b in blinds
            if b["round"] == rn and abs(b["tick"] - g["det_tick"]) <= 2
            and (b.get("entityid") == g.get("entityid") or b.get("attacker") == sid)
        ]  # fmt: skip
        en = [b for b in fb if side_of(b["victim"], rn) not in (None, my_side) and b["duration"] > FLASH_MIN_BLIND_S]
        tm = [b for b in fb if (side_of(b["victim"], rn) == my_side or b["victim"] == sid) and b["duration"] > FLASH_MIN_BLIND_S]
        A = acc[sid]
        A["enemies_flashed"] += len(en)
        A["teammates_flashed"] += len(tm)
        A["enemy_blind_s"] += sum(b["duration"] for b in en)
        if en:
            A["flashes_blinding"] += 1
            A["flash_longest_blind_s"] += max(b["duration"] for b in en)
        # enemies killed while blinded by this flash
        for b in en:
            end = b["tick"] + b["duration"] * tr
            if any(k["victim_steamid"] == b["victim"] and b["tick"] <= k["tick"] <= end for k in enemy_kills):
                A["flash_kills"] += 1

    for d in damages:
        att = d.get("attacker_steamid")
        if att not in acc or d.get("attacker_side") is None:
            continue
        enemy = d.get("attacker_side") != d.get("victim_side")
        w = d.get("weapon")
        if w == "hegrenade":
            acc[att]["he_damage" if enemy else "he_team_damage"] += d["dmg_capped"] if enemy else d["dmg_health"]
        elif w in MOLOTOV_WEAPONS:
            acc[att]["molotov_damage" if enemy else "molotov_team_damage"] += d["dmg_capped"] if enemy else d["dmg_health"]
        if att != d["victim_steamid"] and enemy:
            acc[att]["damage"] += d["dmg_capped"]
        if d["victim_steamid"] in acc and att != d["victim_steamid"] and enemy:
            acc[d["victim_steamid"]]["damage_taken"] += d["dmg_capped"]

    # CT smokes that stopped a push
    for g in grenades:
        sid = g.get("steamid")
        if g["type"] != "smoke" or sid not in acc or not g.get("pos"):
            continue
        rn = g["round"]
        if side_of(sid, rn) != SIDE_CT:
            continue
        t0 = td.idx(g["det_tick"])
        t1 = td.idx(g.get("end_tick") or g["det_tick"] + int(SMOKE_DEFAULT_S * tr))
        if t1 <= t0:
            continue
        sl = slice(t0, t1 + 1, 8)
        tmask = (teamn[sl] == 2) & alive[sl]
        dx = a["x"][sl] - g["pos"][0]
        dy = a["y"][sl] - g["pos"][1]
        near = np.nan_to_num(np.hypot(dx, dy), nan=1e9) <= SMOKE_PUSH_RANGE
        acc[sid]["ct_smokes"] += 1
        acc[sid]["ct_smokes_stopped_push"] += bool((near & tmask).any())

    # unused utility on death
    for di in events.get("death_inventory", []):
        sid = di["victim"]
        if sid not in acc:
            continue
        val = sum(UTILITY_PRICE.get(str(it).lower(), 0) for it in di.get("items", []))
        acc[sid]["unused_util_value"] += val
        acc[sid]["deaths_tracked"] += 1

    # ---------------------------------------------------------------- trades / openings / survival
    trade_ticks = int(TRADE_WINDOW_S * tr)
    by_round: dict[int, list[dict]] = defaultdict(list)
    for k in kills:
        by_round[k["round"]].append(k)
    for rn, ks in by_round.items():
        r = rmap[rn]
        opening_done = False
        for n_, k in enumerate(ks):
            if not is_enemy_kill(k):
                continue
            att, vic = k["attacker_steamid"], k["victim_steamid"]
            vside = k["victim_side"]
            if not opening_done:
                opening_done = True
                for sid, won in ((att, True), (vic, False)):
                    if sid not in acc:
                        continue
                    sd = side_of(sid, rn)
                    A = acc[sid]
                    A["opening_attempts"] += 1
                    A["opening_wins"] += won
                    A[f"opening_attempts_{sd}"] += 1
                    A[f"opening_wins_{sd}"] += won
                    if won:
                        A["opening_kill_rounds"] += 1
                        A["opening_kill_round_wins"] += r["winner"] == sd
            later = [x for x in ks[n_ + 1 :] if x["tick"] - k["tick"] <= trade_ticks]
            traders = {x["attacker_steamid"] for x in later if x["victim_steamid"] == att and is_enemy_kill(x) and x["attacker_side"] == vside}
            # teammates of the victim that could trade
            ki = td.idx(k["tick"] - 1)
            vj = pmap.get(vic)
            if vj is None:
                continue
            vpos = (a["x"][ki, vj], a["y"][ki, vj])
            mates_near = []
            for sid, j in pmap.items():
                if sid == vic or side_of(sid, rn) != vside or not alive[ki, j]:
                    continue
                dist = math.hypot(float(a["x"][ki, j] - vpos[0]), float(a["y"][ki, j] - vpos[1]))
                if dist <= TRADE_RANGE_UNITS:
                    mates_near.append(sid)
            if vic in acc:
                if mates_near:
                    acc[vic]["traded_death_opps"] += 1
                if traders:
                    acc[vic]["traded_deaths"] += 1
            for sid in mates_near:
                if sid not in acc:
                    continue
                acc[sid]["trade_kill_opps"] += 1
                attempted = sid in traders or any(
                    d["attacker_steamid"] == sid and d["victim_steamid"] == att and k["tick"] <= d["tick"] <= k["tick"] + trade_ticks
                    for d in bullet_hurts
                )
                acc[sid]["trade_kill_attempts"] += attempted
                acc[sid]["trade_kills"] += sid in traders
        # survival time
        for sid in (r.get("participants") or {}):
            if sid not in acc:
                continue
            death = next((k["tick"] for k in ks if k["victim_steamid"] == sid), None)
            end = min(death, r["end_tick"]) if death is not None else r["end_tick"]
            acc[sid]["time_alive_s"] += max(0, end - r["freeze_end_tick"]) / tr
            acc[sid]["rounds"] += 1

    for k in enemy_kills:
        A = acc.get(k["attacker_steamid"])
        if A is None:
            continue
        A["kills"] += 1
        if k.get("distance") is not None:
            A["kill_distance_sum"] += k["distance"]
            A["kill_distance_n"] += 1
        A["wallbang_kills"] += bool(k.get("penetrated"))
        A["smoke_kills"] += bool(k.get("through_smoke"))
        A["blind_kills"] += bool(k.get("attacker_blind"))
        A["noscope_kills"] += bool(k.get("noscope"))

    # ---------------------------------------------------------------- economy
    pistols = pistol_rounds(rounds)
    economy: dict[int, dict] = {}
    for r in rounds:
        k = td.idx(min(r["freeze_end_tick"] + 5 * tr, r["end_tick"]))
        vals: dict[str, list[int]] = {"team1": [], "team2": []}
        for sid, sd in (r.get("participants") or {}).items():
            j = pmap.get(sid)
            if j is None:
                continue
            team = "team1" if sd == r["team1_side"] else "team2"
            vals[team].append(int(a["equip"][k, j]))
            if sid in acc:
                acc[sid]["equip_sum"] += int(a["equip"][k, j])
        economy[r["number"]] = {
            t: buy_type(sum(v) / len(v) if v else 0, r["number"] in pistols) for t, v in vals.items()
        }
        economy[r["number"]]["equip"] = {t: (round(sum(v) / len(v)) if v else 0) for t, v in vals.items()}
        for sid, sd in (r.get("participants") or {}).items():
            if sid not in acc:
                continue
            team = "team1" if sd == r["team1_side"] else "team2"
            bt = economy[r["number"]][team]
            acc[sid][f"rounds_{bt}"] += 1
            acc[sid][f"wins_{bt}"] += r["winner"] == sd

    # ---------------------------------------------------------------- assemble
    out = {}
    for sid in td.players:
        A, S = acc[sid], samples[sid]
        m = assemble_metrics(A, S)
        # raw counters + samples so profiles can aggregate exactly across matches
        m["_counts"] = {k: round(v, 3) for k, v in A.items() if v}
        m["_samples"] = {k: v for k, v in S.items() if v}
        out[sid] = m
    return {"version": METRICS_VERSION, "players": out, "economy": economy, "spotted_interval_ticks": interval}
