from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# JSONB on Postgres, plain JSON elsewhere (sqlite in unit tests).
JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Match(Base):
    __tablename__ = "matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|parsing|parsed|failed
    error: Mapped[str | None] = mapped_column(Text)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    demo_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    upload_path: Mapped[str | None] = mapped_column(Text)  # cleared once the file is deleted
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    parsed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    map: Mapped[str] = mapped_column(String(64), default="")
    server_name: Mapped[str | None] = mapped_column(String(255))
    tickrate: Mapped[int] = mapped_column(Integer, default=64)
    rounds_total: Mapped[int] = mapped_column(Integer, default=0)
    duration_s: Mapped[float] = mapped_column(Float, default=0)
    team1_name: Mapped[str] = mapped_column(String(128), default="Team 1")
    team2_name: Mapped[str] = mapped_column(String(128), default="Team 2")
    team1_score: Mapped[int] = mapped_column(Integer, default=0)
    team2_score: Mapped[int] = mapped_column(Integer, default=0)
    team1_start_side: Mapped[str | None] = mapped_column(String(2))
    # Final score by the side each team finished the match on.
    score_t: Mapped[int] = mapped_column(Integer, default=0)
    score_ct: Mapped[int] = mapped_column(Integer, default=0)
    parser_version: Mapped[int | None] = mapped_column(Integer)

    players: Mapped[list[MatchPlayer]] = relationship(back_populates="match", cascade="all, delete-orphan")
    rounds: Mapped[list[Round]] = relationship(
        back_populates="match", cascade="all, delete-orphan", order_by="Round.number"
    )
    highlights: Mapped[list[Highlight]] = relationship(
        back_populates="match", cascade="all, delete-orphan", order_by="Highlight.id"
    )
    raw: Mapped[MatchRaw | None] = relationship(cascade="all, delete-orphan", uselist=False)


class MatchRaw(Base):
    """The full parser output, kept so stats can be recomputed after the demo is gone."""

    __tablename__ = "match_raw"

    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONType)


class MatchPlayer(Base):
    __tablename__ = "match_players"
    __table_args__ = (UniqueConstraint("match_id", "steamid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    steamid: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(128))
    team: Mapped[str] = mapped_column(String(8))
    rounds_played: Mapped[int] = mapped_column(Integer, default=0)
    kills: Mapped[int] = mapped_column(Integer, default=0)
    deaths: Mapped[int] = mapped_column(Integer, default=0)
    assists: Mapped[int] = mapped_column(Integer, default=0)
    kd: Mapped[float] = mapped_column(Float, default=0)
    adr: Mapped[float] = mapped_column(Float, default=0)
    hs_pct: Mapped[float] = mapped_column(Float, default=0)
    kast_pct: Mapped[float] = mapped_column(Float, default=0)
    rating: Mapped[float] = mapped_column(Float, default=0)
    first_kills: Mapped[int] = mapped_column(Integer, default=0)
    first_deaths: Mapped[int] = mapped_column(Integer, default=0)
    mk_2k: Mapped[int] = mapped_column(Integer, default=0)
    mk_3k: Mapped[int] = mapped_column(Integer, default=0)
    mk_4k: Mapped[int] = mapped_column(Integer, default=0)
    mk_5k: Mapped[int] = mapped_column(Integer, default=0)
    clutches_won: Mapped[int] = mapped_column(Integer, default=0)
    clutches_attempted: Mapped[int] = mapped_column(Integer, default=0)
    utility_damage: Mapped[int] = mapped_column(Integer, default=0)
    flash_assists: Mapped[int] = mapped_column(Integer, default=0)
    mvps: Mapped[int] = mapped_column(Integer, default=0)
    team_kills: Mapped[int] = mapped_column(Integer, default=0)
    damage_total: Mapped[int] = mapped_column(Integer, default=0)

    match: Mapped[Match] = relationship(back_populates="players")


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (UniqueConstraint("match_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    winner: Mapped[str] = mapped_column(String(2))
    winner_team: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(String(32))
    start_tick: Mapped[int] = mapped_column(Integer)
    freeze_end_tick: Mapped[int] = mapped_column(Integer)
    end_tick: Mapped[int] = mapped_column(Integer)
    team1_side: Mapped[str] = mapped_column(String(2))
    score_team1: Mapped[int] = mapped_column(Integer)
    score_team2: Mapped[int] = mapped_column(Integer)

    match: Mapped[Match] = relationship(back_populates="rounds")


class Kill(Base):
    __tablename__ = "kills"
    __table_args__ = (Index("ix_kills_match_round", "match_id", "round"),)

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"))
    round: Mapped[int] = mapped_column(Integer)
    tick: Mapped[int] = mapped_column(Integer)
    time_in_round_s: Mapped[float] = mapped_column(Float)
    attacker_steamid: Mapped[str | None] = mapped_column(String(32))
    attacker_name: Mapped[str | None] = mapped_column(String(128))
    attacker_team: Mapped[str | None] = mapped_column(String(8))
    victim_steamid: Mapped[str] = mapped_column(String(32))
    victim_name: Mapped[str | None] = mapped_column(String(128))
    victim_team: Mapped[str | None] = mapped_column(String(8))
    assister_steamid: Mapped[str | None] = mapped_column(String(32))
    assister_name: Mapped[str | None] = mapped_column(String(128))
    assisted_flash: Mapped[bool] = mapped_column(Boolean, default=False)
    weapon: Mapped[str] = mapped_column(String(64))
    headshot: Mapped[bool] = mapped_column(Boolean, default=False)
    wallbang: Mapped[bool] = mapped_column(Boolean, default=False)
    through_smoke: Mapped[bool] = mapped_column(Boolean, default=False)
    noscope: Mapped[bool] = mapped_column(Boolean, default=False)
    attacker_blind: Mapped[bool] = mapped_column(Boolean, default=False)
    distance_m: Mapped[float | None] = mapped_column(Float)
    team_kill: Mapped[bool] = mapped_column(Boolean, default=False)


class Highlight(Base):
    __tablename__ = "highlights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    round: Mapped[int] = mapped_column(Integer)
    steamid: Mapped[str] = mapped_column(String(32))
    player_name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(String(64))
    start_tick: Mapped[int] = mapped_column(Integer)
    end_tick: Mapped[int] = mapped_column(Integer)
    kills: Mapped[int] = mapped_column(Integer, default=0)

    match: Mapped[Match] = relationship(back_populates="highlights")
