"""Scraper for Delhi Watch Company, https://delhiwatchcompany.com (a Shopify store).

Product URLs look like https://delhiwatchcompany.com/products/dwc-terra
Add ?variant=<id> to watch one dial/strap variant instead of the whole product.
"""

from __future__ import annotations

from scraper.shopify import ShopifyScraper


class DWCScraper(ShopifyScraper):
    brand = "DWC"
    domains = frozenset({"delhiwatchcompany.com", "www.delhiwatchcompany.com"})
    store_url = "https://delhiwatchcompany.com"
