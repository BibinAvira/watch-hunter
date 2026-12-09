"""When a stock change deserves an alert."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from database.models import Product, StockStatus


class AlertKind(StrEnum):
    BACK_IN_STOCK = "BACK_IN_STOCK"  # was OUT_OF_STOCK, now IN_STOCK
    IN_STOCK = "IN_STOCK"            # first successful check found it IN_STOCK


@dataclass(frozen=True, slots=True)
class StockAlert:
    kind: AlertKind
    product: Product  # the product after the check

    @property
    def title(self) -> str:
        return "Back in stock" if self.kind is AlertKind.BACK_IN_STOCK else "In stock"


def alert_for(before: Product, after: Product) -> StockAlert | None:
    """Alert only when a product becomes buyable.

    OUT_OF_STOCK -> IN_STOCK      -> BACK_IN_STOCK
    UNKNOWN (never known) -> IN_STOCK -> IN_STOCK
    Anything else (still in stock, went out of stock, ...) -> no alert.
    """
    if after.current_status is not StockStatus.IN_STOCK:
        return None
    if before.current_status is StockStatus.OUT_OF_STOCK:
        return StockAlert(AlertKind.BACK_IN_STOCK, after)
    if before.current_status is StockStatus.UNKNOWN:
        return StockAlert(AlertKind.IN_STOCK, after)
    return None
