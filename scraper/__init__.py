"""Website scrapers. Each brand has one scraper class; all inherit BaseScraper."""

from scraper.base_scraper import (
    BaseScraper,
    BlockedError,
    DiscoveredProduct,
    FetchError,
    InvalidPageError,
    ScrapedProduct,
    ScraperError,
)
from scraper.dwc import DWCScraper
from scraper.hmt import HMTScraper
from scraper.seiko import SeikoScraper
from scraper.shopify import ShopifyScraper

SCRAPER_CLASSES: tuple[type[BaseScraper], ...] = (HMTScraper, DWCScraper, SeikoScraper)

# Lower-case brand -> scraper class.
SCRAPERS: dict[str, type[BaseScraper]] = {cls.brand.lower(): cls for cls in SCRAPER_CLASSES}


def supported_brands() -> list[str]:
    return [cls.brand for cls in SCRAPER_CLASSES]


def scraper_for_brand(brand: str) -> type[BaseScraper] | None:
    return SCRAPERS.get(brand.strip().lower())


def scraper_for_url(url: str) -> type[BaseScraper] | None:
    """The scraper whose website hosts `url`, if any (by domain only)."""
    return next((cls for cls in SCRAPER_CLASSES if cls.handles_domain(url)), None)


__all__ = [
    "SCRAPERS",
    "SCRAPER_CLASSES",
    "BaseScraper",
    "BlockedError",
    "DWCScraper",
    "DiscoveredProduct",
    "FetchError",
    "HMTScraper",
    "InvalidPageError",
    "ScrapedProduct",
    "ScraperError",
    "SeikoScraper",
    "ShopifyScraper",
    "scraper_for_brand",
    "scraper_for_url",
    "supported_brands",
]
