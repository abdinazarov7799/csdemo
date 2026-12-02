"""A tiny fake Telegram Bot API server (aiohttp) for tests and the Linux end-to-end run.

Point the bot at it with TELEGRAM_API_BASE=http://127.0.0.1:<port>. It records
every call; ``GET /_calls`` returns them as JSON and ``POST /_updates`` queues an
update for getUpdates (to simulate a user typing a command).

    python -m tests.fake_telegram --port 8181
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import time

from aiohttp import web

BOT_USER = {"id": 4242, "is_bot": True, "first_name": "csdemo", "username": "csdemo_test_bot"}
# getMe returns the full bot info (Bot API 10.x); aiogram validates all of these.
BOT_FULL_INFO = {
    **BOT_USER,
    **dict.fromkeys(
        ["can_join_groups", "can_read_all_group_messages", "supports_guest_queries", "supports_inline_queries",
         "needs_inline_query_location", "can_connect_to_business", "has_main_web_app", "has_topics_enabled",
         "allows_users_to_create_topics", "has_topic_sidebar", "can_manage_bots", "supports_join_request_queries"],
        False,
    ),
}  # fmt: skip


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.updates: list[dict] = []
        self._update_id = itertools.count(1)
        self._msg_id = itertools.count(100)
        self.new_update = asyncio.Event()

    def app(self) -> web.Application:
        app = web.Application(client_max_size=4 * 1024**3)
        app.router.add_route("*", "/bot{token}/{method}", self.handle)
        app.router.add_get("/_calls", self.get_calls)
        app.router.add_post("/_updates", self.post_update)
        return app

    def queue_message(self, chat_id: int, text: str, username: str = "owner") -> None:
        uid = next(self._update_id)
        self.updates.append(
            {
                "update_id": uid,
                "message": {
                    "message_id": next(self._msg_id),
                    "date": int(time.time()),
                    "chat": {"id": chat_id, "type": "private", "username": username},
                    "from": {"id": chat_id, "is_bot": False, "first_name": username, "username": username},
                    "text": text,
                    "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
                    if text.startswith("/")
                    else [],
                },
            }
        )
        self.new_update.set()

    async def post_update(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.queue_message(int(body["chat_id"]), body["text"], body.get("username", "owner"))
        return web.json_response({"ok": True})

    async def get_calls(self, request: web.Request) -> web.Response:
        return web.json_response(self.calls)

    async def handle(self, request: web.Request) -> web.Response:
        method = request.match_info["method"]
        params: dict = {}
        files: dict = {}
        if request.content_type.startswith("multipart/"):
            reader = await request.multipart()
            async for part in reader:
                data = await part.read()
                if part.filename:
                    files[part.name] = {"filename": part.filename, "size": len(data), "head": data[:12].hex()}
                else:
                    params[part.name] = data.decode()
        elif request.can_read_body:
            if request.content_type == "application/json":
                params = await request.json()
            else:
                params = dict(await request.post())
        self.calls.append({"method": method, "params": params, "files": files})

        if method == "getMe":
            return web.json_response({"ok": True, "result": BOT_FULL_INFO})
        if method in ("deleteWebhook", "close", "logOut", "setMyCommands"):
            return web.json_response({"ok": True, "result": True})
        if method == "getUpdates":
            offset = int(params.get("offset") or 0)
            pending = [u for u in self.updates if u["update_id"] >= offset]
            if not pending:
                self.new_update.clear()
                try:
                    await asyncio.wait_for(self.new_update.wait(), timeout=min(float(params.get("timeout") or 0), 2.0))
                except asyncio.TimeoutError:
                    pass
                pending = [u for u in self.updates if u["update_id"] >= offset]
            return web.json_response({"ok": True, "result": pending})
        if method in ("sendMessage", "sendVideo", "sendDocument"):
            chat_id = int(params.get("chat_id", 0))
            result = {
                "message_id": next(self._msg_id),
                "date": int(time.time()),
                "chat": {"id": chat_id, "type": "private"},
                "from": BOT_USER,
            }
            if method == "sendMessage":
                result["text"] = params.get("text", "")
            if method == "sendVideo":
                result["video"] = {
                    "file_id": "vid1",
                    "file_unique_id": "u1",
                    "width": int(params.get("width") or 0),
                    "height": int(params.get("height") or 0),
                    "duration": int(params.get("duration") or 0),
                }
                result["caption"] = params.get("caption")
            return web.json_response({"ok": True, "result": result})
        return web.json_response({"ok": False, "error_code": 404, "description": f"fake: {method} not implemented"}, status=404)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8181)
    ap.add_argument("--log", default=None, help="write calls as JSON to this file on every call")
    args = ap.parse_args()
    fake = FakeTelegram()
    if args.log:
        orig = fake.handle

        async def logged(request):
            resp = await orig(request)
            with open(args.log, "w") as f:
                json.dump(fake.calls, f)
            return resp

        fake.handle = logged  # type: ignore[method-assign]
    web.run_app(fake.app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
