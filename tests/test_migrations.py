from __future__ import annotations

import sqlite3

import pytest

from database import Database
from database.migrate import apply_migrations, discover_migrations


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_phase1_schema_untouched_and_phase2_tables_added(db):
    names = tables(db.conn)
    assert {"products", "stock_history", "meta"} <= names
    assert {"brands", "sources", "catalogue_snapshots", "schema_migrations"} <= names


def test_migrations_are_applied_once(db_path):
    with Database(db_path) as first:
        versions = [r[0] for r in first.conn.execute("SELECT version FROM schema_migrations")]
    with Database(db_path) as second:
        again = [r[0] for r in second.conn.execute("SELECT version FROM schema_migrations")]
        assert apply_migrations(second.conn) == []
    assert versions == again == [v for v, _, _ in discover_migrations()]


def test_existing_phase1_data_survives_migration(db_path):
    # A Phase 1 database: only the original schema, with data in it.
    from database.database import SCHEMA

    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO products (brand, name, url, created_at) VALUES ('HMT','Pilot','https://x/1','2026-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()
    with Database(db_path) as db:
        assert [p.name for p in db.get_products()] == ["Pilot"]
        assert "brands" in tables(db.conn)


def test_failed_migration_rolls_back_and_is_not_recorded(tmp_path):
    (tmp_path / "0001_ok.sql").write_text("CREATE TABLE a (x INTEGER);")
    (tmp_path / "0002_bad.sql").write_text("CREATE TABLE b (x INTEGER); SELECT * FROM missing_table;")
    conn = sqlite3.connect(":memory:")
    with pytest.raises(sqlite3.Error):
        apply_migrations(conn, tmp_path)
    assert "a" in tables(conn) and "b" not in tables(conn)
    assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations")] == [1]


def test_bad_migration_file_name_is_rejected(tmp_path):
    (tmp_path / "add_stuff.sql").write_text("SELECT 1;")
    with pytest.raises(ValueError):
        discover_migrations(tmp_path)
