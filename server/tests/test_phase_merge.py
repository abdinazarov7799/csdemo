"""Glue between phase 2 (queue, Steam login) and phases 3/4 (import, analytics)."""

from __future__ import annotations

import asyncio

from tests.test_clips import (  # noqa: F401  (fixtures)
    _clear_caches,
    _login,
    app_env,
    auth_client,
)


def test_api_token_with_steam_login(auth_client, monkeypatch):
    c = auth_client
    assert c.get("/api/me/token-check").status_code == 401  # no cookie, no token
    _login(c, monkeypatch, "76561198000000002")
    tok = c.post("/api/me/tokens", json={"name": "chrome"}).json()["token"]
    c.cookies.clear()
    h = {"Authorization": f"Bearer {tok}"}
    # the browser extension: Bearer token only, no session cookie
    assert c.get("/api/me/token-check", headers=h).json() == {"ok": True, "owner": "76561198000000002"}
    assert c.get("/api/me/token-check", headers={"Authorization": "Bearer csd_nope"}).status_code == 401
    # owner removed from the allowlist -> the token stops working too
    monkeypatch.setenv("CSDEMO_ALLOWED_STEAMIDS", "76561198000000001")
    _clear_caches()
    assert c.get("/api/me/token-check", headers=h).status_code == 401


def test_parse_queue_uses_arq_when_redis_configured(monkeypatch):
    from csdemo import queue
    from csdemo.api import parse_queue

    sent = []

    async def fake_enqueue(mid):
        sent.append(mid)

    monkeypatch.setattr(queue, "enabled", lambda: True)
    monkeypatch.setattr(queue, "enqueue_parse_once", fake_enqueue)
    assert parse_queue.enqueue_parse(7) is None  # sync caller (download thread)

    async def from_loop():  # also safe when called on an event-loop thread
        parse_queue.enqueue_parse(8)

    asyncio.run(from_loop())
    assert sent == [7, 8]


def test_steam_poll_cron_runs_once_per_interval(monkeypatch):
    from csdemo import worker
    from csdemo.importer import config as icfg

    class FakeRedis:
        def __init__(self):
            self.keys = {}

        async def set(self, key, value, ex=None, nx=False):
            if nx and key in self.keys:
                return None
            self.keys[key] = ex
            return True

    calls = []
    monkeypatch.setattr(worker.importer, "poll_once", lambda: calls.append(1) or [])
    monkeypatch.setenv("CSDEMO_STEAM_POLL_MINUTES", "10")
    icfg.get_import_settings.cache_clear()
    ctx = {"redis": FakeRedis()}
    try:
        assert asyncio.run(worker.steam_poll(ctx)) == []
        assert asyncio.run(worker.steam_poll(ctx)) is None  # within the interval: skipped
        assert calls == [1] and ctx["redis"].keys[worker.STEAM_POLL_KEY] == 600
        monkeypatch.setenv("CSDEMO_STEAM_POLL_MINUTES", "0")
        icfg.get_import_settings.cache_clear()
        assert asyncio.run(worker.steam_poll({"redis": FakeRedis()})) is None and calls == [1]
    finally:
        icfg.get_import_settings.cache_clear()


def test_poller_thread_only_without_queue(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from csdemo import queue
    from csdemo.api import main
    from csdemo.importer import service

    started = []
    monkeypatch.setattr(service.poller, "start", lambda: started.append(1))
    with TestClient(main.create_app()):
        pass
    assert started == [1]
    monkeypatch.setattr(queue, "enabled", lambda: True)

    async def no_resume(mid):  # lifespan re-enqueues pending matches
        pass

    monkeypatch.setattr(queue, "enqueue_parse", no_resume)
    with TestClient(main.create_app()):
        pass
    assert started == [1]  # the worker's cron job polls instead
