"""Request models shared by the clip and montage routers."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

SPEEDS = (1.0, 0.5, 0.25)


class Effects(BaseModel):
    """Per-clip/segment recording effects (see recorder/csdemo_recorder/effects.py, DESIGN.md "Effects")."""

    hud: Literal["full", "deathnotices", "none"] | None = None  # None: the recorder's default
    xray: bool = False
    highlight_kills: bool = True  # highlight the POV player's kills in the kill feed
    voice: bool | None = None  # player voice chat; None: the recorder's default
    slowmo: Literal["off", "kill", "all"] = "off"  # kill: around each kill only
    speed: float = 0.5  # slow-motion speed (used when slowmo != off)
    enemy_pov: Literal["off", "switch", "replay"] = "off"  # victim POV around the kill

    @field_validator("speed")
    @classmethod
    def _speed(cls, v: float) -> float:
        if v not in SPEEDS:
            raise ValueError(f"speed must be one of {SPEEDS}")
        return v


class KillRef(BaseModel):
    """A kill of the segment's match, picked by id (or by tick: the POV player's kill at that tick).

    Victim fields sent by a client are ignored: the server replaces them with the
    values of the Kill row (montage.service.resolve_kills). They end up in the
    recorder's options and must never come from a client.
    """

    kill_id: int | None = None
    tick: int | None = Field(default=None, ge=0)
    victim_steamid: str | None = Field(default=None, max_length=32)
    victim_name: str | None = Field(default=None, max_length=128)


class SegmentIn(BaseModel):
    match_id: int
    steamid: str = Field(min_length=1, max_length=32)  # POV player
    start_tick: int = Field(ge=0)
    end_tick: int = Field(ge=1)
    round: int | None = None
    label: str | None = Field(default=None, max_length=128)
    kills: list[KillRef] = Field(default_factory=list, max_length=10)
    effects: Effects = Field(default_factory=Effects)


class MusicOptions(BaseModel):
    music_id: int
    offset_s: float = Field(default=0.0, ge=0, le=3600)
    volume: float = Field(default=0.8, ge=0, le=2)
    fade_in_s: float = Field(default=1.0, ge=0, le=10)
    fade_out_s: float = Field(default=2.0, ge=0, le=10)


class JobIn(BaseModel):
    kind: Literal["montage", "narezka", "round"] = "montage"
    title: str = Field(default="", max_length=128)
    resolution: Literal["720p", "1080p", "1440p"] = "1080p"
    fps: Literal[60, 120] = 60
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    framing: Literal["crop", "blur"] = "crop"  # 9:16 only
    transition: Literal["none", "crossfade"] = "crossfade"
    transition_s: float = Field(default=0.5, ge=0.1, le=2.0)
    game_volume: float = Field(default=1.0, ge=0, le=2)
    duck: bool = False  # lower the music while the game is loud (sidechain compression)
    music: MusicOptions | None = None
    merge_overlaps: bool = True  # join overlapping/adjacent segments of the same player
    segments: list[SegmentIn] = Field(min_length=1, max_length=60)


class ComposeOptionsIn(BaseModel):
    """Re-compose a finished job (music, transitions) without recording again."""

    transition: Literal["none", "crossfade"] | None = None
    transition_s: float | None = Field(default=None, ge=0.1, le=2.0)
    game_volume: float | None = Field(default=None, ge=0, le=2)
    duck: bool | None = None
    music: MusicOptions | None = None
    remove_music: bool = False
