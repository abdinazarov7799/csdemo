"""Phase 4 endpoints: replay, heatmap, duels, metrics, maps, players.

The synthetic test stubs the parser and the tick extraction; the real-demo test
runs the full pipeline (skipped without CSDEMO_TEST_DEMOS).
"""

from __future__ import annotations

import gzip
import shutil

import pytest
from fastapi.testclient import TestClient

from csdemo.decompress import DEMO_MAGIC
from tests.conftest import demo_files


def _make_client(tmp_path, monkeypatch, parse=None, analytics=None):
    monkeypatch.setenv("CSDEMO_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
    from csdemo.api import config, db, ingest, main

    for f in (config.get_settings, db.get_engine, db.get_sessionmaker):
        f.cache_clear()
    if parse is not None:
        monkeypatch.setattr(ingest, "parse_demo", parse)
    if analytics is not None:
        monkeypatch.setattr(ingest, "build_analytics", analytics)
    return TestClient(main.create_app())


def _clear_caches():
    from csdemo.api import config, db

    for f in (config.get_settings, db.get_engine, db.get_sessionmaker):
        f.cache_clear()


@pytest.fixture
def synth_client(tmp_path, monkeypatch):
    from csdemo.analytics.pipeline import _produce
    from tests.test_metrics import _synthetic

    data, td, events = _synthetic()
    data["meta"]["map"] = "de_mirage"

    def analytics(path, d, match_id, root=None):
        res = _produce(td, d, match_id, root, events=events)
        res.update(status="ok", seconds=0.1)
        return res

    with _make_client(tmp_path, monkeypatch, parse=lambda p: data, analytics=analytics) as c:
        c.data_dir = tmp_path / "data"
        yield c
    _clear_caches()


def _upload(c, name="m.dem.gz", body=b"x" * 100) -> int:
    r = c.post("/api/demos", files={"file": (name, gzip.compress(DEMO_MAGIC + body))})
    assert r.status_code == 200, r.text
    return r.json()["match_id"]


def test_synthetic_endpoints(synth_client):
    c = synth_client
    mid = _upload(c)
    assert c.get(f"/api/matches/{mid}").json()["status"] == "parsed"

    idx = c.get(f"/api/matches/{mid}/replay").json()
    assert idx["available"] and idx["hz"] == 8 and [r["round"] for r in idx["rounds"]] == [1]
    assert idx["map"]["name"] == "de_mirage" and idx["map"]["scale"] == 5.0
    assert idx["map"]["radar_url"] is None  # no radar installed in the test data dir

    r = c.get(f"/api/matches/{mid}/replay?round=1", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    p = r.json()
    assert p["round"] == 1 and len(p["players"]) == 4 and p["n"] == len(p["frames"]["x"][0])
    assert c.get(f"/api/matches/{mid}/replay?round=9").status_code == 404

    heat = c.get(f"/api/matches/{mid}/heatmap?type=kills").json()
    assert heat["available"]  # synthetic events have no kill positions -> no points
    assert c.get(f"/api/matches/{mid}/heatmap?type=bogus").status_code == 422

    duels = c.get(f"/api/matches/{mid}/duels").json()
    assert duels["kills"]["a1"] == {"b1": 1, "b2": 1}
    assert duels["kills"]["b2"] == {"a2": 1}
    assert duels["opening"] == {"a1": {"b1": 1}}
    assert duels["headshots"] == {"a1": {"b1": 1}}

    met = c.get(f"/api/matches/{mid}/metrics").json()
    assert met["available"] and met["economy"]["1"]["team1"] == "pistol"
    a1 = next(p for p in met["players"] if p["steamid"] == "a1")["metrics"]
    assert a1["trade_kills"] == 1 and "_samples" not in a1 and "_counts" not in a1

    players = c.get("/api/players").json()
    assert {p["steamid"] for p in players} == {"a1", "a2", "b1", "b2"}
    mates = c.get("/api/players?with=a1").json()
    assert {p["steamid"] for p in mates} == {"a2", "b1", "b2"}
    assert next(p for p in mates if p["steamid"] == "a2")["teammate"] == 1

    prof = c.get("/api/players/a1").json()
    assert prof["aggregates"]["matches"] == 1 and prof["aggregates"]["wins"] == 1
    assert prof["per_map"][0]["map"] == "de_mirage"
    assert prof["records"]["most_kills"]["value"] == 2
    assert prof["metrics"]["trade_kills"] == 1 and prof["metrics"]["matches_with_metrics"] == 1
    assert len(prof["trend"]) == 1 and prof["recent"][0]["result"] == "win"
    assert c.get("/api/players/nobody").status_code == 404

    cmp_ = c.get("/api/players/compare?a=a1&b=b1").json()
    assert cmp_["common_matches"] == 1 and cmp_["opponent_matches"] == 1
    assert cmp_["head_to_head"] == {"a_killed_b": 1, "b_killed_a": 0}


def test_maps_and_radar(synth_client, tmp_path):
    c = synth_client
    assert c.get("/api/maps/de_nuke").json()["lower_max_z"] == -495.0
    assert c.get("/api/maps/de_nowhere").status_code == 404
    assert c.get("/api/maps/de_mirage/radar").status_code == 404
    assert c.get("/api/maps/..%2Fetc/radar").status_code == 404
    rd = c.data_dir / "radars"
    rd.mkdir(parents=True)
    (rd / "de_mirage_radar_psd.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    r = c.get("/api/maps/de_mirage/radar")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert c.get("/api/maps/de_mirage").json()["radar_url"] == "/api/maps/de_mirage/radar"
    assert any(m["name"] == "de_inferno" for m in c.get("/api/maps").json())


def test_failed_analytics_does_not_fail_match(tmp_path, monkeypatch):
    from tests.test_api import fake_match

    with _make_client(tmp_path, monkeypatch, parse=lambda p: fake_match()) as c:
        mid = _upload(c)  # real tick extraction on a fake demo -> fails gracefully
        assert c.get(f"/api/matches/{mid}").json()["status"] == "parsed"
        idx = c.get(f"/api/matches/{mid}/replay").json()
        assert idx["available"] is False and idx["status"] == "failed"
        assert c.get(f"/api/matches/{mid}/metrics").json()["available"] is False
    _clear_caches()


REAL = [p for p in demo_files() if p.name.startswith("laihoe") and p.suffix == ".dem"]


@pytest.mark.skipif(not REAL, reason="set CSDEMO_TEST_DEMOS (needs laihoe_test_demo.dem)")
def test_real_demo_pipeline(tmp_path, monkeypatch):
    with _make_client(tmp_path, monkeypatch) as c:
        src = tmp_path / "x.dem"
        shutil.copyfile(REAL[0], src)
        with open(src, "rb") as fh:
            r = c.post("/api/demos", files={"file": ("x.dem", fh)})
        mid = r.json()["match_id"]
        assert c.get(f"/api/matches/{mid}").json()["status"] == "parsed"
        art = tmp_path / "data" / "analytics" / str(mid)
        assert (art / "ticks.npz.zst").is_file() and (art / "events.json.zst").is_file()
        idx = c.get(f"/api/matches/{mid}/replay").json()
        assert idx["available"] and len(idx["rounds"]) == c.get(f"/api/matches/{mid}").json()["rounds_total"]
        for rr in idx["rounds"]:
            assert rr["gzip_bytes"] < 80 * 1024
        p = c.get(f"/api/matches/{mid}/replay?round=2").json()
        assert p["kills"] and p["grenades"]
        heat = c.get(f"/api/matches/{mid}/heatmap?type=deaths").json()
        assert len(heat["points"]) >= 0.9 * len(c.get(f"/api/matches/{mid}/kills").json())
        met = c.get(f"/api/matches/{mid}/metrics").json()
        assert met["available"] and all(p["metrics"] for p in met["players"])
        sid = met["players"][0]["steamid"]
        assert c.get(f"/api/players/{sid}").json()["metrics"]["matches_with_metrics"] == 1
    _clear_caches()
