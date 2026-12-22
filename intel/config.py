"""sources.json: every external source lives here, never in code."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SOURCES_PATH = BASE_DIR / "sources.json"

SourceType = Literal["shopify", "html", "rss", "reddit", "manual"]
Trust = Literal["official", "retailer", "news", "community"]
MIN_POLL_MINUTES = 15  # nothing here needs to be polled faster than the 10-minute stock job allows


class SourcesConfigError(Exception):
    """sources.json is missing or invalid."""


class BrandConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="Must match products.brand for Phase 1 brands")
    country: str | None = None
    is_indian: bool | None = None
    website: str | None = None
    official_domains: list[str] = Field(default_factory=list, description="Hosts that count as the brand's own")


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    type: SourceType
    brand: str | None = Field(default=None, description="Brand name; empty for multi-brand retailers, news and community")
    url: str = Field(min_length=1)
    poll_interval_minutes: int = Field(ge=MIN_POLL_MINUTES)
    enabled: bool
    trust: Trust
    notes: str = ""
    # Set only after the source was checked (exists, reachable, robots.txt allows, terms read).
    verified_on: date | None = None
    auto_watch: bool = Field(default=False, description="Add newly discovered products to the Phase 1 watchlist")
    options: dict[str, str] = Field(default_factory=dict, description="Per-source settings, e.g. CSS selectors")

    @model_validator(mode="after")
    def _check(self) -> SourceConfig:
        if self.type == "manual":
            return self
        parsed = urlparse(self.url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(f"{self.id}: url must be an absolute https URL, got {self.url!r}")
        if self.enabled and self.verified_on is None:
            raise ValueError(f"{self.id}: a source cannot be enabled until verified_on is set")
        if self.auto_watch and self.type not in ("shopify", "html"):
            raise ValueError(f"{self.id}: auto_watch only applies to shopify/html sources")
        return self

    @property
    def host(self) -> str | None:
        return urlparse(self.url).hostname


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brands: list[BrandConfig]
    sources: list[SourceConfig]

    @model_validator(mode="after")
    def _check(self) -> SourcesConfig:
        names = [b.name.lower() for b in self.brands]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate brand names")
        ids = [s.id for s in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate source ids")
        known = set(names)
        for source in self.sources:
            if source.brand and source.brand.lower() not in known:
                raise ValueError(f"{source.id}: unknown brand {source.brand!r}; add it to 'brands'")
            if source.type == "reddit" and source.trust != "community":
                raise ValueError(f"{source.id}: reddit sources are community trust")
        return self

    def brand(self, name: str) -> BrandConfig | None:
        return next((b for b in self.brands if b.name.lower() == name.lower()), None)

    def enabled_sources(self, *types: str) -> list[SourceConfig]:
        return [s for s in self.sources if s.enabled and (not types or s.type in types)]

    def is_official_url(self, brand: str, url: str) -> bool:
        """Whether `url` is on one of the brand's own domains (what makes a source 'confirmed')."""
        cfg = self.brand(brand)
        host = (urlparse(url).hostname or "").lower()
        return bool(cfg and host and any(host == d or host.endswith("." + d) for d in cfg.official_domains))


def load_sources(path: Path | str | None = None) -> SourcesConfig:
    path = Path(path) if path else DEFAULT_SOURCES_PATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SourcesConfigError(f"Sources file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SourcesConfigError(f"{path.name} is not valid JSON: {exc}") from exc
    try:
        return SourcesConfig.model_validate(raw)
    except ValueError as exc:
        raise SourcesConfigError(f"{path.name} is invalid: {exc}") from exc
