"""Phase 4 tables: tick-analytics status and per-player deep metrics.

Kept in their own module (same declarative Base) so ``init_db``'s create_all
picks them up as soon as this module is imported (api.analytics imports it).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, JSONType, utcnow


class MatchAnalytics(Base):
    """One row per match whose tick artifacts were (attempted to be) produced."""

    __tablename__ = "match_analytics"

    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))  # ok | failed
    error: Mapped[str | None] = mapped_column(Text)
    metrics_version: Mapped[int | None] = mapped_column(Integer)
    replay_hz: Mapped[int | None] = mapped_column(Integer)
    seconds: Mapped[float | None] = mapped_column(Float)  # extra parse time spent on tick analytics
    info: Mapped[dict | None] = mapped_column(JSONType)  # sizes per round etc.
    economy: Mapped[dict | None] = mapped_column(JSONType)  # round -> {team1, team2, equip}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlayerMatchMetrics(Base):
    __tablename__ = "player_match_metrics"
    __table_args__ = (UniqueConstraint("match_id", "steamid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    steamid: Mapped[str] = mapped_column(String(32), index=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict] = mapped_column(JSONType)
