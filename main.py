"""Watch Hunter command line: one monitoring run (used by GitHub Actions / cron)."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from config import LOG_DIR, Config, ConfigError, load_config
from database import Database, StockStatus
from notifier import Notifier, TelegramNotifier
from services import CheckResult, MonitorService, WatchlistError, load_watchlist

logger = logging.getLogger("watch_hunter")


def setup_logging(level: str = "INFO") -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")

    file_handler = RotatingFileHandler(
        LOG_DIR / "watch_hunter.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(fmt)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(getattr(logging, level, logging.INFO))
    root.addHandler(file_handler)
    root.addHandler(console_handler)
    # urllib3 logs full request URLs at DEBUG, which would leak the bot token.
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def run_database_test() -> bool:
    """Exercise the database layer against an in-memory SQLite database."""
    logger.info("Running database test (in-memory)")
    checks: list[tuple[str, bool]] = []

    with Database(":memory:") as db:
        product = db.add_product(
            brand="HMT",
            name="Pilot",
            url="https://example.com/hmt-pilot",
            category="Mechanical",
            status=StockStatus.OUT_OF_STOCK,
            price=3500.0,
        )
        checks.append(("product inserted", product.id is not None))
        checks.append(("lookup by URL", db.get_product_by_url(product.url) == product))
        checks.append(("duplicate URL ignored", db.add_product("HMT", "Pilot", product.url).id == product.id))
        checks.append(("initial history row", len(db.get_stock_history(product.id)) == 1))

        restock = db.update_product(product.id, StockStatus.IN_STOCK, price=3500.0)
        checks.append(("OUT_OF_STOCK -> IN_STOCK changed", restock.status_changed is True))
        checks.append(("previous_status recorded",
                       restock.product.previous_status == StockStatus.OUT_OF_STOCK))
        checks.append(("history row added on change", len(db.get_stock_history(product.id)) == 2))

        same = db.update_product(product.id, StockStatus.IN_STOCK, price=3500.0)
        checks.append(("IN_STOCK -> IN_STOCK not changed", same.status_changed is False))
        checks.append(("no history row without change", len(db.get_stock_history(product.id)) == 2))

        price_drop = db.update_product(product.id, StockStatus.IN_STOCK, price=3200.0)
        checks.append(("price change detected",
                       price_drop.price_changed and not price_drop.status_changed))

        history = db.get_stock_history(product.id)
        checks.append(("history order", [h.status for h in history] == [
            StockStatus.OUT_OF_STOCK, StockStatus.IN_STOCK, StockStatus.IN_STOCK]))
        checks.append(("get_products", len(db.get_products()) == 1))
        checks.append(("get_products by status", len(db.get_products(StockStatus.OUT_OF_STOCK)) == 0))

        for entry in history:
            logger.info("  history: %s %-12s price=%s", entry.checked_at, entry.status, entry.price)

    for label, ok in checks:
        logger.info("  [%s] %s", "PASS" if ok else "FAIL", label)
    passed = all(ok for _, ok in checks)
    logger.info("Database test %s (%d/%d checks)",
                "passed" if passed else "FAILED", sum(ok for _, ok in checks), len(checks))
    return passed


def print_result(result: CheckResult) -> None:
    """One line per product; changes and alerts are marked so they stand out in long runs."""
    product = result.product
    label = f"{product.brand:<6}| {product.name}"
    if not result.ok:
        print(f"  ERROR        | {label} | {result.error}")
        return
    price = f"₹{product.price:,.0f}" if product.price is not None else "?"
    note = f"  (was {product.previous_status})" if result.status_changed else ""
    if result.alert:
        note += f"  >> ALERT {result.alert.title} ({'sent' if result.alert_sent else 'NOT sent'})"
    print(f"  {product.current_status:<12} | {label} | {price}{note}")


def build_notifiers(config: Config) -> list[Notifier]:
    if not config.telegram_enabled:
        logger.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set: alerts will only be logged")
        return []
    return [TelegramNotifier(config.telegram_bot_token, config.telegram_chat_id, config.request_timeout)]


def run_monitor(config: Config) -> int:
    """One monitoring run: sync the watchlist, check every product, alert on restocks."""
    try:
        watchlist = load_watchlist(config.watched_products_path)
    except WatchlistError as exc:
        logger.error("%s", exc)
        return 1

    notifiers = build_notifiers(config)
    try:
        with Database(config.database_path) as db, MonitorService(
            db, notifiers, timeout=config.request_timeout
        ) as monitor:
            sync = monitor.sync_watchlist(watchlist)
            if sync.added:
                logger.info("Added %d new product(s)", sync.added)
            results = monitor.run(quiet_ids=sync.quiet_ids)
    finally:
        for notifier in notifiers:
            notifier.close()

    for result in results:
        print_result(result)
    failures = sum(not r.ok for r in results)
    alerts = sum(r.alert is not None for r in results)
    logger.info("Done: %d ok, %d failed, %d alert(s)", len(results) - failures, failures, alerts)
    if not results:
        logger.error("No products to check: add some to %s", config.watched_products_path.name)
        return 1
    # Exit 1 only when nothing could be checked (site down, scraper broken).
    # A single flaky product shouldn't fail a scheduled run; it's logged above.
    return 1 if failures == len(results) else 0


def run_phase2_hooks(config: Config) -> None:
    """Phase 2 work that must follow each stock check (limited-edition lifecycle, sale reminders).

    Never raises and never changes the stock job's exit code. Set PHASE2_HOOKS=0 to switch it off.
    """
    if os.getenv("PHASE2_HOOKS", "1").strip() == "0":
        return
    try:
        from intel.post_monitor import run_post_monitor

        run_post_monitor(config)
    except Exception:  # noqa: BLE001 - must never affect the Phase 1 job
        logger.exception("Phase 2 post-monitor step failed (the stock check itself is unaffected)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch Hunter: check watched products once")
    parser.add_argument("--db-test", action="store_true",
                        help="run the database self-test (in-memory) and exit")
    args = parser.parse_args()

    setup_logging()

    if args.db_test:
        return 0 if run_database_test() else 1

    try:
        config = load_config(require_telegram=False)
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1
    setup_logging(config.log_level)
    exit_code = run_monitor(config)
    run_phase2_hooks(config)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
