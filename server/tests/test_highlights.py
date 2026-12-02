from csdemo.highlights import detect_highlights
from csdemo.highlights.core import POST_ROLL_S, PRE_ROLL_S
from tests.synthetic import kill, make_match, make_round

TICK = 64


def test_multikill_kinds_and_windows():
    rounds = [make_round(i, "CT") for i in range(1, 5)]
    kills = []
    for n, r in zip([2, 3, 4, 5], rounds):
        kills += [kill(r, 1000 + 200 * i, "a1", f"b{i + 1}") for i in range(n)]
    hs = detect_highlights(make_match(rounds, kills))
    assert [(h["round"], h["kind"], h["kills"]) for h in hs] == [(2, "3k", 3), (3, "4k", 4), (4, "ace", 5)]
    ace = hs[-1]
    r4 = rounds[3]
    assert ace["start_tick"] == r4["freeze_end_tick"] + 1000 - int(PRE_ROLL_S * TICK)
    assert ace["end_tick"] == r4["freeze_end_tick"] + 1000 + 4 * 200 + int(POST_ROLL_S * TICK)
    assert ace["steamid"] == "a1" and ace["player_name"] == "a1"


def test_highlight_start_is_clamped_to_freeze_end():
    r = make_round(1, "CT")
    kills = [kill(r, 10 + i, "a1", f"b{i + 1}") for i in range(3)]
    (h,) = detect_highlights(make_match([r], kills))
    assert h["start_tick"] == r["freeze_end_tick"]


def test_team_kills_do_not_count_for_multikills():
    r = make_round(1, "CT")
    kills = [kill(r, 100, "a1", "b1"), kill(r, 200, "a1", "b2"), kill(r, 300, "a1", "a2")]
    assert detect_highlights(make_match([r], kills)) == []


def test_clutch_won_highlight_only_when_won():
    r = make_round(1, "CT")
    kills = [kill(r, 100 + i, "b1", f"a{i + 1}") for i in range(4)]
    kills += [kill(r, 500, "a5", "b1"), kill(r, 600, "a5", "b2")]
    data = make_match([r], kills)
    data["rounds"][0]["participants"] = {**{f"a{i}": "CT" for i in range(1, 6)}, "b1": "T", "b2": "T"}
    hs = [h for h in detect_highlights(data) if h["kind"] == "clutch"]
    assert len(hs) == 1
    assert hs[0]["detail"] == "1v2" and hs[0]["steamid"] == "a5" and hs[0]["kills"] == 2
    assert hs[0]["start_tick"] < r["freeze_end_tick"] + 103 < hs[0]["end_tick"]

    r2 = make_round(1, "T")
    data2 = make_match([r2], [kill(r2, 100 + i, "b1", f"a{i + 1}") for i in range(4)])
    assert [h for h in detect_highlights(data2) if h["kind"] == "clutch"] == []


def test_ninja_defuse():
    r = make_round(1, "CT", reason="bomb_defused")
    kills = [kill(r, 100 + i, "a1", f"b{i + 1}") for i in range(4)]  # b5 still alive
    bomb = [
        {"round": 1, "tick": r["freeze_end_tick"] + 3000, "type": "planted", "steamid": "b5", "name": "b5", "site": 1},
        {"round": 1, "tick": r["freeze_end_tick"] + 4000, "type": "begindefuse", "steamid": "a2", "name": "a2", "site": 1},
        {"round": 1, "tick": r["freeze_end_tick"] + 4640, "type": "defused", "steamid": "a2", "name": "a2", "site": 1},
    ]
    hs = [h for h in detect_highlights(make_match([r], kills, bomb=bomb)) if h["kind"] == "ninja_defuse"]
    assert len(hs) == 1 and hs[0]["steamid"] == "a2"
    assert hs[0]["start_tick"] == r["freeze_end_tick"] + 4000 - int(PRE_ROLL_S * TICK)
    assert hs[0]["end_tick"] == r["freeze_end_tick"] + 4640 + int(POST_ROLL_S * TICK)

    # all terrorists dead before the defuse -> not a ninja defuse
    kills.append(kill(r, 3500, "a1", "b5"))
    assert not [h for h in detect_highlights(make_match([r], kills, bomb=bomb)) if h["kind"] == "ninja_defuse"]
