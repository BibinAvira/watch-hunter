"""FastAPI dependencies: settings, a per-request database connection, API-key check."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from config import Config, load_config
from database import Database


@lru_cache
def get_settings() -> Config:
    return load_config(require_telegram=False)


def get_db(request: Request) -> Iterator[Database]:
    """One SQLite connection per request (cheap, and avoids sharing across threads)."""
    db = Database(request.app.state.settings.database_path)
    db.initialize_database()
    try:
        yield db
    finally:
        db.close()


def require_api_key(
    request: Request,
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    """Protects write endpoints when API_KEY is configured."""
    expected = request.app.state.settings.api_key
    if expected and not (x_api_key and secrets.compare_digest(x_api_key, expected)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid X-API-Key header")


def require_admin_key(
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
) -> None:
    """Protects /admin/*. Unlike require_api_key this FAILS CLOSED: with no ADMIN_API_KEY configured the admin API is off."""
    expected = request.app.state.settings.admin_api_key
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Admin API is disabled: ADMIN_API_KEY is not set")
    if not (x_admin_key and secrets.compare_digest(x_admin_key, expected)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid X-Admin-Key header")


DB = Annotated[Database, Depends(get_db)]
