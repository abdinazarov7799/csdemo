"""Import API router (registered in csdemo.api.main with one include_router line)."""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.api.auth import User, _user_for, current_user
from csdemo.api.config import get_settings
from csdemo.api.db import get_db
from csdemo.api.models import utcnow

from . import crypto, service, sharecode
from . import models as _models  # noqa: F401  (registers the tables before create_all)
from .config import get_import_settings
from .download import UrlNotAllowed
from .models import ApiToken, ImportJob, SteamImportSettings
from .steam import SteamGcClient

STEAMID64_RE = re.compile(r"^7656119\d{10}$")
# Game authentication code, e.g. "AAAA-AAAAA-AAAA".
AUTH_CODE_RE = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{5}-[A-Z0-9]{4}$")
TOKEN_PREFIX = "csd_"


@asynccontextmanager
async def lifespan(app):
    # With the Redis queue the worker service runs the poll as an arq cron job
    # (csdemo.worker.steam_poll); the in-process thread is the no-queue fallback.
    if not queue.enabled():
        service.poller.start()
    yield
    service.poller.stop()


router = APIRouter(prefix="/api", tags=["imports"], lifespan=lifespan)


def owner_of(user: User) -> str:
    return user.steamid or "local"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def token_or_session_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Browser extension: ``Authorization: Bearer csd_...``; web UI: the normal session."""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        row = db.scalars(select(ApiToken).where(ApiToken.token_hash == _hash_token(token))).first()
        if row is None:
            raise HTTPException(401, "invalid API token")
        settings = get_settings()
        if not settings.auth_disabled and row.owner not in settings.allowed:
            # the owner was removed from CSDEMO_ALLOWED_STEAMIDS (or the token
            # was made while login was disabled): the token no longer works
            raise HTTPException(401, "API token owner is not allowed")
        row.last_used_at = utcnow()
        db.commit()
        if row.owner == "local":
            return User(steamid=None, anonymous=True)
        return _user_for(row.owner)
    return await current_user(request)


# --------------------------------------------------------------------------- steam settings


class SteamImportIn(BaseModel):
    steamid: str | None = None
    auth_code: str | None = None
    share_code: str | None = None
    enabled: bool | None = None


def _settings_out(row: SteamImportSettings | None) -> dict:
    cfg = get_import_settings()
    return {
        "steamid": row.steamid if row else None,
        "auth_code_set": bool(row and row.auth_code_enc),
        "auth_code_hint": row.auth_code_hint if row else None,
        "last_share_code": row.last_share_code if row else None,
        "enabled": row.enabled if row else False,
        "last_checked_at": row.last_checked_at.isoformat() if row and row.last_checked_at else None,
        "last_error": row.last_error if row else None,
        "poll_minutes": cfg.steam_poll_minutes,
        "server": {
            "steam_web_api_key": bool(cfg.steam_web_api_key),
            "secret_key": crypto.secret_key_configured(),
        },
    }


def _get_row(db: Session, owner: str) -> SteamImportSettings | None:
    return db.scalars(select(SteamImportSettings).where(SteamImportSettings.owner == owner)).first()


@router.get("/me/steam-import")
def get_steam_import(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return _settings_out(_get_row(db, owner_of(user)))


@router.get("/me/steam-import/status")
def steam_gc_status(user: User = Depends(current_user)) -> dict:
    return SteamGcClient().health()


@router.put("/me/steam-import")
def put_steam_import(body: SteamImportIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    owner = owner_of(user)
    row = _get_row(db, owner)
    if row is None:
        row = SteamImportSettings(owner=owner, enabled=True)
        db.add(row)
    if body.steamid is not None:
        sid = body.steamid.strip()
        if sid and not STEAMID64_RE.match(sid):
            raise HTTPException(422, "SteamID64 must be 17 digits starting with 7656119")
        row.steamid = sid or None
    if body.auth_code is not None:
        code = body.auth_code.strip().upper()
        if not code:
            row.auth_code_enc = row.auth_code_hint = None
        else:
            if not AUTH_CODE_RE.match(code):
                raise HTTPException(422, "authentication code must look like XXXX-XXXXX-XXXX")
            try:
                row.auth_code_enc = crypto.encrypt(code)
            except crypto.SecretKeyMissing:
                raise HTTPException(503, "server misconfigured: CSDEMO_SECRET_KEY is not set") from None
            row.auth_code_hint = f"{code[:4]}-…-{code[-4:]}"
    if body.share_code is not None:
        if body.share_code.strip():
            try:
                code = sharecode.normalize(body.share_code)
                sharecode.decode(code)
            except sharecode.InvalidShareCode as e:
                raise HTTPException(422, str(e)) from None
            if code != row.last_share_code:
                row.last_share_code = code
                row.import_known_code = True
        else:
            row.last_share_code = None
    if body.enabled is not None:
        row.enabled = body.enabled
    row.last_error = None
    db.commit()
    return _settings_out(row)


@router.post("/me/steam-import/check", status_code=202)
def check_now(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    owner = owner_of(user)
    row = _get_row(db, owner)
    if row is None or not (row.steamid and row.auth_code_enc and row.last_share_code):
        raise HTTPException(409, "set SteamID, authentication code and a share code first")
    threading.Thread(target=service.check_steam_user, args=(owner,), name="steam-check", daemon=True).start()
    return {"started": True}


# --------------------------------------------------------------------------- imports


@router.get("/imports")
def list_imports(limit: int = 50, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(
        select(ImportJob)
        .where(ImportJob.owner == owner_of(user))
        .order_by(ImportJob.created_at.desc(), ImportJob.id.desc())
        .limit(max(1, min(limit, 200)))
    ).all()
    return [service.job_to_dict(j) for j in rows]


class UrlImportIn(BaseModel):
    url: str = Field(max_length=4096)
    source: str = "url"  # "faceit" from the extension
    faceit_match_id: str | None = Field(default=None, max_length=64)


@router.post("/imports/url", status_code=202)
def import_url(body: UrlImportIn, user: User = Depends(token_or_session_user)) -> dict:
    source = body.source if body.source in ("url", "faceit") else "url"
    try:
        job, created = service.start_url_import(owner_of(user), body.url, source, body.faceit_match_id)
    except UrlNotAllowed as e:
        raise HTTPException(400, str(e)) from None
    return {"created": created, "job": service.job_to_dict(job)}


@router.get("/me/token-check")
def token_check(user: User = Depends(token_or_session_user)) -> dict:
    """Used by the browser extension's "test connection" button."""
    return {"ok": True, "owner": owner_of(user)}


class ShareCodeIn(BaseModel):
    share_code: str = Field(max_length=300)


@router.post("/imports/sharecode", status_code=202)
def import_sharecode(body: ShareCodeIn, user: User = Depends(current_user)) -> dict:
    try:
        job, created = service.start_sharecode_import(owner_of(user), body.share_code)
    except sharecode.InvalidShareCode as e:
        raise HTTPException(422, str(e)) from None
    return {"created": created, "job": service.job_to_dict(job)}


# --------------------------------------------------------------------------- API tokens


class TokenIn(BaseModel):
    name: str = Field(default="", max_length=64)


def _token_out(t: ApiToken) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "prefix": t.prefix,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
    }


@router.get("/me/tokens")
def list_tokens(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(ApiToken).where(ApiToken.owner == owner_of(user)).order_by(ApiToken.id)).all()
    return [_token_out(t) for t in rows]


@router.post("/me/tokens", status_code=201)
def create_token(body: TokenIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(owner=owner_of(user), name=body.name.strip() or "extension", token_hash=_hash_token(token),
                   prefix=token[:10])  # fmt: skip
    db.add(row)
    db.commit()
    return {**_token_out(row), "token": token}  # shown once


@router.delete("/me/tokens/{token_id}", status_code=204)
def delete_token(token_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    row = db.get(ApiToken, token_id)
    if row is None or row.owner != owner_of(user):
        raise HTTPException(404, "token not found")
    db.delete(row)
    db.commit()
