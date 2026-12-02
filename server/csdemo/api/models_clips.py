"""Phase-2 tables: demo archive, clips and Telegram links (new tables only)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, utcnow

# Clip lifecycle: queued -> recording -> encoding -> done | failed.
CLIP_STATUSES = ("queued", "recording", "encoding", "done", "failed")
CLIP_ACTIVE = ("queued", "recording", "encoding")
RESOLUTIONS = {"720p": (1280, 720), "1080p": (1920, 1080), "1440p": (2560, 1440)}
FPS_CHOICES = (60, 120)
ORIENTATIONS = ("horizontal", "vertical")


class DemoArchive(Base):
    """A parsed demo kept (zstd) for recording until ``expires_at``."""

    __tablename__ = "demo_archives"

    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str | None] = mapped_column(Text)  # None once deleted
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64))  # of the archived (.zst) file
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    # Highlights are re-created when a match is re-parsed, so the clip keeps a copy
    # of what it records and only a loose reference to the highlight.
    highlight_id: Mapped[int | None] = mapped_column(Integer, index=True)
    round: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(String(64))
    steamid: Mapped[str] = mapped_column(String(32))
    player_name: Mapped[str] = mapped_column(String(128))
    start_tick: Mapped[int] = mapped_column(Integer)
    end_tick: Mapped[int] = mapped_column(Integer)
    # Player slot for "spec_player <slot>" at start_tick (user_id + 1), set by prepare_clips.
    spec_slot: Mapped[int | None] = mapped_column(Integer)

    resolution: Mapped[str] = mapped_column(String(8), default="1080p")
    fps: Mapped[int] = mapped_column(Integer, default=60)
    orientation: Mapped[str] = mapped_column(String(12), default="horizontal")

    requested_by: Mapped[str | None] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    prepared: Mapped[bool] = mapped_column(default=False)
    progress: Mapped[float] = mapped_column(Float, default=0.0)  # 0..1
    note: Mapped[str | None] = mapped_column(Text)  # e.g. why it waits
    error: Mapped[str | None] = mapped_column(Text)
    recorder_id: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    file_name: Mapped[str | None] = mapped_column(String(255))  # relative to the clip dir
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    duration_s: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    encoder: Mapped[str | None] = mapped_column(String(32))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notify_error: Mapped[str | None] = mapped_column(Text)
    # Added by migration 0002 (kept last: same column order as the migration).
    # Visible to the other allowlisted users (the friends feed); default private.
    shared: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Times housekeeping re-enqueued it while queued (lost video job); capped.
    requeues: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class TelegramLink(Base):
    """SteamID -> Telegram chat, created by /start <code> in the bot."""

    __tablename__ = "telegram_links"

    steamid: Mapped[str] = mapped_column(String(32), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    username: Mapped[str | None] = mapped_column(String(64))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TelegramLinkCode(Base):
    __tablename__ = "telegram_link_codes"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    steamid: Mapped[str] = mapped_column(String(32), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SessionVersion(Base):
    """Server-side session revocation: a session cookie is valid only while its
    version equals the user's current version. Logout increments it, which
    invalidates every session of that user (also stolen copies of the cookie)."""

    __tablename__ = "session_versions"

    steamid: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
