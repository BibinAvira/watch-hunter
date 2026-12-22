"""Additive schema migrations for Phase 2.

Phase 1's schema (database.database.SCHEMA) is the baseline and is still
created exactly as before. Numbered files in database/migrations/ are applied
once each, in order, and recorded in schema_migrations. A migration may only
add things (tables, indexes, nullable columns); never drop or rewrite.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_NAME_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, str, Path]]:
    found = []
    for path in sorted(directory.glob("*.sql")):
        match = _NAME_RE.match(path.name)
        if not match:
            raise ValueError(f"Bad migration file name: {path.name} (want 0001_name.sql)")
        found.append((int(match.group(1)), path.name, path))
    versions = [v for v, _, _ in found]
    if len(versions) != len(set(versions)):
        raise ValueError("Duplicate migration version numbers")
    return found


def applied_versions(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}


def apply_migrations(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> list[int]:
    """Apply pending migrations. Returns the versions applied now."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    conn.commit()
    done = applied_versions(conn)
    applied = []
    for version, name, path in discover_migrations(directory):
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        now = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            # executescript commits any open transaction first, so wrap the
            # migration and its bookkeeping row in one explicit transaction.
            conn.executescript(
                f"BEGIN;\n{sql}\n"
                f"INSERT INTO schema_migrations (version, name, applied_at) "
                f"VALUES ({version}, '{name}', '{now}');\nCOMMIT;"
            )
        except sqlite3.Error:
            if conn.in_transaction:
                conn.rollback()
            logger.exception("Migration %s failed", name)
            raise
        applied.append(version)
        logger.info("Applied migration %s", name)
    return applied
