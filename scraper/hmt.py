"""Scraper for the official HMT store, https://hmtwatches.in.

How the site behaves (checked December 2026):

* Product URLs look like https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey
* Product pages put the product in "._product-detail-content": title in
  ".product-title", price in "h4.price" ("MRP 2899"), an "Out Of Stock" label
  and a "Notify Me" button (onclick="notifyMe(<id>)") when unavailable.
  Note the Notify Me button also carries the "add-to-cart" CSS class.
* Some requests get a small JavaScript check page instead of the product page.
  We don't try to get past it: we fall back to the homepage, whose product
  cards show name, price and a ".outofstock" badge ("Coming Soon").
"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup, Tag

from database.models import StockStatus
from scraper.base_scraper import (
    BaseScraper,
    BlockedError,
    DiscoveredProduct,
    InvalidPageError,
    ScrapedProduct,
    parse_price,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://hmtwatches.in"
SITEMAP_URL = f"{BASE_URL}/sitemap.xml"
_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.IGNORECASE)
HMT_HOSTS = {"hmtwatches.in", "www.hmtwatches.in"}

_SLUG_RE = re.compile(r"^/product-(\d+)(?:-([a-z0-9-]+))?/?$", re.IGNORECASE)

OUT_OF_STOCK_TEXT = ("out of stock", "sold out", "coming soon", "notify me", "currently unavailable")
IN_STOCK_TEXT = ("add to cart", "buy now")
OUT_OF_STOCK_SELECTOR = ".outofstock, .out-of-stock, .sold-out, [onclick*='notifyMe']"
# HMT reuses the "add-to-cart" class for its Notify Me button, so a cart-styled
# element only counts as "in stock" when its text or onclick is about the cart.
CART_BUTTON_SELECTOR = (
    ".add_to_cart:not([disabled]), .add-to-cart:not([disabled]), "
    "[onclick*='addToCart'], [onclick*='add_cart'], [title='Add To Cart' i]"
)
PRICE_SELECTOR = (
    "[itemprop='price'], .product_cost, .product-price, .offer-price, .price, .cost, "
    ".bc_p_detail p"
)
PRODUCT_BLOCK_SELECTOR = (
    "._product-detail-content, .product_content, .product-details, .product_details, .product-detail, "
    ".product-info, [itemtype*='schema.org/Product']"
)
GENERIC_TITLES = {"product detail", "product details", "hmt watches"}
# Page furniture that mentions stock words without being about this product.
NOISE_SELECTOR = "script, style, noscript, header, nav, footer, .modal, .filter-item"


def product_id_from_url(url: str) -> str | None:
    """Return the HMT product id in a URL, or None if it isn't an HMT product URL."""
    parsed = urlparse(url.strip())
    if parsed.hostname not in HMT_HOSTS:
        return None
    match = _SLUG_RE.match(parsed.path)
    if match:
        return match.group(1)
    if parsed.path.rstrip("/") == "/product_details":
        ids = parse_qs(parsed.query).get("id", [])
        if ids and ids[0].isdigit():
            return ids[0]
    return None


def name_from_url(url: str) -> str | None:
    """'.../product-1103-hmt-kohinoor-quartz-b1-grey' -> 'HMT Kohinoor Quartz B1 Grey'."""
    match = _SLUG_RE.match(urlparse(url).path)
    if not match or not match.group(2):
        return None
    words = []
    for word in match.group(2).split("-"):
        if word.lower() == "hmt" or any(ch.isdigit() for ch in word):
            words.append(word.upper())
        else:
            words.append(word.capitalize())
    return " ".join(words)


class HMTScraper(BaseScraper):
    brand = "HMT"
    domains = frozenset(HMT_HOSTS)
    # Brand-wide monitoring checks ~130 pages per run; 1 s apart keeps a run
    # around 2-3 minutes while staying gentle on the site.
    default_request_delay = 1.0
    listing_urls: tuple[str, ...] = (f"{BASE_URL}/",)
    listing_cache_seconds = 300

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._listing_cache: dict[str, tuple[float, BeautifulSoup]] = {}
        # Once a product page comes back as a bot check, skip product pages
        # for the rest of this run instead of hitting the check every time.
        self._product_pages_blocked = False

    # --------------------------------------------------------------- public

    @classmethod
    def is_product_url(cls, url: str) -> bool:
        return product_id_from_url(url) is not None

    @classmethod
    def is_placeholder_name(cls, name: str, url: str) -> bool:
        return name == name_from_url(url)

    def discover_products(self) -> list[DiscoveredProduct]:
        """All products in HMT's sitemap.xml (the site's own index of product pages)."""
        xml = self.fetch_text(SITEMAP_URL, accept="application/xml,text/xml")
        found: dict[str, DiscoveredProduct] = {}
        for url in _LOC_RE.findall(xml):
            product_id = product_id_from_url(url)
            if product_id and product_id not in found:
                found[product_id] = DiscoveredProduct(url=url, name=name_from_url(url) or f"HMT {product_id}")
        if not found:
            raise InvalidPageError(f"No product URLs in {SITEMAP_URL}")
        return list(found.values())

    def parse_product(self, url: str) -> ScrapedProduct:
        product_id = product_id_from_url(url)
        if product_id is None:
            raise InvalidPageError(f"Not an HMT product URL: {url}")

        if not self._product_pages_blocked:
            try:
                soup = self.fetch_page(url)
            except BlockedError:
                logger.info("HMT product pages are behind a bot check; using listing pages instead")
                self._product_pages_blocked = True
            else:
                return self._parse_product_page(soup, url)

        return self._parse_from_listings(url, product_id)

    def get_stock_status(self, element: Tag) -> StockStatus:
        stock_input = element.select_one("#prodInStock[value]")
        if stock_input is not None:
            value = str(stock_input.get("value", "")).strip().lower()
            if value in {"0", "no", "false"}:
                return StockStatus.OUT_OF_STOCK
            if value in {"1", "yes", "true"}:
                return StockStatus.IN_STOCK

        if element.select_one(OUT_OF_STOCK_SELECTOR):
            return StockStatus.OUT_OF_STOCK
        text = element.get_text(" ", strip=True).lower()
        if any(marker in text for marker in OUT_OF_STOCK_TEXT):
            return StockStatus.OUT_OF_STOCK

        for button in element.select(CART_BUTTON_SELECTOR):
            label = " ".join(
                [button.get_text(" ", strip=True), str(button.get("onclick", "")), str(button.get("title", ""))]
            ).lower()
            if "cart" in label or "buy" in label:
                return StockStatus.IN_STOCK
        if any(marker in text for marker in IN_STOCK_TEXT):
            return StockStatus.IN_STOCK
        return StockStatus.UNKNOWN

    def get_price(self, element: Tag) -> float | None:
        meta = element.select_one("meta[property='product:price:amount'][content]")
        if meta is not None and (price := parse_price(str(meta["content"]))):
            return price

        for candidate in element.select(PRICE_SELECTOR):
            if candidate.name in {"del", "s", "strike"} or candidate.find_parent(["del", "s", "strike"]):
                continue  # crossed-out MRP, not the selling price
            raw = candidate.get("content") or candidate.get_text(" ", strip=True)
            if price := parse_price(str(raw)):
                return price

        # Last resort: any amount written with a currency marker.
        return parse_price(element.get_text(" ", strip=True), require_currency=True)

    # ---------------------------------------------------------- product page

    def _parse_product_page(self, soup: BeautifulSoup, url: str) -> ScrapedProduct:
        for noise in soup.select(NOISE_SELECTOR):
            noise.decompose()

        block = self._product_block(soup)
        name = self._page_title(block) or self._page_title(soup)
        price = self.get_price(block)
        if name is None and price is None:
            raise InvalidPageError(f"No product name or price found on page: {url}")

        return ScrapedProduct(
            brand=self.brand,
            name=name or name_from_url(url) or "Unknown product",
            url=url,
            status=self.get_stock_status(block),
            price=price,
            source="product_page",
        )

    @staticmethod
    def _page_title(element: Tag) -> str | None:
        for selector in (".product_title", ".product-title", "h1"):
            for candidate in element.select(selector):
                text = candidate.get_text(" ", strip=True)
                if text and text.lower() not in GENERIC_TITLES:
                    return text
        meta = element.select_one("meta[property='og:title'][content]")
        if meta and (text := str(meta["content"]).strip()):
            return text
        return None

    def _product_block(self, soup: BeautifulSoup) -> Tag:
        """The part of the page about this product, so 'related products' don't leak in."""
        block = soup.select_one(PRODUCT_BLOCK_SELECTOR)
        if block is not None:
            return block
        title = soup.select_one(".product_title, .product-title, h1")
        node = title
        for _ in range(5):
            if node is None or node.parent is None:
                break
            node = node.parent
            if self.get_price(node) is not None:
                return node
        return soup.body or soup

    # ---------------------------------------------------------- listing pages

    def _parse_from_listings(self, url: str, product_id: str) -> ScrapedProduct:
        for listing_url in self.listing_urls:
            card = self._find_card(self._get_listing(listing_url), product_id)
            if card is None:
                continue
            name_el = card.select_one(".bc_p_name")
            name = name_el.get_text(" ", strip=True) if name_el else ""
            if not name or name.endswith(".."):  # the site truncates long names
                name = name_from_url(url) or name.rstrip(".") or "Unknown product"
            return ScrapedProduct(
                brand=self.brand,
                name=name,
                url=url,
                status=self.get_stock_status(card),
                price=self.get_price(card),
                source="listing",
            )

        raise InvalidPageError(
            f"Product page is behind a bot check and product {product_id} "
            f"isn't listed on: {', '.join(self.listing_urls)}"
        )

    def _get_listing(self, listing_url: str) -> BeautifulSoup:
        cached = self._listing_cache.get(listing_url)
        if cached and time.monotonic() - cached[0] < self.listing_cache_seconds:
            return cached[1]
        soup = self.fetch_page(listing_url)
        if not soup.select(".bc_p_item"):
            raise InvalidPageError(f"No product cards found on listing page: {listing_url}")
        self._listing_cache[listing_url] = (time.monotonic(), soup)
        return soup

    @staticmethod
    def _find_card(soup: BeautifulSoup, product_id: str) -> Tag | None:
        for item in soup.select(".bc_p_item"):
            link = item.select_one("a[href]")
            if link is None or product_id_from_url(str(link["href"])) != product_id:
                continue
            # The card's buttons (Notify Me / Add To Cart) sit next to .bc_p_item,
            # inside the enclosing ".item" element.
            return item.find_parent(class_="item") or item.parent or item
        return None
