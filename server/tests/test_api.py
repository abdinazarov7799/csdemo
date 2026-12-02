"""API tests on SQLite with a stubbed parser (no demo needed)."""

import gzip

import pytest
from fastapi.testclient import TestClient

from csdemo.decompress import DEMO_MAGIC
from tests.synthetic import hurt, kill, make_match, make_round


def fake_match():
    r1 = make_round(1, "CT", team1_side="CT")
    r2 = make_round(2, "T", team1_side="T")
    kills = [kill(r1, 100 + i * 50, "a1", f"b{i + 1}", headshot=i == 0) for i in range(5)]
    kills += [kill(r2, 100, "a2", "b1"), kill(r2, 200, None, "b2", weapon="world")]
    dmg = [hurt(r1, 100, "a1", "b1", 120, 0, weapon="awp")]
    return make_match([r1, r2], kills, damages=dmg)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CSDEMO_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
    from csdemo.api import config, db, ingest, main

    for f in (config.get_settings, db.get_engine, db.get_sessionmaker):
        f.cache_clear()
    calls = []

    def parse(path):
        calls.append(path)
        with open(path, "rb") as fh:
            body = fh.read()
        if b"BROKEN" in body:
            raise RuntimeError("corrupt demo")
        return fake_match()

    monkeypatch.setattr(ingest, "parse_demo", parse)
    with TestClient(main.create_app()) as c:
        c.calls = calls
        c.data_dir = tmp_path / "data"
        yield c
    for f in (config.get_settings, db.get_engine, db.get_sessionmaker):
        f.cache_clear()


def test_health(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True and body["status"] in ("ok", "warn")
    assert body["checks"]["db"]["ok"] is True


def test_upload_parse_and_read(client):
    payload = gzip.compress(DEMO_MAGIC + b"x" * 100)
    r = client.post("/api/demos", files={"file": ("match.dem.gz", payload)})
    assert r.status_code == 200, r.text
    mid = r.json()["match_id"]
    assert r.json()["status"] == "queued"
    # TestClient runs background tasks before returning; the demo must be gone.
    assert list((client.data_dir / "uploads").iterdir()) == []

    lst = client.get("/api/matches").json()
    assert len(lst) == 1
    m = lst[0]
    assert m["id"] == mid and m["status"] == "parsed" and m["map"] == "de_test"
    assert (m["team1_score"], m["team2_score"], m["rounds"]) == (2, 0, 2)
    assert (m["score_t"], m["score_ct"]) == (2, 0)  # team1 finished on T
    for key in ("played_at", "uploaded_at", "team1_name", "team2_name", "duration_s"):
        assert key in m

    d = client.get(f"/api/matches/{mid}").json()
    assert d["status"] == "parsed" and d["error"] is None and d["tickrate"] == 64 and d["rounds_total"] == 2
    assert d["teams"][0] == {"key": "team1", "name": "Team 1", "score": 2, "start_side": "CT"}
    assert d["teams"][1]["start_side"] == "T"
    a1 = next(p for p in d["players"] if p["steamid"] == "a1")
    assert a1["kills"] == 5 and a1["mk_5k"] == 1 and a1["team"] == "team1" and a1["adr"] == 50.0
    assert set(a1) >= {"kd", "hs_pct", "kast_pct", "rating", "first_kills", "first_deaths", "clutches_won",
                       "clutches_attempted", "utility_damage", "flash_assists", "mvps"}  # fmt: skip
    assert [r["winner_team"] for r in d["rounds"]] == ["team1", "team1"]
    assert d["rounds"][1]["winner"] == "T" and d["rounds"][1]["score_team1"] == 2
    assert [h["kind"] for h in d["highlights"]] == ["ace"]
    assert isinstance(d["highlights"][0]["id"], int)

    k1 = client.get(f"/api/matches/{mid}/kills", params={"round": 1}).json()
    assert len(k1) == 5 and k1[0]["headshot"] is True and k1[0]["attacker_team"] == "team1"
    assert k1[0]["time_in_round_s"] == pytest.approx(100 / 64, abs=0.01)
    k2 = client.get(f"/api/matches/{mid}/kills?round=2").json()
    assert k2[0]["attacker_team"] == "team1" and k2[0]["victim_team"] == "team2"
    assert k2[1]["attacker_steamid"] is None and k2[1]["attacker_name"] == "world"
    assert len(client.get(f"/api/matches/{mid}/kills").json()) == 7


def test_duplicate_upload_returns_existing(client):
    payload = DEMO_MAGIC + b"same"
    a = client.post("/api/demos", files={"file": ("a.dem", payload)}).json()
    b = client.post("/api/demos", files={"file": ("b.dem", payload)}).json()
    assert a["match_id"] == b["match_id"] and b["status"] == "parsed"
    assert len(client.calls) == 1


def test_failed_parse_is_reported_and_file_deleted(client):
    r = client.post("/api/demos", files={"file": ("bad.dem", DEMO_MAGIC + b"BROKEN")}).json()
    d = client.get(f"/api/matches/{r['match_id']}").json()
    assert d["status"] == "failed" and "corrupt demo" in d["error"]
    assert d["players"] == [] and d["teams"] == []
    assert list((client.data_dir / "uploads").iterdir()) == []


def test_rejects_bad_uploads(client):
    assert client.post("/api/demos", files={"file": ("x.txt", b"hello")}).status_code == 400
    assert client.post("/api/demos", files={"file": ("x.dem", b"HL2DEMO\x00old")}).status_code == 400
    assert client.post("/api/demos", files={"file": ("x.dem", b"")}).status_code == 400
    assert client.get("/api/matches").json() == []


def test_404(client):
    assert client.get("/api/matches/123").status_code == 404
    assert client.get("/api/matches/123/kills").status_code == 404
