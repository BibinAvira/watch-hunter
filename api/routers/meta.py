from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from api.dependencies import DB
from api.schemas import BrandOut, HealthOut
from database.repos.editions import brand_details
from scraper import supported_brands

router = APIRouter(tags=["meta"])

API_VERSION = "1.1.0"


@router.get("/brands", response_model=list[BrandOut], response_model_exclude_unset=True, summary="Brands for filters and the stock dashboard")
def list_brands(
    db: DB,
    details: Annotated[bool, Query(description="Add id, country, is_indian and website to each brand")] = False,
    all_: Annotated[bool, Query(alias="all", description="Also list brands known only from releases/limited editions (e.g. Titan, Casio); implies details")] = False,
) -> list[BrandOut]:
    """Every supported brand (even with no products yet) plus any brand found in the database.

    By default the response is exactly the Phase 1 shape. With `details=true` (or `all=true`) each entry also carries
    `id`, `country`, `is_indian` and `website` (null when unknown).
    """
    counts = {b.brand.lower(): b for b in db.get_brands()}
    supported = {b.lower(): b for b in supported_brands()}
    known = brand_details(db.conn)
    keys = supported.keys() | counts.keys() | (known.keys() if all_ else set())
    out = []
    for key in sorted(keys):
        summary, info = counts.get(key), known.get(key)
        fields = dict(
            brand=supported.get(key) or (summary.brand if summary else info["name"]),
            product_count=summary.product_count if summary else 0,
            in_stock_count=summary.in_stock_count if summary else 0,
            supported=key in supported,
        )
        if details or all_:  # only set when asked, so the default JSON stays identical to Phase 1
            fields.update(
                id=info["id"] if info else None, country=info["country"] if info else None,
                is_indian=None if not info or info["is_indian"] is None else bool(info["is_indian"]),
                website=info["website"] if info else None)
        out.append(BrandOut(**fields))
    return out


@router.get("/health", response_model=HealthOut, summary="Liveness check")
def health(db: DB) -> HealthOut:
    return HealthOut(status="ok", version=API_VERSION, products=db.count_products())
