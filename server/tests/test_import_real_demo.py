"""End to end with a real demo: share code -> mocked Web API + steam-gc -> .dem.bz2 served
by a local "Valve CDN" that drops connections -> download with resume -> real parser."""

import bz2
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from csdemo.importer import sharecode
from tests.mock_steam import MockSteam

DEMO = Path(os.environ.get("CSDEMO_TEST_DEMOS", "/nonexistent")) / "laihoe_test_demo.dem"
pytestmark = pytest.mark.skipif(not DEMO.is_file(), reason="real test demo not available")


def test_real_demo_import_via_steam_poller(tmp_path, monkeypatch):
    payload = bz2.compress(DEMO.read_bytes(), compresslevel=1)
    with MockSteam() as mock:
        monkeypatch.setenv("CSDEMO_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
        monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
        monkeypatch.setenv("CSDEMO_SECRET_KEY", "k" * 32)
        monkeypatch.setenv("STEAM_WEB_API_KEY", mock.api_key)
        monkeypatch.setenv("CSDEMO_STEAM_WEB_API_URL", mock.base)
        monkeypatch.setenv("CSDEMO_STEAM_GC_URL", mock.base)
        monkeypatch.setenv("CSDEMO_STEAM_POLL_MINUTES", "0")
        monkeypatch.setenv("CSDEMO_STEAM_API_DELAY_S", "0")
        monkeypatch.setenv("CSDEMO_IMPORT_EXTRA_HOSTS", f"127.0.0.1:{mock.port}")
        from csdemo.api import config, db, main
        from csdemo.importer import config as icfg
        from csdemo.importer import service

        caches = (config.get_settings, db.get_engine, db.get_sessionmaker, icfg.get_import_settings)
        for f in caches:
            f.cache_clear()
        known = sharecode.encode(3638895521671676000, 3638901437266296000, 1100)
        new = sharecode.encode(3638895521671676017, 3638901437266296867, 1102)
        path = "/730/003638895521671676017_1102521424.dem.bz2"
        mock.files[path] = payload
        mock.drop_every = 8_400_000  # Valve's CDN cuts connections every ~8.4 MB
        mock.chain = {known: new}
        mock.gc_matches[new] = {"share_code": new, "match_id": "3638895521671676017", "match_time": 1764600000,
                                "demo_url": mock.base + path, "game_type": "premier"}  # fmt: skip
        with TestClient(main.create_app()) as c:
            r = c.put("/api/me/steam-import",
                      json={"steamid": "76561198000000001", "auth_code": mock.auth_code, "share_code": known})  # fmt: skip
            assert r.status_code == 200
            # the user's own known code is "already played" here: mark it imported
            from csdemo.api.db import get_sessionmaker
            from csdemo.importer.models import SteamImportSettings

            with get_sessionmaker()() as s:
                s.query(SteamImportSettings).update({"import_known_code": False})
                s.commit()
            owner = c.get("/api/auth/me").json()["steamid"]  # phase 2 dev user (auth disabled)
            res = service.check_steam_user(owner)  # the poller's per-user job
            assert res == {"ok": True, "new_codes": 1, "imported": 1, "skipped": 0, "failed": 0, "error": None}
            job = c.get("/api/imports").json()[0]
            assert job["bytes_downloaded"] == len(payload)
            # wait for the background parse (real parser)
            service_parse = __import__("csdemo.api.parse_queue", fromlist=["x"])
            service_parse._executor.submit(lambda: None).result(timeout=600)
            m = c.get(f"/api/matches/{job['match_id']}").json()
            assert m["status"] == "parsed", m.get("error")
            assert m["rounds_total"] >= 10 and len(m["players"]) >= 10
            assert c.get("/api/matches").json()[0]["played_at"].startswith("2025-12-01")
            assert list((tmp_path / "data" / "uploads").iterdir()) == []
        for f in caches:
            f.cache_clear()
