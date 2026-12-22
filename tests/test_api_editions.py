from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from database import Database
from database.repos.brands import sync_brands, sync_sources
from editions.curated import CuratedEntry, import_entry
from editions.pipeline import ItemText, record_item
from intel.config import load_sources

CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")
CASIO = "https://www.casio.com/in/watches/gshock/products/collection/special/"


@pytest.fixture
def seeded(settings):
    with Database(settings.database_path) as db:
        c = db.conn
        sync_brands(c, CONFIG)
        sync_sources(c, CONFIG)
        record_item(c, CONFIG, ItemText("titan-news", "official", "https://www.titancompany.in/news/stellar", "Titan Stellar 2.0",
                                        "Titan Astra Meteorite Automatic is limited to 300 pieces and is priced at INR 1,29,995.", "Titan"))
        record_item(c, CONFIG, ItemText("fratello-rss", "news", "https://news.test/raga", "Titan launches new Raga collection",
                                        "A new range of everyday watches.", "Titan", "2026-12-01T10:00:00+00:00"))
        import_entry(c, CONFIG, CuratedEntry(brand="Casio", title="Casio Timed Drop", source_url=CASIO, confidence="confirmed",
                                             sale_datetime="2099-01-05T18:30:00+05:30", sale_channel="boutique", edition_size=2000))
        import_entry(c, CONFIG, CuratedEntry(brand="Casio", title="Casio Date Only Drop", source_url=CASIO, confidence="reported",
                                             sale_date="2099-01-05"))
        import_entry(c, CONFIG, CuratedEntry(brand="Seiko", title="Seiko Far Future", source_url="https://seikowatches.com/x",
                                             confidence="confirmed", sale_date="2099-06-01"))
        c.execute("INSERT INTO limited_editions (brand_id, title, status, confidence, created_at, updated_at) "
                  "VALUES (NULL, 'Old sold out', 'sold_out', 'reported', '2020-01-01T00:00:00+00:00', '2020-01-01T00:00:00+00:00')")
        c.execute("UPDATE limited_editions SET sale_date = '2099-01-05' WHERE title = 'Old sold out'")
        c.commit()


@pytest.fixture
def client(settings, seeded):
    with TestClient(create_app(settings)) as c:
        yield c


def titles(resp):
    return [i["title"] for i in resp.json()["items"]]


def test_list_filters_and_unknowns_are_null(client):
    body = client.get("/limited-editions").json()
    assert body["total"] == 5
    astra = next(i for i in body["items"] if i["title"] == "Titan Astra Meteorite Automatic")
    assert (astra["edition_size"], astra["price_inr"], astra["confidence"]) == (300, 129995.0, "confirmed")
    assert astra["sale_datetime_utc"] is None and astra["sale_datetime_ist"] is None and astra["announce_date"] is None
    assert astra["sources"][0]["url"] == "https://www.titancompany.in/news/stellar" and astra["sources"][0]["type"] == "official"
    assert astra["sources"][0]["evidence_quote"] and astra["sources"][0]["fetched_at"]
    assert titles(client.get("/limited-editions", params={"brand": "casio"})) .__len__() == 2
    assert titles(client.get("/limited-editions", params={"status": "sold_out"})) == ["Old sold out"]
    assert client.get("/limited-editions", params={"status": "bogus"}).status_code == 422


def test_upcoming_is_soonest_first_and_excludes_sold_out_and_undated(client):
    t = titles(client.get("/limited-editions", params={"upcoming": "true"}))
    assert t == ["Casio Timed Drop", "Casio Date Only Drop", "Seiko Far Future"]  # by date; same day: known time first
    assert "Titan Astra Meteorite Automatic" not in t and "Old sold out" not in t


def test_ist_time_has_offset(client):
    item = next(i for i in client.get("/limited-editions", params={"brand": "Casio"}).json()["items"] if i["title"] == "Casio Timed Drop")
    assert item["sale_datetime_ist"].endswith("+05:30") and item["sale_datetime_ist"].startswith("2099-01-05T18:30:00")
    assert item["sale_datetime_utc"].startswith("2099-01-05T13:00:00")
    assert item["sale_channel"] == "boutique" and item["region_available_in_india"] is None


def test_pagination_offset_and_cursor(client):
    first = client.get("/limited-editions", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    second = client.get("/limited-editions", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert second["offset"] == 2 and not set(map(lambda i: i["id"], first["items"])) & set(map(lambda i: i["id"], second["items"]))
    via_offset = client.get("/limited-editions", params={"limit": 2, "offset": 2}).json()
    assert [i["id"] for i in via_offset["items"]] == [i["id"] for i in second["items"]]
    last = client.get("/limited-editions", params={"limit": 2, "offset": 4}).json()
    assert last["next_cursor"] is None
    assert client.get("/limited-editions", params={"cursor": "!!"}).status_code == 400


def test_detail_has_sources_history_and_community_placeholder(client):
    lid = next(i["id"] for i in client.get("/limited-editions").json()["items"] if i["title"] == "Casio Timed Drop")
    d = client.get(f"/limited-editions/{lid}").json()
    assert d["status"] == "upcoming" and d["community_posts"] == []
    assert [h["new_status"] for h in d["status_history"]] == ["upcoming"] and d["status_history"][0]["old_status"] is None
    assert d["sources"][0]["type"] == "curated" and d["origin"] == "curated"
    assert client.get("/limited-editions/9999").status_code == 404


def test_releases_include_limited_editions_and_plain_announcements(client):
    body = client.get("/releases").json()
    t = [i["title"] for i in body["items"]]
    assert "Titan launches new Raga collection" in t and "Titan Astra Meteorite Automatic" in t
    raga = next(i for i in body["items"] if i["title"].startswith("Titan launches"))
    assert raga["type"] == "announced" and raga["confidence"] == "reported" and raga["occurred_at"].startswith("2026-12-01")
    assert raga["sources"][0]["url"] == "https://news.test/raga"
    astra = next(i for i in body["items"] if i["title"] == "Titan Astra Meteorite Automatic")
    assert astra["occurred_at"] is None and astra["confidence"] == "confirmed" and astra["sources"][0]["type"] == "official"
    assert client.get("/releases", params={"brand": "casio"}).json()["total"] == 2
    assert client.get("/releases", params={"type": "restock"}).json()["total"] == 0
    assert client.get("/releases", params={"type": "nope"}).status_code == 422
    assert client.get("/releases", params={"since": "2099-01-01T00:00:00Z"}).json()["total"] == 0


def test_calendar_ist_dates_and_unknown_times(client):
    body = client.get("/calendar", params={"from": "2099-01-01", "to": "2099-01-31"}).json()
    assert body["timezone"] == "Asia/Kolkata" and body["from"] == "2099-01-01"
    assert [i["title"] for i in body["items"]] == ["Casio Timed Drop", "Casio Date Only Drop"]  # same day: timed first
    timed = next(i for i in body["items"] if i["title"] == "Casio Timed Drop")
    dated = next(i for i in body["items"] if i["title"] == "Casio Date Only Drop")
    assert timed["time_known"] and timed["sale_datetime_ist"].endswith("+05:30") and timed["date_ist"] == "2099-01-05"
    assert not dated["time_known"] and dated["sale_datetime_ist"] is None and dated["date_ist"] == "2099-01-05"
    assert all(i["title"] != "Old sold out" for i in body["items"])
    assert client.get("/calendar", params={"from": "2099-02-01", "to": "2099-12-31"}).json()["items"][0]["title"] == "Seiko Far Future"
    assert client.get("/calendar", params={"from": "2099-03-01", "to": "2099-02-01"}).status_code == 400
    assert client.get("/calendar", params={"from": "2099-01-01", "to": "2101-01-01"}).status_code == 400


def test_calendar_day_boundary_uses_india_date(settings):
    with Database(settings.database_path) as db:
        sync_brands(db.conn, CONFIG)
        import_entry(db.conn, CONFIG, CuratedEntry(brand="Casio", title="Late night drop", source_url=CASIO, confidence="reported",
                                                   sale_datetime="2099-03-10T00:30:00+05:30"))  # 19:00 UTC on the 9th
    with TestClient(create_app(settings)) as c:
        item = c.get("/calendar", params={"from": "2099-03-01", "to": "2099-03-31"}).json()["items"][0]
        assert item["date_ist"] == "2099-03-10" and item["sale_datetime_utc"].startswith("2099-03-09T19:00:00")


def test_brands_default_is_unchanged_and_details_are_opt_in(client):
    default = client.get("/brands").json()
    assert all(set(b) == {"brand", "product_count", "in_stock_count", "supported"} for b in default)
    assert {b["brand"] for b in default} == {"DWC", "HMT", "Seiko"}
    detailed = {b["brand"]: b for b in client.get("/brands", params={"details": "true"}).json()}
    assert detailed["Seiko"]["is_indian"] is False and detailed["HMT"]["country"] == "India" and detailed["HMT"]["id"]
    everything = {b["brand"]: b for b in client.get("/brands", params={"all": "true"}).json()}
    assert {"Titan", "Casio", "G-Shock"} <= set(everything) and everything["Titan"]["supported"] is False


def test_empty_database_endpoints_work(settings):
    with TestClient(create_app(settings)) as c:
        assert c.get("/limited-editions").json()["total"] == 0
        assert c.get("/releases").json()["items"] == []
        assert c.get("/calendar").json()["items"] == []
