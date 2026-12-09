"""watched_products.json: the list of products to seed into the database."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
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


def load_watchlist(path: Path) -> list[WatchedProduct]:
    """Read the watchlist. Invalid entries are logged and skipped."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise WatchlistError(f"Watched products file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise WatchlistError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise WatchlistError(f"{path.name} must contain a JSON list of products")

    products = []
    for index, entry in enumerate(data, start=1):
        required = {k: entry.get(k) for k in ("brand", "name", "url")} if isinstance(entry, dict) else {}
        if not required or not all(isinstance(v, str) and v.strip() for v in required.values()):
            logger.warning("Skipping entry %d in %s: needs brand, name and url", index, path.name)
            continue
        category = entry.get("category")
        products.append(
            WatchedProduct(
                **{k: v.strip() for k, v in required.items()},
                category=category.strip() if isinstance(category, str) and category.strip() else None,
            )
        )
    return products
