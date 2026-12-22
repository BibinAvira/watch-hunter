from __future__ import annotations

import json
from pathlib import Path

import pytest

from database import StockStatus
from database.repos.brands import sync_brands, sync_sources
from discovery.alerts import send_new_release_alerts
from discovery.catalogue import (CatalogueError, fetch_shopify_catalogue, poll_hmt_sitemap, poll_shopify)
from discovery.coming_soon import detect, find_countdown_target
from intel.config import load_sources
from intel.http import FetchResult, PoliteFetchError
from intel.run import run_discovery
from scraper import ScrapedProduct
from scraper.shopify import parse_catalogue_page
from notifier.base import Notifier

FIX = Path(__file__).resolve().parent / "fixtures"
CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")
BWC = CONFIG.get_source("bwc-shopify") if hasattr(CONFIG, "get_source") else next(s for s in CONFIG.sources if s.id == "bwc-shopify")
DWC = next(s for s in CONFIG.sources if s.id == "dwc-shopify")
HMT = next(s for s in CONFIG.sources if s.id == "hmt-site")


def load(name, file):
    return json.loads((FIX / name / file).read_text())


BWC_DATA = load("bwc-shopify", "bangalorewatchco_in_products_json_limit_5.json")
DWC_DATA = load("dwc-shopify", "delhiwatchcompany_com_products_json_limit_5.json")


class FakeNotifier(Notifier):
    name = "fake"

    def __init__(self):
        self.sent = []

    def notify(self, alert):
        return False

    def send(self, message):
        self.sent.append(message)
        return True


class Client:
    """Serves {url: bytes/FetchResult/Exception}; unknown URLs fail like a network error."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, accept="*/*", etag=None, last_modified=None):
        self.calls.append(url)
        body = self.routes.get(url)
        if body is None:
            raise PoliteFetchError(f"no route {url}")
        if isinstance(body, Exception):
            raise body
        return body if isinstance(body, FetchResult) else FetchResult(url, 200, body)


def shop(store, products):
    base = f"{store}/products.json?limit=250&page="
    return {base + "1": json.dumps({"products": products}).encode(), base + "2": b'{"products": []}'}


@pytest.fixture
def setup(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    return db


# ---- parsing real fixtures ---------------------------------------------------------------

@pytest.mark.parametrize("name,file,store", [
    ("bwc-shopify", "bangalorewatchco_in_products_json_limit_5.json", "https://bangalorewatchco.in"),
    ("dwc-shopify", "delhiwatchcompany_com_products_json_limit_5.json", "https://delhiwatchcompany.com"),
    ("seiko-in-shopify", "seikowatches_co_in_products_json_limit_5.json", "https://seikowatches.co.in"),
    ("jwc-shopify", "jaipur_watch_products_json_limit_5.json", "https://jaipurwatchcompany.com"),
])
def test_parse_catalogue_page_on_recorded_stores(name, file, store):
    items = parse_catalogue_page(load(name, file), store)
    assert items and all(i.handle and i.title and i.url.startswith("https://") for i in items)


def test_preorder_is_flagged_on_bwc_but_not_dwc():
    bwc = {i.handle: detect(i.title, i.tags, i.body_text) for i in parse_catalogue_page(BWC_DATA, BWC.url)}
    assert bwc["executive"].kind == "preorder" and "pre-order" in bwc["executive"].evidence
    assert bwc["forty-seven"] is None
    assert all(detect(i.title, i.tags, i.body_text) is None for i in parse_catalogue_page(DWC_DATA, DWC.url))


# ---- rule tests (synthetic strings, only to exercise the rules) ---------------------------

def test_detect_ignores_policy_text():
    assert detect("Classic", [], "Refunds are not available for pre-ordered items after dispatch.") is None


def test_detect_body_phrase_and_date():
    cs = detect("Classic", [], "Pre-orders open on 5 January 2099. Limited run.")
    assert cs and cs.kind == "preorder"


def test_countdown_with_and_without_offset():
    a = find_countdown_target('<div data-countdown="2099-01-05T18:30:00+05:30"></div>')
    assert a.date == "2099-01-05" and a.datetime_utc == "2099-01-05T13:00:00+00:00"
    b = find_countdown_target('<div data-countdown="2099-01-05 18:30"></div>')
    assert b.date == "2099-01-05" and b.datetime_utc is None   # no offset => never guess a time zone
    assert find_countdown_target("<p>nothing here</p>") is None


# ---- Shopify polling ---------------------------------------------------------------------

def test_baseline_then_new_product_then_no_duplicates(setup):
    db = setup
    older = BWC_DATA["products"][1:]
    r1 = poll_shopify(db, CONFIG, Client(shop(BWC.url, older)), BWC)
    assert r1.baseline and r1.new == 0
    kinds = {r["type"] for r in db.conn.execute("SELECT type FROM release_events")}
    assert "new_listing" not in kinds                      # baseline never floods
    assert "preorder_open" in kinds                        # but a current pre-order is news

    full = Client(shop(BWC.url, BWC_DATA["products"]))
    r2 = poll_shopify(db, CONFIG, full, BWC)
    assert not r2.baseline and r2.new == 1
    ev = db.conn.execute("SELECT * FROM release_events WHERE type = 'new_listing'").fetchall()
    assert len(ev) == 1 and ev[0]["confidence"] == "confirmed" and ev[0]["source_url"].startswith("https://bangalorewatchco.in/")
    assert ev[0]["occurred_at"].endswith("+00:00") and ev[0]["detail"]
    poll_shopify(db, CONFIG, full, BWC)
    assert db.conn.execute("SELECT COUNT(*) FROM release_events WHERE type = 'new_listing'").fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM release_events WHERE type = 'preorder_open'").fetchone()[0] == 2  # executive + statesman, deduped


def test_removed_product_makes_no_event(setup):
    db = setup
    poll_shopify(db, CONFIG, Client(shop(DWC.url, DWC_DATA["products"])), DWC)
    poll_shopify(db, CONFIG, Client(shop(DWC.url, DWC_DATA["products"][1:])), DWC)
    assert db.conn.execute("SELECT COUNT(*) FROM release_events WHERE type = 'new_listing'").fetchone()[0] == 0


def test_failed_or_empty_catalogue_leaves_snapshot_untouched(setup):
    db = setup
    poll_shopify(db, CONFIG, Client(shop(DWC.url, DWC_DATA["products"])), DWC)
    before = db.conn.execute("SELECT COUNT(*), MAX(last_seen_at) FROM catalogue_snapshots").fetchone()
    base = f"{DWC.url}/products.json?limit=250&page="
    for routes in ({base + "1": PoliteFetchError("boom")}, shop(DWC.url, []), {base + "1": b"<html>not json"}):
        with pytest.raises(PoliteFetchError):
            poll_shopify(db, CONFIG, Client(routes), DWC)
    assert tuple(db.conn.execute("SELECT COUNT(*), MAX(last_seen_at) FROM catalogue_snapshots").fetchone()) == tuple(before)


def test_too_many_pages_is_an_error():
    pages = {f"https://x.test/products.json?limit=250&page={n}": json.dumps({"products": [DWC_DATA["products"][0] | {"handle": f"h{n}"}]}).encode()
             for n in range(1, 4)}
    with pytest.raises(CatalogueError):
        fetch_shopify_catalogue(Client(pages), "https://x.test", max_pages=3)


def test_limited_item_goes_through_the_edition_pipeline(setup):
    db = setup
    base = DWC_DATA["products"][0]
    poll_shopify(db, CONFIG, Client(shop(DWC.url, [base])), DWC)
    limited = base | {"id": 999, "handle": "ltd", "title": "Synthetic Test Edition", "tags": [],
                      "body_html": "<p>Limited to 250 pieces. Priced at Rs. 24,995.</p>"}
    r = poll_shopify(db, CONFIG, Client(shop(DWC.url, [base, limited])), DWC)
    assert r.limited_created == 1
    row = db.conn.execute("SELECT * FROM limited_editions").fetchone()
    assert row["edition_size"] == 250 and row["confidence"] == "confirmed"


def test_countdown_read_from_product_page_for_new_preorder(setup):
    db = setup
    base = BWC_DATA["products"][2]
    poll_shopify(db, CONFIG, Client(shop(BWC.url, [base])), BWC)
    pre = base | {"id": 777, "handle": "soon", "title": "Synthetic Soon", "tags": ["pre-order"], "body_html": "<p>Plain.</p>"}
    routes = shop(BWC.url, [base, pre]) | {f"{BWC.url}/products/soon": b'<div data-countdown="2099-03-01T10:00:00+05:30"></div>'}
    poll_shopify(db, CONFIG, Client(routes), BWC)
    d = db.conn.execute("SELECT detail FROM release_events WHERE dedupe_key LIKE 'coming_soon:%soon'").fetchone()["detail"]
    assert "2099-03-01" in d


# ---- auto-watch --------------------------------------------------------------------------

class QuietScraper:
    brand = "DWC"

    def __init__(self):
        self.calls = []

    def parse_product(self, url):
        self.calls.append(url)
        return ScrapedProduct("DWC", "n", url, StockStatus.IN_STOCK, 1000.0, "fake")

    def close(self):
        pass


def test_auto_watch_adds_new_products_quietly_and_not_on_baseline(setup):
    db = setup
    src = DWC.model_copy(update={"auto_watch": True})
    scraper = QuietScraper()
    poll_shopify(db, CONFIG, Client(shop(DWC.url, DWC_DATA["products"][1:])), src, lambda cls: scraper)
    assert db.get_products() == [] and scraper.calls == []            # baseline: nothing watched
    r = poll_shopify(db, CONFIG, Client(shop(DWC.url, DWC_DATA["products"])), src, lambda cls: scraper)
    assert r.watched == 1 and len(db.get_products()) == 1 and len(scraper.calls) == 1


def test_auto_watch_skips_brands_without_a_scraper(setup):
    db = setup
    src = BWC.model_copy(update={"auto_watch": True})
    poll_shopify(db, CONFIG, Client(shop(BWC.url, BWC_DATA["products"][1:])), src)
    r = poll_shopify(db, CONFIG, Client(shop(BWC.url, BWC_DATA["products"])), src)
    assert r.new == 1 and r.watched == 0 and db.get_products() == []


# ---- HMT sitemap -------------------------------------------------------------------------

def test_hmt_sitemap_baseline_then_new_page(setup):
    db = setup
    xml = (FIX / "hmt-sitemap/hmtwatches_in_sitemap_xml.xml").read_bytes()
    r1 = poll_hmt_sitemap(db, CONFIG, Client({HMT.url: xml}), HMT)
    assert r1.baseline and r1.seen > 5
    extra = xml.replace(b"</urlset>", b"<url><loc>https://hmtwatches.in/product-99999-synthetic-new-watch</loc></url></urlset>")
    r2 = poll_hmt_sitemap(db, CONFIG, Client({HMT.url: extra}), HMT)
    assert r2.new == 1
    ev = db.conn.execute("SELECT * FROM release_events WHERE type = 'new_listing'").fetchone()
    assert ev["confidence"] == "confirmed" and "99999" in ev["source_url"]
    with pytest.raises(CatalogueError):
        poll_hmt_sitemap(db, CONFIG, Client({HMT.url: b"<urlset></urlset>"}), HMT)


# ---- runner ------------------------------------------------------------------------------

def test_run_discovery_reports_and_records_failures(setup):
    db = setup
    routes = shop(DWC.url, DWC_DATA["products"])
    report = run_discovery(db, CONFIG, Client(routes), force=True)
    assert report["dwc-shopify"].startswith("ok") and report["bwc-shopify"].startswith("FAILED")
    row = db.conn.execute("SELECT consecutive_failures FROM sources WHERE id = 'bwc-shopify'").fetchone()
    assert row["consecutive_failures"] == 1
    assert run_discovery(db, CONFIG, Client(routes)) == {}            # not due yet


# ---- alerts ------------------------------------------------------------------------------

def _seed(db, n, brand="Bangalore Watch Company"):
    bid = db.conn.execute("SELECT id FROM brands WHERE name = ?", (brand,)).fetchone()["id"]
    for i in range(n):
        db.conn.execute("INSERT INTO release_events (brand_id, type, title, confidence, source_url, dedupe_key, detected_at, detail) "
                        "VALUES (?, 'new_listing', ?, 'confirmed', ?, ?, strftime('%Y-%m-%dT%H:%M:%f+00:00','now'), 'price unknown')",
                        (bid, f"Watch {i}", f"https://e.test/{brand[:3]}{i}", f"k{brand[:3]}{i}"))
    db.conn.commit()


def test_new_release_alert_sent_once_and_filtered_by_followed_brand(setup):
    db = setup
    _seed(db, 2)
    n = FakeNotifier()
    assert send_new_release_alerts(db.conn, [n], followed=["Seiko"]) == 0 and not n.sent
    assert send_new_release_alerts(db.conn, [n], followed=["bangalore watch company"]) == 2
    assert send_new_release_alerts(db.conn, [n]) == 0                  # deduped
    assert "CONFIRMED" in n.sent[0].title and n.sent[0].url


def test_new_release_alert_summarises_many_and_respects_disable(setup):
    db = setup
    _seed(db, 12)
    n = FakeNotifier()
    assert send_new_release_alerts(db.conn, [n], disabled=["new_release"]) == 0
    assert send_new_release_alerts(db.conn, [n]) == 1 and len(n.sent) == 1 and "12 new" in n.sent[0].body


def test_new_release_alert_skipped_when_limited_edition_has_same_url(setup):
    db = setup
    _seed(db, 1)
    url = db.conn.execute("SELECT source_url FROM release_events").fetchone()[0]
    db.conn.execute("INSERT INTO limited_editions (title, confidence, status, created_at, updated_at) VALUES ('x','confirmed','announced','2099','2099')")
    db.conn.execute("INSERT INTO limited_edition_sources (limited_edition_id, source_url, source_type, fetched_at) VALUES (1, ?, 'official', '2099')", (url,))
    db.conn.commit()
    n = FakeNotifier()
    assert send_new_release_alerts(db.conn, [n]) == 0


def test_releases_endpoint_shows_detail(setup, settings):
    from fastapi.testclient import TestClient
    from api.app import create_app
    db = setup
    _seed(db, 1)
    with TestClient(create_app(settings)) as client:
        item = client.get("/releases").json()["items"][0]
    assert item["detail"] == "price unknown" and item["confidence"] == "confirmed"
