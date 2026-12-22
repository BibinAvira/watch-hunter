"""Shared scraper for watch brands whose online store runs on Shopify.

Every Shopify store serves a public JSON description of each product at
/products/<handle>.js, including whether it can be bought ("available") and
its price. That is far more reliable than reading the HTML theme, which
differs from store to store.

A watched URL may point at a specific variant (e.g. a dial colour) with
?variant=<id>; then only that variant's availability and price count.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from database.models import StockStatus
from scraper.base_scraper import BaseScraper, DiscoveredProduct, InvalidPageError, ScrapedProduct

_HANDLE_RE = re.compile(r"/products/([A-Za-z0-9][A-Za-z0-9_-]*)(?:\.js|\.json)?/?$")


def handle_from_url(url: str) -> str | None:
    """'https://shop/collections/x/products/dwc-terra?variant=1' -> 'dwc-terra'."""
    match = _HANDLE_RE.search(urlparse(url.strip()).path)
    return match.group(1) if match else None


def variant_from_url(url: str) -> str | None:
    values = parse_qs(urlparse(url.strip()).query).get("variant", [])
    return values[0] if values and values[0].isdigit() else None


def _money(value: Any) -> float | None:
    """Shopify .js prices are integers in the smallest unit (paise); .json uses '1999.00'."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value / 100 if value > 0 else None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return amount if amount > 0 else None


def shopify_stock_status(data: Any) -> StockStatus:
    """Availability of a Shopify product or variant dict (shared by the stock scraper and Phase 2 discovery)."""
    available = data.get("available") if isinstance(data, dict) else None
    if available is None and isinstance(data, dict) and isinstance(data.get("variants"), list):
        flags = [v.get("available") for v in data["variants"] if isinstance(v, dict)]
        available = any(flags) if any(f is not None for f in flags) else None
    if available is True:
        return StockStatus.IN_STOCK
    if available is False:
        return StockStatus.OUT_OF_STOCK
    return StockStatus.UNKNOWN


def shopify_price(data: Any) -> float | None:
    """Lowest price among purchasable variants (or all variants if none are)."""
    if not isinstance(data, dict):
        return None
    variants = [v for v in data.get("variants") or [] if isinstance(v, dict)]
    if not variants:
        return _money(data.get("price"))
    pool = [v for v in variants if v.get("available")] or variants
    prices = [p for v in pool if (p := _money(v.get("price"))) is not None]
    return min(prices) if prices else _money(data.get("price"))


@dataclass(frozen=True, slots=True)
class CatalogueItem:
    """One product of a Shopify store's public /products.json, as Phase 2 discovery needs it."""

    handle: str
    url: str
    title: str
    published_at: str | None
    created_at: str | None
    tags: tuple[str, ...]
    product_type: str
    body_text: str
    price: float | None
    status: StockStatus
    variants: int


def _tags(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):  # the .json feed can return a comma-separated string
        value = value.split(",")
    return tuple(str(t).strip() for t in value or [] if str(t).strip())


def parse_catalogue_page(data: Any, store_url: str) -> list[CatalogueItem]:
    """Items of one /products.json page. Products without a handle are skipped."""
    products = data.get("products") if isinstance(data, dict) else None
    items = []
    for product in products or []:
        if not isinstance(product, dict) or not product.get("handle"):
            continue
        body = re.sub(r"\s+", " ", BeautifulSoup(str(product.get("body_html") or ""), "html.parser").get_text(" ")).strip()
        items.append(CatalogueItem(
            handle=str(product["handle"]), url=f"{store_url.rstrip('/')}/products/{product['handle']}",
            title=str(product.get("title") or product["handle"]).strip(),
            published_at=product.get("published_at"), created_at=product.get("created_at"),
            tags=_tags(product.get("tags")), product_type=str(product.get("product_type") or ""),
            body_text=body[:4000], price=shopify_price(product), status=shopify_stock_status(product),
            variants=len([v for v in product.get("variants") or [] if isinstance(v, dict)])))
    return items


class ShopifyScraper(BaseScraper):
    """Base for Shopify stores. Subclasses set `brand`, `domains` and `store_url`."""

    store_url: str = ""  # e.g. "https://delhiwatchcompany.com"; needed for discover_products()
    max_catalogue_pages = 20  # 250 products per page

    def discover_products(self) -> list[DiscoveredProduct]:
        """Every product in the store, from Shopify's public /products.json feed."""
        if not self.store_url:
            return super().discover_products()
        found: list[DiscoveredProduct] = []
        for page in range(1, self.max_catalogue_pages + 1):
            data = self.fetch_json(f"{self.store_url}/products.json?limit=250&page={page}")
            products = data.get("products") if isinstance(data, dict) else None
            if not products:
                break
            for product in products:
                if isinstance(product, dict) and product.get("handle"):
                    found.append(DiscoveredProduct(
                        url=f"{self.store_url}/products/{product['handle']}",
                        name=str(product.get("title") or product["handle"]).strip(),
                    ))
        if not found:
            raise InvalidPageError(f"No products listed at {self.store_url}/products.json")
        return found

    @classmethod
    def is_product_url(cls, url: str) -> bool:
        return cls.handles_domain(url) and handle_from_url(url) is not None

    def parse_product(self, url: str) -> ScrapedProduct:
        handle = handle_from_url(url)
        if not self.handles_domain(url) or handle is None:
            raise InvalidPageError(f"Not a {self.brand} product URL: {url}")
        host = urlparse(url.strip()).hostname
        data = self.fetch_json(f"https://{host}/products/{handle}.js")
        return self.product_from_json(data, url, variant_from_url(url))

    def product_from_json(
        self, data: Any, url: str, variant_id: str | None = None
    ) -> ScrapedProduct:
        if not isinstance(data, dict) or not data.get("title") or not isinstance(data.get("variants"), list):
            raise InvalidPageError(f"Product data is missing title/variants: {url}")

        name = str(data["title"]).strip()
        target: dict[str, Any] = data
        if variant_id is not None:
            variant = next((v for v in data["variants"] if str(v.get("id")) == variant_id), None)
            if variant is None:
                raise InvalidPageError(f"Variant {variant_id} not found for: {url}")
            target = variant
            if variant.get("title") and variant["title"] != "Default Title":
                name = f"{name} ({variant['title']})"

        return ScrapedProduct(
            brand=self.brand,
            name=name,
            url=url,
            status=self.get_stock_status(target),
            price=self.get_price(target),
            source="shopify_json",
        )

    def get_stock_status(self, data: Any) -> StockStatus:
        """`data` is a Shopify product or variant dict."""
        return shopify_stock_status(data)

    def get_price(self, data: Any) -> float | None:
        """Lowest price among purchasable variants (or all variants if none are)."""
        return shopify_price(data)
