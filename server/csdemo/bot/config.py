from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_API_BASE = "https://api.telegram.org"


class BotSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_bot_token: str = ""
    # Base URL of the Bot API. Set to the local server (compose profile
    # "tgapi": http://telegram-bot-api:8081) to send files up to 2000 MB.
    telegram_api_base: str = DEFAULT_API_BASE
    # Upload limit for sendVideo. Default: 50 MB on the cloud Bot API, 2000 MB
    # when TELEGRAM_API_BASE points elsewhere (local Bot API server).
    telegram_upload_limit_mb: int | None = None
    csdemo_public_url: str = ""

    @property
    def is_local_api(self) -> bool:
        return self.telegram_api_base.rstrip("/") != DEFAULT_API_BASE

    @property
    def upload_limit_bytes(self) -> int:
        mb = self.telegram_upload_limit_mb
        if mb is None:
            mb = 2000 if self.is_local_api else 50
        return mb * 1024 * 1024


@lru_cache
def get_bot_settings() -> BotSettings:
    return BotSettings()
