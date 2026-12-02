"""Recorder configuration: environment variables with prefix RECORDER_ or recorder/.env."""

from __future__ import annotations

import os
import socket
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = os.environ.get("RECORDER_ENV_FILE", ".env")


class RecorderSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RECORDER_", env_file=ENV_FILE, extra="ignore")

    # --- connections ---------------------------------------------------------
    # The csdemo API (Docker in WSL2; Docker Desktop forwards published ports to
    # Windows localhost).
    api_url: str = "http://localhost:8000"
    token: str = ""  # = RECORDER_TOKEN of the server .env
    # Redis of the compose stack, published on 127.0.0.1 only.
    redis_url: str = "redis://localhost:6379/0"
    id: str = Field(default_factory=lambda: f"recorder-{socket.gethostname()}"[:64])

    # --- backend ---------------------------------------------------------------
    backend: Literal["hlae", "fake"] = "hlae"
    cs2_exe: Path = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe")
    hlae_exe: Path = Path(r"C:\HLAE\HLAE.exe")
    ffmpeg_exe: Path = Path("ffmpeg")
    ffprobe_exe: Path = Path("ffprobe")

    # --- storage (all on the HDD; raw frames are never written anywhere) -------
    work_dir: Path = Path(r"D:\csdemo\recorder\work")
    demo_cache_dir: Path = Path(r"D:\csdemo\recorder\demos")
    demo_cache_max: int = 3
    # Final MP4s. With result_mode=register this must be the folder the API
    # serves as its clip dir (CSDEMO_CLIPS_PATH, e.g. D:\csdemo\clips).
    clip_dir: Path = Path(r"D:\csdemo\clips")
    result_mode: Literal["upload", "register"] = "upload"
    keep_local_copy: bool = False  # upload mode: keep the MP4 in clip_dir after upload
    min_free_gb: float = 20.0

    # --- encoding ----------------------------------------------------------------
    encoder: Literal["auto", "h264_nvenc", "libx264"] = "auto"
    nvenc_preset: str = "p5"
    nvenc_cq: int = 19
    x264_preset: str = "veryfast"
    x264_crf: int = 18
    record_audio: bool = True
    audio_bitrate: str = "192k"

    # --- game ----------------------------------------------------------------------
    hud: Literal["deathnotices", "full", "none"] = "deathnotices"
    player_voices: bool = False
    volume: float = 0.6
    setup_lead_s: float = 1.0  # seek this long before the clip starts (CSDM: 1 s)
    hide_demoui: bool = False
    extra_launch_args: str = ""
    game_process_names: str = "cs2.exe,csgo.exe"

    # --- safety / scheduling ----------------------------------------------------------
    busy_retry_s: int = 300
    preflight_retry_s: int = 900
    launch_timeout_s: int = 240
    # Batch timeout = launch_timeout + sum(clip durations) * speed_factor + 120 s.
    speed_factor: float = 4.0
    max_attempts: int = 2
    # Steam account the recorder may use (SteamID64 or 32-bit account id). When
    # set, recording is refused while Steam is logged into another account.
    steam_account_id: str = ""
    # Optional: don't record while the owner's main account is in-game (any PC).
    owner_steamid: str = ""
    steam_web_api_key: str = ""
    # Optional: only record after the PC had no keyboard/mouse input for N minutes.
    min_idle_minutes: float = 0.0

    # --- fake backend (Linux tests) -----------------------------------------------------
    fake_max_seconds: float | None = None

    @field_validator("fake_max_seconds", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def game_names(self) -> set[str]:
        return {n.strip().lower() for n in self.game_process_names.split(",") if n.strip()}

    @property
    def state_file(self) -> Path:
        return self.work_dir / "recorder-state.json"


@lru_cache
def get_settings() -> RecorderSettings:
    return RecorderSettings()
