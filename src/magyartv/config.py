"""Runtime settings, read from environment variables prefixed ``MAGYARTV_`` or a ``.env`` file."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MAGYARTV_", env_file=".env", extra="ignore")

    # Paths
    channels_file: Path = Path("channels.yaml")
    data_dir: Path = Path("data")
    recordings_dir: Path | None = None  # defaults to <data_dir>/recordings

    # Access control. When set, every request except /healthz needs the token
    # (Bearer header, ?token= query or the cookie set by /login).
    access_token: str | None = None
    # Signs proxied segment URLs so /stream can't be used as an open proxy.
    # Generated per process when unset, which invalidates old links on restart.
    signing_key: str = Field(default_factory=lambda: secrets.token_urlsafe(32))

    # Upstream fetching
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    )
    http_timeout: float = 15.0
    resolve_ttl_seconds: int = 1800  # stream URLs are signed and expire; re-resolve after this

    # Proxy mode: "always" routes video through this server (needed for browsers,
    # since upstream lacks CORS and wants a Referer); "never" hands out upstream URLs.
    proxy_mode: str = "always"
    # Read-ahead cache for proxied live streams (segcache.py): memory cap in MB, 0 = off.
    segment_cache_mb: int = 256

    # Stream availability: fetch every channel's playlist this often (0 = off), with
    # this timeout. Drives the up/down dot in the web player.
    health_check_minutes: float = 10
    health_check_timeout: float = 8.0

    # HDHomeRun emulation (hdhr.py), so Plex/Emby/Jellyfin can add this server as a tuner.
    # Each tuned channel runs one ffmpeg (stream copy to MPEG-TS); hdhr_tuners caps how many.
    hdhr_enabled: bool = True
    hdhr_name: str = "MagyarTV"
    hdhr_device_id: str | None = None  # 8 hex digits; derived from the host name when unset
    hdhr_tuners: int = 4

    # EPG
    epg_urls: list[str] = []  # XMLTV sources (.xml or .xml.gz)
    epg_refresh_hours: int = 6
    epg_days: int = 3

    # Recording
    ffmpeg_path: str = "ffmpeg"
    scheduler_interval_seconds: int = 30

    @property
    def recordings_path(self) -> Path:
        return self.recordings_dir or self.data_dir / "recordings"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "magyartv.sqlite3"


@lru_cache
def get_settings() -> Settings:
    return Settings()
