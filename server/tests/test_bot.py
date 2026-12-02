"""Telegram bot against a fake Bot API server (no real token / network)."""

from __future__ import annotations

import asyncio
import time

import pytest
from aiohttp.test_utils import TestServer
from aiogram.types import Update
from fastapi.testclient import TestClient

from tests.fake_telegram import FakeTelegram
from tests.test_clips import AUTH, _clear_caches, app_env, tiny_mp4, upload  # noqa: F401 (fixture)


@pytest.fixture
def env(app_env, monkeypatch):
    from csdemo.api import main

    with TestClient(main.create_app()) as c:
        c.data_dir = app_env / "data"
        yield c


def _update(chat_id: int, text: str) -> Update:
    return Update.model_validate(
        {
            "update_id": 1,
            "message": {
                "message_id": 1,
                "date": int(time.time()),
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": chat_id, "is_bot": False, "first_name": "Owner", "username": "owner"},
                "text": text,
                "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}],
            },
        }
    )


async def _run_bot_flow(base: str, client, tmp_path, monkeypatch, limit_mb=None):
    from csdemo.bot import config as bot_config
    from csdemo.bot.core import make_bot, make_dispatcher, notify_clip

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TEST")
    monkeypatch.setenv("TELEGRAM_API_BASE", base)
    if limit_mb is not None:
        monkeypatch.setenv("TELEGRAM_UPLOAD_LIMIT_MB", str(limit_mb))
    bot_config.get_bot_settings.cache_clear()
    bot, dp = make_bot(), make_dispatcher()
    try:
        # web: user asks for a one-time code; telegram: /start <code>
        code = client.post("/api/telegram/link-code").json()["code"]
        await dp.feed_update(bot, _update(555, "/start WRONG123"))
        await dp.feed_update(bot, _update(555, f"/start {code}"))
        await dp.feed_update(bot, _update(555, f"/start {code}"))  # one-time
        assert client.get("/api/telegram/status").json()["linked"] is True

        mid = upload(client)
        hid = client.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
        cid = client.post(f"/api/highlights/{hid}/clip").json()["id"]
        client.post("/api/internal/recorder/claim", json={"clip_id": cid, "recorder_id": "r"}, headers=AUTH)
        mp4 = tiny_mp4(tmp_path / "x.mp4")
        client.put(f"/api/internal/clips/{cid}/file?duration_s=1&width=320&height=180", content=mp4.read_bytes(), headers=AUTH)
        result = await notify_clip({"bot": bot}, cid)
        await dp.feed_update(bot, _update(555, "/clips"))
        await dp.feed_update(bot, _update(777, "/clips"))  # unlinked chat
        return cid, result, mp4.stat().st_size
    finally:
        await bot.session.close()
        bot_config.get_bot_settings.cache_clear()


def test_link_notify_and_clips(env, tmp_path, monkeypatch):
    fake = FakeTelegram()

    async def go():
        server = TestServer(fake.app())
        await server.start_server()
        try:
            return await _run_bot_flow(str(server.make_url("")).rstrip("/"), env, tmp_path, monkeypatch)
        finally:
            await server.close()

    cid, result, size = asyncio.run(go())
    assert result == "sent"
    texts = [c["params"].get("text", "") for c in fake.calls if c["method"] == "sendMessage"]
    assert "noto'g'ri" in texts[0] and "Ulandi" in texts[1] and "noto'g'ri" in texts[2]
    videos = [c for c in fake.calls if c["method"] == "sendVideo"]
    assert len(videos) == 1
    v = videos[0]
    assert v["params"]["chat_id"] == "555" and "Klip tayyor" in v["params"]["caption"]
    attached = v["params"]["video"].removeprefix("attach://")
    f = v["files"][attached]
    assert f["size"] == size and bytes.fromhex(f["head"])[4:8] == b"ftyp" and f["filename"].endswith(".mp4")
    assert "Oxirgi kliplar" in texts[3] and f"#{cid}" in texts[3] and "tayyor" in texts[3]
    assert "ulanmagan" in texts[4]
    assert env.get(f"/api/clips/{cid}").json()["notified_at"] is not None


def test_too_big_for_cloud_api_sends_link(env, tmp_path, monkeypatch):
    fake = FakeTelegram()
    monkeypatch.setenv("CSDEMO_PUBLIC_URL", "https://cs.example.com")

    async def go():
        server = TestServer(fake.app())
        await server.start_server()
        try:
            return await _run_bot_flow(str(server.make_url("")).rstrip("/"), env, tmp_path, monkeypatch, limit_mb=0)
        finally:
            await server.close()

    _, result, _ = asyncio.run(go())
    assert result == "too-big"
    assert not [c for c in fake.calls if c["method"] == "sendVideo"]
    assert any("juda katta" in c["params"].get("text", "") for c in fake.calls)


def test_upload_limit_defaults():
    from csdemo.bot.config import BotSettings

    assert BotSettings(telegram_api_base="https://api.telegram.org").upload_limit_bytes == 50 * 1024 * 1024
    local = BotSettings(telegram_api_base="http://telegram-bot-api:8081")
    assert local.is_local_api and local.upload_limit_bytes == 2000 * 1024 * 1024
    _clear_caches()
