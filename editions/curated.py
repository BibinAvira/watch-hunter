"""Reviewed manual entries: curated_releases.json and POST /admin/releases.

For announcements that only exist on Instagram, in a newsletter or on a page we are not allowed to fetch
(Casio, G-Shock, Sonata, Fastrack ...). A human reads the source and enters what it states.
Each entry needs a source_url and a confidence; anything left out is stored as unknown.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

from editions.pipeline import Candidate, now_text, store_candidate
from intel.config import BASE_DIR, SourcesConfig
from intel.timeutil import IST, to_utc_text

logger = logging.getLogger(__name__)
DEFAULT_CURATED_PATH = BASE_DIR / "curated_releases.json"
CURATED_SOURCE_ID = "curated-releases"
Confidence = Literal["confirmed", "reported", "rumoured"]
SaleChannel = Literal["brand_site", "boutique", "retailer", "raffle", "pre_order", "other"]


class CuratedEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {
        "brand": "Casio", "title": "G-Shock <model name as shown on the page>", "reference": "<reference if shown>",
        "edition_size": 5000, "price_inr": 12995, "sale_channel": "boutique",
        "source_url": "https://www.casio.com/in/watches/gshock/products/collection/special/", "confidence": "confirmed",
        "evidence_quote": "<exact words from the page>"}})

    brand: str = Field(min_length=1)
    title: str = Field(min_length=3, max_length=200)
    model: str | None = None
    reference: str | None = None
    edition_size: int | None = Field(default=None, ge=2, le=100_000)
    price_inr: float | None = Field(default=None, gt=0)
    announce_date: date | None = None
    sale_date: date | None = Field(default=None, description="India date, when only a date is stated")
    sale_datetime: datetime | None = Field(default=None, description="Must include a UTC offset, e.g. 2027-01-05T12:00:00+05:30")
    sale_channel: SaleChannel | None = None
    region_available_in_india: bool | None = None
    status: Literal["announced", "upcoming", "on_sale", "sold_out", "ended"] | None = Field(
        default=None, description="Only when the source says so (e.g. 'sold out'); statuses never move backwards")
    product_url: str | None = Field(default=None, description="Watched Phase 1 product page: links stock history to this edition")
    source_url: str
    source_type: Literal["curated", "community"] = Field(
        default="curated", description="'community' = a forum/Reddit thread you read; always stored as 'rumoured'")
    confidence: Confidence
    evidence_quote: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("source_url", "product_url")
    @classmethod
    def _https(cls, v: str | None) -> str | None:
        if v is None:
            return v
        p = urlparse(v)
        if p.scheme != "https" or not p.hostname:
            raise ValueError("URL must be an absolute https URL")
        return v

    @field_validator("sale_datetime")
    @classmethod
    def _aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("sale_datetime needs a UTC offset (e.g. +05:30); a bare time is ambiguous")
        return v


class CuratedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    help: str | None = Field(default=None, alias="_help")
    entries: list[CuratedEntry] = []


class CuratedError(ValueError):
    pass


def load_curated_file(path: Path | str = DEFAULT_CURATED_PATH) -> list[CuratedEntry]:
    path = Path(path)
    if not path.exists():
        return []
    try:
        return CuratedFile.model_validate(json.loads(path.read_text(encoding="utf-8"))).entries
    except (ValueError, json.JSONDecodeError) as exc:
        raise CuratedError(f"{path.name} is invalid: {exc}") from exc


def import_entry(conn: sqlite3.Connection, config: SourcesConfig, entry: CuratedEntry) -> tuple[int, bool, str]:
    """Store one entry. Returns (limited_edition_id, created, confidence_used).

    'confirmed' is only kept when source_url is on the brand's official domains; otherwise it is stored as 'reported'.
    """
    brand = config.brand(entry.brand)
    if brand is None:
        raise CuratedError(f"Unknown brand {entry.brand!r}: add it to sources.json first")
    confidence = entry.confidence
    if entry.source_type == "community" and confidence != "rumoured":
        logger.warning("Curated %r is community talk: confidence %r stored as 'rumoured'", entry.title, confidence)
        confidence = "rumoured"
    if confidence == "confirmed" and not config.is_official_url(brand.name, entry.source_url):
        logger.warning("Curated %r claims 'confirmed' but %s is not an official %s domain: stored as 'reported'",
                       entry.title, entry.source_url, brand.name)
        confidence = "reported"
    row = conn.execute("SELECT id FROM brands WHERE name = ?", (brand.name,)).fetchone()
    brand_id = row["id"] if row else None
    now = now_text()
    sale_date = entry.sale_date
    if sale_date is None and entry.sale_datetime is not None:
        sale_date = entry.sale_datetime.astimezone(IST).date()
    cand = Candidate(
        title=entry.title, model=entry.model, reference=entry.reference, size=entry.edition_size, price=entry.price_inr,
        sale_date=sale_date.isoformat() if sale_date else None,
        quote=entry.evidence_quote or entry.title, notes=entry.notes,
        sale_datetime_utc=to_utc_text(entry.sale_datetime) if entry.sale_datetime else None,
        sale_channel=entry.sale_channel,
        announce_date=entry.announce_date.isoformat() if entry.announce_date else None,
        region_in_india=None if entry.region_available_in_india is None else int(entry.region_available_in_india),
        status=entry.status, product_url=entry.product_url)
    with conn:
        le_id, created = store_candidate(
            conn, brand_id, cand, source_url=entry.source_url, source_type=entry.source_type, source_id=CURATED_SOURCE_ID,
            confidence=confidence, india_flag=None, announce_date=cand.announce_date, now=now, origin="curated")
    return le_id, created, confidence


def import_curated_file(conn: sqlite3.Connection, config: SourcesConfig, path: Path | str = DEFAULT_CURATED_PATH) -> dict[str, int]:
    """Import every entry of curated_releases.json (safe to run repeatedly). A bad entry stops with a clear error."""
    counts = {"created": 0, "merged": 0}
    for entry in load_curated_file(path):
        _, created, _ = import_entry(conn, config, entry)
        counts["created" if created else "merged"] += 1
    return counts
