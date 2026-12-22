"""New-release discovery for brand stores: Shopify /products.json and HMT's sitemap.

How it works
* A snapshot of every product handle seen is kept per source (`catalogue_snapshots`).
* The FIRST poll of a source is a baseline: it records what is there and emits no `new_listing` events, so adding a
  source never floods you with its whole catalogue. A fetch that is incomplete or empty is an error and never touches
  the snapshot (otherwise the missing products would later look "new").
* A handle not in the snapshot is a `new_listing` event. Pre-order / coming-soon products also get an event, even on
  the baseline, because that is current news. Limited editions found in a product's text go through the same
  pipeline as news (merge, confidence, alerts).
* Auto-watch (per source, off by default) adds NEW products (never the baseline) to the Phase 1 watchlist.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass

from database import Database, StockStatus
from discovery.coming_soon import ComingSoon, detect, find_countdown_target
from editions.extract import analyse, find_references
from editions.pipeline import Candidate, now_text, store_candidate
from intel.config import SourceConfig, SourcesConfig
from intel.http import PoliteClient, PoliteFetchError
from intel.timeutil import parse_utc, to_utc_text
from notifier.messages import inr
from scraper import scraper_for_brand
from scraper.hmt import _LOC_RE, name_from_url, product_id_from_url
from scraper.shopify import CatalogueItem, parse_catalogue_page

logger = logging.getLogger(__name__)
MAX_PAGES = 20
MAX_COUNTDOWN_PAGE_FETCHES = 3   # product pages fetched per poll to look for a countdown
MAX_AUTO_WATCH_PER_POLL = 10


class CatalogueError(PoliteFetchError):
    """The catalogue could not be read completely."""


@dataclass(slots=True)
class PollResult:
    baseline: bool = False
    seen: int = 0
    new: int = 0
    coming_soon: int = 0
    limited_created: int = 0
    watched: int = 0

    def summary(self) -> str:
        head = f"baseline of {self.seen} product(s) recorded" if self.baseline else f"{self.new} new of {self.seen}"
        extra = [f"{self.coming_soon} coming-soon/pre-order", f"{self.limited_created} limited edition(s)", f"{self.watched} auto-watched"]
        shown = [e for e in extra if not e.startswith("0 ")]
        return head + ("; " + ", ".join(shown) if shown else "")


# ----------------------------------------------------------------------- shared pieces

def fetch_shopify_catalogue(client: PoliteClient, store_url: str, max_pages: int = MAX_PAGES) -> list[CatalogueItem]:
    items: dict[str, CatalogueItem] = {}
    for page in range(1, max_pages + 1):
        result = client.get(f"{store_url.rstrip('/')}/products.json?limit=250&page={page}", accept="application/json")
        try:
            data = json.loads(result.content)
        except ValueError as exc:
            raise CatalogueError(f"Not JSON: {store_url} page {page}") from exc
        page_items = parse_catalogue_page(data, store_url)
        if not page_items:
            break
        for item in page_items:
            items.setdefault(item.handle, item)
    else:
        raise CatalogueError(f"{store_url}: more than {max_pages} pages; refusing to treat a partial list as complete")
    if not items:
        raise CatalogueError(f"{store_url}: /products.json listed no products")
    return list(items.values())


def diff_snapshot(conn: sqlite3.Connection, source_id: str, seen: dict[str, str]) -> tuple[set[str], bool]:
    """Record `seen` ({handle_or_url: raw_json}); return (new handles, was this the baseline poll)."""
    known = {r["handle_or_url"] for r in conn.execute("SELECT handle_or_url FROM catalogue_snapshots WHERE source_id = ?", (source_id,))}
    baseline = not known
    now = now_text()
    with conn:
        for key, raw in seen.items():
            if key in known:
                conn.execute("UPDATE catalogue_snapshots SET last_seen_at = ? WHERE source_id = ? AND handle_or_url = ?", (now, source_id, key))
            else:
                conn.execute("INSERT INTO catalogue_snapshots (source_id, handle_or_url, first_seen_at, last_seen_at, raw_json) VALUES (?, ?, ?, ?, ?)",
                             (source_id, key, now, now, raw))
    return set(seen) - known, baseline


def _add_event(conn, brand_id, type_, title, occurred_at, confidence, url, dedupe_key, detail) -> None:
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO release_events (brand_id, type, title, occurred_at, detected_at, confidence, source_url, dedupe_key, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (brand_id, type_, title, occurred_at, now_text(), confidence, url, dedupe_key, detail))


def _brand_id(conn, name: str | None) -> int | None:
    row = conn.execute("SELECT id FROM brands WHERE name = ?", (name,)).fetchone() if name else None
    return row["id"] if row else None


def _confidence(config: SourcesConfig, source: SourceConfig, url: str) -> str:
    return "confirmed" if source.trust == "official" and source.brand and config.is_official_url(source.brand, url) else "reported"


def _utc(published_at: str | None) -> str | None:
    try:
        return to_utc_text(parse_utc(published_at)) if published_at else None
    except ValueError:
        return None


def _availability(item: CatalogueItem) -> str:
    return {"IN_STOCK": "in stock", "OUT_OF_STOCK": "out of stock"}.get(item.status.value, "availability unknown")


# ----------------------------------------------------------------------- pollers

def _record_store_limited(conn, source: SourceConfig, item: CatalogueItem, brand_id, confidence: str, occurred: str | None,
                          cs: ComingSoon | None, sale_date: str | None, sale_utc: str | None, baseline: bool) -> int:
    """Record a limited edition sold in a brand store. Returns 1 if a new edition was created.

    For a store product the product title IS the edition's name, the store's own price is its price, and the size is read
    from the description only when it states exactly one. On the baseline poll only products that are live now (in stock or
    pre-order) are recorded: old sold-out catalogue entries say nothing about what is happening today.
    """
    text = re.sub(r"\s+", " ", f"{item.title}. {item.body_text}").strip()
    signals = analyse(text)
    if not signals.is_limited:
        return 0
    live = item.status is StockStatus.IN_STOCK or cs is not None
    if baseline and not live:
        return 0
    sizes = [f for f in signals.sizes]
    size = sizes[0].value if len(sizes) == 1 else None
    refs = find_references(item.title)
    quote = next((q for q in ([f.quote for f in sizes] + signals.quotes) if q and q in text), item.title)
    notes = None if len(sizes) <= 1 else "The description gives several piece counts; edition size left unknown"
    status = "on_sale" if item.status is StockStatus.IN_STOCK and cs is None else None
    cand = Candidate(
        title=item.title, model=None, reference=refs[0] if len(refs) == 1 else None, size=size,
        price=item.price if item.price and item.price > 0 else None, sale_date=sale_date, quote=quote[:500], notes=notes,
        sale_datetime_utc=sale_utc, sale_channel="brand_site" if confidence == "confirmed" else "retailer",
        announce_date=occurred, status=status, product_url=item.url)
    with conn:
        _, created = store_candidate(
            conn, brand_id, cand, source_url=item.url, source_type="official" if confidence == "confirmed" else "retailer",
            source_id=source.id, confidence=confidence, india_flag=None, announce_date=occurred, now=now_text())
    return int(created)


def poll_shopify(db: Database, config: SourcesConfig, client: PoliteClient, source: SourceConfig,
                 scraper_factory=None) -> PollResult:
    conn = db.conn
    items = fetch_shopify_catalogue(client, source.url)          # raises before anything is stored
    brand_id = _brand_id(conn, source.brand)
    signals = {i.handle: detect(i.title, i.tags, i.body_text) for i in items}
    raw = {i.handle: json.dumps({"title": i.title, "price": i.price, "status": i.status.value,
                                 "tags": list(i.tags), "published_at": i.published_at}) for i in items}
    new, baseline = diff_snapshot(conn, source.id, raw)
    result = PollResult(baseline=baseline, seen=len(items), new=0 if baseline else len(new))
    countdown_fetches = 0
    fresh_products: list[CatalogueItem] = []

    for item in items:
        confidence = _confidence(config, source, item.url)
        occurred = _utc(item.published_at)
        is_new = item.handle in new
        if is_new and not baseline:
            price = f"price {inr(item.price)}" if item.price is not None else "price unknown"
            _add_event(conn, brand_id, "new_listing", item.title, occurred, confidence, item.url,
                       f"new_listing:{source.id}:{item.handle}", f"{price}; {_availability(item)}")
            fresh_products.append(item)

        cs: ComingSoon | None = signals[item.handle]
        sale_date = sale_utc = None
        if cs is not None:
            sale_date, sale_utc = cs.date, cs.datetime_utc
            if sale_date is None and is_new and countdown_fetches < MAX_COUNTDOWN_PAGE_FETCHES:
                countdown_fetches += 1
                try:
                    page = client.get(item.url, accept="text/html")
                    found = find_countdown_target(page.text)
                    if found:
                        sale_date, sale_utc = found.date, found.datetime_utc
                except PoliteFetchError as exc:
                    logger.info("Could not read %s for a countdown: %s", item.url, exc)
            when = f"; launch date {sale_date}" if sale_date else "; launch date not stated"
            _add_event(conn, brand_id, "preorder_open" if cs.kind == "preorder" else "announced", item.title, None, confidence,
                       item.url, f"coming_soon:{source.id}:{item.handle}",
                       f"{'Pre-order' if cs.kind == 'preorder' else 'Coming soon'} ({cs.evidence}){when}")
            result.coming_soon += 1

        if is_new:
            result.limited_created += _record_store_limited(
                conn, source, item, brand_id, confidence, occurred, cs, sale_date, sale_utc, baseline)

    if source.auto_watch and not baseline and fresh_products:
        result.watched = auto_watch(db, source.brand, fresh_products, scraper_factory)
    return result


def poll_hmt_sitemap(db: Database, config: SourcesConfig, client: PoliteClient, source: SourceConfig,
                     scraper_factory=None) -> PollResult:
    conn = db.conn
    xml = client.get(source.url, accept="application/xml,text/xml").text
    found: dict[str, tuple[str, str]] = {}
    for url in _LOC_RE.findall(xml):
        pid = product_id_from_url(url)
        if pid and pid not in found:
            found[pid] = (url, name_from_url(url) or f"HMT {pid}")
    if not found:
        raise CatalogueError(f"No product URLs in {source.url}")
    new, baseline = diff_snapshot(conn, source.id, {pid: json.dumps({"url": url, "title": name}) for pid, (url, name) in found.items()})
    result = PollResult(baseline=baseline, seen=len(found), new=0 if baseline else len(new))
    brand_id = _brand_id(conn, source.brand)
    if not baseline:
        for pid in sorted(new):
            url, name = found[pid]
            _add_event(conn, brand_id, "new_listing", name, None, _confidence(config, source, url), url,
                       f"new_listing:{source.id}:{pid}", "New product page in HMT's sitemap; name taken from the page address")
    return result


def auto_watch(db: Database, brand: str | None, items: list[CatalogueItem], scraper_factory=None) -> int:
    """Add new products to the Phase 1 watchlist and check each once, quietly (the new-release alert covers it).

    Only brands that already have a stock scraper can be watched (DWC, Seiko, HMT).
    """
    scraper_cls = scraper_for_brand(brand) if brand else None
    if scraper_cls is None:
        logger.warning("auto_watch: no stock scraper for brand %r; cannot watch its products", brand)
        return 0
    from services.monitor import MonitorService

    added = 0
    with MonitorService(db, scraper_factory=scraper_factory) as monitor:
        for item in items[:MAX_AUTO_WATCH_PER_POLL]:
            if not scraper_cls.is_product_url(item.url) or db.get_product_by_url(item.url):
                continue
            product = db.add_product(brand=scraper_cls.brand, name=item.title, url=item.url)
            monitor.check_product(product, notify=False)
            added += 1
    return added
