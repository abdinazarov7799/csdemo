"""Unit tests for the demo-independent parts of the parser (round selection, teams)."""

from csdemo.parser.core import _assign_round, _reason, _resolve_teams, _select_rounds, _side, _sid


def re_(tick, winner, reason, warmup=False):
    return {"tick": tick, "winner": winner, "reason": reason, "is_warmup_period": warmup}


def test_side_and_reason_normalisation():
    assert _side(2) == _side("T") == _side("TERRORIST") == _side(2.0) == "T"
    assert _side(3) == _side("CT") == "CT"
    assert _side(None) is None and _side(float("nan")) is None and _side(1) is None
    assert _reason(9) == "ct_killed" and _reason(8) == "t_killed" and _reason(1) == "bomb_exploded"
    assert _reason(7) == "bomb_defused" and _reason(12) == "time_ran_out" and _reason("T_Killed") == "t_killed"
    assert _sid(76561198000000000) == "76561198000000000"
    assert _sid(0, "Bot Ivan") == "BOT-Bot Ivan" and _sid(None) is None


def test_select_rounds_drops_warmup_knife_restart_and_game_start():
    ends = [
        re_(100, None, None, warmup=True),  # warmup
        re_(1000, 3, 8),  # knife round before the restart
        re_(2000, 2, 9),  # round 1 before an mp_restartgame
        re_(3500, 2, 16),  # "game commencing"
        re_(5000, 3, 8),  # live round 1
        re_(9000, "T", "bomb_exploded"),  # live round 2 (string format)
    ]
    starts = [0, 500, 1500, 2500, 4000, 6000]
    freeze = [600, 1600, 2600, 4200, 6200]
    match_starts = [50, 3000]  # restart at 3000
    rounds = _select_rounds(ends, starts, freeze, match_starts)
    assert [(r["end_tick"], r["winner"], r["reason"]) for r in rounds] == [
        (5000, "CT", "t_killed"),
        (9000, "T", "bomb_exploded"),
    ]
    assert rounds[0]["start_tick"] == 4000 and rounds[0]["freeze_end_tick"] == 4200
    assert rounds[0]["window_end_tick"] == 5000 + 7 * 64  # post-round cap before next start (6000)
    assert rounds[1]["window_end_tick"] == 9000 + 7 * 64  # last round: post-round cap


def test_assign_round_windows():
    rounds = [
        {"number": 1, "start_tick": 100, "window_end_tick": 500},
        {"number": 2, "start_tick": 600, "window_end_tick": 900},
    ]
    assert _assign_round(50, rounds) is None
    assert _assign_round(100, rounds) == 1
    assert _assign_round(499, rounds) == 1
    assert _assign_round(550, rounds) is None  # gap between windows
    assert _assign_round(600, rounds) == 2
    assert _assign_round(900, rounds) is None


def test_resolve_teams_across_halftime_and_overtime():
    A = ["a1", "a2", "a3", "a4", "a5"]
    B = ["b1", "b2", "b3", "b4", "b5"]
    # MR12: sides swap after round 12; overtime (MR3) keeps the second-half sides
    # for rounds 25-27 and swaps again for 28-30.
    team1_ct = {n for n in range(1, 31) if n <= 12 or 28 <= n <= 30}
    rounds, parts = [], {}
    for n in range(1, 31):
        s1 = "CT" if n in team1_ct else "T"
        s2 = "T" if s1 == "CT" else "CT"
        parts[n] = {**{p: s1 for p in A}, **{p: s2 for p in B}}
        rounds.append({"number": n})
    # a substitute replaces a5 in the second half
    for n in range(13, 31):
        del parts[n]["a5"]
        parts[n]["sub"] = "CT" if n in team1_ct else "T"
    team1_side, player_team = _resolve_teams(rounds, parts)
    for n in range(1, 31):
        assert team1_side[n] == ("CT" if n in team1_ct else "T"), n
    assert {p for p, t in player_team.items() if t == "team1"} == set(A) | {"sub"}
    assert {p for p, t in player_team.items() if t == "team2"} == set(B)
