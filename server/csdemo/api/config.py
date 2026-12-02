from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration from environment variables (prefix ``CSDEMO_``) or a .env file."""

    model_config = SettingsConfigDict(env_prefix="CSDEMO_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://csdemo:csdemo@localhost:5432/csdemo"
    # Uploaded demos are stored here until they are parsed, then deleted.
    data_dir: Path = Path("./data")
    max_upload_mb: int = 1024
    # Max size of a demo after decompression (zip-bomb guard).
    max_demo_mb: int = 3072
    # Keep the demo file when parsing fails (for debugging). Successful parses
    # always delete the demo.
    keep_failed_demos: bool = False
    cors_origins: str = ""  # comma separated; empty = no CORS middleware

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
