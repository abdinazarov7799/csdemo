"""Authentication: Steam OpenID 2.0 login, SteamID allowlist, signed session cookie.

Flow (https://steamcommunity.com/dev "Sign in through Steam", OpenID 2.0):
  * GET /api/auth/steam        -> 302 to Steam (openid.mode=checkid_setup) with a
    random ``state`` in return_to and in a short-lived cookie (login CSRF guard).
  * GET /api/auth/steam/callback -> the assertion is verified by sending it back
    to Steam with openid.mode=check_authentication (Steam answers is_valid:true),
    the SteamID64 is taken from openid.claimed_id and must be in the allowlist
    (CSDEMO_ALLOWED_STEAMIDS + CSDEMO_ADMIN_STEAMID). A signed (itsdangerous)
    session cookie is then set.
  * ``current_user`` validates that cookie on every /api request (the allowlist
    is re-checked each time, so removing a SteamID revokes access).

CSDEMO_AUTH_DISABLED=true bypasses all of it (tests / local dev only): every
request is the admin.
"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .config import get_settings

log = logging.getLogger("csdemo.auth")

SESSION_COOKIE = "csdemo_session"
STATE_COOKIE = "csdemo_oid_state"
OPENID_NS = "http://specs.openid.net/auth/2.0"
IDENTIFIER_SELECT = "http://specs.openid.net/auth/2.0/identifier_select"
CLAIMED_ID_RE = re.compile(r"^https://steamcommunity\.com/openid/id/(7656\d{13})$")
PUBLIC_PATHS = {"/api/health"}
DEV_STEAMID = "76561197960265728"  # SteamID64 of account id 0, used when auth is disabled


@dataclass
class User:
    steamid: str | None
    anonymous: bool = True
    is_admin: bool = False


def _serializer() -> URLSafeTimedSerializer:
    secret = get_settings().session_secret
    if not secret:
        raise HTTPException(500, "CSDEMO_SESSION_SECRET is not set")
    return URLSafeTimedSerializer(secret, salt="csdemo-session")


def make_session(steamid: str) -> str:
    return _serializer().dumps({"sid": steamid})


def read_session(token: str) -> str | None:
    s = get_settings()
    try:
        data = _serializer().loads(token, max_age=s.session_days * 86400)
    except BadSignature:
        return None
    sid = data.get("sid") if isinstance(data, dict) else None
    return sid if isinstance(sid, str) else None


def _user_for(steamid: str) -> User:
    admin = get_settings().admin_steamid.strip()
    return User(steamid=steamid, anonymous=False, is_admin=bool(admin) and steamid == admin)


async def current_user(request: Request) -> User:
    s = get_settings()
    if s.auth_disabled:
        return User(steamid=s.admin_steamid.strip() or DEV_STEAMID, anonymous=False, is_admin=True)
    if request.url.path in PUBLIC_PATHS:
        return User(steamid=None)
    token = request.cookies.get(SESSION_COOKIE)
    sid = read_session(token) if token else None
    if not sid or sid not in s.allowed:
        raise HTTPException(401, "login required")
    return _user_for(sid)


# --------------------------------------------------------------------------- router

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _base_url(request: Request) -> str:
    s = get_settings()
    if s.public_url.strip():
        return s.public_url.strip().rstrip("/")
    return str(request.base_url).rstrip("/")


def build_login_url(base: str, state: str) -> str:
    s = get_settings()
    params = {
        "openid.ns": OPENID_NS,
        "openid.mode": "checkid_setup",
        "openid.return_to": f"{base}/api/auth/steam/callback?state={state}",
        "openid.realm": base,
        "openid.identity": IDENTIFIER_SELECT,
        "openid.claimed_id": IDENTIFIER_SELECT,
    }
    return f"{s.steam_openid_endpoint}?{urlencode(params)}"


async def verify_assertion(params: dict[str, str]) -> bool:
    """Ask Steam whether the positive assertion is genuine (check_authentication)."""
    data = dict(params)
    data["openid.mode"] = "check_authentication"
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(get_settings().steam_openid_endpoint, data=data)
    if r.status_code != 200:
        return False
    lines = dict(line.split(":", 1) for line in r.text.splitlines() if ":" in line)
    return lines.get("is_valid", "").strip() == "true"


def _cookie_kwargs(max_age: int) -> dict:
    return {"max_age": max_age, "httponly": True, "samesite": "lax", "secure": get_settings().cookie_secure, "path": "/"}


@router.get("/steam")
async def steam_login(request: Request, next: str = "/"):
    state = secrets.token_urlsafe(24)
    resp = RedirectResponse(build_login_url(_base_url(request), state), status_code=302)
    safe_next = next if next.startswith("/") and not next.startswith("//") else "/"
    resp.set_cookie(STATE_COOKIE, f"{state}|{safe_next}", **_cookie_kwargs(600))
    return resp


@router.get("/steam/callback")
async def steam_callback(request: Request):
    q = dict(request.query_params)
    state = q.get("state", "")
    cookie = request.cookies.get(STATE_COOKIE, "")
    expected, _, next_url = cookie.partition("|")
    if not state or not expected or not secrets.compare_digest(state, expected):
        raise HTTPException(400, "invalid login state, try again")
    if q.get("openid.mode") != "id_res":
        return RedirectResponse("/login?error=cancelled", status_code=302)
    base = _base_url(request)
    return_to = q.get("openid.return_to", "")
    if not return_to.startswith(f"{base}/api/auth/steam/callback"):
        raise HTTPException(400, "return_to mismatch")
    if q.get("openid.op_endpoint") != get_settings().steam_openid_endpoint:
        raise HTTPException(400, "unexpected OpenID provider")
    m = CLAIMED_ID_RE.match(q.get("openid.claimed_id", ""))
    if not m:
        raise HTTPException(400, "invalid claimed_id")
    openid_params = {k: v for k, v in q.items() if k.startswith("openid.")}
    if not await verify_assertion(openid_params):
        raise HTTPException(401, "Steam could not verify the login")
    steamid = m.group(1)
    if steamid not in get_settings().allowed:
        log.warning("login refused for %s (not in allowlist)", steamid)
        resp = RedirectResponse(f"/login?error=not_allowed&steamid={steamid}", status_code=302)
        resp.delete_cookie(STATE_COOKIE, path="/")
        return resp
    resp = RedirectResponse(next_url or "/", status_code=302)
    resp.set_cookie(SESSION_COOKIE, make_session(steamid), **_cookie_kwargs(get_settings().session_days * 86400))
    resp.delete_cookie(STATE_COOKIE, path="/")
    log.info("login %s", steamid)
    return resp


@router.get("/me")
async def me(request: Request) -> dict:
    s = get_settings()
    try:
        u = await current_user(request)
    except HTTPException:
        return {"authenticated": False, "steamid": None, "is_admin": False, "auth_disabled": False}
    return {"authenticated": True, "steamid": u.steamid, "is_admin": u.is_admin, "auth_disabled": s.auth_disabled}


@router.post("/logout")
async def logout():
    from fastapi.responses import JSONResponse

    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp
