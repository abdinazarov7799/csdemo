"""Import API tests: mocked Steam Web API + steam-gc + demo CDN over real local HTTP,
SQLite DB and a stubbed parser."""

import bz2
import gzip

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from csdemo.decompress import DEMO_MAGIC
from csdemo.importer import sharecode
from tests.mock_steam import MockSteam
from tests.test_api import fake_match

STEAMID = "76561198000000001"
FRIEND = "76561198000000002"
CODES = [sharecode.encode(3_000_000_000 + i, 4_000_000_000 + i, 1000 + i) for i in range(6)]


def demo_bytes(i: int) -> bytes:
    return bz2.compress(DEMO_MAGIC + f"demo-{i}".encode() * 100)


@pytest.fixture
def env(tmp_path, monkeypatch):
    with MockSteam() as mock:
        monkeypatch.setenv("CSDEMO_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
        monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
        monkeypatch.setenv("CSDEMO_SECRET_KEY", "test-secret-key-0123456789")
        monkeypatch.setenv("STEAM_WEB_API_KEY", mock.api_key)
        monkeypatch.setenv("CSDEMO_STEAM_WEB_API_URL", mock.base)
        monkeypatch.setenv("CSDEMO_STEAM_GC_URL", mock.base)
        monkeypatch.setenv("CSDEMO_STEAM_POLL_MINUTES", "0")
        monkeypatch.setenv("CSDEMO_STEAM_API_DELAY_S", "0")
        monkeypatch.setenv("CSDEMO_IMPORT_EXTRA_HOSTS", f"127.0.0.1:{mock.port}")
        from csdemo.api import config, db, ingest, main, parse_queue
        from csdemo.importer import api as iapi
        from csdemo.importer import config as icfg
        from csdemo.importer import service

        caches = (config.get_settings, db.get_engine, db.get_sessionmaker, icfg.get_import_settings)
        for f in caches:
            f.cache_clear()
        monkeypatch.setattr(ingest, "parse_demo", lambda path: fake_match())
        # run downloads / parses inline so tests are deterministic
        monkeypatch.setattr(service, "submit", lambda fn, *a: service._guard(fn, *a))
        monkeypatch.setattr(parse_queue, "enqueue_parse", lambda mid: ingest.process_match(mid))

        class SyncThread:
            def __init__(self, target, args=(), **kw):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        monkeypatch.setattr(iapi.threading, "Thread", SyncThread)
        for i, code in enumerate(CODES):
            dec = sharecode.decode(code)
            path = f"/730/{dec.match_id:021d}_{1000 + i}.dem.bz2"
            mock.files[path] = demo_bytes(i)
            mock.gc_matches[code] = {
                "share_code": code,
                "match_id": str(dec.match_id),
                "match_time": 1764600000 + i,
                "demo_url": mock.base + path,
                "game_type": "premier",
                "team_scores": [13, 7],
            }
        mock.chain = {CODES[0]: CODES[1], CODES[1]: CODES[2]}
        with TestClient(main.create_app()) as c:
            c.mock = mock
            c.service = service
            yield c
        for f in caches:
            f.cache_clear()


def setup_steam(c, code=CODES[0]):
    r = c.put("/api/me/steam-import", json={"steamid": STEAMID, "auth_code": c.mock.auth_code, "share_code": code})
    assert r.status_code == 200, r.text
    return r.json()


def test_settings_validation_and_encryption(env):
    c = env
    s = c.get("/api/me/steam-import").json()
    assert s["auth_code_set"] is False and s["server"] == {"steam_web_api_key": True, "secret_key": True}
    assert c.put("/api/me/steam-import", json={"steamid": "123"}).status_code == 422
    assert c.put("/api/me/steam-import", json={"auth_code": "nope"}).status_code == 422
    assert c.put("/api/me/steam-import", json={"share_code": "CSGO-xxxx"}).status_code == 422
    s = setup_steam(c)
    assert s["auth_code_set"] and s["auth_code_hint"] == "ABCD-…-WXYZ" and s["last_share_code"] == CODES[0]
    assert "12345" not in str(s)
    from csdemo.api.db import get_sessionmaker
    from csdemo.importer.models import SteamImportSettings

    with get_sessionmaker()() as s:
        row = s.scalars(select(SteamImportSettings)).one()
        assert c.mock.auth_code not in row.auth_code_enc and row.import_known_code


def test_secret_key_required(env, monkeypatch):
    from csdemo.importer import config as icfg

    monkeypatch.setenv("CSDEMO_SECRET_KEY", "")
    icfg.get_import_settings.cache_clear()
    r = env.put("/api/me/steam-import", json={"auth_code": "ABCD-12345-WXYZ"})
    assert r.status_code == 503 and "CSDEMO_SECRET_KEY" in r.json()["detail"]


def test_steam_check_imports_chain_and_dedupes(env):
    c = env
    setup_steam(c)
    assert c.post("/api/me/steam-import/check").status_code == 202
    s = c.get("/api/me/steam-import").json()
    assert s["last_error"] is None and s["last_share_code"] == CODES[2] and s["last_checked_at"]
    jobs = c.get("/api/imports").json()
    assert sorted(j["share_code"] for j in jobs) == sorted(CODES[:3])
    assert {j["status"] for j in jobs} == {"queued"} and all(j["match_id"] for j in jobs)
    assert jobs[0]["meta"]["game_type"] == "premier"
    matches = c.get("/api/matches").json()
    assert len(matches) == 3 and {m["status"] for m in matches} == {"parsed"}
    assert all(m["played_at"] for m in matches)  # from the GC match time
    assert not list((c.data_dir if hasattr(c, "data_dir") else c.service.get_settings().upload_dir).glob("*"))

    # nothing new
    resolves = sum(1 for r in c.mock.requests if r == ("POST", "/v1/resolve"))
    c.post("/api/me/steam-import/check")
    assert sum(1 for r in c.mock.requests if r == ("POST", "/v1/resolve")) == resolves

    # a friend's chain shares match 2 and adds match 3: match 2 is not downloaded twice
    from csdemo.api.db import get_sessionmaker
    from csdemo.importer import crypto
    from csdemo.importer.models import SteamImportSettings

    with get_sessionmaker()() as s:
        s.add(SteamImportSettings(owner=FRIEND, steamid=FRIEND, auth_code_enc=crypto.encrypt(c.mock.auth_code),
                                  last_share_code=CODES[1], import_known_code=False, enabled=True))  # fmt: skip
        s.commit()
    c.mock.chain[CODES[2]] = CODES[3]
    res = c.service.check_steam_user(FRIEND)
    assert res["ok"] and res["skipped"] == 1 and res["imported"] == 1
    assert len(c.get("/api/matches").json()) == 4


def test_gc_not_configured_keeps_share_code_and_retries(env):
    c = env
    c.mock.gc_configured = False
    setup_steam(c)
    c.post("/api/me/steam-import/check")
    s = c.get("/api/me/steam-import").json()
    assert "not configured" in s["last_error"] and s["last_share_code"] == CODES[0]
    jobs = c.get("/api/imports").json()
    assert len(jobs) == 1 and jobs[0]["status"] == "failed"
    status = c.get("/api/me/steam-import/status").json()
    assert status["configured"] is False

    c.mock.gc_configured = True
    c.post("/api/me/steam-import/check")
    s = c.get("/api/me/steam-import").json()
    assert s["last_error"] is None and s["last_share_code"] == CODES[2]
    assert [j["status"] for j in c.get("/api/imports").json()] == ["queued"] * 3


@pytest.mark.parametrize("status,needle", [(412, "412"), (429, "rate limit")])
def test_steam_api_errors(env, status, needle):
    c = env
    setup_steam(c)
    c.mock.api_status_override = status
    c.post("/api/me/steam-import/check")
    s = c.get("/api/me/steam-import").json()
    assert needle in s["last_error"]
    # the user-supplied code itself was still imported
    assert [j["share_code"] for j in c.get("/api/imports").json()] == [CODES[0]]


def test_wrong_auth_code(env):
    c = env
    setup_steam(c)
    c.put("/api/me/steam-import", json={"auth_code": "ZZZZ-99999-ZZZZ"})
    c.post("/api/me/steam-import/check")
    assert "403" in c.get("/api/me/steam-import").json()["last_error"]


def test_check_requires_setup(env):
    assert env.post("/api/me/steam-import/check").status_code == 409


def test_expired_demo(env):
    c = env
    dec = sharecode.decode(CODES[5])
    c.mock.files.pop(f"/730/{dec.match_id:021d}_1005.dem.bz2")
    r = c.post("/api/imports/sharecode", json={"share_code": CODES[5]})
    assert r.status_code == 202
    job = c.get("/api/imports").json()[0]
    assert job["status"] == "failed" and "no longer available" in job["error"]


def test_sharecode_paste_and_dedupe(env):
    c = env
    r = c.post("/api/imports/sharecode", json={"share_code": f"steam://rungame/730/1/+csgo_download_match%20{CODES[4]}"})
    assert r.status_code == 202 and r.json()["created"]
    job = c.get("/api/imports").json()[0]
    assert job["status"] == "queued" and job["share_code"] == CODES[4]
    assert c.get(f"/api/matches/{job['match_id']}").json()["status"] == "parsed"
    r = c.post("/api/imports/sharecode", json={"share_code": CODES[4]})
    assert r.json()["created"] is False
    assert c.post("/api/imports/sharecode", json={"share_code": "bad"}).status_code == 422


def test_url_import_with_token(env):
    c = env
    c.mock.files["/cs2/1-abc.dem.gz"] = gzip.compress(DEMO_MAGIC + b"faceit" * 50)
    url = f"{c.mock.base}/cs2/1-abc.dem.gz?X-Amz-Signature=secret"
    fid = "1-0123abcd-0123-4567-89ab-0123456789ab"

    assert c.post("/api/imports/url", json={"url": url}, headers={"Authorization": "Bearer nope"}).status_code == 401
    tok = c.post("/api/me/tokens", json={"name": "chrome"}).json()
    assert tok["token"].startswith("csd_")
    h = {"Authorization": f"Bearer {tok['token']}"}
    # phase 2: with CSDEMO_AUTH_DISABLED the dev user has a SteamID (not "local")
    me = c.get("/api/auth/me").json()["steamid"]
    assert c.get("/api/me/token-check", headers=h).json() == {"ok": True, "owner": me}
    assert c.get("/api/me/token-check", headers={"Authorization": "Bearer x"}).status_code == 401
    r = c.post("/api/imports/url", json={"url": url, "source": "faceit", "faceit_match_id": fid}, headers=h)
    assert r.status_code == 202, r.text
    job = r.json()["job"]
    assert job["source"] == "faceit" and "secret" not in (job["url"] or "")
    job = c.get("/api/imports").json()[0]
    assert job["status"] == "queued" and job["external_id"] == fid
    assert c.get(f"/api/matches/{job['match_id']}").json()["status"] == "parsed"
    # same FACEIT match again -> not re-imported
    r = c.post("/api/imports/url", json={"url": url, "source": "faceit", "faceit_match_id": fid}, headers=h)
    assert r.json()["created"] is False

    toks = c.get("/api/me/tokens").json()
    assert len(toks) == 1 and toks[0]["last_used_at"] and "token" not in toks[0]
    assert c.delete(f"/api/me/tokens/{toks[0]['id']}").status_code == 204
    assert c.post("/api/imports/url", json={"url": url}, headers=h).status_code == 401


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:1/x.dem", "http://localhost/x", "https://evil.example.com/cs2/x.dem.zst", "file:///etc/passwd"]
)
def test_url_import_ssrf_guard(env, url):
    r = env.post("/api/imports/url", json={"url": url})
    assert r.status_code == 400


def test_url_import_not_a_demo(env):
    c = env
    c.mock.files["/730/9_9.dem.bz2"] = b"<html>nope</html>"
    c.post("/api/imports/url", json={"url": f"{c.mock.base}/730/9_9.dem.bz2"})
    job = c.get("/api/imports").json()[0]
    assert job["status"] == "failed" and "not a CS2 demo" in job["error"]
    assert c.get("/api/matches").json() == []
