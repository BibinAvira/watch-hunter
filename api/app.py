"""FastAPI application.

Run locally:   uvicorn api.app:app --reload
Docs:          http://127.0.0.1:8000/docs   (OpenAPI JSON at /openapi.json)
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.dependencies import get_settings
from api.routers import admin, editions, history, meta, products, stock_stats
from api.routers.meta import API_VERSION
from config import Config
from database import Database

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Create tables at startup so requests never meet a missing schema.
    with Database(app.state.settings.database_path):
        pass
    yield


def create_app(settings: Config | None = None) -> FastAPI:
    settings = settings or get_settings()

    app = FastAPI(
        title="Watch Hunter API",
        version=API_VERSION,
        description="Watched products, stock status, price/availability history, releases and limited editions.",
        lifespan=lifespan,
    )
    app.state.settings = settings

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-API-Key"],
        )
    if not settings.api_key:
        logger.warning("API_KEY is not set: anyone who can reach the API can add products")

    app.include_router(products.router)
    app.include_router(history.router)
    app.include_router(meta.router)
    app.include_router(editions.router)
    app.include_router(stock_stats.router)
    app.include_router(admin.router)
    return app


app = create_app()
