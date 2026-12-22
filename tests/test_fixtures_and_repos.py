from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from database.repos.brands import record_poll, sync_brands, sync_sources
from intel.config import load_sources

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROOT = FIXTURES.parent.parent
MANIFESTS = sorted(FIXTURES.glob("*/manifest.json"))


def test_there_are_recorded_fixtures():
    assert len(MANIFESTS) >= 10


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: p.parent.name)
def test_fixtures_match_their_manifest_and_parse(manifest):
    entries = json.loads(manifest.read_text())
    assert entries
    for name, meta in entries.items():
        data = (manifest.parent / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == meta["sha256"], f"{name} was modified after recording"
        assert meta["url"].startswith("https://") and meta["fetched_at"] and meta["status"] == 200
        if name.endswith(".json"):
            products = json.loads(data)["products"]
            assert products and all(p["handle"] and p["variants"] for p in products)
        elif name.endswith(".html"):
            assert b"<html" in data.lower()
        else:
            # Real feeds can start with blank lines (Time+Tide does); the M3 parser must tolerate that too.
            ET.fromstring(data.lstrip())


def test_every_enabled_fixture_source_exists_in_sources_json():
    ids = {s.id for s in load_sources(ROOT / "sources.json").sources}
    assert {m.parent.name for m in MANIFESTS} <= ids | {"hmt-sitemap"}


def test_sync_brands_and_sources(db):
    config = load_sources(ROOT / "sources.json")
    db.add_product("HMT", "Pilot", "https://hmtwatches.in/product-1-x")
    db.add_product("Tissot", "PRX", "https://example.com/tissot")  # Phase 1 brand not in sources.json
    created = sync_brands(db.conn, config)
    assert created == len(config.brands) + 1  # every configured brand, plus Tissot from Phase 1 products
    assert sync_brands(db.conn, config) == 0  # idempotent
    names = {r["name"] for r in db.conn.execute("SELECT name FROM brands")}
    assert {"HMT", "Tissot", "Seiko"} <= names
    row = db.conn.execute("SELECT is_indian FROM brands WHERE name = 'seiko'").fetchone()  # NOCASE
    assert row["is_indian"] == 0

    sync_sources(db.conn, config)
    sync_sources(db.conn, config)
    assert db.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == len(config.sources)


def test_record_poll_counts_consecutive_failures_and_keeps_validators(db):
    config = load_sources(ROOT / "sources.json")
    sync_brands(db.conn, config)
    sync_sources(db.conn, config)
    sid = "dwc-shopify"
    assert record_poll(db.conn, sid, ok=False, status="error", error="boom") == 1
    assert record_poll(db.conn, sid, ok=False, status="error", error="boom") == 2
    assert record_poll(db.conn, sid, ok=True, status="200", etag='"e1"') == 0
    assert record_poll(db.conn, sid, ok=True, status="304") == 0  # 304 keeps the stored etag
    row = db.conn.execute("SELECT etag, last_error FROM sources WHERE id = ?", (sid,)).fetchone()
    assert row["etag"] == '"e1"' and row["last_error"] is None
    sync_sources(db.conn, config)  # re-sync must not wipe runtime state
    assert db.conn.execute("SELECT etag FROM sources WHERE id = ?", (sid,)).fetchone()["etag"] == '"e1"'
