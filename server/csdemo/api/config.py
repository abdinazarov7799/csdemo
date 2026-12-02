from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration from environment variables (prefix ``CSDEMO_``) or a .env file."""

    model_config = SettingsConfigDict(env_prefix="CSDEMO_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://csdemo:csdemo@localhost:5432/csdemo"
    # Uploads are stored in <data_dir>/uploads until they are parsed.
    data_dir: Path = Path("./data")
    max_upload_mb: int = 1024
    # Max size of a demo after decompression (zip-bomb guard).
    max_demo_mb: int = 3072
    # Keep the demo file when parsing fails (for debugging).
    keep_failed_demos: bool = False
    cors_origins: str = ""  # comma separated; empty = no CORS middleware

    # --- phase 2: job queue -------------------------------------------------
    # Redis URL for the arq job queues. Empty = no queue: parsing runs in-process
    # (FastAPI background task) and clips cannot be recorded (dev/tests only).
    redis_url: str = ""
    # Seconds a new clip waits before it is handed to the recorder, so that
    # several clips requested in a row for one demo are recorded in one CS2 run.
    clip_batch_delay_s: float = 5.0
    # A clip that reports no progress for this long is marked failed.
    clip_stale_minutes: int = 120
    # A clip still queued after this many days fails (e.g. the recorder PC was
    # off), so that its demo archive is not held forever.
    clip_queue_max_days: float = 7

    # --- phase 2: demo archive (needed by the recorder) ----------------------
    # Parsed demos are kept zstd-compressed here for this many days so that
    # clips can be recorded later, then deleted. 0 = delete right after parsing
    # (phase-1 behaviour; recording is then impossible).
    demo_archive_dir: Path | None = None  # default: <data_dir>/archive
    demo_retention_days: int = 30
    demo_archive_zstd_level: int = 10

    # --- phase 2: clips -------------------------------------------------------
    clip_dir: Path | None = None  # default: <data_dir>/clips (bind-mount the HDD here)
    max_clip_upload_mb: int = 4096
    # Shared secret of the Windows recorder (Authorization: Bearer <token>).
    recorder_token: str = ""

    # --- phase 2: auth ---------------------------------------------------------
    # Dev/test bypass: every request is treated as the admin (never in production).
    auth_disabled: bool = False
    allowed_steamids: str = ""  # comma separated SteamID64s
    admin_steamid: str = ""
    session_secret: str = ""
    session_days: int = 30
    cookie_secure: bool = False  # forces Secure; it is automatic when public_url is https
    # Public base URL used for the Steam OpenID return_to/realm, e.g.
    # https://csdemo.example.com. Required when auth is enabled (startup fails
    # without it; the Host header is never used).
    public_url: str = ""
    steam_openid_endpoint: str = "https://steamcommunity.com/openid/login"

    # --- phase 2: telegram -----------------------------------------------------
    telegram_bot_username: str = ""  # without @, for the t.me deep link in the web UI
    telegram_link_code_minutes: int = 15

    # --- phase 5: montage / music --------------------------------------------
    music_max_mb: int = 30  # per uploaded music file (validated with ffprobe)
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    # Montage composition (concat, crossfades, music) runs in the parse worker on the CPU.
    montage_x264_preset: str = "veryfast"
    montage_crf: int = 20

    # --- ops hardening ---------------------------------------------------------
    # Resumable (tus) uploads: max PATCH body. Keep it well under Cloudflare's
    # 100 MB request limit; nginx's /api/uploads/ client_max_body_size must be larger.
    tus_chunk_mb: int = 50
    # Unfinished uploads untouched for this long are deleted (worker cron).
    tus_expire_hours: int = 24
    # Unfinished uploads one user may have at a time.
    tus_max_open_per_user: int = 5
    # Refuse new uploads when less than this would stay free on the data disk.
    upload_min_free_mb: int = 2048
    # Daily pg_dump target (mounted read-only into the api for /api/health).
    backup_dir: Path | None = None
    # /api/health "warn" thresholds.
    health_min_free_gb: float = 20.0
    backup_max_age_hours: float = 36.0
    # Enables FastAPI /docs, /redoc and /openapi.json (off in production).
    debug: bool = False

    @property
    def tus_dir(self) -> Path:
        return self.upload_dir / "tus"

    @property
    def music_dir(self) -> Path:
        return self.data_dir / "music"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def archive_dir(self) -> Path:
        return self.demo_archive_dir or (self.data_dir / "archive")

    @property
    def clips_dir(self) -> Path:
        return self.clip_dir or (self.data_dir / "clips")

    @property
    def allowed(self) -> set[str]:
        ids = {s.strip() for s in self.allowed_steamids.split(",") if s.strip()}
        if self.admin_steamid.strip():
            ids.add(self.admin_steamid.strip())
        return ids


@lru_cache
def get_settings() -> Settings:
    return Settings()
