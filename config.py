"""Application configuration loaded from environment variables (.env supported)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
DEFAULT_DB_PATH = BASE_DIR / "watch_hunter.db"
DEFAULT_WATCHED_PRODUCTS_PATH = BASE_DIR / "watched_products.json"


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True, slots=True)
class Config:
    telegram_bot_token: str
    telegram_chat_id: str
    log_level: str = "INFO"
    database_path: Path = DEFAULT_DB_PATH
    request_timeout: int = 10
    watched_products_path: Path = DEFAULT_WATCHED_PRODUCTS_PATH
    # API: when api_key is set, write endpoints (POST) need the X-API-Key header.
    api_key: str = ""
    # API: browser origins allowed to call the API (e.g. a Flutter web build).
    cors_origins: tuple[str, ...] = ()
    # Admin API (POST /admin/*): a SEPARATE key from api_key, and disabled when unset.
    admin_api_key: str = ""
    # Phase 2 alert types to switch off, e.g. DISABLED_ALERT_TYPES=sale_reminder_24h,weekly_digest
    disabled_alert_types: tuple[str, ...] = ()
    # Brands whose new listings trigger an alert (FOLLOWED_BRANDS=Titan,Seiko). Empty = every brand with a store source.
    followed_brands: tuple[str, ...] = ()

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(
            f"Missing required environment variable: {name}. "
            "Copy .env.example to .env and fill it in."
        )
    return value


def load_config(env_file: Path | None = None, require_telegram: bool = True) -> Config:
    """Load configuration from the environment, reading .env first if present.

    With require_telegram=False the Telegram settings may be missing (empty strings).
    """
    load_dotenv(env_file or BASE_DIR / ".env")

    timeout_raw = os.getenv("REQUEST_TIMEOUT", "10").strip()
    try:
        timeout = int(timeout_raw)
        if timeout <= 0:
            raise ValueError
    except ValueError as exc:
        raise ConfigError(
            f"REQUEST_TIMEOUT must be a positive integer, got {timeout_raw!r}"
        ) from exc

    db_path = os.getenv("DATABASE_PATH", "").strip()
    watched_path = os.getenv("WATCHED_PRODUCTS_PATH", "").strip()

    if require_telegram:
        bot_token = _require("TELEGRAM_BOT_TOKEN")
        chat_id = _require("TELEGRAM_CHAT_ID")
    else:
        bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    return Config(
        telegram_bot_token=bot_token,
        telegram_chat_id=chat_id,
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
        database_path=Path(db_path) if db_path else DEFAULT_DB_PATH,
        request_timeout=timeout,
        watched_products_path=Path(watched_path) if watched_path else DEFAULT_WATCHED_PRODUCTS_PATH,
        api_key=os.getenv("API_KEY", "").strip(),
        admin_api_key=os.getenv("ADMIN_API_KEY", "").strip(),
        followed_brands=tuple(b.strip() for b in os.getenv("FOLLOWED_BRANDS", "").split(",") if b.strip()),
        disabled_alert_types=tuple(t.strip() for t in os.getenv("DISABLED_ALERT_TYPES", "").split(",") if t.strip()),
        cors_origins=tuple(
            o.strip() for o in os.getenv("API_CORS_ORIGINS", "").split(",") if o.strip()
        ),
    )
