from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.app import create_app
from database.repos.brands import sync_brands, sync_sources
from editions.curated import CuratedEntry, CuratedError, import_curated_file, import_entry, load_curated_file
from editions.pipeline import ItemText, record_item
from intel.config import load_sources

ROOT = Path(__file__).resolve().parent.parent
CONFIG = load_sources(ROOT / "sources.json")
CASIO_PAGE = "https://www.casio.com/in/watches/gshock/products/collection/special/"


def entry(**over):
    base = dict(brand="Casio", title="Example edition title", source_url=CASIO_PAGE, confidence="confirmed")
    return CuratedEntry(**{**base, **over})


@pytest.fixture
def conn(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    return db.conn


def row(conn, id=1):
    return conn.execute("SELECT * FROM limited_editions WHERE id = ?", (id,)).fetchone()


def test_shipped_curated_file_is_valid_and_has_no_invented_entries():
    assert load_curated_file(ROOT / "curated_releases.json") == []


@pytest.mark.parametrize("bad", [
    dict(source_url="http://www.casio.com/x"), dict(source_url="not a url"), dict(confidence="sure"),
    dict(edition_size=1), dict(price_inr=0), dict(sale_datetime="2027-01-05T12:00:00"),  # naive time
    dict(sale_channel="street"), dict(title="ab"), dict(unknown_field=1),
])
def test_invalid_entries_are_rejected(bad):
    with pytest.raises(ValidationError):
        entry(**bad)


def test_source_url_and_confidence_are_required():
    with pytest.raises(ValidationError):
        CuratedEntry(brand="Casio", title="No source here")


def test_import_stores_only_stated_facts_and_ist_sale_time(conn):
    le_id, created, conf = import_entry(conn, CONFIG, entry(
        edition_size=5000, price_inr=12995, sale_datetime="2027-01-05T12:00:00+05:30", sale_channel="boutique",
        evidence_quote="exact words"))
    r = row(conn, le_id)
    assert created and conf == "confirmed" and r["origin"] == "curated"
    assert (r["edition_size"], r["price_inr"], r["sale_channel"]) == (5000, 12995.0, "boutique")
    assert r["sale_datetime_utc"] == "2027-01-05T06:30:00+00:00" and r["sale_date"] == "2027-01-05"
    assert r["reference"] is None and r["announce_date"] is None and r["region_available_in_india"] is None
    assert r["status"] == "upcoming"
    src = conn.execute("SELECT * FROM limited_edition_sources").fetchone()
    assert (src["source_url"], src["source_type"], src["evidence_quote"]) == (CASIO_PAGE, "curated", "exact words")


def test_confirmed_needs_an_official_domain_else_it_is_lowered(conn):
    _, _, conf = import_entry(conn, CONFIG, entry(source_url="https://instagram.com/p/abc", confidence="confirmed"))
    assert conf == "reported"
    assert row(conn)["confidence"] == "reported"
    assert import_entry(conn, CONFIG, entry(title="Another one here", source_url="https://reddit.test/x", confidence="rumoured"))[2] == "rumoured"


def test_unknown_brand_is_an_error(conn):
    with pytest.raises(CuratedError, match="Unknown brand"):
        import_entry(conn, CONFIG, entry(brand="Nobody"))


def test_reimport_is_idempotent_and_merges_with_scraped_records(conn):
    record_item(conn, CONFIG, ItemText("fratello-rss", "news", "https://news.test/a", "Titan Caelum Tiger Eye",
                                       "Titan Caelum Tiger Eye is limited to 500 pieces.", "Titan"))
    e = entry(brand="Titan", title="Titan Caelum Tiger Eye", edition_size=500, price_inr=64999,
              source_url="https://www.titan.co.in/product/caelum", confidence="confirmed")
    _, created, _ = import_entry(conn, CONFIG, e)
    assert not created
    r = row(conn)
    assert conn.execute("SELECT COUNT(*) FROM limited_editions").fetchone()[0] == 1
    assert r["confidence"] == "confirmed" and r["price_inr"] == 64999.0   # unknown filled, confidence raised
    import_entry(conn, CONFIG, e)
    assert conn.execute("SELECT COUNT(*) FROM limited_edition_sources").fetchone()[0] == 2


def test_conflicting_curated_value_does_not_overwrite_and_is_noted(conn):
    import_entry(conn, CONFIG, entry(title="Casio Conflict Edition", price_inr=10000))
    import_entry(conn, CONFIG, entry(title="Casio Conflict Edition", price_inr=12000, source_url="https://www.casio.com/in/other/"))
    r = row(conn)
    assert r["price_inr"] == 10000.0 and "price_inr: 12000.0" in r["notes"]


def test_file_import(conn, tmp_path):
    f = tmp_path / "c.json"
    f.write_text(json.dumps({"entries": [json.loads(entry(title="From the file").model_dump_json())]}))
    assert import_curated_file(conn, CONFIG, f) == {"created": 1, "merged": 0}
    assert import_curated_file(conn, CONFIG, f) == {"created": 0, "merged": 1}
    f.write_text(json.dumps({"entries": [{"brand": "Casio"}]}))
    with pytest.raises(CuratedError):
        import_curated_file(conn, CONFIG, f)


# --- POST /admin/releases ----------------------------------------------------------------------

PAYLOAD = dict(brand="Casio", title="Admin added edition", source_url=CASIO_PAGE, confidence="confirmed", edition_size=3000)


@pytest.fixture
def api(settings):
    def make(key):
        with TestClient(create_app(replace(settings, admin_api_key=key))) as c:
            return c
    return make


def test_admin_is_off_when_no_key_is_configured(api):
    c = api("")
    assert c.post("/admin/releases", json=PAYLOAD).status_code == 503
    assert c.post("/admin/releases", json=PAYLOAD, headers={"X-Admin-Key": ""}).status_code == 503


def test_admin_rejects_missing_and_wrong_keys_and_the_normal_api_key(api, settings):
    c = api("s3cret")
    assert c.post("/admin/releases", json=PAYLOAD).status_code == 401
    assert c.post("/admin/releases", json=PAYLOAD, headers={"X-Admin-Key": "nope"}).status_code == 401
    assert c.post("/admin/releases", json=PAYLOAD, headers={"X-API-Key": "s3cret"}).status_code == 401


def test_admin_creates_then_merges(api):
    c = api("s3cret")
    h = {"X-Admin-Key": "s3cret"}
    r = c.post("/admin/releases", json=PAYLOAD, headers=h)
    assert r.status_code == 201 and r.json()["created"] is True and r.json()["confidence"] == "confirmed"
    again = c.post("/admin/releases", json=PAYLOAD, headers=h)
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["id"] == r.json()["id"]


def test_admin_validation_and_lowered_confidence(api):
    c = api("s3cret")
    h = {"X-Admin-Key": "s3cret"}
    assert c.post("/admin/releases", json={**PAYLOAD, "source_url": "http://x"}, headers=h).status_code == 422
    assert c.post("/admin/releases", json={**PAYLOAD, "brand": "Nobody"}, headers=h).status_code == 400
    low = c.post("/admin/releases", json={**PAYLOAD, "title": "From insta edition", "source_url": "https://instagram.com/p/1"}, headers=h)
    assert low.status_code == 201 and low.json()["confidence"] == "reported" and "lowered" in low.json()["note"]


def test_phase1_endpoints_unaffected_by_admin_router(api):
    c = api("")
    assert c.get("/health").status_code == 200 and c.get("/brands").status_code == 200
