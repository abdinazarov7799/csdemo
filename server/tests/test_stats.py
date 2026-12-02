import pytest

from csdemo.stats import capped_damages, compute_player_stats, find_clutches, hltv2_rating
from tests.synthetic import hurt, kill, make_match, make_round

TICK = 64


def stats_by_id(data):
    return {p["steamid"]: p for p in compute_player_stats(data)}


def test_team_kills_and_suicides_are_not_kills_but_are_deaths():
    r = make_round(1, "CT")
    kills = [
        kill(r, 100, "a1", "b1"),  # enemy kill
        kill(r, 200, "a1", "a2"),  # team kill
        kill(r, 300, "b2", "b2", weapon="hegrenade"),  # suicide
        kill(r, 400, None, "b3", weapon="world"),  # fall damage
    ]
    s = stats_by_id(make_match([r], kills))
    assert s["a1"]["kills"] == 1
    assert s["a1"]["team_kills"] == 1
    assert s["a2"]["deaths"] == 1
    assert s["b2"]["kills"] == 0 and s["b2"]["deaths"] == 1
    assert s["b3"]["deaths"] == 1
    assert sum(p["kills"] for p in s.values()) == 1
    assert sum(p["deaths"] for p in s.values()) == 4


def test_damage_is_capped_at_remaining_health():
    r = make_round(1, "CT")
    dmg = [
        hurt(r, 10, "a1", "b1", 112, 0, weapon="awp"),  # AWP body shot on 100 HP -> 100
        hurt(r, 20, "a1", "b2", 50, 50),
        hurt(r, 30, "a2", "b2", 80, 0),  # only 50 HP left -> 50
        hurt(r, 40, "a1", "a3", 30, 70),  # team damage: not counted
    ]
    capped = [d["dmg_capped"] for d in capped_damages(dmg)]
    assert capped == [100, 50, 50, 30]
    s = stats_by_id(make_match([r], [kill(r, 10, "a1", "b1"), kill(r, 30, "a2", "b2")], damages=dmg))
    assert s["a1"]["adr"] == 150.0
    assert s["a2"]["adr"] == 50.0


def test_adr_divides_by_rounds_played():
    r1, r2 = make_round(1, "CT"), make_round(2, "CT")
    dmg = [hurt(r1, 10, "a1", "b1", 100, 0), hurt(r2, 10, "a1", "b1", 60, 40)]
    s = stats_by_id(make_match([r1, r2], [kill(r1, 10, "a1", "b1")], damages=dmg))
    assert s["a1"]["adr"] == 80.0


def test_utility_damage():
    r = make_round(1, "CT")
    dmg = [hurt(r, 10, "a1", "b1", 40, 60, weapon="hegrenade"), hurt(r, 20, "a1", "b1", 30, 30, weapon="inferno"),
           hurt(r, 30, "a1", "b1", 30, 0, weapon="ak47")]  # fmt: skip
    s = stats_by_id(make_match([r], [kill(r, 30, "a1", "b1")], damages=dmg))
    assert s["a1"]["utility_damage"] == 70


def test_kast_trade_within_five_seconds():
    r = make_round(1, "CT")
    kills = [
        kill(r, 100, "b1", "a1"),  # a1 dies...
        kill(r, 100 + 4 * TICK, "a2", "b1"),  # ...traded 4 s later -> KAST for a1
        kill(r, 1000, "b2", "a3"),  # a3 dies...
        kill(r, 1000 + 6 * TICK, "a4", "b2"),  # ...revenge after 6 s -> not a trade
    ]
    s = stats_by_id(make_match([r], kills))
    assert s["a1"]["kast_pct"] == 100.0
    assert s["a3"]["kast_pct"] == 0.0
    assert s["a5"]["kast_pct"] == 100.0  # survived
    assert s["b1"]["kast_pct"] == 100.0  # kill
    assert s["b3"]["kast_pct"] == 100.0  # survived


def test_assists_flash_assists_and_kast():
    r = make_round(1, "CT")
    kills = [
        kill(r, 100, "b1", "a1"),
        kill(r, 200, "a2", "b1", assister="a3"),
        kill(r, 300, "a2", "b2", assister="a4", flash=True),
        kill(r, 400, "b3", "a3"),
        kill(r, 500, "b3", "a4"),
        kill(r, 600, "b3", "a5", assister="b3"),  # self-assist ignored
    ]
    s = stats_by_id(make_match([r], kills))
    assert s["a3"]["assists"] == 1 and s["a3"]["flash_assists"] == 0
    assert s["a4"]["assists"] == 0 and s["a4"]["flash_assists"] == 1
    assert s["a3"]["kast_pct"] == 100.0  # died but assisted
    assert s["a4"]["kast_pct"] == 100.0  # died but flash assisted
    assert s["b3"]["assists"] == 0


def test_first_kill_and_first_death_and_hs():
    r1, r2 = make_round(1, "CT"), make_round(2, "T")
    kills = [
        kill(r1, 50, "a1", "a2"),  # team kill is not an opening kill
        kill(r1, 100, "b1", "a3", headshot=True),
        kill(r1, 200, "a1", "b1"),
        kill(r2, 100, "a1", "b2", headshot=True),
    ]
    s = stats_by_id(make_match([r1, r2], kills))
    assert s["b1"]["first_kills"] == 1 and s["a3"]["first_deaths"] == 1
    assert s["a1"]["first_kills"] == 1 and s["b2"]["first_deaths"] == 1
    assert s["a1"]["hs_pct"] == 50.0
    assert s["b1"]["hs_pct"] == 100.0


def test_multikills():
    rounds = [make_round(i, "CT") for i in range(1, 5)]
    kills = []
    for n, r in zip([2, 3, 4, 5], rounds):
        kills += [kill(r, 100 * (i + 1), "a1", f"b{i + 1}") for i in range(n)]
    s = stats_by_id(make_match(rounds, kills))
    a1 = s["a1"]
    assert (a1["mk_2k"], a1["mk_3k"], a1["mk_4k"], a1["mk_5k"]) == (1, 1, 1, 1)
    assert a1["kills"] == 14


def _clutch_round(winner: str, clutch_kills: int):
    r = make_round(1, winner)
    kills = [kill(r, 100 + i * 10, "b1", f"a{i + 1}") for i in range(4)]  # a5 alone vs 5
    kills.append(kill(r, 200, "a5", "b2"))
    kills.append(kill(r, 210, "a5", "b3"))
    # clutch started when a4 died (1v5); a5 then kills b2, b3 and the rest
    for i, v in enumerate(["b1", "b4", "b5"][:clutch_kills]):
        kills.append(kill(r, 300 + i * 10, "a5", v))
    return r, kills


def test_clutch_won_and_lost():
    r, kills = _clutch_round("CT", 3)
    data = make_match([r], kills)
    cl = [c for c in find_clutches(data["rounds"], kills) if c["steamid"] == "a5"]
    assert len(cl) == 1 and cl[0]["vs"] == 5 and cl[0]["won"] and cl[0]["kills"] == 5
    s = stats_by_id(data)
    assert s["a5"]["clutches_won"] == 1 and s["a5"]["clutches_attempted"] == 1

    r, kills = _clutch_round("T", 0)
    kills.append(kill(r, 400, "b1", "a5"))
    s = stats_by_id(make_match([r], kills))
    assert s["a5"]["clutches_won"] == 0 and s["a5"]["clutches_attempted"] == 1


def test_one_v_one_gives_both_players_an_attempt():
    r = make_round(1, "T")
    kills = [kill(r, 10 + i, "b1", f"a{i + 1}") for i in range(4)]
    kills += [kill(r, 100 + i, "a5", f"b{i + 2}") for i in range(4)]  # now a5 vs b1: 1v1
    kills.append(kill(r, 200, "b1", "a5"))
    cl = {c["steamid"]: c for c in find_clutches(make_match([r], kills)["rounds"], kills)}
    assert cl["a5"]["vs"] == 5 and not cl["a5"]["won"]
    assert cl["b1"]["vs"] == 1 and cl["b1"]["won"]


def test_rating_formula_matches_published_coefficients():
    # KPR .7, DPR .65, KAST 72 %, ADR 80, APR .12
    impact = 2.13 * 0.7 + 0.42 * 0.12 - 0.41
    expected = 0.0073 * 72 + 0.3591 * 0.7 - 0.5329 * 0.65 + 0.2372 * impact + 0.0032 * 80 + 0.1587
    assert hltv2_rating(0.7, 0.65, 72, 80, 0.12) == pytest.approx(expected)
    assert 0.95 < expected < 1.15  # an "average" line should be about 1.0


def test_halftime_switch_keeps_team_identity_in_stats():
    r1 = make_round(1, "CT", team1_side="CT")
    r13 = make_round(13, "T", team1_side="T")
    kills = [kill(r1, 100, "a1", "b1"), kill(r13, 100, "a1", "b1")]
    data = make_match([r1, r13], kills)
    assert [r["winner_team"] for r in data["rounds"]] == ["team1", "team1"]
    s = stats_by_id(data)
    assert s["a1"]["kills"] == 2 and s["a1"]["team"] == "team1"
