"""DB tables for the import feature (new tables only; created by Base.metadata.create_all)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from csdemo.api.models import Base, JSONType, utcnow


class SteamImportSettings(Base):
    """Per-user settings for automatic Steam (Premier / matchmaking) import."""

    __tablename__ = "steam_import_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Owner key of the csdemo user (their login SteamID64, or "local" while auth is disabled).
    owner: Mapped[str] = mapped_column(String(32), unique=True)
    steamid: Mapped[str | None] = mapped_column(String(20))
    auth_code_enc: Mapped[str | None] = mapped_column(Text)  # Fernet token, key from CSDEMO_SECRET_KEY
    auth_code_hint: Mapped[str | None] = mapped_column(String(16))  # e.g. "ABCD-…-WXYZ"
    last_share_code: Mapped[str | None] = mapped_column(String(40))
    # The user-supplied share code itself has not been imported yet.
    import_known_code: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ImportJob(Base):
    """One demo import attempt (Steam share code, FACEIT link or direct URL)."""

    __tablename__ = "import_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(String(16))  # steam | sharecode | faceit | url
    # Dedupe key: "valve:<matchid>" or "url:<host+path>" — a match shared by several
    # friends is imported once.  NULL never collides.
    dedupe_key: Mapped[str | None] = mapped_column(String(300), unique=True)
    share_code: Mapped[str | None] = mapped_column(String(40))
    external_id: Mapped[str | None] = mapped_column(String(64))  # Valve matchid / FACEIT match id
    # Host + path only: signed query strings are secrets and expire anyway.
    url_display: Mapped[str | None] = mapped_column(Text)
    # pending -> resolving -> downloading -> queued (handed to the parser) | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    bytes_downloaded: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict | None] = mapped_column(JSONType)
    match_id: Mapped[int | None] = mapped_column(ForeignKey("matches.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ApiToken(Base):
    """Per-user API token (used by the browser extension). Only a SHA-256 hash is stored."""

    __tablename__ = "api_tokens"
    __table_args__ = (UniqueConstraint("token_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    token_hash: Mapped[str] = mapped_column(String(64))
    prefix: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
