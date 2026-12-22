"""Brands and per-source runtime state (the sources.json configuration is the source of truth)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from intel.config import SourcesConfig


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sync_brands(conn: sqlite3.Connection, config: SourcesConfig) -> int:
    """Insert or update the configured brands, and add brands already in Phase 1 `products`.

    Returns the number of brands created. Never deletes anything.
    """
    created = 0
    with conn:
        for brand in config.brands:
            row = conn.execute("SELECT id FROM brands WHERE name = ?", (brand.name,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO brands (name, country, is_indian, website, created_at) VALUES (?, ?, ?, ?, ?)",
                    (brand.name, brand.country, None if brand.is_indian is None else int(brand.is_indian),
                     brand.website, _now()),
                )
                created += 1
            else:
                conn.execute(
                    "UPDATE brands SET country = ?, is_indian = ?, website = ? WHERE id = ?",
                    (brand.country, None if brand.is_indian is None else int(brand.is_indian),
                     brand.website, row["id"]),
                )
        # A brand that has Phase 1 products but is not configured is still a brand.
        for row in conn.execute("SELECT DISTINCT brand FROM products").fetchall():
            if conn.execute("SELECT 1 FROM brands WHERE name = ?", (row["brand"],)).fetchone() is None:
                conn.execute("INSERT INTO brands (name, created_at) VALUES (?, ?)", (row["brand"], _now()))
                created += 1
    return created


def get_brand_id(conn: sqlite3.Connection, name: str) -> int | None:
    row = conn.execute("SELECT id FROM brands WHERE name = ?", (name,)).fetchone()
    return row["id"] if row else None


def sync_sources(conn: sqlite3.Connection, config: SourcesConfig) -> None:
    """Mirror sources.json into the `sources` table, keeping runtime state (etag, failures, ...)."""
    with conn:
        for source in config.sources:
            brand_id = get_brand_id(conn, source.brand) if source.brand else None
            conn.execute(
                """
                INSERT INTO sources (id, type, brand_id, url, enabled) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET type = excluded.type, brand_id = excluded.brand_id,
                                              url = excluded.url, enabled = excluded.enabled
                """,
                (source.id, source.type, brand_id, source.url, int(source.enabled)),
            )


def record_poll(
    conn: sqlite3.Connection,
    source_id: str,
    *,
    ok: bool,
    status: str,
    error: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
) -> int:
    """Store the outcome of one poll. Returns consecutive_failures after this poll."""
    now = _now()
    with conn:
        if ok:
            conn.execute(
                """
                UPDATE sources SET last_polled_at = ?, last_success_at = ?, last_status = ?, last_error = NULL,
                       consecutive_failures = 0,
                       etag = COALESCE(?, etag), last_modified = COALESCE(?, last_modified)
                WHERE id = ?
                """,
                (now, now, status, etag, last_modified, source_id),
            )
        else:
            conn.execute(
                """
                UPDATE sources SET last_polled_at = ?, last_status = ?, last_error = ?,
                       consecutive_failures = consecutive_failures + 1
                WHERE id = ?
                """,
                (now, status, error, source_id),
            )
    row = conn.execute("SELECT consecutive_failures FROM sources WHERE id = ?", (source_id,)).fetchone()
    return row["consecutive_failures"]
