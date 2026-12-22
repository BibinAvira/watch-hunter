"""Phase 2 response models (limited editions, releases, calendar). Same envelope style as Phase 1."""

from __future__ import annotations

import base64
import sqlite3
from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from intel.timeutil import parse_utc, to_ist

T = TypeVar("T")
Confidence = Literal["confirmed", "reported", "rumoured"]
LimitedStatus = Literal["announced", "upcoming", "on_sale", "sold_out", "ended"]
ReleaseType = Literal["new_listing", "announced", "preorder_open", "sale_start", "restock", "sold_out", "price_change"]


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o:{offset}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> int | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        return int(raw.removeprefix("o:")) if raw.startswith("o:") else None
    except (ValueError, UnicodeDecodeError):
        return None


class CursorPage(BaseModel, Generic[T]):
    """Phase 1's envelope plus `next_cursor`: pass it back as `cursor` (or keep using offset). null on the last page."""

    items: list[T]
    total: int
    limit: int
    offset: int
    next_cursor: str | None = None

    @classmethod
    def build(cls, items: list, total: int, limit: int, offset: int) -> CursorPage:
        nxt = offset + limit
        return cls(items=items, total=total, limit=limit, offset=offset, next_cursor=encode_cursor(nxt) if nxt < total else None)


class SourceOut(BaseModel):
    url: str
    type: str = Field(description="official | retailer | news | community | curated")
    fetched_at: datetime
    evidence_quote: str | None = Field(description="Exact words from the source that support the facts")

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> SourceOut:
        return cls(url=r["source_url"], type=r["source_type"], fetched_at=r["fetched_at"], evidence_quote=r["evidence_quote"])


class StatusChangeOut(BaseModel):
    old_status: str | None
    new_status: str
    changed_at: datetime


class LimitedEditionOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "id": 7, "brand": "Titan", "title": "Titan Astra Meteorite Automatic", "model": "Titan Astra Meteorite Automatic",
        "reference": None, "edition_size": 300, "price_inr": 129995.0, "currency": "INR", "announce_date": None,
        "sale_date": None, "sale_datetime_utc": None, "sale_datetime_ist": None, "sale_channel": None,
        "region_available_in_india": True, "status": "announced", "confidence": "confirmed", "origin": "scraped",
        "notes": None, "created_at": "2026-12-22T07:11:02Z", "updated_at": "2026-12-22T07:11:02Z",
        "sources": [{"url": "https://www.titancompany.in/news/titan-launches-stellar-20-cosmic-inspired-watch-collection",
                     "type": "official", "fetched_at": "2026-12-22T07:11:02Z",
                     "evidence_quote": "This variant is limited to 300 pieces and is priced at INR 1,29,995."}]}})

    id: int
    brand: str | None
    title: str
    model: str | None
    reference: str | None
    product_id: int | None = Field(default=None, description="Linked watched product (Phase 1), whose stock history drives on_sale/sold_out")
    edition_size: int | None = Field(description="null = unknown")
    price_inr: float | None = Field(description="null = unknown")
    currency: str = "INR"
    announce_date: str | None = Field(description="ISO date or timestamp stated by the source; null = unknown")
    sale_date: date | None = Field(description="India date when only a date is known")
    sale_datetime_utc: datetime | None
    sale_datetime_ist: datetime | None = Field(description="Same instant with the +05:30 offset, for display")
    sale_channel: str | None
    region_available_in_india: bool | None = Field(description="null = unknown")
    status: LimitedStatus
    confidence: Confidence
    origin: Literal["scraped", "curated"]
    notes: str | None
    created_at: datetime
    updated_at: datetime
    sources: list[SourceOut]

    @classmethod
    def from_row(cls, r: sqlite3.Row, sources: list[sqlite3.Row]) -> LimitedEditionOut:
        sale_utc = parse_utc(r["sale_datetime_utc"]) if r["sale_datetime_utc"] else None
        region = r["region_available_in_india"]
        return cls(
            id=r["id"], brand=r["brand"], title=r["title"], model=r["model"], reference=r["reference"],
            product_id=r["product_id"], edition_size=r["edition_size"], price_inr=r["price_inr"], currency=r["currency"], announce_date=r["announce_date"],
            sale_date=r["sale_date"], sale_datetime_utc=sale_utc, sale_datetime_ist=to_ist(sale_utc) if sale_utc else None,
            sale_channel=r["sale_channel"], region_available_in_india=None if region is None else bool(region),
            status=r["status"], confidence=r["confidence"], origin=r["origin"], notes=r["notes"],
            created_at=r["created_at"], updated_at=r["updated_at"], sources=[SourceOut.from_row(s) for s in sources])


class CommunityPostRef(BaseModel):
    id: int
    title: str
    url: str
    score: int | None = None
    match_confidence: float


class LimitedEditionDetailOut(LimitedEditionOut):
    status_history: list[StatusChangeOut]
    lasted_seconds: int | None = Field(default=None, description="Time between on_sale and sold_out as seen by our checks (about ±10 min); null if unknown")
    community_posts: list[CommunityPostRef] = Field(default_factory=list, description="Filled once community ingest exists; empty for now")


class ReleaseOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "id": 3, "brand": "Titan", "type": "announced", "title": "Titan Launches Stellar 2.0 – A Cosmic-Inspired Watch Collection",
        "occurred_at": None, "detected_at": "2026-12-22T07:11:02Z", "confidence": "confirmed",
        "sources": [{"url": "https://www.titancompany.in/news/titan-launches-stellar-20-cosmic-inspired-watch-collection",
                     "type": "official", "fetched_at": "2026-12-22T07:11:02Z", "evidence_quote": None}]}})

    id: int
    brand: str | None
    type: ReleaseType
    title: str | None
    occurred_at: datetime | None = Field(description="When it happened per the source; null = the source gives no date")
    detected_at: datetime = Field(description="When Watch Hunter first saw it")
    detail: str | None = Field(default=None, description="Facts the source gave, e.g. price, 'Pre-order (tag ...)', launch date; null if none")
    confidence: Confidence
    sources: list[SourceOut]

    @classmethod
    def from_row(cls, r: sqlite3.Row, source_type: str) -> ReleaseOut:
        return cls(id=r["id"], brand=r["brand"], type=r["type"], title=r["title"], occurred_at=r["occurred_at"],
                   detected_at=r["detected_at"], detail=r["detail"], confidence=r["confidence"],
                   sources=[SourceOut(url=r["source_url"], type=source_type, fetched_at=r["detected_at"], evidence_quote=None)])


class CalendarItem(BaseModel):
    limited_edition_id: int
    title: str
    brand: str | None
    date_ist: date = Field(description="Sale date in India")
    sale_datetime_ist: datetime | None = Field(description="Exact time with +05:30 when known; null when only the date is known")
    sale_datetime_utc: datetime | None
    time_known: bool
    status: LimitedStatus
    confidence: Confidence
    sale_channel: str | None
    sources: list[SourceOut]


class CalendarOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "from": "2027-01-01", "to": "2027-01-31", "timezone": "Asia/Kolkata", "items": []}})

    from_: date = Field(alias="from")
    to: date
    timezone: str = "Asia/Kolkata"
    items: list[CalendarItem]
