"""Shared scraping infrastructure: HTTP fetching, error types, result model."""

from __future__ import annotations

import json
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from database.models import StockStatus

logger = logging.getLogger(__name__)

USER_AGENT = "WatchHunter/0.6 (personal stock monitor; python-requests)"

_PRICE_RE = re.compile(r"(₹|\brs\.?|\binr)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE)
_BOT_CHECK_MARKERS = ("enable javascript", "location.reload", "checking your browser", "captcha")


class ScraperError(Exception):
    """Base class for all scraping failures."""


class FetchError(ScraperError):
    """The page could not be downloaded: timeout, connection problem or HTTP error."""


class InvalidPageError(ScraperError):
    """The page was downloaded but isn't usable (empty, wrong format, missing data, bad URL)."""


class BlockedError(InvalidPageError):
    """The site answered with a bot check / JavaScript challenge instead of content."""


@dataclass(frozen=True, slots=True)
class DiscoveredProduct:
    """A product found by browsing a store's catalogue (not yet checked)."""

    url: str
    name: str


@dataclass(frozen=True, slots=True)
class ScrapedProduct:
    brand: str
    name: str
    url: str
    status: StockStatus
    price: float | None
    source: str  # where the data came from, e.g. "product_page", "listing", "shopify_json"


def parse_price(text: str | None, require_currency: bool = False) -> float | None:
    """Turn text such as 'RS. 1,599', '₹ 2899.00' or 'INR 1,10,000.00' into a float.

    With require_currency, only amounts preceded by ₹ / Rs / INR count.
    """
    if not text:
        return None
    for match in _PRICE_RE.finditer(text.replace("\xa0", " ")):
        if require_currency and not match.group(1):
            continue
        break
    else:
        return None
    try:
        value = float(match.group(2).replace(",", ""))
    except ValueError:
        return None
    return value if value > 0 else None


class BaseScraper(ABC):
    """Base class for one website's scraper.

    A subclass declares its `brand` and the `domains` it handles, and implements:

    * parse_product(url): scrape one product URL into a ScrapedProduct
    * get_stock_status(data) / get_price(data): read availability and price from
      whatever the scraper parsed (an HTML element, a JSON dict, ...)

    fetch_page() / fetch_json() handle HTTP, error mapping and a polite delay.
    """

    brand: ClassVar[str]
    domains: ClassVar[frozenset[str]] = frozenset()
    default_request_delay: ClassVar[float] = 2.0  # seconds between requests to this site

    def __init__(
        self,
        timeout: float = 10,
        request_delay: float | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.timeout = timeout
        self.request_delay = self.default_request_delay if request_delay is None else request_delay
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", USER_AGENT)
        self._last_request = 0.0

    # ------------------------------------------------------------ URL routing

    @classmethod
    def handles_domain(cls, url: str) -> bool:
        host = (urlparse(url.strip()).hostname or "").lower()
        return host in cls.domains

    @classmethod
    def is_product_url(cls, url: str) -> bool:
        """Whether `url` is a product URL this scraper can check. Override to be stricter."""
        return cls.handles_domain(url)

    # ------------------------------------------------------------------- HTTP

    def fetch_page(self, url: str) -> BeautifulSoup:
        """Download an HTML page and return it parsed.

        Raises FetchError for timeouts, connection failures and HTTP errors,
        InvalidPageError for empty / non-HTML responses and BlockedError for
        bot-check pages.
        """
        response = self._get(url, accept="text/html,application/xhtml+xml")
        content_type = response.headers.get("Content-Type", "")
        if content_type and "html" not in content_type.lower():
            raise InvalidPageError(f"Expected HTML but got {content_type!r}: {url}")

        html = response.text or ""
        if not html.strip():
            raise InvalidPageError(f"Empty response: {url}")
        if self.looks_like_bot_check(html):
            raise BlockedError(f"Site returned a bot-check page instead of content: {url}")

        soup = BeautifulSoup(html, "html.parser")
        if soup.find(True) is None:
            raise InvalidPageError(f"Response contains no HTML: {url}")
        return soup

    def fetch_json(self, url: str) -> Any:
        """Download a JSON document. Same error mapping as fetch_page()."""
        response = self._get(url, accept="application/json")
        body = response.text or ""
        if not body.strip():
            raise InvalidPageError(f"Empty response: {url}")
        try:
            return json.loads(body)
        except ValueError as exc:
            if self.looks_like_bot_check(body):
                raise BlockedError(f"Site returned a bot-check page instead of data: {url}") from exc
            raise InvalidPageError(f"Response is not valid JSON: {url}") from exc

    def fetch_text(self, url: str, accept: str = "*/*") -> str:
        """Download any text document (e.g. a sitemap). Same error mapping as fetch_page()."""
        text = self._get(url, accept=accept).text or ""
        if not text.strip():
            raise InvalidPageError(f"Empty response: {url}")
        return text

    def _get(self, url: str, accept: str) -> requests.Response:
        self._wait_politely()
        logger.debug("GET %s", url)
        try:
            response = self.session.get(url, timeout=self.timeout, headers={"Accept": accept})
        except requests.Timeout as exc:
            raise FetchError(f"Timed out after {self.timeout}s: {url}") from exc
        except requests.ConnectionError as exc:
            raise FetchError(f"Connection failed: {url}") from exc
        except requests.RequestException as exc:
            raise FetchError(f"Request failed: {url} ({exc})") from exc
        finally:
            self._last_request = time.monotonic()

        if response.status_code == 404:
            raise InvalidPageError(f"Page not found (HTTP 404): {url}")
        if response.status_code == 429:
            raise FetchError(f"Rate limited by the website (HTTP 429): {url}")
        if response.status_code >= 400:
            raise FetchError(f"Website error (HTTP {response.status_code}): {url}")
        return response

    @staticmethod
    def looks_like_bot_check(html: str) -> bool:
        """A tiny page whose only job is a JS check / captcha, not real content."""
        if len(html) > 5000:
            return False
        lower = html.lower()
        return any(marker in lower for marker in _BOT_CHECK_MARKERS)

    def _wait_politely(self) -> None:
        wait = self._last_request + self.request_delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> BaseScraper:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------ per-website

    @classmethod
    def is_placeholder_name(cls, name: str, url: str) -> bool:
        """Whether `name` was only guessed (e.g. from the URL) and may be replaced
        by the name read from the product page."""
        return False

    def discover_products(self) -> list[DiscoveredProduct]:
        """Every product in the store's catalogue, for brand-wide monitoring.

        Optional: scrapers that can't list their catalogue keep this default.
        """
        raise NotImplementedError(f"{self.brand} scraper can't list its catalogue")

    @abstractmethod
    def parse_product(self, url: str) -> ScrapedProduct:
        """Scrape one product URL. Raises ScraperError on failure."""

    @abstractmethod
    def get_stock_status(self, data: Any) -> StockStatus:
        """Work out availability from the parsed product data."""

    @abstractmethod
    def get_price(self, data: Any) -> float | None:
        """Extract the selling price from the parsed product data."""
