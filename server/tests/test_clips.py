"""Phase 2: demo archive, clip API, recorder internal API, auth (SQLite, no Redis)."""

from __future__ import annotations

import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from csdemo.decompress import DEMO_MAGIC
from tests.synthetic import kill, make_match, make_round
from tests.test_api import fake_match

TOKEN = "test-recorder-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def two_highlight_match():
    r1 = make_round(1, "CT", team1_side="CT")
    r2 = make_round(2, "CT", team1_side="CT")
    kills = [kill(r1, 100 + i * 50, "a1", f"b{i + 1}") for i in range(5)]
    kills += [kill(r2, 300 + i * 40, "a2", f"b{i + 1}") for i in range(3)]
    return make_match([r1, r2], kills)


def _clear_caches():
    from csdemo.api import config, db

    for f in (config.get_settings, db.get_engine, db.get_sessionmaker):
        f.cache_clear()


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CSDEMO_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CSDEMO_RECORDER_TOKEN", TOKEN)
    monkeypatch.delenv("CSDEMO_REDIS_URL", raising=False)
    _clear_caches()
    from csdemo.api import ingest
    from csdemo.clips import slots

    monkeypatch.setattr(ingest, "parse_demo", lambda path: two_highlight_match())
    monkeypatch.setattr(slots, "resolve_slots", lambda demo, wanted, max_bytes=None: {w: 3 for w in wanted})
    yield tmp_path
    _clear_caches()


@pytest.fixture
def client(app_env):
    from csdemo.api import main

    with TestClient(main.create_app()) as c:
        c.data_dir = app_env / "data"
        yield c


def upload(client, body=b"x" * 100, name="m.dem"):
    r = client.post("/api/demos", files={"file": (name, DEMO_MAGIC + body)})
    assert r.status_code == 200, r.text
    return r.json()["match_id"]


def tiny_mp4(path: Path, seconds=1) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=30:duration={seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
        check=True,
    )  # fmt: skip
    return path


# --------------------------------------------------------------------------- archive


def test_parsed_demo_is_archived_compressed(client):
    import zstandard

    mid = upload(client, b"payload" * 1000)
    assert list((client.data_dir / "uploads").iterdir()) == []
    arch = client.data_dir / "archive" / f"match_{mid}.dem.zst"
    assert arch.is_file()
    plain = zstandard.ZstdDecompressor().decompress(arch.read_bytes(), max_output_size=1 << 20)
    assert plain == DEMO_MAGIC + b"payload" * 1000
    info = client.get(f"/api/matches/{mid}/clip-info").json()
    assert info["demo_available"] is True and info["queue_enabled"] is False and info["clips"] == []
    exp = datetime.fromisoformat(info["demo_expires_at"])
    assert timedelta(days=29) < exp - datetime.now(timezone.utc) <= timedelta(days=30)


def test_zstd_upload_is_kept_as_is(client):
    import zstandard

    raw = zstandard.ZstdCompressor().compress(DEMO_MAGIC + b"z" * 500)
    r = client.post("/api/demos", files={"file": ("m.dem.zst", raw)}).json()
    assert (client.data_dir / "archive" / f"match_{r['match_id']}.dem.zst").read_bytes() == raw


def test_retention_zero_keeps_phase1_behaviour(app_env, monkeypatch):
    monkeypatch.setenv("CSDEMO_DEMO_RETENTION_DAYS", "0")
    _clear_caches()
    from csdemo.api import main

    with TestClient(main.create_app()) as c:
        mid = upload(c)
        assert not (app_env / "data" / "archive").exists() or list((app_env / "data" / "archive").iterdir()) == []
        assert c.get(f"/api/matches/{mid}/clip-info").json()["demo_available"] is False
        hid = c.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
        assert c.post(f"/api/highlights/{hid}/clip").status_code == 409


def test_expired_archives_are_deleted(client):
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models_clips import DemoArchive
    from csdemo.archive import cleanup_expired_archives

    mid = upload(client)
    with get_sessionmaker()() as s:
        a = s.get(DemoArchive, mid)
        path = Path(a.path)
        a.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        s.commit()
    assert cleanup_expired_archives() == 1
    assert not path.exists()
    assert client.get(f"/api/matches/{mid}/clip-info").json()["demo_available"] is False


# --------------------------------------------------------------------------- clip API + recorder protocol


def test_clip_request_and_full_recorder_protocol(client, tmp_path):
    mid = upload(client)
    hl = client.get(f"/api/matches/{mid}").json()["highlights"]
    assert [h["kind"] for h in hl] == ["ace", "3k"]

    r = client.post(f"/api/highlights/{hl[0]['id']}/clip", json={"resolution": "1080p", "fps": 60})
    assert r.status_code == 201, r.text
    c1 = r.json()
    assert c1["status"] == "queued" and c1["resolution"] == "1080p" and c1["orientation"] == "horizontal"
    assert c1["start_tick"] == hl[0]["start_tick"] and c1["map"] == "de_test"
    # same request again -> same clip (no duplicate recording)
    assert client.post(f"/api/highlights/{hl[0]['id']}/clip", json={"resolution": "1080p", "fps": 60}).json()["id"] == c1["id"]
    c2 = client.post(f"/api/highlights/{hl[1]['id']}/clip", json={"orientation": "vertical"}).json()
    c3 = client.post(f"/api/highlights/{hl[1]['id']}/clip", json={"fps": 120}).json()
    assert client.post(f"/api/highlights/{hl[1]['id']}/clip", json={"fps": 30}).status_code == 422
    assert client.post("/api/highlights/9999/clip").status_code == 404

    # internal API needs the token
    assert client.post("/api/internal/recorder/claim", json={"clip_id": c1["id"], "recorder_id": "r1"}).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert client.post("/api/internal/recorder/claim", json={"clip_id": c1["id"], "recorder_id": "r1"}, headers=bad).status_code == 401

    batch = client.post("/api/internal/recorder/claim", json={"clip_id": c2["id"], "recorder_id": "r1"}, headers=AUTH).json()["batch"]
    # c1 and c2 share resolution+fps -> one CS2 run, sorted by start tick; c3 (120 fps) is separate
    assert [c["id"] for c in batch["clips"]] == [c1["id"], c2["id"]]
    assert batch["width"] == 1920 and batch["height"] == 1080 and batch["fps"] == 60 and batch["tickrate"] == 64
    assert batch["clips"][0]["spec_slot"] == 3 and batch["clips"][1]["orientation"] == "vertical"
    assert batch["demo"]["url"] == f"/api/internal/demos/{mid}"
    # already claimed -> nothing to do for the job of c1
    assert client.post("/api/internal/recorder/claim", json={"clip_id": c1["id"], "recorder_id": "r1"}, headers=AUTH).json() == {"batch": None}
    assert client.get(f"/api/clips/{c1['id']}").json()["status"] == "recording"

    demo = client.get(batch["demo"]["url"], headers=AUTH)
    assert demo.status_code == 200 and len(demo.content) == batch["demo"]["size"]
    assert client.get(batch["demo"]["url"]).status_code == 401

    st = client.post(f"/api/internal/clips/{c1['id']}/status", json={"status": "recording", "progress": 0.5}, headers=AUTH).json()
    assert st["progress"] == 0.5
    client.post(f"/api/internal/clips/{c1['id']}/status", json={"status": "encoding", "progress": 0.9}, headers=AUTH)

    mp4 = tiny_mp4(tmp_path / "c1.mp4")
    assert client.put(f"/api/internal/clips/{c1['id']}/file", content=b"not a video", headers=AUTH).status_code == 400
    done = client.put(
        f"/api/internal/clips/{c1['id']}/file?duration_s=1&width=320&height=180&encoder=libx264",
        content=mp4.read_bytes(),
        headers=AUTH,
    ).json()
    assert done["status"] == "done" and done["file_url"] == f"/api/clips/{c1['id']}/file" and done["file_size"] == mp4.stat().st_size

    f = client.get(done["file_url"])
    assert f.status_code == 200 and f.headers["content-type"] == "video/mp4" and f.content == mp4.read_bytes()
    part = client.get(done["file_url"], headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    assert part.headers["content-range"].startswith("bytes 0-99/")
    assert "attachment" in client.get(done["file_url"] + "?download=1").headers["content-disposition"]

    # register mode: the recorder wrote the file into the shared clip dir itself
    clip_dir = client.data_dir / "clips"
    (clip_dir / "rec_c2.mp4").write_bytes(mp4.read_bytes())
    assert client.post(f"/api/internal/clips/{c2['id']}/register", json={"file_name": "../x.mp4"}, headers=AUTH).status_code == 400
    reg = client.post(f"/api/internal/clips/{c2['id']}/register", json={"file_name": "rec_c2.mp4", "duration_s": 1.0}, headers=AUTH).json()
    assert reg["status"] == "done"

    lst = client.get("/api/clips").json()
    assert [c["id"] for c in lst] == [c3["id"], c2["id"], c1["id"]]
    assert [c["id"] for c in client.get("/api/clips", params={"status": "done"}).json()] == [c2["id"], c1["id"]]
    assert len(client.get(f"/api/matches/{mid}/clip-info").json()["clips"]) == 3

    # streamed files must not pin a DB connection for the whole (browser-held) stream
    from csdemo.api.auth import User
    from csdemo.api.clips import clip_file
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.internal import demo_file

    admin = User(steamid="76561197960265728", anonymous=False, is_admin=True)
    for call in (lambda s: clip_file(c1["id"], db=s, user=admin), lambda s: demo_file(mid, db=s)):
        with get_sessionmaker()() as s:
            call(s)
            assert not s.in_transaction()

    assert client.delete(f"/api/clips/{c1['id']}").json() == {"ok": True}
    assert not (clip_dir / f"clip_{c1['id']}.mp4").exists()
    assert client.get(f"/api/clips/{c1['id']}").status_code == 404


def test_failure_requeue_and_reset(client):
    mid = upload(client)
    hid = client.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
    cid = client.post(f"/api/highlights/{hid}/clip").json()["id"]
    claim = {"clip_id": cid, "recorder_id": "rec-A"}
    assert client.post("/api/internal/recorder/claim", json=claim, headers=AUTH).json()["batch"]
    # recorder crashed and restarted -> its clips go back to the queue
    assert client.post("/api/internal/recorder/reset", json={"recorder_id": "rec-A"}, headers=AUTH).json() == {"requeued": [cid]}
    c = client.get(f"/api/clips/{cid}").json()
    assert c["status"] == "queued" and c["progress"] == 0
    # the recorder gives a clip back (e.g. CS2 started by the owner) -> queued again
    assert client.post("/api/internal/recorder/claim", json=claim, headers=AUTH).json()["batch"]
    back = client.post(f"/api/internal/clips/{cid}/status", json={"status": "queued", "note": "owner is playing"}, headers=AUTH).json()
    assert back["status"] == "queued" and back["note"] == "owner is playing"
    assert client.post("/api/internal/recorder/claim", json=claim, headers=AUTH).json()["batch"]
    failed = client.post(f"/api/internal/clips/{cid}/status", json={"status": "failed", "error": "CS2 crashed"}, headers=AUTH).json()
    assert failed["status"] == "failed" and failed["error"] == "CS2 crashed"
    # a failed clip can be requested again (new clip)
    cid2 = client.post(f"/api/highlights/{hid}/clip").json()["id"]
    assert cid2 != cid

    # a batch that keeps timing out is re-queued at most MAX_CLIP_ATTEMPTS times
    claim2 = {"clip_id": cid2, "recorder_id": "rec-A"}
    for attempt in (1, 2, 3):
        assert client.post("/api/internal/recorder/claim", json=claim2, headers=AUTH).json()["batch"]
        r = client.post(f"/api/internal/clips/{cid2}/status", json={"status": "queued", "note": "retrying after: timeout"}, headers=AUTH).json()
        assert r["status"] == ("queued" if attempt < 3 else "failed"), attempt
    assert r["error"] == "gave up after 3 attempts: retrying after: timeout"


def test_stale_clips_fail(client):
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models_clips import Clip
    from csdemo.clips.service import fail_stale_clips

    mid = upload(client)
    hid = client.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
    cid = client.post(f"/api/highlights/{hid}/clip").json()["id"]
    client.post("/api/internal/recorder/claim", json={"clip_id": cid, "recorder_id": "r"}, headers=AUTH)
    with get_sessionmaker()() as s:
        s.get(Clip, cid).updated_at = datetime.now(timezone.utc) - timedelta(hours=5)
        s.commit()
    assert fail_stale_clips() == [cid]
    assert client.get(f"/api/clips/{cid}").json()["status"] == "failed"


def test_recorder_endpoints_disabled_without_token(app_env, monkeypatch):
    monkeypatch.setenv("CSDEMO_RECORDER_TOKEN", "")
    _clear_caches()
    from csdemo.api import main

    with TestClient(main.create_app()) as c:
        assert c.post("/api/internal/recorder/claim", json={"clip_id": 1, "recorder_id": "r"}, headers={"Authorization": "Bearer "}).status_code == 503


# --------------------------------------------------------------------------- auth


@pytest.fixture
def auth_client(app_env, monkeypatch):
    monkeypatch.setenv("CSDEMO_AUTH_DISABLED", "false")
    monkeypatch.setenv("CSDEMO_SESSION_SECRET", "s3cret")
    monkeypatch.setenv("CSDEMO_ALLOWED_STEAMIDS", "76561198000000001, 76561198000000002")
    monkeypatch.setenv("CSDEMO_ADMIN_STEAMID", "76561198000000009")
    monkeypatch.setenv("CSDEMO_PUBLIC_URL", "https://cs.example.com")
    _clear_caches()
    from csdemo.api import main

    with TestClient(main.create_app(), base_url="https://cs.example.com") as c:
        yield c


def fresh_nonce(age_s: float = 0) -> str:
    import secrets

    t = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") + secrets.token_hex(4)


def _callback_params(state: str, steamid: str, nonce: str | None = None) -> dict:
    return {
        "state": state,
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "id_res",
        "openid.op_endpoint": "https://steamcommunity.com/openid/login",
        "openid.claimed_id": f"https://steamcommunity.com/openid/id/{steamid}",
        "openid.identity": f"https://steamcommunity.com/openid/id/{steamid}",
        "openid.return_to": f"https://cs.example.com/api/auth/steam/callback?state={state}",
        "openid.response_nonce": nonce or fresh_nonce(),
        "openid.assoc_handle": "1234567890",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "c2lnbmF0dXJl",
    }


def _login(c, monkeypatch, steamid, valid=True):
    from csdemo.api import auth

    seen = {}

    async def fake_verify(params):
        seen.update(params)
        return valid

    monkeypatch.setattr(auth, "verify_assertion", fake_verify)
    r = c.get("/api/auth/steam", params={"next": "/clips"}, follow_redirects=False)
    assert r.status_code == 302
    loc = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(loc.query).items()}
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == "https://steamcommunity.com/openid/login"
    assert q["openid.mode"] == "checkid_setup" and q["openid.realm"] == "https://cs.example.com"
    assert q["openid.identity"] == q["openid.claimed_id"] == "http://specs.openid.net/auth/2.0/identifier_select"
    state = parse_qs(urlparse(q["openid.return_to"]).query)["state"][0]
    cb = c.get("/api/auth/steam/callback", params=_callback_params(state, steamid), follow_redirects=False)
    return cb, seen


def test_auth_required_and_health_public(auth_client):
    assert auth_client.get("/api/health").status_code == 200
    assert auth_client.get("/api/matches").status_code == 401
    assert auth_client.get("/api/clips").status_code == 401
    assert auth_client.get("/api/auth/me").json()["authenticated"] is False
    # forged cookie
    auth_client.cookies.set("csdemo_session", "garbage")
    assert auth_client.get("/api/matches").status_code == 401


def test_steam_login_allowlisted(auth_client, monkeypatch):
    cb, seen = _login(auth_client, monkeypatch, "76561198000000001")
    assert cb.status_code == 302 and cb.headers["location"] == "/clips"
    assert seen["openid.mode"] == "id_res"  # verify_assertion gets the original params
    assert auth_client.get("/api/matches").status_code == 200
    me = auth_client.get("/api/auth/me").json()
    assert me == {"authenticated": True, "steamid": "76561198000000001", "is_admin": False, "auth_disabled": False}
    assert auth_client.post("/api/auth/logout").json() == {"ok": True}
    auth_client.cookies.clear()
    assert auth_client.get("/api/matches").status_code == 401


def test_steam_login_admin_and_refusals(auth_client, monkeypatch):
    cb, _ = _login(auth_client, monkeypatch, "76561198000000009")
    assert cb.status_code == 302
    assert auth_client.get("/api/auth/me").json()["is_admin"] is True
    auth_client.cookies.clear()

    cb, _ = _login(auth_client, monkeypatch, "76561198000000005")  # not allowlisted
    assert cb.status_code == 302 and cb.headers["location"].startswith("/login?error=not_allowed")
    assert auth_client.get("/api/matches").status_code == 401

    cb, _ = _login(auth_client, monkeypatch, "76561198000000001", valid=False)  # Steam says invalid
    assert cb.status_code == 401

    # state mismatch (login CSRF)
    auth_client.get("/api/auth/steam", follow_redirects=False)
    bad = auth_client.get("/api/auth/steam/callback", params=_callback_params("wrong", "76561198000000001"), follow_redirects=False)
    assert bad.status_code == 400


def test_session_revoked_when_removed_from_allowlist(auth_client, monkeypatch):
    _login(auth_client, monkeypatch, "76561198000000002")
    assert auth_client.get("/api/matches").status_code == 200
    monkeypatch.setenv("CSDEMO_ALLOWED_STEAMIDS", "76561198000000001")
    from csdemo.api import config

    config.get_settings.cache_clear()
    assert auth_client.get("/api/matches").status_code == 401


def test_telegram_link_code(client):
    st = client.get("/api/telegram/status").json()
    assert st["linked"] is False
    a = client.post("/api/telegram/link-code").json()
    b = client.post("/api/telegram/link-code").json()
    assert len(a["code"]) == 8 and a["code"] != b["code"] and a["deep_link"] is None
