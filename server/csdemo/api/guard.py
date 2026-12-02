"""Request-body guard (ASGI middleware): authenticate and cap sizes BEFORE the body is read.

FastAPI parses multipart/JSON bodies before it runs dependencies such as
``current_user``, so without this an anonymous client could make the server
spool gigabytes to disk and only then get its 401. For every /api request with
a body this middleware

* rejects it at once when the declared Content-Length is above the route's cap,
* for upload routes, checks the session cookie first (401 without reading a byte),
* counts the bytes while they stream in and answers 413 as soon as the cap is
  passed (also for chunked bodies without Content-Length).

The recorder API (/api/internal/) authenticates with its own bearer token in a
router dependency and streams the body itself; it only gets the size cap of
the clip upload.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from fastapi import HTTPException
from starlette.requests import Request

from .auth import current_user
from .config import get_settings

MB = 1024 * 1024
SLACK = 256 * 1024  # multipart framing / headers on top of the file itself
DEFAULT_LIMIT = 2 * MB  # JSON bodies of ordinary API calls


@dataclass(frozen=True)
class Rule:
    method: str
    pattern: re.Pattern
    auth: bool
    limit: str  # name of a callable below


def _limit(name: str) -> int:
    s = get_settings()
    return {
        "demo": s.max_upload_mb * MB + SLACK,
        "music": s.music_max_mb * MB + SLACK,
        "chunk": s.tus_chunk_mb * MB,
        "clip": s.max_clip_upload_mb * MB,
        "small": 64 * 1024,
    }[name]


RULES = [
    Rule("POST", re.compile(r"^/api/demos/?$"), True, "demo"),
    Rule("POST", re.compile(r"^/api/montage/music/?$"), True, "music"),
    Rule("PATCH", re.compile(r"^/api/uploads/[^/]+$"), True, "chunk"),
    Rule("POST", re.compile(r"^/api/uploads/?$"), True, "small"),
    Rule("PUT", re.compile(r"^/api/internal/clips/\d+/file$"), False, "clip"),
]


class _TooLarge(Exception):
    pass


class UploadGuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        clen_raw = headers.get("content-length")
        chunked = "chunked" in headers.get("transfer-encoding", "").lower()
        try:
            clen = int(clen_raw) if clen_raw is not None else None
        except ValueError:
            return await _reply(send, 400, "invalid Content-Length")
        if not chunked and not clen:
            return await self.app(scope, receive, send)  # no body

        rule = next((r for r in RULES if r.method == scope["method"] and r.pattern.match(scope["path"])), None)
        limit = _limit(rule.limit) if rule else DEFAULT_LIMIT
        if rule is not None and rule.auth:
            try:
                await current_user(Request(scope))
            except HTTPException as e:
                return await _reply(send, e.status_code, e.detail)
        if clen is not None and clen > limit:
            return await _reply(send, 413, f"request body larger than {limit // MB or 1} MB")

        received = 0
        exceeded = False
        started = False

        async def limited_receive():
            nonlocal received, exceeded
            if exceeded:
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg["type"] == "http.request":
                received += len(msg.get("body", b""))
                if received > limit:
                    exceeded = True
                    # The app sees a disconnect (its cleanup paths run); we answer 413.
                    return {"type": "http.disconnect"}
            return msg

        async def tracking_send(msg):
            nonlocal started
            if msg["type"] == "http.response.start":
                if exceeded:
                    raise _TooLarge()
                started = True
            await send(msg)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except Exception:
            if exceeded and not started:
                return await _reply(send, 413, f"request body larger than {limit // MB or 1} MB")
            raise
        if exceeded and not started:
            await _reply(send, 413, f"request body larger than {limit // MB or 1} MB")


async def _reply(send, status: int, detail) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({
        "type": "http.response.start", "status": status,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close")],
    })  # fmt: skip
    await send({"type": "http.response.body", "body": body})
