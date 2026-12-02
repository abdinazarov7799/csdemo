"""Deep-metric helpers and the metric driver on synthetic tick data."""

from __future__ import annotations

import numpy as np
import pytest

from csdemo.analytics import metrics as M
from csdemo.analytics.extract import ARRAYS, TickData
from csdemo.analytics.replay import build_round_replay
from tests.synthetic import hurt, kill, make_match, make_round

# ----------------------------------------------------------------- geometry


def test_angle_to_target_basics():
    eye = [0, 0, 64]
    assert M.angle_to_target(0, 0, eye, [100, 0, 64]) == pytest.approx(0, abs=1e-6)
    assert M.angle_to_target(90, 0, eye, [100, 0, 64]) == pytest.approx(90, abs=1e-6)
    assert M.angle_to_target(0, 0, eye, [100, 100, 64]) == pytest.approx(45, abs=1e-6)
    # pitch > 0 looks down in CS
    assert M.angle_to_target(0, 45, eye, [100, 0, -36]) == pytest.approx(0, abs=1e-6)
    assert M.angle_to_target(180, 0, eye, [100, 0, 64]) == pytest.approx(180, abs=1e-6)


def test_sight_starts_bridges_short_gaps():
    vis = np.array([0, 1, 1, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1], dtype=bool)
    st = M.sight_starts(vis, gap=3)
    assert st.tolist() == [-1, 1, 1, -1, 1, 1, -1, -1, -1, -1, -1, -1, -1, -1, 14]
    assert M.sight_starts(np.zeros(4, bool)).tolist() == [-1] * 4


def test_estimate_first_sight():
    vis = np.zeros(200, bool)
    vis[64:120] = True
    st = M.sight_starts(vis, gap=8)
    # damage inside the sighting: first sight = onset - interval/2
    assert M.estimate_first_sight(st, 90, interval=32) == (64, 48)
    # damage shortly after the sighting ended (lookback)
    assert M.estimate_first_sight(st, 125, interval=32, lookback=16) == (64, 48)
    # damage just before the flag was refreshed on: halfway between previous refresh and damage
    onset, first = M.estimate_first_sight(st, 60, interval=32)
    assert onset == 64 and first == (32 + 60) // 2
    # unrelated damage
    assert M.estimate_first_sight(st, 10, interval=32) == (-1, -1)


def test_spotted_update_interval():
    sp = np.zeros((300, 2), dtype=np.uint64)
    sp[32:64, 0] = 1
    sp[96:128, 0] = 2
    sp[64:96, 1] = 1
    assert M.spotted_update_interval(sp) == 32
    assert M.spotted_update_interval(np.zeros((10, 2), np.uint64)) == 1


def test_reaction_index():
    errs = np.array([10.0, 10.0, 9.5, 7.9, 3.0])
    assert M.reaction_index(errs, np.zeros(5, bool)) == 3  # moved >= 2 deg towards target
    assert M.reaction_index(errs, np.array([0, 1, 0, 0, 0], bool)) == 1  # shot first
    assert M.reaction_index(np.array([1.0, 1.0]), np.zeros(2, bool)) is None


def test_match_hits_and_bursts():
    shots = [{"tick": t, "steamid": "a"} for t in (100, 106, 112, 200)] + [{"tick": 105, "steamid": "b"}]
    shots.sort(key=lambda s: s["tick"])
    hurts = [
        {"tick": 101, "attacker_steamid": "a"},  # -> shot 100
        {"tick": 112, "attacker_steamid": "a"},  # -> shot 112
        {"tick": 112, "attacker_steamid": "a"},  # second pellet of the same shot
        {"tick": 150, "attacker_steamid": "a"},  # no shot within 2 ticks
        {"tick": 105, "attacker_steamid": "b"},
    ]
    res = M.match_hits(shots, hurts)
    hit_ticks = sorted((s["steamid"], s["tick"]) for s, h in zip(shots, res, strict=True) if h is not None)
    assert hit_ticks == [("a", 100), ("a", 112), ("b", 105)]

    first, pos, lengths = M.burst_positions([100, 106, 112, 200, 300, 305], gap_first=26, gap_spray=10)
    assert first == [True, False, False, True, True, False]
    assert pos == [0, 1, 2, 0, 0, 1]
    assert lengths == [3, 3, 3, 1, 2, 2]


def test_economy_helpers():
    assert M.buy_type(800, pistol=True) == "pistol"
    assert M.buy_type(1000, pistol=False) == "eco"
    assert M.buy_type(2500, pistol=False) == "force"
    assert M.buy_type(4200, pistol=False) == "full"
    rounds = [make_round(n, "CT", team1_side="CT" if n <= 12 else "T") for n in range(1, 16)]
    assert M.pistol_rounds(rounds) == {1, 13}


def test_assemble_aggregates_counts_and_samples():
    a = M.assemble_metrics({"cs_good": 3, "cs_shots": 4, "rounds": 10}, {"ttd_ms": [300, 500], "cp_deg": [2.0, 9.0]})
    b = M.assemble_metrics({"cs_good": 1, "cs_shots": 4, "rounds": 10}, {"ttd_ms": [700], "cp_deg": [4.0]})
    assert a["counter_strafe_pct"] == 75.0 and b["counter_strafe_pct"] == 25.0
    both = M.assemble_metrics({"cs_good": 4, "cs_shots": 8, "rounds": 20}, {"ttd_ms": [300, 500, 700], "cp_deg": [2.0, 9.0, 4.0]})
    assert both["counter_strafe_pct"] == 50.0
    assert both["ttd_ms"] == 500 and both["crosshair_placement_deg"] == 4.0
    assert both["preaim_pct"] == pytest.approx(66.7)


# ----------------------------------------------------------------- driver on synthetic ticks

PLAYERS = ["a1", "a2", "b1", "b2"]  # a* = team1 (CT in round 1), b* = team2 (T)


def _tickdata(rnd: dict) -> TickData:
    t0, t1 = rnd["start_tick"], rnd["window_end_tick"]
    ticks = np.arange(t0, t1, dtype=np.int32)
    T, P = len(ticks), len(PLAYERS)
    a = {}
    for name, (_, dtype, fill) in ARRAYS.items():
        a[name] = np.full((T, P), fill, dtype=dtype)
    a["weapon"] = np.zeros((T, P), np.int16)
    a["spotted_by"] = np.zeros((T, P), np.uint64)
    a["alive"][:] = True
    a["hp"][:] = 100
    a["team"][:, :2] = 3
    a["team"][:, 2:] = 2
    a["equip"][:] = 4500
    a["equip"][:, 2:] = 800
    # a1 at origin looking +x; b1 at x=1000 slightly to the left (y=35 -> ~2 deg)
    for j, (x, y) in enumerate([(0, 0), (-100, 0), (1000, 35), (2000, 70)]):
        a["x"][:, j], a["y"][:, j], a["z"][:, j] = x, y, 0
        a["yaw"][:, j], a["pitch"][:, j] = 0, 0
    return TickData(ticks=ticks, players=PLAYERS, a=a, weapons=["", "AK-47"], tickrate=64)


def _synthetic():
    import tests.synthetic as S

    old = (S.T1, S.T2)
    S.T1, S.T2 = ["a1", "a2"], ["b1", "b2"]
    try:
        r1 = make_round(1, "CT", team1_side="CT")
        fe = r1["freeze_end_tick"]
        kills = [kill(r1, 1000, "a1", "b1", headshot=True), kill(r1, 2000, "b2", "a2"), kill(r1, 2100, "a1", "b2")]
        dmg = [
            hurt(r1, 1000, "a1", "b1", 100, 0),
            hurt(r1, 2000, "b2", "a2", 100, 0),
            hurt(r1, 2100, "a1", "b2", 100, 0),
        ]
        dmg[0]["hitgroup"] = "head"
        data = make_match([r1], kills, damages=dmg)
    finally:
        S.T1, S.T2 = old
    td = _tickdata(r1)
    i = lambda tick: tick - r1["start_tick"]  # noqa: E731
    # a1 (bit 0) spots b1 (col 2) from fe+968 (flag refreshed every 32 ticks)
    td.a["spotted_by"][i(fe + 968) : i(fe + 1001), 2] = 1 << 0
    td.a["spotted_by"][i(fe + 2060) : i(fe + 2101), 3] = 1 << 0
    # b1 dies at fe+1000
    td.a["alive"][i(fe + 1000) :, 2] = False
    td.a["hp"][i(fe + 1000) :, 2] = 0
    td.a["alive"][i(fe + 2000) :, 1] = False
    td.a["alive"][i(fe + 2100) :, 3] = False
    # a1 moves slowly while shooting (counter-strafed), sprints for the last shot
    td.a["vx"][:, 0] = 40.0
    td.a["vx"][i(fe + 2090) :, 0] = 200.0
    events = {
        "shots": [
            {"tick": fe + 990, "round": 1, "steamid": "a1", "weapon": "ak47"},
            {"tick": fe + 1000, "round": 1, "steamid": "a1", "weapon": "ak47"},
            {"tick": fe + 2095, "round": 1, "steamid": "a1", "weapon": "ak47"},
            {"tick": fe + 2100, "round": 1, "steamid": "a1", "weapon": "ak47"},
        ],
        "blinds": [
            {"tick": fe + 500, "round": 1, "attacker": "a2", "victim": "b1", "duration": 2.5, "entityid": 7},
            {"tick": fe + 500, "round": 1, "attacker": "a2", "victim": "a1", "duration": 1.5, "entityid": 7},
            {"tick": fe + 500, "round": 1, "attacker": "a2", "victim": "b2", "duration": 0.5, "entityid": 7},
        ],
        "grenades": [
            {"type": "flash", "round": 1, "steamid": "a2", "throw_tick": fe + 400, "det_tick": fe + 500, "end_tick": None,
             "pos": [500, 0, 0], "entityid": 7, "path": []},
            {"type": "smoke", "round": 1, "steamid": "a1", "throw_tick": fe + 100, "det_tick": fe + 200,
             "end_tick": fe + 1300, "pos": [900, 0, 0], "entityid": 8, "path": []},
        ],  # fmt: skip
        "death_inventory": [{"tick": fe + 1000, "victim": "b1", "items": ["knife_t", "Glock-18", "Flashbang", "Molotov"]}],
        "kill_positions": [],
        "bomb": [],
    }
    return data, td, events


def test_compute_match_metrics_synthetic():
    data, td, events = _synthetic()
    res = M.compute_match_metrics(data, td, events)
    a1 = res["players"]["a1"]
    # engagement 1: onset fe+968, interval -> first sight ~ fe+952; damage at fe+1000
    assert a1["engagements"] == 2
    assert 400 <= a1["ttd_ms"] <= 1000
    assert a1["crosshair_placement_deg"] == pytest.approx(2.0, abs=0.3)
    assert a1["preaim_pct"] == 100.0
    # 4 rifle shots all with an enemy spotted; 3 hits (fe+1000, fe+2100 ... fe+990 missed)
    assert a1["shots"] == 4 and a1["accuracy_pct"] == 50.0
    assert a1["counter_strafe_pct"] == 50.0  # 40 u/s good, 200 u/s bad
    assert a1["head_acc_pct"] == 50.0
    # flash by a2: one enemy > 1.1 s, one teammate (a1), b2 below threshold
    a2 = res["players"]["a2"]
    assert a2["flashes_thrown"] == 1 and a2["enemies_flashed"] == 1
    assert a2["teammates_flashed_per_flash"] == 1.0 and a2["avg_blind_time_s"] == 2.5
    assert a2["flash_kills"] == 0  # b1 died after the 2.5 s blind ended
    # CT smoke with an enemy (b1 at x=1000) within 800 units
    assert a1["smokes_thrown"] == 1 and a1["ct_smokes_stopped_push_pct"] == 100.0
    assert res["players"]["b1"]["unused_util_on_death"] == 600
    # openings: a1 won the opening duel vs b1
    assert a1["opening_attempts"] == 1 and a1["opening_win_pct"] == 100.0
    assert res["players"]["b1"]["opening_win_pct"] == 0.0 and res["players"]["b1"]["entry_attempts"] == 1
    # trade: a2 killed by b2, a1 (100 units away) killed b2 within 5 s
    assert a1["trade_kills"] == 1 and a1["trade_kill_opps"] == 1 and a1["trade_kill_pct"] == 100.0
    assert res["players"]["a2"]["traded_death_pct"] == 100.0
    assert res["economy"][1] == {"team1": "pistol", "team2": "pistol", "equip": {"team1": 4500, "team2": 800}}


def test_replay_payload_shape():
    data, td, events = _synthetic()
    rnd = data["rounds"][0]
    p = build_round_replay(td, data, events, rnd, hz=8)
    assert p["step"] == 8 and p["hz"] == 8
    assert p["n"] == len(p["frames"]["x"][0]) == len(range(p["t0"], rnd["window_end_tick"], 8))
    assert len(p["players"]) == 4 and {pl["side"] for pl in p["players"]} == {"CT", "T"}
    # b1 is dead after its death tick
    j = [pl["steamid"] for pl in p["players"]].index("b1")
    k = (rnd["freeze_end_tick"] + 1100 - p["t0"]) // 8
    assert p["frames"]["hp"][j][k] == 0 and p["frames"]["flags"][j][k] & 1 == 0
    assert len(p["kills"]) == 3 and len(p["grenades"]) == 2
