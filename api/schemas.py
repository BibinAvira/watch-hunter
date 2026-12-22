"""Response/request models. These define the JSON contract the Flutter app codes against."""

from __future__ import annotations

from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from database import Product, StockHistory, StockStatus

T = TypeVar("T")

CURRENCY = "INR"  # every supported store sells in rupees


class Page(BaseModel, Generic[T]):
    """A page of results. Fetch the next page with offset = offset + limit while offset + limit < total."""

    items: list[T]
    total: int
    limit: int
    offset: int


class ProductOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "id": 1, "brand": "HMT", "name": "Kohinoor Quartz B1 Grey",
        "url": "https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey",
        "category": None, "status": "OUT_OF_STOCK", "previous_status": "OUT_OF_STOCK",
        "in_stock": False, "price": 2899.0, "currency": "INR",
        "last_checked": "2026-12-09T06:35:27Z", "created_at": "2026-12-09T06:35:21Z",
    }})

    id: int
    brand: str
    name: str
    url: str
    category: str | None
    status: StockStatus
    previous_status: StockStatus | None
    in_stock: bool
    price: float | None
    currency: str = CURRENCY
    last_checked: datetime | None
    created_at: datetime

    @classmethod
    def from_product(cls, p: Product) -> ProductOut:
        return cls(
            id=p.id, brand=p.brand, name=p.name, url=p.url, category=p.category,
            status=p.current_status, previous_status=p.previous_status,
            in_stock=p.current_status is StockStatus.IN_STOCK, price=p.price,
            last_checked=p.last_checked, created_at=p.created_at,
        )


class HistoryEntryOut(BaseModel):
    """One stock_history row: written when a product is added and whenever its status or price changes."""

    id: int
    product_id: int
    status: StockStatus
    price: float | None
    checked_at: datetime

    @classmethod
    def from_history(cls, h: StockHistory) -> HistoryEntryOut:
        return cls(id=h.id, product_id=h.product_id, status=h.status, price=h.price, checked_at=h.checked_at)


class PricePoint(BaseModel):
    price: float
    at: datetime


class AvailabilityPoint(BaseModel):
    status: StockStatus
    at: datetime


class ProductDetailOut(ProductOut):
    """A product plus chart-ready series, oldest first.

    price_history: one point per price change (for price charts).
    availability_history: one point per status change (for stock timelines).
    """

    price_history: list[PricePoint]
    availability_history: list[AvailabilityPoint]

    @classmethod
    def from_product_and_history(cls, p: Product, history: list[StockHistory]) -> ProductDetailOut:
        prices: list[PricePoint] = []
        statuses: list[AvailabilityPoint] = []
        for h in sorted(history, key=lambda h: (h.checked_at, h.id)):
            if h.price is not None and (not prices or prices[-1].price != h.price):
                prices.append(PricePoint(price=h.price, at=h.checked_at))
            if not statuses or statuses[-1].status != h.status:
                statuses.append(AvailabilityPoint(status=h.status, at=h.checked_at))
        return cls(
            **ProductOut.from_product(p).model_dump(),
            price_history=prices,
            availability_history=statuses,
        )


class ProductCreate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "name": "Terra", "url": "https://delhiwatchcompany.com/products/dwc-terra",
    }})

    url: HttpUrl
    name: str = Field(min_length=1, max_length=200)
    brand: str | None = Field(default=None, description="Optional; inferred from the URL's website when omitted")
    category: str | None = Field(default=None, max_length=100)


class BrandOut(BaseModel):
    brand: str
    product_count: int
    in_stock_count: int
    supported: bool = Field(description="Whether Watch Hunter has a scraper for this brand")
    # Added in API 1.1.0 (null when the brand is not in the brands table yet):
    id: int | None = Field(default=None, description="Brand id, used by /brands/{id}/...")
    country: str | None = None
    is_indian: bool | None = None
    website: str | None = None


class HealthOut(BaseModel):
    status: str
    version: str
    products: int
