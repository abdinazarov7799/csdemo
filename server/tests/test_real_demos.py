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
from csdemo.stats import compute_player_stats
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


def test_rounds_and_scores(match):
    rounds, teams = match["rounds"], match["teams"]
    assert [r["number"] for r in rounds] == list(range(1, len(rounds) + 1))
    s1, s2 = teams[0]["score"], teams[1]["score"]
    assert s1 + s2 == len(rounds)
    assert (rounds[-1]["score_team1"], rounds[-1]["score_team2"]) == (s1, s2)
    for prev, cur in zip(rounds, rounds[1:]):
        assert cur["start_tick"] > prev["end_tick"]
        assert cur["score_team1"] + cur["score_team2"] == prev["score_team1"] + prev["score_team2"] + 1
    for r in rounds:
        assert r["winner"] in ("T", "CT") and r["winner_team"] in ("team1", "team2")
        assert r["start_tick"] <= r["freeze_end_tick"] <= r["end_tick"]
        sides = list(r["participants"].values())
        assert sides.count("T") >= 1 and sides.count("CT") >= 1
        assert len(sides) <= 12
    # MR12: a finished match is won with 13 (or ≥16 in overtime) unless someone surrendered.
    if not rounds[-1]["reason"].endswith("surrender"):
        hi, lo = max(s1, s2), min(s1, s2)
        assert hi == 13 or (hi >= 16 and hi - lo >= 2 and lo >= 12), (s1, s2)
    # halftime: sides swap after round 12 when the match went that far
    if len(rounds) > 12:
        assert rounds[11]["team1_side"] != rounds[12]["team1_side"]
        assert all(r["team1_side"] == rounds[0]["team1_side"] for r in rounds[:12])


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
    total_deaths = len([k for k in kills if k["victim_steamid"] in {p["steamid"] for p in stats}])
    assert sum(p["deaths"] for p in stats) == total_deaths
    enemy_kills = [k for k in kills if k["attacker_steamid"] and k["attacker_side"] and k["victim_side"]
                   and k["attacker_side"] != k["victim_side"]]  # fmt: skip
    assert sum(p["kills"] for p in stats) <= len(enemy_kills)
    assert sum(p["kills"] for p in stats) <= sum(p["deaths"] for p in stats)
    # nobody dies more than once per round
    per = {}
    for k in kills:
        per[(k["round"], k["victim_steamid"])] = per.get((k["round"], k["victim_steamid"]), 0) + 1
    assert max(per.values()) == 1
    # each round: at most 5 deaths per side (+ substitutes)
    for r in match["rounds"]:
        rk = [k for k in kills if k["round"] == r["number"]]
        assert len(rk) <= len(r["participants"]) + 2


def test_stats_match_game_scoreboard(match):
    """Our K/D/A must agree with the game's own counters for players still connected."""
    sb = match["meta"]["game_scoreboard"]
    compared = 0
    for p in match["player_stats"]:
        g = sb.get(p["steamid"])
        if not g or g.get("kills") is None or p["team_kills"]:
            continue
        compared += 1
        assert p["kills"] == g["kills"], p["name"]
        assert p["deaths"] == g["deaths"], p["name"]
        assert p["assists"] + p["flash_assists"] == g["assists"], p["name"]
        if g.get("damage"):
            assert abs(p["damage_total"] - g["damage"]) <= max(30, 0.03 * g["damage"]), p["name"]
    assert compared >= 6


def test_player_stats_plausible(match):
    stats = match["player_stats"]
    assert 2 <= len(stats) <= 14
    assert {p["team"] for p in stats} == {"team1", "team2"}
    for p in stats:
        assert 0 <= p["adr"] <= 250, p
        assert 0 <= p["hs_pct"] <= 100 and 0 <= p["kast_pct"] <= 100
        assert -1.0 <= p["rating"] <= 3.5
        assert p["clutches_won"] <= p["clutches_attempted"]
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
