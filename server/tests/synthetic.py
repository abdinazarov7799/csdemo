"""Builders for tiny synthetic matches (parser-dict shaped) used by unit tests."""

from __future__ import annotations

T1 = ["a1", "a2", "a3", "a4", "a5"]  # team1, CT in round 1
T2 = ["b1", "b2", "b3", "b4", "b5"]  # team2, T in round 1

ROUND_TICKS = 10_000


def side_of(sid: str, rnd: dict) -> str:
    team1 = sid in T1
    return rnd["team1_side"] if team1 else ("T" if rnd["team1_side"] == "CT" else "CT")


def make_round(number: int, winner: str, team1_side: str = "CT", reason: str | None = None) -> dict:
    start = number * ROUND_TICKS
    participants = {}
    for sid in T1:
        participants[sid] = team1_side
    for sid in T2:
        participants[sid] = "T" if team1_side == "CT" else "CT"
    return {
        "number": number,
        "start_tick": start,
        "freeze_end_tick": start + 1000,
        "end_tick": start + 8000,
        "window_end_tick": start + 8448,
        "winner": winner,
        "winner_team": "team1" if winner == team1_side else "team2",
        "reason": reason or ("t_killed" if winner == "CT" else "ct_killed"),
        "team1_side": team1_side,
        "participants": participants,
    }


def kill(rnd: dict, offset: int, attacker: str | None, victim: str, *, headshot=False, weapon="ak47",
         assister: str | None = None, flash=False) -> dict:  # fmt: skip
    return {
        "round": rnd["number"],
        "tick": rnd["freeze_end_tick"] + offset,
        "attacker_steamid": attacker,
        "attacker_name": attacker,
        "attacker_side": side_of(attacker, rnd) if attacker else None,
        "victim_steamid": victim,
        "victim_name": victim,
        "victim_side": side_of(victim, rnd),
        "assister_steamid": assister,
        "assister_name": assister,
        "assister_side": side_of(assister, rnd) if assister else None,
        "assisted_flash": flash,
        "weapon": weapon,
        "headshot": headshot,
        "penetrated": 0,
        "through_smoke": False,
        "noscope": False,
        "attacker_blind": False,
        "distance": 10.0,
    }


def hurt(rnd: dict, offset: int, attacker: str | None, victim: str, dmg: int, health_after: int,
         weapon="ak47") -> dict:  # fmt: skip
    return {
        "round": rnd["number"],
        "tick": rnd["freeze_end_tick"] + offset,
        "attacker_steamid": attacker,
        "attacker_side": side_of(attacker, rnd) if attacker else None,
        "victim_steamid": victim,
        "victim_side": side_of(victim, rnd),
        "dmg_health": dmg,
        "dmg_armor": 0,
        "health": health_after,
        "weapon": weapon,
        "hitgroup": "chest",
    }


def make_match(rounds: list[dict], kills: list[dict], damages=(), bomb=(), mvps=()) -> dict:
    s1 = s2 = 0
    for r in rounds:
        if r["winner_team"] == "team1":
            s1 += 1
        else:
            s2 += 1
        r["score_team1"], r["score_team2"] = s1, s2
    players = [{"steamid": s, "name": s, "team": "team1"} for s in T1]
    players += [{"steamid": s, "name": s, "team": "team2"} for s in T2]
    return {
        "parser_version": 1,
        "meta": {"map": "de_test", "tickrate": 64, "duration_s": 0, "game_scoreboard": {}},
        "teams": [
            {"key": "team1", "name": "Team 1", "score": s1, "start_side": rounds[0]["team1_side"]},
            {"key": "team2", "name": "Team 2", "score": s2, "start_side": "T" if rounds[0]["team1_side"] == "CT" else "CT"},
        ],
        "players": players,
        "rounds": rounds,
        "kills": kills,
        "damages": list(damages),
        "bomb": list(bomb),
        "mvps": list(mvps),
    }
