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
