"""Local mock of the Steam Web API, the steam-gc service and Valve's replay CDN.

One threaded HTTP server plays all three roles so import flows can be tested
end to end over real HTTP without a Steam account.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class MockSteam:
    def __init__(self) -> None:
        self.chain: dict[str, str] = {}  # knowncode -> nextcode
        self.auth_code = "ABCD-12345-WXYZ"
        self.api_key = "testkey"
        self.api_status_override: int | None = None
        self.gc_configured = True
        self.gc_matches: dict[str, dict] = {}  # share code -> resolve response
        self.files: dict[str, bytes] = {}  # path -> body
        self.drop_every: int | None = None  # close the connection after N bytes (Valve-like)
        self.requests: list[tuple[str, str]] = []
        self.gc_token = ""
        handler = self._handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def _handler(self):
        mock = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _json(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                u = urlsplit(self.path)
                mock.requests.append(("GET", u.path))
                if u.path == "/ICSGOPlayers_730/GetNextMatchSharingCode/v1":
                    return self._next_code(parse_qs(u.query))
                if u.path == "/health":
                    return self._json(200, {"ok": True, "configured": mock.gc_configured,
                                            "state": "idle" if mock.gc_configured else "not_configured"})  # fmt: skip
                if u.path in mock.files:
                    return self._file(mock.files[u.path])
                self._json(404, {"error": "not found"})

            def do_POST(self):  # noqa: N802
                u = urlsplit(self.path)
                mock.requests.append(("POST", u.path))
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if u.path != "/v1/resolve":
                    return self._json(404, {"error": "not found"})
                if mock.gc_token and self.headers.get("Authorization") != f"Bearer {mock.gc_token}":
                    return self._json(401, {"error": "unauthorized"})
                if not mock.gc_configured:
                    return self._json(503, {"error": "not_configured", "message": "no bot credentials"})
                m = mock.gc_matches.get(body.get("share_code"))
                if m is None:
                    return self._json(404, {"error": "match_not_found", "message": "empty matchList"})
                self._json(200, m)

            def _next_code(self, q):
                if mock.api_status_override:
                    return self._json(mock.api_status_override, {})
                if q.get("key") != [mock.api_key] or q.get("steamidkey") != [mock.auth_code]:
                    return self._json(403, {})
                known = q.get("knowncode", [""])[0]
                if known not in mock.chain and known not in mock.chain.values():
                    return self._json(412, {})
                nxt = mock.chain.get(known)
                if nxt is None:
                    return self._json(202, {"result": {"nextcode": "n/a"}})
                self._json(200, {"result": {"nextcode": nxt}})

            def _file(self, data: bytes):
                start = 0
                rng = self.headers.get("Range")
                if rng:
                    m = re.match(r"bytes=(\d+)-$", rng)
                    start = int(m.group(1))
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(data)}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(data) - start))
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                end = len(data) if mock.drop_every is None else min(len(data), start + mock.drop_every)
                view = memoryview(data)
                pos = start
                while pos < end:
                    self.wfile.write(view[pos : min(end, pos + 65536)])
                    pos += 65536
                if end < len(data):
                    self.close_connection = True  # premature close, like Valve's CDN

        return H
