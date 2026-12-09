from __future__ import annotations

import pytest
import requests

from database import StockStatus
from scraper import (
    DWCScraper,
    FetchError,
    HMTScraper,
    InvalidPageError,
    SeikoScraper,
    scraper_for_brand,
    scraper_for_url,
)
from scraper.base_scraper import BaseScraper, BlockedError, parse_price
from scraper.shopify import ShopifyScraper, handle_from_url

from .conftest import DWC_URL, HMT_URL


class Resp:
    def __init__(self, text: str, status: int = 200, ctype: str = "text/html; charset=utf-8"):
        self.text, self.status_code, self.headers = text, status, {"Content-Type": ctype}


class Session:
    def __init__(self, route):
        self.route, self.headers, self.calls = route, {}, []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        result = self.route(url)
        if isinstance(result, Exception):
            raise result
        return result

    def close(self):
        pass


def make(cls, route):
    return cls(request_delay=0, session=Session(route))


# ------------------------------------------------------------------ helpers

@pytest.mark.parametrize("text,expected", [
    ("RS. 1599", 1599), ("₹ 12,499.50", 12499.5), ("INR 1,10,000.00", 110000), ("Coming Soon", None),
])
def test_parse_price(text, expected):
    assert parse_price(text) == expected


def test_parse_price_require_currency_skips_model_numbers():
    assert parse_price("DASS 07 now Rs. 3,299", require_currency=True) == 3299


def test_registry_routes_by_brand_and_domain():
    assert scraper_for_brand("hmt") is HMTScraper
    assert scraper_for_brand("Seiko") is SeikoScraper
    assert scraper_for_url(DWC_URL) is DWCScraper
    assert scraper_for_url("https://seikowatches.co.in/products/x") is SeikoScraper
    assert scraper_for_url("https://example.com/products/x") is None


def test_all_scrapers_inherit_base():
    for cls in (HMTScraper, DWCScraper, SeikoScraper):
        assert issubclass(cls, BaseScraper)


@pytest.mark.parametrize("cls,url,ok", [
    (HMTScraper, HMT_URL, True),
    (HMTScraper, "https://hmtwatches.in/mens", False),
    (DWCScraper, DWC_URL, True),
    (DWCScraper, "https://delhiwatchcompany.com/collections/all", False),
    (SeikoScraper, "https://www.seikowatches.com/in-en/products/5sports/srpl83", True),
    (SeikoScraper, "https://www.seikowatches.com/in-en/products/5sports", False),
    (SeikoScraper, "https://seikowatches.co.in/products/abc-srpl83k1", True),
])
def test_is_product_url(cls, url, ok):
    assert cls.is_product_url(url) is ok


# ------------------------------------------------------------------ HTTP errors

@pytest.mark.parametrize("route,exc,msg", [
    (lambda u: requests.Timeout(), FetchError, "Timed out"),
    (lambda u: requests.ConnectionError(), FetchError, "Connection failed"),
    (lambda u: Resp("oops", 500), FetchError, "HTTP 500"),
    (lambda u: Resp("slow down", 429), FetchError, "429"),
    (lambda u: Resp("nf", 404), InvalidPageError, "404"),
    (lambda u: Resp("   "), InvalidPageError, "Empty"),
    (lambda u: Resp("{}", ctype="application/json"), InvalidPageError, "Expected HTML"),
])
def test_fetch_page_errors(route, exc, msg):
    with pytest.raises(exc, match=msg):
        make(HMTScraper, route).fetch_page(HMT_URL)


def test_fetch_json_rejects_html():
    with pytest.raises(InvalidPageError, match="not valid JSON"):
        make(DWCScraper, lambda u: Resp("<html>maintenance</html>")).fetch_json(DWC_URL + ".js")


# ------------------------------------------------------------------ HMT

HMT_PAGE = """<html><body><header>Include out of Stock</header>
<div class="details _product-detail-content"><h3 class="product-title">HMT Kohinoor Quartz B1 Grey</h3>
<h4 class="price discountPrice">MRP <i class="fa fa-rupee"></i> 2899</h4>{marker}</div>
<section class="related"><div class="outofstock">Coming Soon</div></section></body></html>"""
NOTIFY = '<p class="vote text-danger"><strong>Out Of Stock</strong></p><a class="add-to-cart btn" onclick="notifyMe(1103)">Notify Me</a>'
CART = '<a class="add-to-cart btn" onclick="addToCart(1103)">Add To Cart</a>'


def test_hmt_product_page_out_of_stock():
    p = make(HMTScraper, lambda u: Resp(HMT_PAGE.format(marker=NOTIFY))).parse_product(HMT_URL)
    assert (p.name, p.status, p.price, p.source) == (
        "HMT Kohinoor Quartz B1 Grey", StockStatus.OUT_OF_STOCK, 2899, "product_page")


def test_hmt_product_page_in_stock_ignores_related_products():
    p = make(HMTScraper, lambda u: Resp(HMT_PAGE.format(marker=CART))).parse_product(HMT_URL)
    assert p.status is StockStatus.IN_STOCK


HMT_HOME = """<html><body><div class="item"><div class="hover_de_hide"><div class="bc_p_item">
<a href="https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey" class="bc_p_img"></a>
<div class="bc_p_detail"><a class="bc_p_name"><span>HMT Kohinoor Quartz..</span></a><p>RS. 2899</p>
<div class="outofstock"><strong>Coming Soon</strong></div></div></div></div>
<div class="down_scroll"><span onclick="notifyMe(1103)"></span></div></div></body></html>"""
BOT_CHECK = '<!doctype html><script>document.cookie="x=1";location.reload();</script><noscript>Please enable JavaScript</noscript>'


def test_hmt_falls_back_to_homepage_when_blocked():
    scraper = make(HMTScraper, lambda u: Resp(HMT_HOME) if u.endswith(".in/") else Resp(BOT_CHECK))
    p = scraper.parse_product(HMT_URL)
    assert (p.name, p.status, p.price, p.source) == (
        "HMT Kohinoor Quartz B1 Grey", StockStatus.OUT_OF_STOCK, 2899, "listing")


def test_hmt_blocked_everywhere_raises():
    with pytest.raises(BlockedError):
        make(HMTScraper, lambda u: Resp(BOT_CHECK)).parse_product(HMT_URL)


# ------------------------------------------------------------------ Shopify (DWC / Seiko store)

SHOPIFY_JS = """{"title": "DWC Terra", "available": %s, "price": 449900, "variants": [
 {"id": 11, "title": "Blue", "price": 449900, "available": false},
 {"id": 12, "title": "Green", "price": 499900, "available": %s}]}"""


def test_handle_from_url():
    assert handle_from_url("https://x.com/collections/all/products/dwc-terra?variant=1") == "dwc-terra"


def test_dwc_out_of_stock_uses_shopify_json():
    scraper = make(DWCScraper, lambda u: Resp(SHOPIFY_JS % ("false", "false"), ctype="text/javascript"))
    p = scraper.parse_product(DWC_URL)
    assert scraper.session.calls == [DWC_URL + ".js"]
    assert (p.status, p.price, p.source) == (StockStatus.OUT_OF_STOCK, 4499, "shopify_json")


def test_dwc_in_stock_price_is_cheapest_available_variant():
    p = make(DWCScraper, lambda u: Resp(SHOPIFY_JS % ("true", "true"))).parse_product(DWC_URL)
    assert (p.status, p.price) == (StockStatus.IN_STOCK, 4999)


def test_dwc_specific_variant():
    p = make(DWCScraper, lambda u: Resp(SHOPIFY_JS % ("true", "true"))).parse_product(DWC_URL + "?variant=11")
    assert (p.name, p.status, p.price) == ("DWC Terra (Blue)", StockStatus.OUT_OF_STOCK, 4499)


def test_dwc_unknown_variant_is_invalid():
    with pytest.raises(InvalidPageError, match="Variant 99"):
        make(DWCScraper, lambda u: Resp(SHOPIFY_JS % ("true", "true"))).parse_product(DWC_URL + "?variant=99")


def test_shopify_missing_fields_is_invalid():
    with pytest.raises(InvalidPageError, match="missing"):
        make(DWCScraper, lambda u: Resp('{"errors": "nope"}')).parse_product(DWC_URL)


# ------------------------------------------------------------------ Seiko catalogue

SEIKO_CATALOGUE = """<html><body><div class="productInformation-detail">
<h1 class="_title">SRPL83</h1><div class="_subTitle"><span>5 Sports</span><br><span>SKX series</span></div>
<div class="_price">INR 45,000.00</div><div class="_links">{link}</div>
<div class="_variation"><div class="_info"><div class="_price">INR 99,999.00</div></div></div>
</div></body></html>"""
SEIKO_CAT_URL = "https://www.seikowatches.com/in-en/products/5sports/srpl83"


def test_seiko_catalogue_without_shop_link_is_not_sold_online():
    p = make(SeikoScraper, lambda u: Resp(SEIKO_CATALOGUE.format(link=""))).parse_product(SEIKO_CAT_URL)
    assert (p.name, p.status, p.price, p.source) == (
        "Seiko 5 Sports SKX series SRPL83", StockStatus.OUT_OF_STOCK, 45000, "catalogue")


def test_seiko_catalogue_follows_shop_link_to_store():
    link = '<a class="_btn" href="https://seikowatches.co.in/products/srpl83k1">Shop Online</a>'

    def route(url):
        if url.endswith(".js"):
            return Resp('{"title": "Seiko SRPL83K1", "available": true, "price": 4500000, '
                        '"variants": [{"id": 1, "price": 4500000, "available": true}]}')
        return Resp(SEIKO_CATALOGUE.format(link=link))

    p = make(SeikoScraper, route).parse_product(SEIKO_CAT_URL)
    assert (p.url, p.status, p.price, p.source) == (
        SEIKO_CAT_URL, StockStatus.IN_STOCK, 45000, "catalogue+shopify_json")


def test_shopify_scrapers_share_base():
    assert issubclass(DWCScraper, ShopifyScraper) and issubclass(SeikoScraper, ShopifyScraper)


# ------------------------------------------------------------------ catalogue discovery

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?><urlset>
<url><loc>https://hmtwatches.in</loc></url>
<url><loc>https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey</loc></url>
<url><loc>https://hmtwatches.in/product-1246-hmt-pilot-automatic-ls-black</loc></url>
<url><loc>https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey</loc></url>
</urlset>"""


def test_hmt_discovers_products_from_sitemap():
    scraper = make(HMTScraper, lambda u: Resp(SITEMAP, ctype="application/xml"))
    found = scraper.discover_products()
    assert scraper.session.calls == ["https://hmtwatches.in/sitemap.xml"]
    assert [(p.url.split("/")[-1], p.name) for p in found] == [
        ("product-1103-hmt-kohinoor-quartz-b1-grey", "HMT Kohinoor Quartz B1 Grey"),
        ("product-1246-hmt-pilot-automatic-ls-black", "HMT Pilot Automatic Ls Black"),
    ]
    assert HMTScraper.is_placeholder_name("HMT Pilot Automatic Ls Black", found[1].url)
    assert not HMTScraper.is_placeholder_name("My Pilot", found[1].url)


def test_hmt_empty_sitemap_is_an_error():
    with pytest.raises(InvalidPageError, match="No product URLs"):
        make(HMTScraper, lambda u: Resp("<urlset></urlset>", ctype="application/xml")).discover_products()


def test_shopify_discovers_all_pages():
    pages = {1: '{"products": [{"handle": "dwc-terra", "title": "DWC Terra"}]}',
             2: '{"products": [{"handle": "vayu-bison", "title": "VAYU BISON"}]}',
             3: '{"products": []}'}
    scraper = make(DWCScraper, lambda u: Resp(pages[int(u.rsplit("=", 1)[1])]))
    found = scraper.discover_products()
    assert [(p.url, p.name) for p in found] == [
        ("https://delhiwatchcompany.com/products/dwc-terra", "DWC Terra"),
        ("https://delhiwatchcompany.com/products/vayu-bison", "VAYU BISON"),
    ]
    assert all(DWCScraper.is_product_url(p.url) for p in found)


def test_hmt_uses_one_second_delay_by_default():
    assert HMTScraper(session=Session(lambda u: None)).request_delay == 1.0
    assert DWCScraper(session=Session(lambda u: None)).request_delay == 2.0
