"""Telegram linking for the web UI: one-time code -> /start <code> in the bot."""

from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .auth import User, current_user
from .config import get_settings
from .db import get_db
from .models import utcnow
from .models_clips import TelegramLink, TelegramLinkCode

router = APIRouter(prefix="/api/telegram", dependencies=[Depends(current_user)], tags=["telegram"])
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


@router.get("/status")
def status(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    link = db.get(TelegramLink, user.steamid) if user.steamid else None
    return {
        "linked": link is not None,
        "username": link.username if link else None,
        "bot_username": get_settings().telegram_bot_username or None,
    }


@router.post("/link-code")
def link_code(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    s = get_settings()
    db.execute(delete(TelegramLinkCode).where(TelegramLinkCode.steamid == user.steamid))
    code = new_code()
    expires = utcnow() + timedelta(minutes=s.telegram_link_code_minutes)
    db.add(TelegramLinkCode(code=code, steamid=user.steamid, expires_at=expires))
    db.commit()
    bot = s.telegram_bot_username.strip().lstrip("@")
    return {
        "code": code,
        "expires_at": expires.isoformat(),
        "bot_username": bot or None,
        "deep_link": f"https://t.me/{bot}?start={code}" if bot else None,
    }


@router.delete("/link")
def unlink(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    db.execute(delete(TelegramLink).where(TelegramLink.steamid == user.steamid))
    db.commit()
    return {"ok": True}
