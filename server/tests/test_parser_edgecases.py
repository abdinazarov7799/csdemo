"""Edge cases: backup restores, knife rounds, disconnects, bot takeovers, clutch rules.

``build_match`` is fed a fake demo source, so the whole parser pipeline runs
without a real demo.
"""

from __future__ import annotations

import pytest

from csdemo.highlights import detect_highlights
from csdemo.parser.core import (
    _drop_restored_rounds,
    _is_knife_round,
    _leading_knife_rounds,
    build_match,
)
from csdemo.stats import compute_player_stats, find_clutches, hltv1_rating
from tests.synthetic import kill, make_match, make_round

A = [f"7656119800000000{i}" for i in range(1, 6)]  # CT all match (no halftime in 5 rounds)
B = [f"7656119800000001{i}" for i in range(1, 6)]
NAME = {**{s: f"A{i}" for i, s in enumerate(A, 1)}, **{s: f"B{i}" for i, s in enumerate(B, 1)}}
CT, T = 3, 2


class FakeSource:
    """Minimal stand-in for csdemo.parser.core._DemoSource."""

    def __init__(self, rounds, deaths=(), disconnects=(), takeovers=(), match_starts=()):
        # rounds: list of dict(start, freeze, end, winner, reason, idx, knife)
        self.rounds = rounds
        self.header = {"map_name": "de_test", "server_name": "fake"}
        self.events = {
            "round_end": [
                {"tick": r["end"], "winner": r["winner"], "reason": r["reason"], "is_warmup_period": False}
                for r in rounds
            ],
            "round_start": [{"tick": r["start"]} for r in rounds],
            "round_freeze_end": [{"tick": r["freeze"]} for r in rounds],
            "round_announce_match_start": [{"tick": t} for t in match_starts],
            "player_death": list(deaths),
            "player_disconnect": list(disconnects),
            "bot_takeover": list(takeovers),
        }
        self.gone: dict[str, int] = {e["user_steamid"]: e["tick"] for e in disconnects}

    def event(self, name, player=None, other=None):
        return [dict(e) for e in self.events.get(name, [])]

    def _round_at(self, tick):
        for r in self.rounds:
            if r["start"] <= tick <= r["end"] + 400:
                return r
        return None

    def ticks(self, props, ticks):
        out = []
        for t in ticks:
            r = self._round_at(t)
            for sid in A + B:
                if sid in self.gone and t >= self.gone[sid]:
                    continue
                out.append({
                    "tick": t, "steamid": sid, "name": NAME[sid], "team_num": CT if sid in A else T,
                    "is_alive": True, "total_rounds_played": r["idx"] if r else None,
                    "inventory": ["Karambit"] if r and r.get("knife") else ["Glock-18", "AK-47"],
                })  # fmt: skip
        return out

    def player_info(self):
        return [{"steamid": s, "name": NAME[s]} for s in A + B]


def death(tick, att, vic, weapon="ak47"):
    return {
        "tick": tick,
        "user_steamid": vic, "user_name": NAME.get(vic, vic), "user_team_num": CT if vic in A else T,
        "attacker_steamid": att, "attacker_name": NAME.get(att) if att else None,
        "attacker_team_num": (CT if att in A else T) if att else None,
        "weapon": weapon, "headshot": False,
    }  # fmt: skip


def rnd(i, idx, winner="CT", reason="t_killed", knife=False):
    start = 10_000 * i
    return {"start": start, "freeze": start + 1000, "end": start + 8000, "winner": winner, "reason": reason,
            "idx": idx, "knife": knife}  # fmt: skip


# --------------------------------------------------------------------------- pure helpers


def test_drop_restored_rounds_keeps_last_instance():
    rs = [{"id": c, "game_index": g} for c, g in zip("abcdefg", [0, 1, 2, 3, 2, 3, 4])]
    assert [r["id"] for r in _drop_restored_rounds(rs)] == ["a", "b", "e", "f", "g"]
    # restore to the very beginning (like a restart without begin_new_match)
    rs = [{"id": c, "game_index": g} for c, g in zip("abcd", [0, 1, 0, 1])]
    assert [r["id"] for r in _drop_restored_rounds(rs)] == ["c", "d"]
    # unknown indices: nothing dropped
    rs = [{"id": c, "game_index": None} for c in "abc"]
    assert [r["id"] for r in _drop_restored_rounds(rs)] == ["a", "b", "c"]


def test_knife_round_detection():
    knives = [["M9 Bayonet"], ["knife_t"], ["Karambit", "C4 Explosive"], ["Zeus x27", "Shadow Daggers"]]
    assert _is_knife_round(knives, ["knife_m9_bayonet", "taser"])
    assert _is_knife_round(knives, [])  # nobody died, but nobody has a gun either
    assert not _is_knife_round(knives + [["knife", "Glock-18"]], ["knife"])  # a pistol: real round
    assert not _is_knife_round(knives, ["knife", "usp_silencer"])
    # no inventory data: decided by the kills (≥1, all knife / zeus)
    assert _is_knife_round([], ["knife", "taser"]) and not _is_knife_round([], [])
    assert not _is_knife_round([], ["knife", "glock"])
    flags = [True, True, False, True]
    assert _leading_knife_rounds([{"knife_round": f} for f in flags]) == 2
    assert _leading_knife_rounds([{"knife_round": True}]) == 0  # never drop everything


# --------------------------------------------------------------------------- full pipeline


def test_backup_restore_knife_round_disconnect_and_bot_takeover():
    rounds = [
        rnd(0, 0, "CT", knife=True),  # knife round, no restart afterwards
        rnd(1, 1),
        rnd(2, 2, "T", "ct_killed"),  # played, then a backup restore to before round 2
        rnd(3, 3),
        rnd(4, 2, "T", "ct_killed"),  # replayed round 2
        rnd(5, 3),
        rnd(6, 4),
    ]
    a1, a2, b1, b2, b5 = A[0], A[1], B[0], B[1], B[4]
    deaths = [
        death(rounds[0]["freeze"] + 100, a1, b1, "knife"),
        death(rounds[2]["freeze"] + 100, b1, a1),  # lost with the restore
        death(rounds[4]["freeze"] + 100, a1, b1),  # the real round 2
        death(rounds[5]["start"] + 10, b2, b2, "world"),  # freeze-time suicide: counts
        death(rounds[6]["freeze"] + 50, b1, a1),
        death(rounds[6]["freeze"] + 300, a1, b2),  # a1 controls a bot now
        death(rounds[6]["freeze"] + 400, b1, a1),  # ... and the bot dies
        death(rounds[6]["end"], a2, b1),
        death(rounds[6]["end"] + 100, None, b5, "world"),  # after the match ended
    ]
    disconnects = [{"tick": rounds[5]["freeze"] + 200, "user_steamid": b5, "user_name": "B5", "reason": 2}]
    takeovers = [{"tick": rounds[6]["freeze"] + 200, "user_steamid": a1, "user_name": "A1"}]
    src = FakeSource(rounds, deaths, disconnects, takeovers)
    data = build_match(src)

    assert data["meta"]["knife_rounds_dropped"] == 1
    assert data["meta"]["restored_rounds_dropped"] == 2
    assert [r["start_tick"] for r in data["rounds"]] == [10_000, 40_000, 50_000, 60_000]
    assert [r["winner"] for r in data["rounds"]] == ["CT", "T", "CT", "CT"]
    assert (data["teams"][0]["score"], data["teams"][1]["score"]) == (3, 1)
    ticks = [k["tick"] for k in data["kills"]]
    assert rounds[2]["freeze"] + 100 not in ticks and rounds[0]["freeze"] + 100 not in ticks
    assert rounds[5]["start"] + 10 in ticks  # freeze-time death kept
    assert rounds[6]["end"] + 100 not in ticks  # post-match death dropped
    assert data["disconnects"] == [
        {"round": 3, "tick": rounds[5]["freeze"] + 200, "steamid": b5, "name": "B5", "reason": 2}
    ]
    assert [(t["round"], t["steamid"], t["side"]) for t in data["bot_takeovers"]] == [(4, a1, "CT")]
    by_tick = {k["tick"]: k for k in data["kills"]}
    assert by_tick[rounds[6]["freeze"] + 300]["attacker_controlling_bot"]
    assert by_tick[rounds[6]["freeze"] + 400]["victim_controlling_bot"]
    assert not by_tick[rounds[6]["freeze"] + 50]["victim_controlling_bot"]

    s = {p["steamid"]: p for p in compute_player_stats(data)}
    assert s[a1]["kills"] == 1  # round 2 only: the bot's kill is not his
    assert s[a1]["deaths"] == 1  # his own death in round 4; the bot's death is not his
    assert s[b2]["deaths"] == 2  # freeze-time suicide + killed by the bot
    assert s[b1]["kills"] == 2  # killing a bot is still a kill
    assert detect_highlights(data) is not None


def make_disconnect_match(disconnect_offset: int | None):
    r = make_round(1, "CT")
    kills = [kill(r, 100 + i, "b1", f"a{i + 1}") for i in range(3)]  # a4, a5 left vs 5
    data = make_match([r], kills)
    if disconnect_offset is not None:
        data["disconnects"] = [{"round": 1, "tick": r["freeze_end_tick"] + disconnect_offset, "steamid": "a4"}]
    return data


def test_disconnect_removes_player_from_alive_set():
    data = make_disconnect_match(None)
    assert find_clutches(data["rounds"], data["kills"], data) == []
    data = make_disconnect_match(500)
    (c,) = find_clutches(data["rounds"], data["kills"], data)
    assert (c["steamid"], c["vs"], c["start_tick"], c["won"]) == ("a5", 5, data["rounds"][0]["freeze_end_tick"] + 500, True)
    s = {p["steamid"]: p for p in compute_player_stats(data)}
    assert s["a5"]["clutches_1v5_won"] == 1 and s["a5"]["clutches_1v5_attempted"] == 1


def test_no_clutch_from_deaths_at_round_end():
    # T wins by bomb explosion; the explosion kills a4 at the round_end tick,
    # which must not hand a5 a (lost) 1vX.
    r = make_round(1, "T", reason="bomb_exploded")
    kills = [kill(r, 100 + i, "b1", f"a{i + 1}") for i in range(3)]
    k = kill(r, 0, None, "a4", weapon="planted_c4")
    k["tick"] = r["end_tick"]
    kills.append(k)
    data = make_match([r], kills)
    assert [c for c in find_clutches(data["rounds"], kills, data) if c["side"] == "CT"] == []


def test_lost_clutch_with_save_and_time_out():
    # CT a5 is last alive (1v5), gets 3 kills, then saves while the bomb
    # explodes: a lost attempt with saved=True (HLTV / Leetify count it).
    r = make_round(1, "T", reason="bomb_exploded")
    kills = [kill(r, 100 + i, "b1", f"a{i + 1}") for i in range(4)]
    kills += [kill(r, 200 + i, "a5", f"b{i + 3}") for i in range(3)]
    data = make_match([r], kills)
    (c,) = [c for c in find_clutches(data["rounds"], kills, data) if c["side"] == "CT"]
    assert c["vs"] == 5 and not c["won"] and c["saved"] and c["kills"] == 3
    # T last alive when the time runs out: a lost attempt (he survived: saved)
    r = make_round(1, "CT", reason="time_ran_out")
    kills = [kill(r, 100 + i, "a1", f"b{i + 1}") for i in range(4)]
    data = make_match([r], kills)
    (c,) = find_clutches(data["rounds"], kills, data)
    assert (c["steamid"], c["vs"], c["won"], c["saved"]) == ("b5", 5, False, True)
    s = {p["steamid"]: p for p in compute_player_stats(data)}
    assert s["b5"]["clutches_attempted"] == 1 and s["b5"]["clutches_1v5_attempted"] == 1
    assert s["b5"]["clutches_won"] == 0


def test_bot_takeover_alive_accounting():
    # a5's side has an invisible bot (a1 takes it over later).  a2..a5 die:
    # with the bot alive, a5's death leaves the bot, not a clutch for a5.
    r = make_round(1, "T")
    r["participants"].pop("a1")  # a1 disconnected earlier; a bot plays his slot
    kills = [kill(r, 100 + i, "b1", f"a{i + 2}") for i in range(3)]  # a2, a3, a4 die
    takeover = {"round": 1, "tick": r["freeze_end_tick"] + 200, "steamid": "a2", "side": "CT"}
    k = kill(r, 300, "b2", "a2")  # the bot (controlled by a2) dies
    k["victim_controlling_bot"] = True
    kills.append(k)
    data = make_match([r], kills)
    data["bot_takeovers"] = [takeover]
    cl = find_clutches(data["rounds"], kills, data)
    (c,) = [c for c in cl if c["side"] == "CT"]
    assert c["steamid"] == "a5" and c["start_tick"] == r["freeze_end_tick"] + 300


def test_uncounted_deaths_and_bot_damage():
    r = make_round(1, "CT")
    k = kill(r, 100, None, "a1", weapon="planted_c4")
    k["counts_as_death"] = False
    data = make_match([r], [k])
    s = {p["steamid"]: p for p in compute_player_stats(data)}
    assert s["a1"]["deaths"] == 0 and s["a1"]["kast_pct"] == 0.0


def test_hltv1_rating_published_formula():
    # an "average" 1.0 line: KPR .679, SPR .317, RMK 1.277
    assert hltv1_rating(0.679, 0.317, {1: 1277}, 1000) == pytest.approx((1 + 0.7 + 1) / 2.7)
    assert hltv1_rating(0.0, 0.0, {}, 0) == 0.0
    # multi-kill rounds are squared: one 3k in 10 rounds = 0.9 RMK per round
    assert hltv1_rating(0.3, 0.5, {3: 1}, 10) == pytest.approx((0.3 / 0.679 + 0.7 * 0.5 / 0.317 + 0.9 / 1.277) / 2.7)
