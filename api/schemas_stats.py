"""Response models for the stock-stats endpoints."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class WindowOut(BaseModel):
    in_stock_from: datetime
    in_stock_until: datetime | None = Field(description="null while still in stock")
    duration_seconds: int | None = Field(description="For an ongoing window: time in stock so far")
    start_censored: bool = Field(description="True when the product was already in stock when tracking began: the real start is unknown")
    ongoing: bool


class FirstSellout(BaseModel):
    seconds: int | None = Field(description="Time from first going into stock to selling out; null if it has not sold out or its start is unknown")
    start_censored: bool
    sold_out: bool


class SummaryOut(BaseModel):
    in_stock_windows: int
    closed_windows: int
    restocks: int = Field(description="In-stock windows after the first one")
    first_sellout: FirstSellout | None
    measurable_windows: int = Field(description="Windows with both ends observed: the sample behind the median and mean")
    median_in_stock_seconds: float | None
    mean_in_stock_seconds: float | None
    restock_gaps: int
    median_seconds_between_restocks: float | None = Field(description="Median gap between consecutive stock-ups; null with fewer than 2 gaps")


class PatternsOut(BaseModel):
    timezone: str = "Asia/Kolkata"
    events: int
    by_hour_ist: list[int] = Field(description="24 counts, index = hour of day in IST")
    by_weekday_ist: list[int] = Field(description="7 counts, Monday first")
    weekday_labels: list[str]


class ProductStockStatsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "product_id": 4, "brand": "DWC", "name": "Terra", "current_status": "OUT_OF_STOCK", "computed_at": "2026-12-22T09:00:00Z",
        "tracked_since": "2026-12-09T06:35:21Z",
        "windows": [{"in_stock_from": "2026-12-10T05:03:11Z", "in_stock_until": "2026-12-10T05:23:09Z", "duration_seconds": 1198,
                     "start_censored": False, "ongoing": False}],
        "summary": {"in_stock_windows": 1, "closed_windows": 1, "restocks": 0,
                    "first_sellout": {"seconds": 1198, "start_censored": False, "sold_out": True}, "measurable_windows": 1,
                    "median_in_stock_seconds": 1198.0, "mean_in_stock_seconds": 1198.0, "restock_gaps": 0,
                    "median_seconds_between_restocks": None},
        "stock_up_patterns": {"timezone": "Asia/Kolkata", "events": 1, "by_hour_ist": [0] * 10 + [1] + [0] * 13,
                              "by_weekday_ist": [0, 0, 0, 1, 0, 0, 0], "weekday_labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]},
        "restock_patterns": {"timezone": "Asia/Kolkata", "events": 0, "by_hour_ist": [0] * 24, "by_weekday_ist": [0] * 7,
                             "weekday_labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]},
        "precision_note": "Times come from stock checks about every 10 minutes ..."}})

    product_id: int
    brand: str
    name: str
    current_status: str
    computed_at: datetime
    tracked_since: datetime | None
    windows: list[WindowOut]
    summary: SummaryOut
    stock_up_patterns: PatternsOut = Field(description="When stock appears: every in-stock window whose start was observed")
    restock_patterns: PatternsOut = Field(description="Only the second and later windows")
    precision_note: str


class GroupOut(BaseModel):
    products: int
    products_with_stock_windows: int
    in_stock_windows: int
    measurable_windows: int
    average_sellout_seconds: float | None = Field(description="Mean in-stock time of closed windows with both ends observed; null with no sample")
    median_sellout_seconds: float | None


class BrandStockStatsOut(BaseModel):
    brand_id: int
    brand: str
    computed_at: datetime
    limited_editions: GroupOut = Field(description="Products linked to a limited edition")
    regular_models: GroupOut
    stock_up_patterns: PatternsOut
    precision_note: str
