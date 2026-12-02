"""Per-player match statistics computed from the parser's dict.

Pure functions over plain lists/dicts so they can be unit-tested with tiny
synthetic event tables.

Definitions
-----------
* kill            – a death whose attacker is on the *other* side.  Team kills,
                    suicides and world damage (fall, bomb) are not kills.  Every
                    death (including suicides / team kills) counts as a death.
* assist          – game assist (assister on the other side than the victim),
                    excluding flash assists, which are counted in
                    ``flash_assists``.
* ADR             – sum over rounds of health damage to enemies, each hit capped
                    at the victim's remaining health, divided by rounds played.
* HS%             – headshot kills / kills.
* KAST            – % of rounds with a Kill, Assist (incl. flash assist),
                    Survived, or Traded (a teammate killed the player's killer
                    within ``TRADE_WINDOW_S`` seconds after the player's death).
* first kill/death – the first enemy-vs-enemy kill of the round.
* multi-kills     – rounds with exactly 2/3/4/5 kills.
* clutch          – the moment a player becomes the last one alive on their
                    side while ≥1 enemy is alive, that is a 1vX attempt (X =
                    enemies alive at that moment).  Won if their team wins the
                    round.
* utility damage  – capped health damage to enemies from HE / molotov /
                    incendiary (plus any other grenade damage).
* rating          – see ``hltv2_rating``.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from csdemo.parser.core import SIDE_CT, SIDE_T, TICKRATE, other_side

TRADE_WINDOW_S = 5.0
UTILITY_DAMAGE_WEAPONS = {"hegrenade", "inferno", "molotov", "incgrenade", "flashbang", "smokegrenade", "decoy"}


def is_enemy_kill(k: dict) -> bool:
    a, v = k.get("attacker_steamid"), k.get("victim_steamid")
    if not a or a == v:
        return False
    if k.get("attacker_side") is None or k.get("victim_side") is None:
        return False
    return k["attacker_side"] != k["victim_side"]


def is_enemy_assist(k: dict) -> bool:
    s = k.get("assister_steamid")
    if not s or s == k.get("victim_steamid") or s == k.get("attacker_steamid"):
        return False
    if k.get("assister_side") is None or k.get("victim_side") is None:
        return False
    return k["assister_side"] != k["victim_side"]


# --------------------------------------------------------------------------- rating


def hltv2_rating(kpr: float, dpr: float, kast_pct: float, adr: float, apr: float) -> float:
    """HLTV Rating 2.0 approximation.

    HLTV has never published the Rating 2.0/2.1 formula.  This is the widely
    used community reverse-engineered linear fit (published by "dave" on
    flashed.gg, 2018, and reproduced by many open-source demo tools), fitted
    against HLTV's published per-match ratings:

        Impact  = 2.13*KPR + 0.42*APR - 0.41
        Rating ≈ 0.0073*KAST + 0.3591*KPR - 0.5329*DPR + 0.2372*Impact
                 + 0.0032*ADR + 0.1587

    with KAST in percent (e.g. 72.0), KPR/DPR/APR per round and ADR in HP.
    It typically lands within ~0.05 of HLTV's number for full matches.
    """
    impact = 2.13 * kpr + 0.42 * apr - 0.41
    return 0.0073 * kast_pct + 0.3591 * kpr - 0.5329 * dpr + 0.2372 * impact + 0.0032 * adr + 0.1587


# --------------------------------------------------------------------------- damage


def capped_damages(damages: list[dict]) -> list[dict]:
    """Return damage rows with ``dmg_capped`` = damage limited to remaining HP.

    Health is tracked per (round, victim) starting at 100.  CS2's
    ``player_hurt.dmg_health`` is *not* capped (an AWP body shot reports 112+ on
    a 100 HP player), so ``min(dmg_health, hp_before)`` is used where
    ``hp_before`` is the tracked health (or ``health_after + dmg`` if that is
    smaller, to recover from missed events).
    """
    hp: dict[tuple[int, str], int] = {}
    out = []
    for d in sorted(damages, key=lambda x: (x["round"], x["tick"])):
        key = (d["round"], d["victim_steamid"])
        before = hp.get(key, 100)
        after = max(int(d.get("health") or 0), 0)
        dmg = max(int(d.get("dmg_health") or 0), 0)
        if after > 0:
            before = min(before, after + dmg)
        capped = max(min(dmg, before), 0)
        hp[key] = after if after > 0 else 0
        out.append({**d, "dmg_capped": capped})
    return out


# --------------------------------------------------------------------------- clutches


def find_clutches(rounds: list[dict], kills: list[dict]) -> list[dict]:
    """Detect 1vX situations.

    Alive sets start from ``round['participants']`` (steamid -> side at freeze
    end).  Every death (any cause) removes the victim.  The first time a side is
    reduced to exactly one living player while the other side has ≥1 alive, that
    player starts a clutch.
    """
    by_round: dict[int, list[dict]] = defaultdict(list)
    for k in kills:
        by_round[k["round"]].append(k)
    out = []
    for r in rounds:
        alive = {SIDE_T: set(), SIDE_CT: set()}
        for sid, side in (r.get("participants") or {}).items():
            alive[side].add(sid)
        started: dict[str, dict] = {}
        for k in sorted(by_round.get(r["number"], []), key=lambda x: x["tick"]):
            if k["tick"] > r["end_tick"]:
                break  # post-round kills don't create clutches
            vic = k["victim_steamid"]
            for side in (SIDE_T, SIDE_CT):
                alive[side].discard(vic)
            for side in (SIDE_T, SIDE_CT):
                if side in started:
                    continue
                enemies = alive[other_side(side)]
                if len(alive[side]) == 1 and enemies:
                    (sid,) = tuple(alive[side])
                    started[side] = {
                        "round": r["number"],
                        "steamid": sid,
                        "side": side,
                        "vs": len(enemies),
                        "start_tick": k["tick"],
                    }
        for side, c in started.items():
            c["won"] = r["winner"] == side
            c["kills"] = sum(
                1
                for k in by_round.get(r["number"], [])
                if k["attacker_steamid"] == c["steamid"] and k["tick"] >= c["start_tick"] and is_enemy_kill(k)
            )
            out.append(c)
    # both sides can be "1" at the same moment (1v1): both get an attempt.
    return sorted(out, key=lambda c: (c["round"], c["start_tick"]))


# --------------------------------------------------------------------------- main


def compute_player_stats(data: dict) -> list[dict]:
    rounds = data["rounds"]
    kills = data["kills"]
    damages = capped_damages(data.get("damages", []))
    players = {p["steamid"]: p for p in data["players"]}
    trade_ticks = int(TRADE_WINDOW_S * TICKRATE)

    def blank() -> dict[str, Any]:
        return defaultdict(int)

    acc: dict[str, dict] = defaultdict(blank)
    rounds_played: dict[str, set] = defaultdict(set)
    for r in rounds:
        for sid in (r.get("participants") or {}):
            rounds_played[sid].add(r["number"])

    # round-level KAST components
    kast: dict[str, set] = defaultdict(set)
    died_in: dict[str, set] = defaultdict(set)
    round_kills: dict[tuple[int, str], int] = defaultdict(int)

    kills_by_round: dict[int, list[dict]] = defaultdict(list)
    for k in sorted(kills, key=lambda x: x["tick"]):
        kills_by_round[k["round"]].append(k)

    for rn, ks in kills_by_round.items():
        first_done = False
        for i, k in enumerate(ks):
            vic, att = k["victim_steamid"], k.get("attacker_steamid")
            acc[vic]["deaths"] += 1
            died_in[vic].add(rn)
            # player appears in kill feed -> counts as having played the round
            rounds_played[vic].add(rn)
            if is_enemy_kill(k):
                a = acc[att]
                a["kills"] += 1
                if k.get("headshot"):
                    a["hs_kills"] += 1
                round_kills[(rn, att)] += 1
                kast[att].add(rn)
                rounds_played[att].add(rn)
                if not first_done:
                    first_done = True
                    a["first_kills"] += 1
                    acc[vic]["first_deaths"] += 1
                # trade: the victim's death is "traded" if a teammate of the victim
                # kills this attacker within the window.
                for later in ks[i + 1 :]:
                    if later["tick"] - k["tick"] > trade_ticks:
                        break
                    if (
                        later["victim_steamid"] == att
                        and is_enemy_kill(later)
                        and later["attacker_side"] == k["victim_side"]
                    ):
                        kast[vic].add(rn)
                        break
            elif att and att != vic and k.get("attacker_side") == k.get("victim_side"):
                acc[att]["team_kills"] += 1
            if is_enemy_assist(k):
                kast[k["assister_steamid"]].add(rn)
                if k.get("assisted_flash"):
                    acc[k["assister_steamid"]]["flash_assists"] += 1
                else:
                    acc[k["assister_steamid"]]["assists"] += 1

    for sid, rns in rounds_played.items():
        for rn in rns:
            if rn not in died_in[sid]:
                kast[sid].add(rn)

    for (rn, sid), n in round_kills.items():
        if n >= 2:
            acc[sid][f"mk_{min(n, 5)}k"] += 1

    for d in damages:
        att, vic = d.get("attacker_steamid"), d["victim_steamid"]
        if not att or att == vic:
            continue
        if d.get("attacker_side") is None or d.get("attacker_side") == d.get("victim_side"):
            continue
        acc[att]["damage"] += d["dmg_capped"]
        if d.get("weapon") in UTILITY_DAMAGE_WEAPONS:
            acc[att]["utility_damage"] += d["dmg_capped"]

    for c in find_clutches(rounds, kills):
        acc[c["steamid"]]["clutches_attempted"] += 1
        if c["won"]:
            acc[c["steamid"]]["clutches_won"] += 1

    if data.get("mvps"):
        for m in data["mvps"]:
            acc[m["steamid"]]["mvps"] += 1
    else:
        # Recent demos may lack round_mvp events: use the game's own counter.
        for sid, row in ((data.get("meta") or {}).get("game_scoreboard") or {}).items():
            if row.get("mvps"):
                acc[sid]["mvps"] = int(row["mvps"])

    out = []
    total_rounds = len(rounds)
    for sid, p in players.items():
        a = acc[sid]
        n = len(rounds_played[sid]) or total_rounds or 1
        k, d = a["kills"], a["deaths"]
        assists = a["assists"]
        kpr, dpr = k / n, d / n
        apr = (assists + a["flash_assists"]) / n
        adr = a["damage"] / n
        kast_pct = 100.0 * len(kast[sid] & set(range(1, total_rounds + 1))) / n
        rating = hltv2_rating(kpr, dpr, kast_pct, adr, apr)
        out.append(
            {
                "steamid": sid,
                "name": p["name"],
                "team": p["team"],
                "rounds_played": n,
                "kills": k,
                "deaths": d,
                "assists": assists,
                "kd": round(k / d, 2) if d else float(k),
                "adr": round(adr, 1),
                "hs_pct": round(100.0 * a["hs_kills"] / k, 1) if k else 0.0,
                "kast_pct": round(kast_pct, 1),
                "rating": round(rating, 2),
                "first_kills": a["first_kills"],
                "first_deaths": a["first_deaths"],
                "mk_2k": a["mk_2k"],
                "mk_3k": a["mk_3k"],
                "mk_4k": a["mk_4k"],
                "mk_5k": a["mk_5k"],
                "clutches_won": a["clutches_won"],
                "clutches_attempted": a["clutches_attempted"],
                "utility_damage": int(a["utility_damage"]),
                "flash_assists": a["flash_assists"],
                "mvps": a["mvps"],
                "team_kills": a["team_kills"],
                "damage_total": int(a["damage"]),
            }
        )
    return out
