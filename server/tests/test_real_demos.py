"""Sanity checks against real CS2 demos.

Runs for every *.dem / *.dem.gz / *.dem.zst / *.dem.bz2 in the directory named by
the env var CSDEMO_TEST_DEMOS; skipped when it is unset.

    CSDEMO_TEST_DEMOS=/home/user/csdemo-testdemos pytest tests/test_real_demos.py
"""

from __future__ import annotations

import tempfile
from functools import lru_cache
from pathlib import Path

import pytest

from csdemo.decompress import decompress_to
from csdemo.highlights import detect_highlights
from csdemo.parser import parse_demo
from csdemo.stats import compute_player_stats, counts_as_death
from tests.conftest import demo_files

DEMOS = demo_files()
pytestmark = pytest.mark.skipif(not DEMOS, reason="set CSDEMO_TEST_DEMOS to a directory with CS2 demos")


@lru_cache(maxsize=None)
def parsed(path: str) -> dict:
    with tempfile.TemporaryDirectory() as td:
        dem = decompress_to(Path(path), Path(td) / "d.dem")
        data = parse_demo(str(dem))
    data["player_stats"] = compute_player_stats(data)
    data["highlights"] = detect_highlights(data)
    return data


@pytest.fixture(params=[str(p) for p in DEMOS] or [None], ids=[p.name for p in DEMOS] or ["none"])
def match(request):
    return parsed(request.param)


def halftime(rounds) -> int | None:
    """Rounds per half: the round after which team1 first changes side."""
    for prev, cur in zip(rounds, rounds[1:]):
        if cur["team1_side"] != prev["team1_side"]:
            return prev["number"]
    return None


def test_rounds_and_scores(match):
    rounds, teams = match["rounds"], match["teams"]
    assert [r["number"] for r in rounds] == list(range(1, len(rounds) + 1))
    s1, s2 = teams[0]["score"], teams[1]["score"]
    assert s1 + s2 == len(rounds)
    assert (rounds[-1]["score_team1"], rounds[-1]["score_team2"]) == (s1, s2)
    for prev, cur in zip(rounds, rounds[1:]):
        assert cur["start_tick"] > prev["end_tick"]
        assert cur["score_team1"] + cur["score_team2"] == prev["score_team1"] + prev["score_team2"] + 1
    players_per_side = max(len(r["participants"]) for r in rounds) // 2
    for r in rounds:
        assert r["winner"] in ("T", "CT") and r["winner_team"] in ("team1", "team2")
        assert r["start_tick"] <= r["freeze_end_tick"] <= r["end_tick"]
        sides = list(r["participants"].values())
        assert sides.count("T") >= 1 and sides.count("CT") >= 1
        assert len(sides) <= 12
    # MR12 (MR8 in 2v2 wingman): sides swap after the first half; a finished
    # match is won with half+1 rounds, or in MR3 overtime (unless someone surrendered).
    h = halftime(rounds) or (8 if players_per_side <= 2 else 12)
    assert h == (8 if players_per_side <= 2 else 12), h
    if not rounds[-1]["reason"].endswith("surrender"):
        hi, lo = max(s1, s2), min(s1, s2)
        assert hi == h + 1 or (hi >= h + 4 and hi - lo >= 2 and lo >= h), (s1, s2)
    first = rounds[0]["team1_side"]
    second = "T" if first == "CT" else "CT"
    for r in rounds:
        n = r["number"]
        if n <= h:
            want = first
        elif n <= 2 * h:
            want = second
        else:  # overtime: MR3 halves; each overtime starts on the sides the previous half ended on
            k = (n - 2 * h - 1) // 3
            want = second if ((k + 1) // 2) % 2 == 0 else first
        assert r["team1_side"] == want, n


def test_scores_match_game_scoreboard(match):
    last = match["rounds"][-1]
    sb = match["meta"]["game_scoreboard"]
    seen = False
    for row in sb.values():
        if row.get("side") and row.get("team_rounds_total") is not None:
            key = "team1" if row["side"] == last["team1_side"] else "team2"
            team = next(t for t in match["teams"] if t["key"] == key)
            assert int(row["team_rounds_total"]) == team["score"]
            seen = True
    assert seen


def test_kills_consistent_with_deaths(match):
    kills, stats = match["kills"], match["player_stats"]
    nrounds = len(match["rounds"])
    assert all(1 <= k["round"] <= nrounds for k in kills)
    total_deaths = len([k for k in kills if k["victim_steamid"] in {p["steamid"] for p in stats} and counts_as_death(k)])
    assert sum(p["deaths"] for p in stats) == total_deaths
    enemy_kills = [k for k in kills if k["attacker_steamid"] and k["attacker_side"] and k["victim_side"]
                   and k["attacker_side"] != k["victim_side"]]  # fmt: skip
    assert sum(p["kills"] for p in stats) <= len(enemy_kills)
    # kills on a bot are kills, but the bot's death is nobody's death
    bot_deaths = len([k for k in kills if k.get("victim_controlling_bot")])
    assert sum(p["kills"] for p in stats) <= sum(p["deaths"] for p in stats) + bot_deaths
    # nobody dies more than once per round (after freeze time; a bot controlled
    # by an already dead player is reported with that player's steamid)
    rmap = {r["number"]: r for r in match["rounds"]}
    per = {}
    for k in kills:
        if k["tick"] < rmap[k["round"]]["freeze_end_tick"] or k.get("victim_controlling_bot"):
            continue
        per[(k["round"], k["victim_steamid"])] = per.get((k["round"], k["victim_steamid"]), 0) + 1
    assert max(per.values()) == 1
    # each round: at most 5 deaths per side (+ substitutes)
    for r in match["rounds"]:
        rk = [k for k in kills if k["round"] == r["number"]]
        assert len(rk) <= len(r["participants"]) + 2 + len([t for t in match["bot_takeovers"] if t["round"] == r["number"]])


def test_stats_match_game_scoreboard(match):
    """Our K/D/A must agree with the game's own counters for players still connected."""
    sb = match["meta"]["game_scoreboard"]
    compared = 0
    for p in match["player_stats"]:
        g = sb.get(p["steamid"])
        if not g or g.get("kills") is None or p["team_kills"]:
            continue
        if p["steamid"] in reconnected(match):
            continue  # some servers reset a player's counters when they reconnect
        compared += 1
        assert p["kills"] == g["kills"], p["name"]
        assert p["deaths"] == g["deaths"], p["name"]
        assert p["assists"] + p["flash_assists"] == g["assists"], p["name"]
        if g.get("damage"):
            assert abs(p["damage_total"] - g["damage"]) <= max(30, 0.03 * g["damage"]), p["name"]
    assert compared >= min(6, len(match["player_stats"]))


def reconnected(match) -> set[str]:
    """Players who missed rounds between their first and last round."""
    seen: dict[str, list[int]] = {}
    for r in match["rounds"]:
        for sid in r["participants"]:
            seen.setdefault(sid, []).append(r["number"])
    return {sid for sid, ns in seen.items() if ns[-1] - ns[0] + 1 != len(ns)}


def test_player_stats_plausible(match):
    stats = match["player_stats"]
    assert 2 <= len(stats) <= 14
    assert {p["team"] for p in stats} == {"team1", "team2"}
    for p in stats:
        assert 0 <= p["adr"] <= 250, p
        assert 0 <= p["hs_pct"] <= 100 and 0 <= p["kast_pct"] <= 100
        assert -1.0 <= p["rating"] <= 3.5
        assert p["clutches_won"] <= p["clutches_attempted"]
        assert p["clutches_attempted"] == sum(p[f"clutches_1v{x}_attempted"] for x in range(1, 6))
        assert p["clutches_won"] == sum(p[f"clutches_1v{x}_won"] for x in range(1, 6))
        assert 0 <= p["rating_v1"] <= 3.5
        assert p["mk_2k"] + p["mk_3k"] + p["mk_4k"] + p["mk_5k"] <= p["rounds_played"]
        assert 2 * p["mk_2k"] + 3 * p["mk_3k"] + 4 * p["mk_4k"] + 5 * p["mk_5k"] <= p["kills"]
        assert p["utility_damage"] <= p["damage_total"]
        assert p["first_kills"] <= p["kills"]
    regulars = [p for p in stats if p["rounds_played"] >= len(match["rounds"]) // 2]
    avg_adr = sum(p["adr"] for p in regulars) / len(regulars)
    assert 40 <= avg_adr <= 130
    assert sum(p["first_kills"] for p in stats) <= len(match["rounds"])
    # total damage can't exceed 100 HP per death plus 100 per survivor
    assert sum(p["damage_total"] for p in stats) <= 100 * sum(len(r["participants"]) for r in match["rounds"])


def test_highlights_reference_valid_rounds(match):
    rounds = {r["number"]: r for r in match["rounds"]}
    players = {p["steamid"] for p in match["players"]}
    for h in match["highlights"]:
        assert h["round"] in rounds
        r = rounds[h["round"]]
        assert h["kind"] in ("ace", "4k", "3k", "clutch", "ninja_defuse")
        assert h["steamid"] in players
        assert r["freeze_end_tick"] <= h["start_tick"] < h["end_tick"]
        assert h["end_tick"] <= r["window_end_tick"] + 5 * 64
        if h["kind"] in ("ace", "4k", "3k"):
            assert h["kills"] == {"3k": 3, "4k": 4, "ace": 5}[h["kind"]]
        if h["kind"] == "clutch":
            assert h["detail"].startswith("1v")
            assert r["winner"] == r["participants"].get(h["steamid"], r["winner"])


def test_disconnects_and_bot_takeovers_reference_valid_rounds(match):
    nrounds = len(match["rounds"])
    for e in match["disconnects"] + match["bot_takeovers"]:
        assert 1 <= e["round"] <= nrounds and e["steamid"]
    # a player controlling a bot is never also credited with that bot's kills
    stats = {p["steamid"]: p for p in match["player_stats"]}
    for k in match["kills"]:
        if k.get("attacker_controlling_bot"):
            assert k["attacker_steamid"] in {t["steamid"] for t in match["bot_takeovers"] if t["round"] == k["round"]}
    assert all(p["kills"] >= 0 for p in stats.values())


# Known real demos (gitlab.com/akiver/cs-demos) with facts checked by hand.
KNOWN = {
    # MR3 overtime once: 12-12 after regulation, 16-12 in OT.
    "renown_1363_2025_ancient_ot.dem": {"map": "de_ancient", "rounds": 28, "scores": (12, 16)},
    # two overtimes: 15-15 after the first one, 19-17.
    "esplay_2025_mirage_2ot.dem": {"map": "de_mirage", "rounds": 36, "scores": (19, 17)},
    # knife round + several restarts before the live match.
    "matchzy_2024_nuke.dem": {"map": "de_nuke", "rounds": 17, "scores": (13, 4)},
    # a player leaves and comes back; teammates take over his bot in 14 rounds.
    "5eplay_2023_nuke_bots.dem": {"map": "de_nuke", "rounds": 22, "scores": (9, 13), "takeovers": 14},
    # 2v2 wingman, MR8.
    "esplay_2025_vertigo_wingman.dem": {"map": "de_vertigo", "rounds": 14, "scores": (5, 9)},
}


@pytest.mark.parametrize("name", sorted(KNOWN))
def test_known_demo_facts(name):
    path = next((p for p in DEMOS if p.name == name), None)
    if path is None:
        pytest.skip(f"{name} not in CSDEMO_TEST_DEMOS")
    m, want = parsed(str(path)), KNOWN[name]
    assert m["meta"]["map"] == want["map"]
    assert len(m["rounds"]) == want["rounds"]
    assert (m["teams"][0]["score"], m["teams"][1]["score"]) == want["scores"]
    if "takeovers" in want:
        assert len(m["bot_takeovers"]) == want["takeovers"]
    # identities survive halftime and every overtime side switch
    for p in m["players"]:
        sides = {r["participants"].get(p["steamid"]) == r["team1_side"] for r in m["rounds"] if p["steamid"] in r["participants"]}
        assert len(sides) == 1, p["name"]
