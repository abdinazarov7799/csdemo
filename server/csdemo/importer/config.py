"""Settings for the import feature (kept separate from csdemo.api.config to ease merging)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hosts the server may download demos from.  Valve serves matchmaking demos over
# plain HTTP from replay<N>.valve.net; FACEIT hands out short-lived presigned
# Backblaze B2 URLs (and lists public resource URLs on *.faceit-cdn.net).
DEFAULT_ALLOWED_HOST_PATTERNS = (
    r"replay\d+\.valve\.net",
    r"[a-z0-9.-]+\.faceit-cdn\.net",
    r"[a-z0-9.-]+\.backblazeb2\.com",
)


class ImportSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CSDEMO_", env_file=".env", extra="ignore")

    # Key used to encrypt Steam auth codes at rest (any long random string).
    secret_key: str = ""
    # Steam Web API key (https://steamcommunity.com/dev/apikey); read without prefix.
    steam_web_api_key: str = Field(
        default="", validation_alias=AliasChoices("STEAM_WEB_API_KEY", "CSDEMO_STEAM_WEB_API_KEY")
    )
    steam_web_api_url: str = "https://api.steampowered.com"
    # Internal steam-gc microservice ("share code -> demo URL").
    steam_gc_url: str = "http://steam-gc:8090"
    steam_gc_token: str = ""
    # Poll interval in minutes; 0 disables the background poller.
    steam_poll_minutes: float = 10
    # Delay between Steam Web API calls (Valve applies strict, unpublished rate limits).
    steam_api_delay_s: float = 1.5
    # Max new share codes walked per user and run.
    steam_max_codes_per_run: int = 20
    # Comma separated extra download hosts, optionally with port ("demos.example.com,127.0.0.1:8899").
    # Hosts listed here may also resolve to private addresses (used for tests / LAN mirrors).
    import_extra_hosts: str = ""
    download_timeout_s: float = 60  # stall timeout per read
    download_max_attempts: int = 8  # attempts without progress (Valve drops connections every few MB)


@lru_cache
def get_import_settings() -> ImportSettings:
    return ImportSettings()
