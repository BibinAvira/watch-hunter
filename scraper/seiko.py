"""Scraper for Seiko India.

Two kinds of URL are accepted:

* Seiko India's online store (Shopify), which has real stock information:
  https://seikowatches.co.in/products/5-sports-skx-redux-in-koniro-blue-srpl83k1
* Seiko's India catalogue, which shows the price but sells nothing itself:
  https://www.seikowatches.com/in-en/products/5sports/srpl83
  If the catalogue page has a "Shop Online" link to the store, that store
  product is checked. Without one the watch isn't sold online, which is
  reported as OUT_OF_STOCK.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any
from urllib.parse import urlparse

from bs4 import Tag

from database.models import StockStatus
from scraper.base_scraper import InvalidPageError, ScrapedProduct, parse_price
from scraper.shopify import ShopifyScraper, handle_from_url

STORE_HOSTS = frozenset({"seikowatches.co.in", "www.seikowatches.co.in"})
CATALOGUE_HOSTS = frozenset({"seikowatches.com", "www.seikowatches.com"})
_CATALOGUE_PATH_RE = re.compile(r"^/in-en/products/(?!special/)[a-z0-9-]+/[a-z0-9-]+/?$", re.IGNORECASE)


def _host(url: str) -> str:
    return (urlparse(url.strip()).hostname or "").lower()


class SeikoScraper(ShopifyScraper):
    brand = "Seiko"
    domains = STORE_HOSTS | CATALOGUE_HOSTS
    store_url = "https://seikowatches.co.in"  # discovery lists the online store

    @classmethod
    def is_product_url(cls, url: str) -> bool:
        host = _host(url)
        if host in STORE_HOSTS:
            return handle_from_url(url) is not None
        if host in CATALOGUE_HOSTS:
            return bool(_CATALOGUE_PATH_RE.match(urlparse(url.strip()).path))
        return False

    def parse_product(self, url: str) -> ScrapedProduct:
        if _host(url) in CATALOGUE_HOSTS:
            return self._parse_catalogue(url)
        return super().parse_product(url)

    def _parse_catalogue(self, url: str) -> ScrapedProduct:
        if not self.is_product_url(url):
            raise InvalidPageError(f"Not a Seiko product URL: {url}")
        soup = self.fetch_page(url)
        detail = soup.select_one(".productInformation-detail")
        if detail is None:
            raise InvalidPageError(f"No product details found on page: {url}")

        shop_link = detail.select_one("._links a[href]")
        shop_url = str(shop_link["href"]) if shop_link else ""
        if _host(shop_url) in STORE_HOSTS and handle_from_url(shop_url):
            product = super().parse_product(shop_url)
            return replace(product, url=url, source="catalogue+shopify_json")

        model = detail.select_one("._title")
        collection = " ".join(s.get_text(strip=True) for s in detail.select("._subTitle span"))
        name = " ".join(p for p in ("Seiko", collection, model.get_text(strip=True) if model else "") if p)
        return ScrapedProduct(
            brand=self.brand,
            name=name,
            url=url,
            status=self.get_stock_status(detail),
            price=self.get_price(detail),
            source="catalogue",
        )

    def get_stock_status(self, data: Any) -> StockStatus:
        if isinstance(data, Tag):  # catalogue page without a store link: not sold online
            return StockStatus.OUT_OF_STOCK
        return super().get_stock_status(data)

    def get_price(self, data: Any) -> float | None:
        if isinstance(data, Tag):
            price = data.select_one("._price")
            return parse_price(price.get_text(" ", strip=True)) if price else None
        return super().get_price(data)
