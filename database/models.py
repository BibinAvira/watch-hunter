"""Data models for the Watch Hunter database."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import StrEnum


class StockStatus(StrEnum):
    IN_STOCK = "IN_STOCK"
    OUT_OF_STOCK = "OUT_OF_STOCK"
    UNKNOWN = "UNKNOWN"


def has_status_changed(previous: StockStatus | str | None, new: StockStatus | str) -> bool:
    """Return True when the stock status differs from the previous one.

    A product with no previous status (never checked) counts as changed.
    """
    if previous is None:
        return True
    return StockStatus(previous) != StockStatus(new)


@dataclass(frozen=True, slots=True)
class Product:
    id: int
    brand: str
    name: str
    url: str
    category: str | None
    current_status: StockStatus
    previous_status: StockStatus | None
    price: float | None
    last_checked: str | None
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Product:
        return cls(
            id=row["id"],
            brand=row["brand"],
            name=row["name"],
            url=row["url"],
            category=row["category"],
            current_status=StockStatus(row["current_status"]),
            previous_status=StockStatus(row["previous_status"]) if row["previous_status"] else None,
            price=row["price"],
            last_checked=row["last_checked"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True, slots=True)
class StockHistory:
    id: int
    product_id: int
    status: StockStatus
    price: float | None
    checked_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> StockHistory:
        return cls(
            id=row["id"],
            product_id=row["product_id"],
            status=StockStatus(row["status"]),
            price=row["price"],
            checked_at=row["checked_at"],
        )


@dataclass(frozen=True, slots=True)
class StockUpdate:
    """Result of update_product(): the updated product and whether its status changed."""

    product: Product
    status_changed: bool
    price_changed: bool
