from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Parser Backend"
    environment: str = "development"
    api_prefix: str = "/api/v1"
    public_base_url: str | None = None
    cors_origins: list[str] = ["http://localhost:5173"]

    database_url: str = "postgresql+asyncpg://parser:1@127.0.0.1:5433/parser"
    redis_url: str = "redis://127.0.0.1:6379/0"

    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 1440
    refresh_token_expire_days: int = 30
    refresh_cookie_name: str = "pf_refresh_token"
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_encryption_key: str = "change-me-session-encryption-key"
    session_default_ttl_minutes: int = 1440
    admin_username: str = "admin"
    admin_password: str = "admin"
    superadmin_username: str = "superadmin"
    superadmin_password: str = "0757"

    sources_config_path: Path = Path("config/sources.yaml")
    keywords_config_path: Path = Path("config/keywords.yaml")
    data_dir: Path = Path("data")
    raw_cache_enabled: bool = True

    checko_api_key: str | None = None
    checko_base_url: str = "https://api.checko.ru/v2"
    checko_daily_limit: int = 100
    checko_enrich_limit_per_run: int = 20

    google_api_key: str | None = None
    google_cse_cx: str | None = None
    google_base_url: str = "https://www.googleapis.com/customsearch/v1"
    google_daily_limit: int = 100

    bitrix24_webhook_url: str | None = None

    max_concurrent_fetches: int = 5
    playwright_concurrency: int = 1
    request_timeout_seconds: float = 20.0
    http_retries: int = 2
    default_max_pages: int = 500
    default_max_depth: int = 5
    default_delay_seconds: float = 1.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
