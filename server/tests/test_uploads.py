"""Resumable tus uploads, the upload guard (auth/size before the body) and /api/health."""

from __future__ import annotations

import base64
import gzip
import os
import tempfile
import time

import pytest
from fastapi.testclient import TestClient

from csdemo.decompress import DEMO_MAGIC
from tests.synthetic import kill, make_match, make_round

TUS = {"Tus-Resumable": "1.0.0"}


def fake_match():
    r1 = make_round(1, "CT", team1_side="CT")
    return make_match([r1], [kill(r1, 100, "a1", "b1")])


def _clear():
    from csdemo.api import config, db

    for f in (config.get_settings, db.get_engine, db.get_sessionmaker):
        f.cache_clear()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CSDEMO_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CSDEMO_TUS_CHUNK_MB", "1")
    monkeypatch.setenv("CSDEMO_MAX_UPLOAD_MB", "8")
    monkeypatch.setenv("CSDEMO_UPLOAD_MIN_FREE_MB", "0")
    monkeypatch.delenv("CSDEMO_REDIS_URL", raising=False)
    _clear()
    from csdemo.api import ingest

    monkeypatch.setattr(ingest, "parse_demo", lambda path: fake_match())
    yield tmp_path
    _clear()


@pytest.fixture
def client(env):
    from csdemo.api import main

    with TestClient(main.create_app()) as c:
        c.data_dir = env / "data"
        yield c


def _meta(name: str) -> str:
    return "filename " + base64.b64encode(name.encode()).decode()


def _create(client, length: int, name="big.dem"):
    r = client.post("/api/uploads/", headers={**TUS, "Upload-Length": str(length), "Upload-Metadata": _meta(name)})
    assert r.status_code == 201, r.text
    assert r.headers["Tus-Resumable"] == "1.0.0"
    return r.headers["Location"]


def _patch(client, loc, offset, data):
    return client.patch(loc, content=data, headers={
        **TUS, "Upload-Offset": str(offset), "Content-Type": "application/offset+octet-stream"})  # fmt: skip


def test_options_advertises_extensions(client):
    r = client.options("/api/uploads/")
    assert r.status_code == 204
    assert r.headers["Tus-Version"] == "1.0.0"
    assert set(r.headers["Tus-Extension"].split(",")) == {"creation", "termination", "expiration"}
    assert int(r.headers["Tus-Max-Size"]) == 8 * 1024 * 1024


def test_full_upload_resume_and_dedupe(client):
    payload = DEMO_MAGIC + os.urandom(2_500_000)
    loc = _create(client, len(payload))
    assert loc.startswith("/api/uploads/")
    # chunk 1
    r = _patch(client, loc, 0, payload[:1_000_000])
    assert r.status_code == 204 and r.headers["Upload-Offset"] == "1000000"
    assert "Upload-Expires" in r.headers
    # a stale offset is refused
    r = _patch(client, loc, 0, payload[:10])
    assert r.status_code == 409
    # "interrupted" chunk: only part of chunk 2 arrived; HEAD tells where to resume
    part = client.data_dir / "uploads" / "tus" / (loc.rsplit("/", 1)[1] + ".part")
    with open(part, "ab") as f:
        f.write(payload[1_000_000:1_300_000])
    h = client.head(loc, headers=TUS)
    assert h.status_code == 200 and h.headers["Upload-Offset"] == "1300000"
    assert h.headers["Upload-Length"] == str(len(payload)) and h.headers["Cache-Control"] == "no-store"
    off = 1_300_000
    while off < len(payload):
        r = _patch(client, loc, off, payload[off:off + 1_000_000])
        assert r.status_code == 204, r.text
        off = int(r.headers["Upload-Offset"])
    mid = int(r.headers["X-Csdemo-Match-Id"])
    assert r.headers["X-Csdemo-Match-Status"] == "queued"
    assert client.get(f"/api/uploads/{loc.rsplit('/', 1)[1]}").json()["match_id"] == mid
    m = client.get(f"/api/matches/{mid}").json()
    assert m["status"] == "parsed"
    # repeating the last PATCH after completion is harmless
    assert _patch(client, loc, len(payload), b"").status_code == 204
    # the same file again (multipart or tus) dedupes to the same match
    loc2 = _create(client, len(payload))
    for o in range(0, len(payload), 1_000_000):
        r = _patch(client, loc2, o, payload[o:o + 1_000_000])
    assert int(r.headers["X-Csdemo-Match-Id"]) == mid
    r = client.post("/api/demos", files={"file": ("x.dem", payload)})
    assert r.json()["match_id"] == mid
    assert list((client.data_dir / "uploads").glob("*.upload")) == []


def test_compressed_upload(client):
    payload = gzip.compress(DEMO_MAGIC + b"y" * 5000)
    loc = _create(client, len(payload), "m.dem.gz")
    r = _patch(client, loc, 0, payload)
    assert r.status_code == 204 and "X-Csdemo-Match-Id" in r.headers


def test_validation(client):
    assert client.post("/api/uploads/", headers={"Upload-Length": "10"}).status_code == 412
    r = client.post("/api/uploads/", headers={**TUS, "Upload-Length": str(9 * 1024 * 1024), "Upload-Metadata": _meta("a.dem")})
    assert r.status_code == 413
    r = client.post("/api/uploads/", headers={**TUS, "Upload-Length": "10", "Upload-Metadata": _meta("a.txt")})
    assert r.status_code == 400
    r = client.post("/api/uploads/", headers={**TUS, "Upload-Length": "0", "Upload-Metadata": _meta("a.dem")})
    assert r.status_code == 400
    loc = _create(client, 100)
    # wrong content type
    r = client.patch(loc, content=b"x", headers={**TUS, "Upload-Offset": "0", "Content-Type": "text/plain"})
    assert r.status_code == 415
    # chunk above CSDEMO_TUS_CHUNK_MB is refused by the guard before the handler
    big = _create(client, 3 * 1024 * 1024)
    r = _patch(client, big, 0, DEMO_MAGIC + b"0" * (1024 * 1024 + 10))
    assert r.status_code == 413
    # beyond Upload-Length
    r = _patch(client, loc, 0, DEMO_MAGIC + b"z" * 200)
    assert r.status_code == 400
    assert client.head(loc, headers=TUS).headers["Upload-Offset"] == "0"
    # not a demo: rejected after the first bytes, upload removed
    r = _patch(client, loc, 0, b"NOTADEMO" * 4)
    assert r.status_code == 400
    assert client.head(loc, headers=TUS).status_code == 404
    # unknown / malformed ids
    assert client.head("/api/uploads/" + "0" * 32, headers=TUS).status_code == 404
    assert client.head("/api/uploads/../../etc", headers=TUS).status_code == 404


def test_terminate(client):
    loc = _create(client, 1000)
    _patch(client, loc, 0, DEMO_MAGIC + b"a" * 100)
    r = client.delete(loc, headers=TUS)
    assert r.status_code == 204
    assert client.head(loc, headers=TUS).status_code == 404
    assert list((client.data_dir / "uploads" / "tus").iterdir()) == []


def test_open_upload_limit(client, monkeypatch):
    monkeypatch.setenv("CSDEMO_TUS_MAX_OPEN_PER_USER", "2")
    from csdemo.api import config

    config.get_settings.cache_clear()
    _create(client, 10)
    _create(client, 10)
    r = client.post("/api/uploads/", headers={**TUS, "Upload-Length": "10", "Upload-Metadata": _meta("a.dem")})
    assert r.status_code == 429


def test_cleanup_stale_uploads(client):
    from csdemo.api.uploads import cleanup_stale_uploads

    loc = _create(client, 1000)
    _patch(client, loc, 0, DEMO_MAGIC + b"a" * 10)
    fresh = _create(client, 1000)
    uid = loc.rsplit("/", 1)[1]
    tus = client.data_dir / "uploads" / "tus"
    old = time.time() - 25 * 3600
    for p in tus.glob(f"{uid}.*"):
        os.utime(p, (old, old))
    (tus / ("f" * 32 + ".part")).write_bytes(b"orphan")
    os.utime(tus / ("f" * 32 + ".part"), (old, old))
    assert cleanup_stale_uploads() == 2
    assert not list(tus.glob(f"{uid}.*"))
    assert client.head(fresh, headers=TUS).status_code == 200


# ----------------------------------------------------------------------------- guard


@pytest.fixture
def authed_client(env, monkeypatch):
    monkeypatch.setenv("CSDEMO_AUTH_DISABLED", "false")
    monkeypatch.setenv("CSDEMO_SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("CSDEMO_PUBLIC_URL", "https://cs.example.com")  # required when login is enabled
    monkeypatch.setenv("CSDEMO_ADMIN_STEAMID", "76561198000000001")
    _clear()
    from csdemo.api import main

    with TestClient(main.create_app()) as c:
        c.data_dir = env / "data"
        yield c


def _tmp_bytes() -> int:
    total = 0
    for root, _, files in os.walk(tempfile.gettempdir()):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def test_anonymous_big_upload_rejected_before_body(authed_client, monkeypatch):
    monkeypatch.setenv("CSDEMO_MAX_UPLOAD_MB", "200")
    from csdemo.api import config

    config.get_settings.cache_clear()
    sent = 0

    def body():
        nonlocal sent
        chunk = b"\0" * (1024 * 1024)
        for _ in range(50):
            sent += len(chunk)
            yield chunk

    before = _tmp_bytes()
    # chunked transfer (no Content-Length): the guard must answer before reading it
    r = authed_client.post("/api/demos", content=body(),
                           headers={"Content-Type": "multipart/form-data; boundary=x"})  # fmt: skip
    assert r.status_code == 401
    assert _tmp_bytes() - before < 5 * 1024 * 1024
    assert not (authed_client.data_dir / "uploads").exists() or not any((authed_client.data_dir / "uploads").iterdir())
    # with Content-Length too (the usual browser case)
    r = authed_client.post("/api/demos", files={"file": ("a.dem", b"\0" * (50 * 1024 * 1024))})
    assert r.status_code == 401
    assert _tmp_bytes() - before < 5 * 1024 * 1024
    # music and tus are guarded the same way
    assert authed_client.post("/api/montage/music", files={"file": ("a.mp3", b"\0" * 1024)}).status_code == 401
    r = authed_client.post("/api/uploads/", headers={**TUS, "Upload-Length": "10", "Upload-Metadata": _meta("a.dem")})
    assert r.status_code == 401
    r = authed_client.patch("/api/uploads/" + "a" * 32, content=b"x" * 100,
                            headers={**TUS, "Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"})  # fmt: skip
    assert r.status_code == 401


def test_logged_in_size_cap_while_streaming(authed_client):
    from csdemo.api.auth import SESSION_COOKIE, make_session

    authed_client.cookies.set(SESSION_COOKIE, make_session("76561198000000001"))
    # declared too large -> 413 at once
    r = authed_client.post("/api/demos", files={"file": ("a.dem", DEMO_MAGIC + b"\0" * (9 * 1024 * 1024))})
    assert r.status_code == 413

    def body():
        for _ in range(12):
            yield b"\0" * (1024 * 1024)

    # chunked without Content-Length: cut off while streaming
    r = authed_client.post("/api/demos", content=body(), headers={"Content-Type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413
    assert not any((authed_client.data_dir / "uploads").glob("*.upload"))
    # ordinary JSON calls are capped at 2 MB
    r = authed_client.post("/api/imports/url", content=b"{" + b" " * (3 * 1024 * 1024) + b"}",
                           headers={"Content-Type": "application/json"})  # fmt: skip
    assert r.status_code == 413


def test_docs_disabled_by_default(authed_client):
    assert authed_client.get("/openapi.json").status_code == 404
    assert authed_client.get("/docs").status_code == 404


# ----------------------------------------------------------------------------- health


def test_health_details_admin_only(authed_client, tmp_path, monkeypatch):
    bdir = tmp_path / "backups"
    bdir.mkdir()
    (bdir / "csdemo_20261201T040000.dump").write_bytes(b"x" * 1000)
    monkeypatch.setenv("CSDEMO_BACKUP_DIR", str(bdir))
    from csdemo.api import config
    from csdemo.api.auth import SESSION_COOKIE, make_session

    config.get_settings.cache_clear()
    r = authed_client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and "path" not in str(body) and body["checks"]["backup"]["ok"] is True
    authed_client.cookies.set(SESSION_COOKIE, make_session("76561198000000001"))
    body = authed_client.get("/api/health").json()
    assert body["checks"]["backup"]["file"] == "csdemo_20261201T040000.dump"
    assert body["checks"]["db"]["ok"] is True and body["checks"]["redis"] == {"ok": True, "configured": False}
    assert set(body["checks"]["disk"]) == {"data", "archive", "clips", "backup"}
    old = time.time() - 48 * 3600
    os.utime(bdir / "csdemo_20261201T040000.dump", (old, old))
    body = authed_client.get("/api/health").json()
    assert body["status"] == "warn" and body["checks"]["backup"]["ok"] is False
