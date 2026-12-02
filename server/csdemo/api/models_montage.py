"""Phase-5 tables: render jobs (montage / narezka / full round), their segments, clip options, music.

A render job is an ordered list of segments. Every segment is recorded as an
ordinary ``Clip`` row with ``kind="segment"`` (hidden from the gallery and from
Telegram), so the phase-2 pipeline is reused as is: slot preparation, one CS2
run per demo (the recorder batches all queued clips of a demo), upload. When
every segment is finished the parse worker concatenates them (optional
crossfades and music) into one MP4, which becomes a normal, visible ``Clip``
(kind = the job kind) and goes to Telegram through the existing bot job.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, JSONType, utcnow

JOB_KINDS = ("montage", "narezka", "round")
# recording -> composing -> done | failed
JOB_STATUSES = ("recording", "composing", "done", "failed")
SEGMENT_KIND = "segment"  # Clip.kind of a job's segment clips


class ClipOption(Base):
    """Recording options of one clip (effects, 9:16 framing), sent to the recorder with the batch."""

    __tablename__ = "clip_options"

    clip_id: Mapped[int] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), primary_key=True)
    options: Mapped[dict] = mapped_column(JSONType, default=dict)


class MusicTrack(Base):
    __tablename__ = "music_tracks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(32), index=True)  # steamid
    name: Mapped[str] = mapped_column(String(255))
    file_name: Mapped[str] = mapped_column(String(255))  # relative to <data_dir>/music
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_s: Mapped[float] = mapped_column(Float, default=0)
    format_name: Mapped[str] = mapped_column(String(64), default="")
    codec: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RenderJob(Base):
    __tablename__ = "render_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="montage")
    title: Mapped[str] = mapped_column(String(128), default="")
    requested_by: Mapped[str | None] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="recording", index=True)
    note: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)

    resolution: Mapped[str] = mapped_column(String(8), default="1080p")
    fps: Mapped[int] = mapped_column(Integer, default=60)
    orientation: Mapped[str] = mapped_column(String(12), default="horizontal")
    # transition, transition_s, music_id, music_offset_s, music_volume, game_volume,
    # duck, fade_in_s, fade_out_s, framing (see montage/service.py JobOptions)
    options: Mapped[dict] = mapped_column(JSONType, default=dict)
    shared: Mapped[bool] = mapped_column(default=False)

    output_clip_id: Mapped[int | None] = mapped_column(Integer, index=True)
    duration_s: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RenderSegment(Base):
    __tablename__ = "render_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("render_jobs.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    match_id: Mapped[int] = mapped_column(Integer, index=True)
    round: Mapped[int] = mapped_column(Integer, default=0)
    steamid: Mapped[str] = mapped_column(String(32))
    player_name: Mapped[str] = mapped_column(String(128), default="")
    start_tick: Mapped[int] = mapped_column(Integer)
    end_tick: Mapped[int] = mapped_column(Integer)
    label: Mapped[str | None] = mapped_column(String(128))
    # the clip that records this segment (Clip.kind == "segment"); its options are in clip_options
    clip_id: Mapped[int | None] = mapped_column(Integer, index=True)
