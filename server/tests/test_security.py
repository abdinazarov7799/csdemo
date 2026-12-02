"""Regression tests for the security review of main (H1 server side lives in test_montage.py)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from tests.test_clips import (  # noqa: F401  (fixtures)
    AUTH,
    _callback_params,
    _clear_caches,
    app_env,
    auth_client,
    client,
    fresh_nonce,
    upload,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

ALICE, BOB, ADMIN = "76561198000000001", "76561198000000002", "76561198000000009"


def _fake_verify(monkeypatch, valid=True):
    from csdemo.api import auth

    async def fake_verify(params):
        return valid

    monkeypatch.setattr(auth, "verify_assertion", fake_verify)


def _state(c, next_="/") -> str:
    r = c.get("/api/auth/steam", params={"next": next_}, follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    return parse_qs(urlparse(q["openid.return_to"]).query)["state"][0]


def _callback(c, steamid=ALICE, next_="/", **over):
    params = _callback_params(_state(c, next_), steamid)
    params.update(over)
    return c.get("/api/auth/steam/callback", params={k: v for k, v in params.items() if v is not None},
                 follow_redirects=False)  # fmt: skip


# --------------------------------------------------------------------------- M1: OpenID


def test_auth_enabled_without_public_url_refuses_to_start(app_env, monkeypatch):
    monkeypatch.setenv("CSDEMO_AUTH_DISABLED", "false")
    monkeypatch.setenv("CSDEMO_SESSION_SECRET", "s3cret")
    monkeypatch.setenv("CSDEMO_PUBLIC_URL", "")
    _clear_caches()
    from csdemo.api import main

    with pytest.raises(RuntimeError, match="CSDEMO_PUBLIC_URL"):
        with TestClient(main.create_app(), base_url="https://evil.example"):
            pass


def test_return_to_never_uses_the_host_header(auth_client):
    r = auth_client.get("/api/auth/steam", headers={"host": "evil.example"}, follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    assert q["openid.return_to"].startswith("https://cs.example.com/api/auth/steam/callback")
    assert q["openid.realm"] == "https://cs.example.com"


@pytest.mark.parametrize("missing", ["claimed_id", "identity", "return_to", "response_nonce", "op_endpoint", "assoc_handle"])
def test_openid_signed_must_cover_required_fields(auth_client, monkeypatch, missing):
    _fake_verify(monkeypatch)
    signed = ",".join(f for f in "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle".split(",")
                      if f != missing)  # fmt: skip
    r = _callback(auth_client, **{"openid.signed": signed})
    assert r.status_code == 400 and "csdemo_session" not in r.headers.get("set-cookie", "")


def test_identity_must_equal_claimed_id(auth_client, monkeypatch):
    _fake_verify(monkeypatch)
    r = _callback(auth_client, **{"openid.identity": f"https://steamcommunity.com/openid/id/{BOB}"})
    assert r.status_code == 400


@pytest.mark.parametrize("age_s", [301, 3600, -61, -3600])
def test_stale_or_future_nonce_rejected(auth_client, monkeypatch, age_s):
    _fake_verify(monkeypatch)
    assert _callback(auth_client, **{"openid.response_nonce": fresh_nonce(age_s)}).status_code == 400
    assert _callback(auth_client, **{"openid.response_nonce": "garbage"}).status_code == 400


def test_nonce_replay_rejected(auth_client, monkeypatch):
    _fake_verify(monkeypatch)
    nonce = fresh_nonce(10)
    assert _callback(auth_client, **{"openid.response_nonce": nonce}).status_code == 302
    auth_client.cookies.clear()
    r = _callback(auth_client, **{"openid.response_nonce": nonce})
    assert r.status_code == 400 and "already used" in r.text


# --------------------------------------------------------------------------- open redirect / cookie / logout


@pytest.mark.parametrize("bad", ["/\\evil.example", "//evil.example", "https://evil.example", "/\\/evil", "/a\\b",
                                 "/x\r\nSet-Cookie: a=b", "/\tevil", "evil", ""])  # fmt: skip
def test_next_only_local_paths(auth_client, monkeypatch, bad):
    from csdemo.api.auth import safe_next

    assert safe_next(bad) == "/"
    _fake_verify(monkeypatch)
    r = _callback(auth_client, next_=bad)
    assert r.status_code == 302 and r.headers["location"] == "/"


def test_next_keeps_local_paths():
    from csdemo.api.auth import safe_next

    for ok in ("/", "/clips", "/matches/7?tab=2", "/players/7656/x#y"):
        assert safe_next(ok) == ok


def test_session_cookie_secure_when_public_url_is_https(auth_client, monkeypatch):
    _fake_verify(monkeypatch)
    r = _callback(auth_client)
    cookie = next(v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("csdemo_session="))
    assert "secure" in cookie.lower() and "httponly" in cookie.lower()


def test_logout_revokes_the_session_server_side(auth_client, monkeypatch):
    _fake_verify(monkeypatch)
    assert _callback(auth_client).status_code == 302
    stolen = auth_client.cookies.get("csdemo_session")
    assert auth_client.get("/api/matches").status_code == 200
    assert auth_client.post("/api/auth/logout").json() == {"ok": True}
    auth_client.cookies.clear()
    auth_client.cookies.set("csdemo_session", stolen)  # a copy of the old cookie
    assert auth_client.get("/api/matches").status_code == 401
    # a new login works again
    auth_client.cookies.clear()
    assert _callback(auth_client).status_code == 302
    assert auth_client.get("/api/matches").status_code == 200


# --------------------------------------------------------------------------- M4: clip / job privacy


def login_as(c, monkeypatch, steamid):
    _fake_verify(monkeypatch)
    c.cookies.clear()
    assert _callback(c, steamid).status_code == 302


def _done(clip_id, tmp_path):
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models import utcnow
    from csdemo.api.models_clips import Clip
    from csdemo.api.config import get_settings

    d = get_settings().clips_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / f"clip_{clip_id}.mp4").write_bytes(b"\0" * 10)
    with get_sessionmaker()() as s:
        c = s.get(Clip, clip_id)
        c.status, c.file_name, c.finished_at, c.progress = "done", f"clip_{clip_id}.mp4", utcnow(), 1.0
        s.commit()


def test_clips_are_private_until_shared(auth_client, monkeypatch, tmp_path):
    c = auth_client
    login_as(c, monkeypatch, ALICE)
    mid = upload(c)
    hl = c.get(f"/api/matches/{mid}").json()["highlights"]
    clip = c.post(f"/api/highlights/{hl[0]['id']}/clip", json={}).json()
    assert clip["shared"] is False and clip["requested_by"] == ALICE
    _done(clip["id"], tmp_path)
    assert [x["id"] for x in c.get("/api/clips").json()] == [clip["id"]]

    login_as(c, monkeypatch, BOB)
    assert c.get("/api/clips").json() == []
    assert c.get(f"/api/clips/{clip['id']}").status_code == 404
    assert c.get(f"/api/clips/{clip['id']}/file").status_code == 404
    assert c.get(f"/api/matches/{mid}/clip-info").json()["clips"] == []
    assert c.get("/api/montage/feed").json() == []
    assert c.patch(f"/api/clips/{clip['id']}", json={"shared": True}).status_code == 404
    assert c.delete(f"/api/clips/{clip['id']}").status_code == 404

    login_as(c, monkeypatch, ALICE)
    assert c.patch(f"/api/clips/{clip['id']}", json={"shared": True}).json()["shared"] is True

    login_as(c, monkeypatch, BOB)
    assert [x["id"] for x in c.get("/api/clips").json()] == [clip["id"]]
    assert c.get(f"/api/clips/{clip['id']}/file").status_code == 200
    feed = c.get("/api/montage/feed").json()
    assert [(f["job_id"], f["clip"]["id"]) for f in feed] == [(None, clip["id"])]
    assert c.patch(f"/api/clips/{clip['id']}", json={"shared": False}).status_code == 403  # not the owner
    assert c.delete(f"/api/clips/{clip['id']}").status_code == 403

    login_as(c, monkeypatch, ALICE)
    c.patch(f"/api/clips/{clip['id']}", json={"shared": False})
    login_as(c, monkeypatch, ADMIN)
    assert [x["id"] for x in c.get("/api/clips").json()] == [clip["id"]]  # the admin sees everything
    assert c.get(f"/api/clips/{clip['id']}").status_code == 200


def test_render_jobs_are_private_until_shared(auth_client, monkeypatch):
    c = auth_client
    login_as(c, monkeypatch, ALICE)
    mid = upload(c)
    k = c.get("/api/montage/kills", params={"steamid": "a1", "match_id": mid}).json()["kills"][0]
    seg = {"match_id": mid, "steamid": "a1", "start_tick": k["tick"] - 128, "end_tick": k["tick"] + 64,
           "kills": [{"kill_id": k["id"]}]}  # fmt: skip
    job = c.post("/api/montage/jobs", json={"segments": [seg]}).json()
    assert [j["id"] for j in c.get("/api/montage/jobs").json()] == [job["id"]]

    login_as(c, monkeypatch, BOB)
    assert c.get("/api/montage/jobs").json() == []
    assert c.get(f"/api/montage/jobs/{job['id']}").status_code == 404
    seg_clip = job["segments"][0]["clip_id"]
    assert c.get(f"/api/clips/{seg_clip}").status_code == 404  # its segment recordings too

    login_as(c, monkeypatch, ALICE)
    assert c.patch(f"/api/montage/jobs/{job['id']}", json={"shared": True}).json()["shared"] is True
    login_as(c, monkeypatch, BOB)
    assert [j["id"] for j in c.get("/api/montage/jobs").json()] == [job["id"]]
    assert c.get(f"/api/montage/jobs/{job['id']}").status_code == 200
    assert c.patch(f"/api/montage/jobs/{job['id']}", json={"shared": False}).status_code == 403
    login_as(c, monkeypatch, ADMIN)
    assert [j["id"] for j in c.get("/api/montage/jobs").json()] == [job["id"]]


def test_clip_dedupe_only_within_the_same_owner(auth_client, monkeypatch, tmp_path):
    from csdemo.api.config import get_settings

    c = auth_client
    login_as(c, monkeypatch, ALICE)
    mid = upload(c)
    hid = c.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
    a = c.post(f"/api/highlights/{hid}/clip", json={}).json()
    assert c.post(f"/api/highlights/{hid}/clip", json={}).json()["id"] == a["id"]  # same owner: deduped
    _done(a["id"], tmp_path)

    login_as(c, monkeypatch, BOB)
    b = c.post(f"/api/highlights/{hid}/clip", json={}).json()
    assert b["id"] != a["id"] and b["requested_by"] == BOB
    assert c.delete(f"/api/clips/{b['id']}").json() == {"ok": True}
    assert (get_settings().clips_dir / f"clip_{a['id']}.mp4").is_file()  # Alice's recording survives
    login_as(c, monkeypatch, ALICE)
    assert c.get(f"/api/clips/{a['id']}").json()["status"] == "done"


# --------------------------------------------------------------------------- low: import retry ownership


def test_retrying_a_failed_import_keeps_its_owner(client):
    from csdemo.api.db import get_sessionmaker
    from csdemo.importer.models import ImportJob
    from csdemo.importer.service import get_or_create_job

    job, created = get_or_create_job(ALICE, "url", "url:example.com/a.dem", url_display="https://example.com/a.dem")
    assert created and job.owner == ALICE
    # not failed: the same job is returned, nothing changes
    again, created = get_or_create_job(BOB, "faceit", "url:example.com/a.dem")
    assert not created and again.id == job.id and again.owner == ALICE
    with get_sessionmaker()() as s:
        s.get(ImportJob, job.id).status = "failed"
        s.commit()
    retry, created = get_or_create_job(BOB, "faceit", "url:example.com/a.dem", url_display="https://example.com/a.dem")
    assert created and retry.id == job.id
    with get_sessionmaker()() as s:
        row = s.get(ImportJob, job.id)
        assert (row.owner, row.source, row.status) == (ALICE, "url", "pending")


# --------------------------------------------------------------------------- low: retention / queue


def _expire_archive(mid):
    from datetime import datetime, timedelta, timezone

    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models_clips import DemoArchive

    with get_sessionmaker()() as s:
        a = s.get(DemoArchive, mid)
        a.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        s.commit()
        return a.path


def _set_clip(cid, **fields):
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models_clips import Clip

    with get_sessionmaker()() as s:
        c = s.get(Clip, cid)
        for k, v in fields.items():
            setattr(c, k, v)
        s.commit()


def test_cleanup_keeps_demos_with_recent_clips(client):
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    from csdemo.archive import cleanup_expired_archives

    mid = upload(client)
    path = _expire_archive(mid)
    hid = client.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
    cid = client.post(f"/api/highlights/{hid}/clip", json={}).json()["id"]
    _set_clip(cid, status="failed")  # not active any more, but requested a moment ago
    assert cleanup_expired_archives() == 0 and Path(path).exists()
    _set_clip(cid, created_at=datetime.now(timezone.utc) - timedelta(hours=1))
    assert cleanup_expired_archives() == 1 and not Path(path).exists()


def test_queued_clips_older_than_max_days_fail(client, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from csdemo.clips.service import fail_overdue_queued_clips

    mid = upload(client)
    hid = client.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
    cid = client.post(f"/api/highlights/{hid}/clip", json={}).json()["id"]
    assert fail_overdue_queued_clips() == []
    _set_clip(cid, created_at=datetime.now(timezone.utc) - timedelta(days=7, minutes=1))
    assert fail_overdue_queued_clips() == [cid]
    c = client.get(f"/api/clips/{cid}").json()
    assert c["status"] == "failed" and "7 days" in c["error"]


def test_orphaned_queued_clips_are_not_requeued_forever(client):
    from datetime import datetime, timedelta, timezone

    from csdemo.clips.service import MAX_CLIP_REQUEUES, orphaned_queued_clips

    mid = upload(client)
    hid = client.get(f"/api/matches/{mid}").json()["highlights"][0]["id"]
    cid = client.post(f"/api/highlights/{hid}/clip", json={}).json()["id"]
    assert client.get(f"/api/clips/{cid}").json()["status"] == "queued"
    now = datetime.now(timezone.utc)
    _set_clip(cid, prepared=True, updated_at=now - timedelta(hours=1))
    assert orphaned_queued_clips(now=now) == [cid]
    assert orphaned_queued_clips(now=now) == []  # counted and touched: not again right away
    assert orphaned_queued_clips(now=now + timedelta(minutes=15)) == []  # the interval doubles (20 min)
    assert orphaned_queued_clips(now=now + timedelta(minutes=21)) == [cid]
    t, n = now + timedelta(minutes=21), 2
    while n < MAX_CLIP_REQUEUES:
        t += timedelta(hours=7)
        assert orphaned_queued_clips(now=t) == [cid]
        n += 1
    assert orphaned_queued_clips(now=t + timedelta(hours=7)) == []
    c = client.get(f"/api/clips/{cid}").json()
    assert c["status"] == "failed" and "re-queues" in c["error"]


# --------------------------------------------------------------------------- low: parse retries


def _queued_match(tmp_path) -> int:
    from csdemo.api import main  # noqa: F401  (registers every table)
    from csdemo.api.db import get_sessionmaker, init_db
    from csdemo.api.models import Match
    from csdemo.decompress import DEMO_MAGIC

    init_db()
    up = tmp_path / "data" / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    f = up / "abc.upload"
    f.write_bytes(DEMO_MAGIC + b"x" * 100)
    with get_sessionmaker()() as s:
        m = Match(status="queued", original_filename="m.dem", upload_path=str(f))
        s.add(m)
        s.commit()
        return m.id


def _blocking_parser(monkeypatch):
    import threading

    from csdemo.api import ingest
    from tests.test_clips import two_highlight_match

    entered, release, calls = threading.Event(), threading.Event(), []

    def parse(path):
        calls.append(path)
        entered.set()
        assert release.wait(30)
        return two_highlight_match()

    monkeypatch.setattr(ingest, "parse_demo", parse)
    return entered, release, calls


def test_parse_retry_does_not_run_while_the_first_attempt_still_parses(app_env, monkeypatch):
    """arq's timeout cancels the await, not the thread: a retry must not parse the same match concurrently."""
    import re
    import threading

    from csdemo import parse_lock
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.ingest import process_match
    from csdemo.api.models import Match

    mid = _queued_match(app_env)
    entered, release, calls = _blocking_parser(monkeypatch)
    monkeypatch.setattr(parse_lock, "WAIT_S", 0.5)
    first = threading.Thread(target=process_match, args=(mid,))
    first.start()
    assert entered.wait(10)
    process_match(mid)  # the "retry" while the first attempt is stuck in the parser thread
    assert len(calls) == 1
    release.set()
    first.join(30)
    with get_sessionmaker()() as s:
        assert s.get(Match, mid).status == "parsed"
    # each attempt has its own work file
    assert re.search(r"\.upload\.[0-9a-f]{12}\.work\.dem$", calls[0])


@pytest.fixture
def redis_url(tmp_path):
    import shutil
    import socket
    import subprocess
    import time

    if not shutil.which("redis-server"):
        pytest.skip("redis-server not installed")
    port = 6409
    proc = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--appendonly", "no",
                             "--dir", str(tmp_path)], stdout=subprocess.DEVNULL)  # fmt: skip
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"redis://127.0.0.1:{port}/0"
    proc.terminate()
    proc.wait(10)


def test_parse_lock_is_shared_through_redis_and_kept_alive(app_env, monkeypatch, redis_url):
    import threading
    import time

    import redis

    from csdemo import parse_lock
    from csdemo.api.ingest import process_match

    monkeypatch.setenv("CSDEMO_REDIS_URL", redis_url)
    _clear_caches()
    mid = _queued_match(app_env)
    r = redis.Redis.from_url(redis_url)
    other_worker = r.lock(f"csdemo:parse_lock:{mid}", timeout=30, thread_local=False)
    assert other_worker.acquire(blocking=False)
    entered, release, calls = _blocking_parser(monkeypatch)
    release.set()
    monkeypatch.setattr(parse_lock, "WAIT_S", 0.5)
    process_match(mid)  # another process holds the lock: no parse here
    assert calls == []
    other_worker.release()

    # the holder's heartbeat keeps a short TTL alive for as long as the parse runs
    monkeypatch.setattr(parse_lock, "LOCK_TTL_S", 1)
    entered, release, calls = _blocking_parser(monkeypatch)
    t = threading.Thread(target=process_match, args=(mid,))
    t.start()
    assert entered.wait(10)
    time.sleep(2.5)
    assert r.exists(f"csdemo:parse_lock:{mid}")
    release.set()
    t.join(30)
    assert len(calls) == 1 and not r.exists(f"csdemo:parse_lock:{mid}")
