from __future__ import annotations

from fastapi import APIRouter

from api.dependencies import DB
from api.schemas import BrandOut, HealthOut
from scraper import supported_brands

router = APIRouter(tags=["meta"])

API_VERSION = "1.0.0"


@router.get("/brands", response_model=list[BrandOut], summary="Brands for filters and the stock dashboard")
def list_brands(db: DB) -> list[BrandOut]:
    """Every supported brand (even with no products yet) plus any brand found in the database."""
    counts = {b.brand.lower(): b for b in db.get_brands()}
    supported = {b.lower(): b for b in supported_brands()}
    out = []
    for key in sorted(supported.keys() | counts.keys()):
        summary = counts.get(key)
        out.append(BrandOut(
            brand=supported.get(key) or summary.brand,
            product_count=summary.product_count if summary else 0,
            in_stock_count=summary.in_stock_count if summary else 0,
            supported=key in supported,
        ))
    return out


@router.get("/health", response_model=HealthOut, summary="Liveness check")
def health(db: DB) -> HealthOut:
    return HealthOut(status="ok", version=API_VERSION, products=db.count_products())
