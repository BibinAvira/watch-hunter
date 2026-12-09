"""watched_products.json: what to monitor.

Two kinds of entry:

    {"brand": "HMT", "name": "Kohinoor", "url": "https://hmtwatches.in/product-..."}
        one product

    {"brand": "HMT", "all": true, "include": ["kohinoor", "stellar dass"], "exclude": ["strap"]}
        every product the brand's store lists (new ones are picked up
        automatically). Optional filters, matched against the product name
        and URL (case-insensitive, "-" counts as a space):
          include: keep only products containing at least one of the phrases
          exclude: skip products containing any of the phrases
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


class WatchlistError(Exception):
    """The watchlist file is missing or malformed."""


@dataclass(frozen=True, slots=True)
class WatchedProduct:
    brand: str
    name: str
    url: str
    category: str | None = None


def _normalise(text: str) -> str:
    return " ".join(text.lower().replace("-", " ").replace("_", " ").split())


@dataclass(frozen=True, slots=True)
class WatchedBrand:
    brand: str
    exclude: tuple[str, ...] = ()
    include: tuple[str, ...] = ()

    def wants(self, name: str, url: str) -> bool:
        text = _normalise(f"{name} {url}")
        if self.include and not any(_normalise(p) in text for p in self.include):
            return False
        return not any(_normalise(p) in text for p in self.exclude)


@dataclass(frozen=True, slots=True)
class Watchlist:
    products: list[WatchedProduct] = field(default_factory=list)
    brands: list[WatchedBrand] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.products) + len(self.brands)


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def load_watchlist(path: Path) -> Watchlist:
    """Read the watchlist. Invalid entries are logged and skipped."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise WatchlistError(f"Watched products file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise WatchlistError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise WatchlistError(f"{path.name} must contain a JSON list of products")

    watchlist = Watchlist()
    for index, entry in enumerate(data, start=1):
        if not isinstance(entry, dict) or not _text(entry.get("brand")):
            logger.warning("Skipping entry %d in %s: needs a brand", index, path.name)
            continue
        brand = _text(entry["brand"])

        if entry.get("all") is True:
            filters = {}
            for key in ("include", "exclude"):
                words = entry.get(key) or []
                if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
                    logger.warning("Skipping entry %d in %s: %s must be a list of words", index, path.name, key)
                    break
                filters[key] = tuple(w.strip() for w in words if w.strip())
            else:
                watchlist.brands.append(WatchedBrand(brand, **filters))
            continue

        name, url = _text(entry.get("name")), _text(entry.get("url"))
        if not name or not url:
            logger.warning('Skipping entry %d in %s: needs name and url (or "all": true)', index, path.name)
            continue
        watchlist.products.append(WatchedProduct(brand, name, url, _text(entry.get("category"))))
    return watchlist
