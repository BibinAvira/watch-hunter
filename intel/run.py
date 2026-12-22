"""Run Phase 2 jobs.

    python -m intel.run --task discovery       poll brand stores for new products / pre-orders
    python -m intel.run --task news            fetch due news feeds + Titan press releases
    python -m intel.run --task curated         import curated_releases.json
    python -m intel.run --task analytics       rebuild the stock statistics cache now (also done daily by --task all)
    python -m intel.run --task all             news, curated entries, then Telegram alerts for new limited editions
    python -m intel.run --task news --force    ignore poll intervals
    python -m intel.run --show                 print limited editions (times in IST)
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import timedelta

from config import load_config
from database import Database
from database.repos.brands import record_poll, sync_brands, sync_sources
from discovery.news import looks_like_watch_release, parse_feed, parse_titan_article, titan_article_links
from editions.curated import import_curated_file
from editions.lifecycle import advance_statuses, link_products
from editions.lifecycle_alerts import send_lifecycle_alerts, send_sale_reminders
from analytics.stats import refresh_all
from discovery.alerts import send_new_release_alerts
from discovery.catalogue import poll_hmt_sitemap, poll_shopify
from editions.alerts import send_new_limited_edition_alerts
from editions.pipeline import ItemText, record_item
from intel.config import SourceConfig, SourcesConfig, load_sources
from intel.source_health import send_source_health_alerts
from intel.http import AccessDenied, PoliteClient, PoliteFetchError
from intel.timeutil import format_ist, parse_utc, utc_now
from intel.notify import build_notifiers

logger = logging.getLogger("watch_hunter.intel")
MAX_TITAN_ARTICLES_PER_RUN = 8
TITAN_BACKFILL_PAGES = 25       # first run only: walk back through older press releases
TITAN_BACKFILL_ARTICLES = 40


ANALYTICS_META_KEY = "analytics_last_run"
ANALYTICS_EVERY = timedelta(hours=23)


def analytics_due(db: Database) -> bool:
    """The stats cache is refreshed about once a day; `--task all` runs every 30 minutes, so check the clock."""
    last = db.get_meta(ANALYTICS_META_KEY)
    return last is None or utc_now() >= parse_utc(last) + ANALYTICS_EVERY


def is_due(conn, source: SourceConfig, force: bool = False) -> bool:
    if force:
        return True
    row = conn.execute("SELECT last_polled_at FROM sources WHERE id = ?", (source.id,)).fetchone()
    if not row or not row["last_polled_at"]:
        return True
    return utc_now() >= parse_utc(row["last_polled_at"]) + timedelta(minutes=source.poll_interval_minutes)


def _process(conn, config: SourcesConfig, items: list[ItemText]) -> tuple[int, int]:
    created = merged = 0
    for item in items:
        outcome = record_item(conn, config, item)
        created += len(outcome.created)
        merged += len(outcome.merged)
    return created, merged


def poll_rss(conn, config, client: PoliteClient, source: SourceConfig) -> tuple[int, int]:
    row = conn.execute("SELECT etag, last_modified FROM sources WHERE id = ?", (source.id,)).fetchone()
    result = client.get(source.url, accept="application/rss+xml, application/xml, text/xml, */*",
                        etag=row["etag"], last_modified=row["last_modified"])
    if result.not_modified:
        record_poll(conn, source.id, ok=True, status="304")
        return 0, 0
    counts = _process(conn, config, parse_feed(result.content, source.id, source.brand))
    record_poll(conn, source.id, ok=True, status=str(result.status), etag=result.etag, last_modified=result.last_modified)
    return counts


def poll_titan(conn, config, client: PoliteClient, source: SourceConfig) -> tuple[int, int]:
    known = {r["url"] for r in conn.execute("SELECT url FROM news_items")}
    first_run = not conn.execute("SELECT 1 FROM news_items WHERE source_id = ?", (source.id,)).fetchone()
    fresh: list[str] = []
    for page in range(TITAN_BACKFILL_PAGES if first_run else 1):
        try:
            listing = client.get(source.url if page == 0 else f"{source.url}?page={page}", accept="text/html")
        except PoliteFetchError:
            if page == 0:
                raise
            break  # an older page failing only ends the backfill
        links = titan_article_links(listing.text)
        fresh += [u for u in links if u not in known and u not in fresh and looks_like_watch_release("", u)]
        if not links:
            break
    items = []
    failed: list[str] = []
    wanted = fresh[: TITAN_BACKFILL_ARTICLES if first_run else MAX_TITAN_ARTICLES_PER_RUN]
    for url in wanted:
        try:
            page = client.get(url, accept="text/html")
        except AccessDenied:
            raise  # the site said no: stop, never retry or evade
        except PoliteFetchError as exc:
            # One article failing must not throw away the rest. It is not stored, so the next run retries it.
            logger.warning("Titan article skipped (will retry next run): %s: %s", url, exc)
            failed.append(url)
            continue
        item = parse_titan_article(page.text, url, source.id)
        if item:
            items.append(item)
    if wanted and failed and not items and len(failed) == len(wanted):
        raise PoliteFetchError(f"Every Titan article request failed ({len(failed)})")
    counts = _process(conn, config, items)
    record_poll(conn, source.id, ok=True, status=f"{len(items)} new article(s)" + (f", {len(failed)} skipped" if failed else ""))
    return counts


def run_discovery(db: Database, config: SourcesConfig, client: PoliteClient, force: bool = False,
                  scraper_factory=None) -> dict[str, str]:
    """Poll due brand stores (Shopify /products.json, HMT sitemap) for new products and pre-orders."""
    report = {}
    for source in config.enabled_sources("shopify", "html"):
        if source.type == "shopify":
            poller = poll_shopify
        elif source.options.get("parser") == "hmt-sitemap":
            poller = poll_hmt_sitemap
        else:
            continue
        if not is_due(db.conn, source, force):
            continue
        try:
            result = poller(db, config, client, source, scraper_factory)
            record_poll(db.conn, source.id, ok=True, status=f"{result.seen} products")
            report[source.id] = "ok: " + result.summary()
        except PoliteFetchError as exc:
            failures = record_poll(db.conn, source.id, ok=False, status="error", error=str(exc)[:300])
            report[source.id] = f"FAILED ({failures} in a row): {exc}"
    return report


def run_news(db: Database, config: SourcesConfig, client: PoliteClient, force: bool = False) -> dict[str, str]:
    report = {}
    for source in config.enabled_sources("rss", "html"):
        poller = poll_rss if source.type == "rss" else poll_titan if source.options.get("parser") == "titan-news" else None
        if poller is None or not is_due(db.conn, source, force):
            continue
        try:
            created, merged = poller(db.conn, config, client, source)
            report[source.id] = f"ok: {created} new limited edition(s), {merged} merged"
        except PoliteFetchError as exc:
            failures = record_poll(db.conn, source.id, ok=False, status="error", error=str(exc)[:300])
            report[source.id] = f"FAILED ({failures} in a row): {exc}"
    return report


def show_editions(db: Database) -> None:
    rows = db.conn.execute(
        """SELECT le.*, b.name AS brand FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id
           ORDER BY le.created_at DESC, le.id""").fetchall()
    if not rows:
        print("No limited editions yet. Run: python -m intel.run --task news")
        return
    for r in rows:
        size = r["edition_size"] if r["edition_size"] is not None else "unknown"
        price = f"₹{r['price_inr']:,.0f}" if r["price_inr"] is not None else "unknown"
        sale = format_ist(r["sale_datetime_utc"]) if r["sale_datetime_utc"] else (r["sale_date"] or "unknown")
        print(f"[{r['confidence'].upper()}] {r['brand'] or 'unknown brand'}: {r['title']}")
        print(f"    edition size: {size} | price: {price} | sale: {sale} | status: {r['status']}")
        for s in db.conn.execute("SELECT source_url, source_type FROM limited_edition_sources WHERE limited_edition_id = ?", (r["id"],)):
            print(f"    source ({s['source_type']}): {s['source_url']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch Hunter Phase 2 jobs")
    parser.add_argument("--task", choices=["discovery", "news", "curated", "alerts", "analytics", "all"], help="job to run")
    parser.add_argument("--force", action="store_true", help="ignore poll intervals")
    parser.add_argument("--show", action="store_true", help="print limited editions")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    settings = load_config(require_telegram=False)
    sources = load_sources()
    with Database(settings.database_path) as db:
        sync_brands(db.conn, sources)
        sync_sources(db.conn, sources)
        if args.task in ("discovery", "news", "all"):
            with PoliteClient(timeout=settings.request_timeout) as client:
                if args.task in ("discovery", "all"):
                    for source_id, line in run_discovery(db, sources, client, args.force).items():
                        print(f"{source_id:<18} {line}")
                if args.task in ("news", "all"):
                    for source_id, line in run_news(db, sources, client, args.force).items():
                        print(f"{source_id:<18} {line}")
        if args.task == "analytics" or (args.task == "all" and analytics_due(db)):
            counts = refresh_all(db.conn)
            db.set_meta(ANALYTICS_META_KEY, utc_now().isoformat(timespec="seconds"))
            print(f"stock stats refreshed: {counts['products']} product(s), {counts['brands']} brand(s)")
        if args.task in ("curated", "all"):
            counts = import_curated_file(db.conn, sources)
            print(f"curated_releases.json: {counts['created']} new, {counts['merged']} already known")
            link_products(db.conn)
            advance_statuses(db.conn)
        if args.task in ("alerts", "all"):
            notifiers = build_notifiers(settings)
            try:
                disabled = settings.disabled_alert_types
                print(f"limited-edition alerts sent: {send_new_limited_edition_alerts(db.conn, notifiers, disabled)}")
                print(f"new-release alerts sent: {send_new_release_alerts(db.conn, notifiers, settings.followed_brands, disabled)}")
                print(f"on-sale / sold-out alerts sent: {send_lifecycle_alerts(db.conn, notifiers, disabled)}")
                print(f"source-failure alerts sent: {send_source_health_alerts(db.conn, notifiers, disabled=disabled)}")
                print(f"sale reminders sent: {send_sale_reminders(db.conn, notifiers, disabled)}")
            finally:
                for notifier in notifiers:
                    notifier.close()
        if args.show or not args.task:
            show_editions(db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
