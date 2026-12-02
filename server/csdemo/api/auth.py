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
    is re-checked each time, so removing a SteamID revokes access), and its
    session version against ``session_versions`` (logout revokes server-side).

Hardening (security review M1): return_to/realm come only from CSDEMO_PUBLIC_URL
(required when auth is enabled, never the Host header); openid.signed must cover
the security relevant fields; response_nonce must be fresh and is accepted once.

CSDEMO_AUTH_DISABLED=true bypasses all of it (tests / local dev only): every
request is the admin.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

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
# Fields Steam signs in a positive assertion; all of them must be covered by openid.sig.
REQUIRED_SIGNED = {"claimed_id", "identity", "return_to", "response_nonce", "op_endpoint", "assoc_handle"}
NONCE_MAX_AGE_S = 300
NONCE_MAX_SKEW_S = 60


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


def auth_config_problems() -> list[str]:
    """Settings that make login unsafe; the API refuses to start with any of them."""
    s = get_settings()
    if s.auth_disabled:
        return []
    out = []
    url = s.public_url.strip()
    parts = urlsplit(url)
    if not url:
        out.append("CSDEMO_PUBLIC_URL must be set when login is enabled (e.g. https://csdemo.example.com); "
                   "the Steam return_to is never derived from the Host header")  # fmt: skip
    elif parts.scheme not in ("https", "http") or not parts.netloc or parts.query or parts.fragment:
        out.append(f"CSDEMO_PUBLIC_URL is not a base URL: {url!r}")
    if not s.session_secret:
        out.append("CSDEMO_SESSION_SECRET must be set when login is enabled")
    return out


def check_auth_config() -> None:
    problems = auth_config_problems()
    if problems:
        raise RuntimeError("unsafe auth configuration: " + "; ".join(problems))


def _session_version(steamid: str) -> int:
    from .db import get_sessionmaker
    from .models_clips import SessionVersion

    with get_sessionmaker()() as db:
        row = db.get(SessionVersion, steamid)
        return row.version if row is not None else 0


def revoke_sessions(steamid: str) -> None:
    """Invalidate every session cookie of ``steamid`` (logout)."""
    from sqlalchemy.exc import IntegrityError

    from .db import get_sessionmaker
    from .models_clips import SessionVersion

    for _ in range(3):
        with get_sessionmaker()() as db:
            row = db.get(SessionVersion, steamid, with_for_update=True)
            if row is None:
                db.add(SessionVersion(steamid=steamid, version=1))
            else:
                row.version += 1
            try:
                db.commit()
                return
            except IntegrityError:  # concurrent first logout
                db.rollback()


def make_session(steamid: str, version: int | None = None) -> str:
    v = _session_version(steamid) if version is None else version
    return _serializer().dumps({"sid": steamid, "v": v})


def read_session_data(token: str) -> tuple[str, int] | None:
    s = get_settings()
    try:
        data = _serializer().loads(token, max_age=s.session_days * 86400)
    except BadSignature:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("sid"), str):
        return None
    v = data.get("v", 0)
    return (data["sid"], v) if isinstance(v, int) else None


def read_session(token: str) -> str | None:
    """SteamID of a valid, not revoked session cookie."""
    d = read_session_data(token)
    if d is None or d[1] != _session_version(d[0]):
        return None
    return d[0]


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
    sid = await asyncio.to_thread(read_session, token) if token else None
    if not sid or sid not in s.allowed:
        raise HTTPException(401, "login required")
    return _user_for(sid)


# --------------------------------------------------------------------------- router

@asynccontextmanager
async def _lifespan(app):
    check_auth_config()  # fail fast: never start with a login that trusts the Host header
    yield


router = APIRouter(prefix="/api/auth", tags=["auth"], lifespan=_lifespan)


def _base_url(request: Request | None = None) -> str:
    """CSDEMO_PUBLIC_URL only: the Host header is attacker controlled."""
    url = get_settings().public_url.strip()
    if not url:
        raise HTTPException(500, "CSDEMO_PUBLIC_URL is not set")
    return url.rstrip("/")


def safe_next(value: str | None) -> str:
    """Local path to go to after login: one leading "/" not followed by "/" or "\\",
    no scheme, no backslashes, no control characters. Anything else -> "/"."""
    v = value or ""
    if (
        not v.startswith("/")
        or v.startswith(("//", "/\\"))
        or "\\" in v
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in v)
        or urlsplit(v).scheme
        or urlsplit(v).netloc
        or len(v) > 512
    ):
        return "/"
    return v


class _NonceStore:
    """Used OpenID response nonces (replay guard): Redis when configured, else in memory."""

    def __init__(self) -> None:
        self._mem: dict[str, float] = {}
        self._lock = threading.Lock()

    async def add(self, nonce: str, ttl_s: int) -> bool:
        """True if the nonce was not seen before (and is now recorded)."""
        from csdemo import queue

        key = f"csdemo:openid_nonce:{nonce}"
        if queue.enabled():
            pool = await queue.get_pool()
            return bool(await pool.set(key, "1", ex=ttl_s, nx=True))
        now = time.monotonic()
        with self._lock:
            for k in [k for k, exp in self._mem.items() if exp <= now]:
                del self._mem[k]
            if key in self._mem:
                return False
            self._mem[key] = now + ttl_s
            return True

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()


nonces = _NonceStore()


def nonce_time(nonce: str) -> datetime | None:
    """OpenID 2.0 response_nonce: "2005-05-15T17:11:51Z" + unique characters."""
    try:
        return datetime.strptime(nonce[:20], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def check_nonce_fresh(nonce: str, now: datetime | None = None) -> None:
    t = nonce_time(nonce)
    if t is None:
        raise HTTPException(400, "invalid response_nonce")
    age = ((now or datetime.now(timezone.utc)) - t).total_seconds()
    if age > NONCE_MAX_AGE_S or age < -NONCE_MAX_SKEW_S:
        raise HTTPException(400, "login response expired, try again")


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


def cookie_secure() -> bool:
    """Secure cookies whenever the public URL is https (or CSDEMO_COOKIE_SECURE=true)."""
    s = get_settings()
    return bool(s.cookie_secure) or s.public_url.strip().lower().startswith("https://")


def _cookie_kwargs(max_age: int) -> dict:
    return {"max_age": max_age, "httponly": True, "samesite": "lax", "secure": cookie_secure(), "path": "/"}


@router.get("/steam")
async def steam_login(request: Request, next: str = "/"):
    state = secrets.token_urlsafe(24)
    resp = RedirectResponse(build_login_url(_base_url(request), state), status_code=302)
    resp.set_cookie(STATE_COOKIE, f"{state}|{safe_next(next)}", **_cookie_kwargs(600))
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
    if q.get("openid.identity") != q.get("openid.claimed_id"):
        raise HTTPException(400, "identity does not match claimed_id")
    signed = {f.strip() for f in q.get("openid.signed", "").split(",")}
    if not REQUIRED_SIGNED <= signed:
        raise HTTPException(400, "the OpenID signature does not cover " + ", ".join(sorted(REQUIRED_SIGNED - signed)))
    nonce = q.get("openid.response_nonce", "")
    check_nonce_fresh(nonce)
    openid_params = {k: v for k, v in q.items() if k.startswith("openid.")}
    if not await verify_assertion(openid_params):
        raise HTTPException(401, "Steam could not verify the login")
    if not await nonces.add(f"{q.get('openid.op_endpoint')}|{nonce}", NONCE_MAX_AGE_S + NONCE_MAX_SKEW_S + 60):
        raise HTTPException(400, "this login response was already used")
    steamid = m.group(1)
    if steamid not in get_settings().allowed:
        log.warning("login refused for %s (not in allowlist)", steamid)
        resp = RedirectResponse(f"/login?error=not_allowed&steamid={steamid}", status_code=302)
        resp.delete_cookie(STATE_COOKIE, path="/")
        return resp
    resp = RedirectResponse(safe_next(next_url), status_code=302)
    token = await asyncio.to_thread(make_session, steamid)
    resp.set_cookie(SESSION_COOKIE, token, **_cookie_kwargs(get_settings().session_days * 86400))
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
async def logout(request: Request):
    from fastapi.responses import JSONResponse

    token = request.cookies.get(SESSION_COOKIE)
    if token and not get_settings().auth_disabled and get_settings().session_secret:
        sid = await asyncio.to_thread(read_session, token)
        if sid:
            await asyncio.to_thread(revoke_sessions, sid)  # every copy of the cookie stops working
            log.info("logout %s (sessions revoked)", sid)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp
