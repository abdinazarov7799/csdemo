"""Tick extraction / replay / metrics sanity checks against real CS2 demos.

    CSDEMO_TEST_DEMOS=/home/user/csdemo-testdemos pytest tests/test_real_analytics.py
"""

from __future__ import annotations

import gzip
import json
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

from csdemo.analytics.extract import extract_ticks
from csdemo.analytics.metrics import compute_match_metrics
from csdemo.analytics.replay import build_replays
from csdemo.analytics.store import load_ticks, save_ticks
from csdemo.decompress import decompress_to
from csdemo.maps import is_lower, map_info, world_to_radar
from csdemo.parser import parse_demo
from tests.conftest import demo_files

# one demo per distinct file content is enough (the .gz copy duplicates laihoe)
DEMOS = [p for p in demo_files() if not p.name.endswith(".gz")]
pytestmark = pytest.mark.skipif(not DEMOS, reason="set CSDEMO_TEST_DEMOS to a directory with CS2 demos")

# Replay payload budget per round (8 Hz): what the browser downloads.
MAX_ROUND_GZIP = 80 * 1024
MAX_ROUND_JSON = 700 * 1024


@lru_cache(maxsize=None)
def analysed(path: str):
    with tempfile.TemporaryDirectory() as td:
        dem = decompress_to(Path(path), Path(td) / "d.dem")
        data = parse_demo(str(dem))
        ticks = extract_ticks(str(dem), data)
    metrics = compute_match_metrics(data, ticks, ticks.events)
    replays = build_replays(ticks, data, ticks.events, hz=8, economy=metrics["economy"])
    return data, ticks, metrics, replays


@pytest.fixture(params=[str(p) for p in DEMOS] or [None], ids=[p.name for p in DEMOS] or ["none"])
def demo(request):
    return analysed(request.param)


def test_tick_arrays(demo):
    data, td, _, _ = demo
    T, P = len(td.ticks), len(td.players)
    assert P == len(data["players"]) and T > 1000
    for name, arr in td.a.items():
        assert arr.shape == (T, P), name
    # every round window is covered by consecutive ticks
    for r in data["rounds"]:
        inside = (td.ticks >= r["freeze_end_tick"]) & (td.ticks < r["end_tick"])
        # some servers (esplay) skip ~7 % of the ticks when recording
        assert inside.sum() >= 0.9 * (r["end_tick"] - r["freeze_end_tick"])
    alive = td.a["alive"]
    assert 0.3 < alive.mean() < 1.0
    # alive players have positions, health and a side
    assert np.isfinite(td.a["x"][alive]).mean() > 0.999
    assert (td.a["hp"][alive] > 0).mean() > 0.99
    assert np.isin(td.a["team"][alive], (2, 3)).mean() > 0.999
    assert (td.a["spotted_by"] != 0).any()


def test_positions_inside_radar(demo):
    data, td, _, _ = demo
    name = data["meta"]["map"]
    if map_info(name) is None:
        pytest.skip(f"no radar data for {name}")
    alive = td.a["alive"]
    xs, ys = td.a["x"][alive], td.a["y"][alive]
    px, py = world_to_radar(name, xs, ys)
    inside = (px >= 0) & (px <= 1024) & (py >= 0) & (py <= 1024)
    assert inside.mean() > 0.99
    assert is_lower(name, -10000) == (map_info(name).get("lower_max_z") is not None)


def test_events(demo):
    data, td, _, _ = demo
    ev = td.events
    assert len(ev["shots"]) > 100
    types = {g["type"] for g in ev["grenades"]}
    assert {"smoke", "flash", "he"} <= types
    for g in ev["grenades"]:
        assert g["det_tick"] >= g["throw_tick"]
        if g["type"] == "smoke" and g["end_tick"]:
            assert 10 * 64 < g["end_tick"] - g["det_tick"] < 25 * 64
    with_path = sum(1 for g in ev["grenades"] if g["path"])
    assert with_path >= 0.8 * len(ev["grenades"])
    kp = ev["kill_positions"]
    assert len(kp) == len(data["kills"])
    assert sum(1 for k in kp if k["v"]) >= 0.95 * len(kp)
    assert any(b["type"] == "planted" and b["pos"] for b in ev["bomb"]) or not any(
        r["reason"] in ("bomb_exploded", "bomb_defused") for r in data["rounds"]
    )


def test_replay_payloads(demo):
    data, td, _, replays = demo
    assert set(replays) == {r["number"] for r in data["rounds"]}
    sizes = []
    for n, p in replays.items():
        raw = json.dumps(p, separators=(",", ":")).encode()
        gz = gzip.compress(raw, 9)
        sizes.append(len(gz))
        assert len(raw) < MAX_ROUND_JSON, (n, len(raw))
        assert len(gz) < MAX_ROUND_GZIP, (n, len(gz))
        assert p["hz"] == 8 and p["n"] > 0
        assert 2 <= len(p["players"]) <= 12
        for key, rows in p["frames"].items():
            assert len(rows) == len(p["players"]) and all(len(r) == p["n"] for r in rows), key
        # someone moves during the round (a surrender vote can end a round before anyone moves)
        x = np.array(p["frames"]["x"])
        if not p["reason"].endswith("surrender"):
            assert np.abs(np.diff(x, axis=1)).sum() > 0
        assert all(0 <= w < len(p["weapons"]) for row in p["frames"]["w"] for w in row)
        rk = [k for k in data["kills"] if k["round"] == n]
        assert len(p["kills"]) == len(rk)
    print(f"replay gzip bytes per round: avg {sum(sizes) / len(sizes):.0f}, max {max(sizes)}")


def test_metrics_ranges(demo):
    data, _, m, _ = demo
    assert set(m["players"]) == {p["steamid"] for p in data["players"]}
    engagements = 0
    for sid, x in m["players"].items():
        engagements += x["engagements"]
        if x["ttd_ms"] is not None:
            assert 0 <= x["ttd_ms"] < 1000
        if x["crosshair_placement_deg"] is not None:
            assert 0 <= x["crosshair_placement_deg"] <= 180
        for k, v in x.items():
            if k.endswith("_pct") and v is not None:
                assert 0 <= v <= 100, (k, v)
    assert engagements >= len(data["rounds"])
    assert set(m["economy"]) == {r["number"] for r in data["rounds"]}
    assert m["economy"][1]["team1"] == "pistol"
    assert 16 <= m["spotted_interval_ticks"] <= 64


def test_tick_store_roundtrip(demo, tmp_path):
    _, td, _, _ = demo
    f = tmp_path / "t.npz.zst"
    size = save_ticks(td, f)
    assert size < 20 * 1024 * 1024
    back = load_ticks(f)
    assert back.players == td.players and back.weapons == td.weapons
    assert np.array_equal(back.ticks, td.ticks)
    ok = np.isfinite(td.a["x"])
    assert np.allclose(back.a["x"][ok], td.a["x"][ok], atol=0.51)
    assert np.allclose(back.a["yaw"][ok], td.a["yaw"][ok], atol=0.006)
    assert np.array_equal(back.a["spotted_by"], td.a["spotted_by"])
    assert np.array_equal(np.isnan(back.a["x"]), np.isnan(td.a["x"]))
