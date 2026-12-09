"""The monitoring run: scrape every product, save the result, send alerts."""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from database import Database, Product, StockStatus
from scraper import BaseScraper, ScrapedProduct, ScraperError, scraper_for_brand, scraper_for_url
from services.alerts import StockAlert, alert_for
from services.watchlist import Watchlist

if TYPE_CHECKING:
    from notifier.base import Notifier

logger = logging.getLogger(__name__)

ScraperFactory = Callable[[type[BaseScraper]], BaseScraper]


class UnsupportedProductError(ValueError):
    """No scraper handles this brand / URL combination."""


@dataclass(slots=True)
class SyncResult:
    added: int = 0
    # Products added by a brand's *first* catalogue import. Their first check
    # records the current status without alerting, so importing ~100 watches
    # doesn't send a message for every one that happens to be in stock.
    quiet_ids: set[int] = field(default_factory=set)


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

    def sync_watchlist(self, watchlist: Watchlist) -> SyncResult:
        """Add watchlist products, and every catalogue product of brand-wide entries,
        that aren't in the database yet."""
        result = SyncResult()
        for entry in watchlist.products:
            if self.db.get_product_by_url(entry.url) is not None:
                continue
            try:
                self.add_product(entry.url, entry.name, entry.brand, entry.category)
            except UnsupportedProductError as exc:
                logger.warning("Skipping watchlist entry %s: %s", entry.name, exc)
                continue
            result.added += 1

        for entry in watchlist.brands:
            self._sync_brand(entry, result)
        return result

    def _sync_brand(self, entry, result: SyncResult) -> None:
        scraper_cls = scraper_for_brand(entry.brand)
        if scraper_cls is None:
            logger.warning("Skipping brand-wide entry: unsupported brand %r", entry.brand)
            return
        try:
            discovered = self._scraper(scraper_cls).discover_products()
        except NotImplementedError:
            logger.warning("%s can't list its catalogue; add its products one by one", scraper_cls.brand)
            return
        except ScraperError as exc:
            # Keep going: products found on earlier runs are still checked.
            logger.error("Could not list %s products: %s", scraper_cls.brand, exc)
            return

        meta_key = f"catalogue_imported:{scraper_cls.brand}"
        first_import = self.db.get_meta(meta_key) is None
        added = 0
        for item in discovered:
            if not entry.wants(item.name, item.url) or not scraper_cls.is_product_url(item.url):
                continue
            if self.db.get_product_by_url(item.url) is not None:
                continue
            product = self.db.add_product(brand=scraper_cls.brand, name=item.name, url=item.url)
            added += 1
            if first_import:
                result.quiet_ids.add(product.id)
            else:
                logger.info("New %s product listed: %s", scraper_cls.brand, item.name)
        result.added += added
        if first_import:
            self.db.set_meta(meta_key, str(len(discovered)))
            logger.info("Imported %d %s product(s); their first check won't send alerts",
                        added, scraper_cls.brand)

    # ---------------------------------------------------------------- checks

    def run(self, quiet_ids: Collection[int] = ()) -> list[CheckResult]:
        """Check every product in the database. Products in quiet_ids don't alert this time."""
        products = self.db.get_products()
        logger.info("Checking %d product(s)", len(products))
        return [self.check_product(p, notify=p.id not in quiet_ids) for p in products]

    def check_product(self, product: Product, notify: bool = True) -> CheckResult:
        try:
            scraper_cls = resolve_scraper(product.brand, product.url)
            scraped = self._scraper(scraper_cls).parse_product(product.url)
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

        if scraped.name and scraped.name != product.name and scraper_cls.is_placeholder_name(
            product.name, product.url
        ):
            self.db.rename_product(product.id, scraped.name)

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

    def _scraper(self, scraper_cls: type[BaseScraper]) -> BaseScraper:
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
