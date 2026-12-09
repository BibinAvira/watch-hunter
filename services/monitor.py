"""The monitoring run: scrape every product, save the result, send alerts."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from database import Database, Product, StockStatus
from scraper import BaseScraper, ScrapedProduct, ScraperError, scraper_for_brand, scraper_for_url
from services.alerts import StockAlert, alert_for
from services.watchlist import WatchedProduct

if TYPE_CHECKING:
    from notifier.base import Notifier

logger = logging.getLogger(__name__)

ScraperFactory = Callable[[type[BaseScraper]], BaseScraper]


class UnsupportedProductError(ValueError):
    """No scraper handles this brand / URL combination."""


@dataclass(frozen=True, slots=True)
class CheckResult:
    product: Product                  # state after the check
    scraped: ScrapedProduct | None    # None when the check failed
    error: str | None = None
    status_changed: bool = False
    alert: StockAlert | None = None
    alert_sent: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None


def resolve_scraper(brand: str | None, url: str) -> type[BaseScraper]:
    """The scraper for a brand/URL pair, checking that the URL belongs to it.

    With no brand, the brand is inferred from the URL's website.
    """
    scraper_cls = scraper_for_brand(brand) if brand else scraper_for_url(url)
    if scraper_cls is None:
        raise UnsupportedProductError(
            f"Unsupported brand {brand!r}" if brand else f"No supported brand for URL {url}"
        )
    if not scraper_cls.is_product_url(url):
        raise UnsupportedProductError(f"Not a {scraper_cls.brand} product URL: {url}")
    return scraper_cls


class MonitorService:
    def __init__(
        self,
        db: Database,
        notifiers: Sequence[Notifier] = (),
        timeout: float = 10,
        scraper_factory: ScraperFactory | None = None,
    ) -> None:
        self.db = db
        self.notifiers = list(notifiers)
        self._factory = scraper_factory or (lambda cls: cls(timeout=timeout))
        self._scrapers: dict[type[BaseScraper], BaseScraper] = {}

    # --------------------------------------------------------------- products

    def add_product(
        self, url: str, name: str, brand: str | None = None, category: str | None = None
    ) -> Product:
        """Validate and store a product. Returns the existing one if the URL is already tracked."""
        scraper_cls = resolve_scraper(brand, url)
        return self.db.add_product(brand=scraper_cls.brand, name=name, url=url.strip(), category=category)

    def sync_watchlist(self, entries: Iterable[WatchedProduct]) -> int:
        """Add watchlist entries that aren't in the database yet. Returns how many were added."""
        added = 0
        for entry in entries:
            if self.db.get_product_by_url(entry.url) is not None:
                continue
            try:
                self.add_product(entry.url, entry.name, entry.brand, entry.category)
            except UnsupportedProductError as exc:
                logger.warning("Skipping watchlist entry %s: %s", entry.name, exc)
                continue
            added += 1
        return added

    # ---------------------------------------------------------------- checks

    def run(self) -> list[CheckResult]:
        """Check every product in the database."""
        products = self.db.get_products()
        logger.info("Checking %d product(s)", len(products))
        return [self.check_product(product) for product in products]

    def check_product(self, product: Product, notify: bool = True) -> CheckResult:
        try:
            scraper = self._scraper_for(product)
            scraped = scraper.parse_product(product.url)
        except (ScraperError, UnsupportedProductError) as exc:
            logger.error("Could not check #%d %s: %s", product.id, product.name, exc)
            return CheckResult(product=product, scraped=None, error=str(exc))

        # UNKNOWN means "couldn't tell this time": keep the last known status
        # so a flaky page doesn't cause IN_STOCK -> UNKNOWN -> IN_STOCK alerts.
        status = scraped.status
        if status is StockStatus.UNKNOWN:
            logger.warning("#%d %s: availability unclear, keeping %s",
                           product.id, product.name, product.current_status)
            status = product.current_status

        update = self.db.update_product(product.id, status, scraped.price)
        alert = alert_for(product, update.product)
        sent = self._dispatch(alert) if alert and notify else False
        return CheckResult(
            product=update.product,
            scraped=scraped,
            status_changed=update.status_changed,
            alert=alert,
            alert_sent=sent,
        )

    def _scraper_for(self, product: Product) -> BaseScraper:
        scraper_cls = resolve_scraper(product.brand, product.url)
        if scraper_cls not in self._scrapers:
            self._scrapers[scraper_cls] = self._factory(scraper_cls)
        return self._scrapers[scraper_cls]

    def _dispatch(self, alert: StockAlert) -> bool:
        if not self.notifiers:
            logger.warning("ALERT (no notifier configured): %s %s %s",
                           alert.title, alert.product.brand, alert.product.name)
            return False
        sent = False
        for notifier in self.notifiers:
            try:
                sent = notifier.notify(alert) or sent
            except Exception:  # a broken channel must not stop the run
                logger.exception("Notifier %s failed", notifier.name)
        return sent

    def close(self) -> None:
        for scraper in self._scrapers.values():
            scraper.close()
        self._scrapers.clear()

    def __enter__(self) -> MonitorService:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
