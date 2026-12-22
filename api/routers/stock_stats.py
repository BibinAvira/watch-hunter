from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from analytics.stats import get_brand_stats, get_product_stats
from api.dependencies import DB
from api.schemas_stats import BrandStockStatsOut, ProductStockStatsOut

router = APIRouter(tags=["stock statistics"])


@router.get("/products/{product_id}/stock-stats", response_model=ProductStockStatsOut,
            summary="In-stock windows, sell-out time and restock patterns for one product",
            responses={404: {"description": "No such product"}})
def product_stock_stats(product_id: int, db: DB) -> ProductStockStatsOut:
    """Built from the product's stock history. Windows already open when tracking began are `start_censored` and are
    left out of the timing figures. Patterns use India time (IST)."""
    stats = get_product_stats(db.conn, product_id)
    if stats is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Product {product_id} not found")
    return ProductStockStatsOut(**stats)


@router.get("/brands/{brand_id}/stock-stats", response_model=BrandStockStatsOut,
            summary="Average sell-out time for a brand: limited editions vs regular models",
            responses={404: {"description": "No such brand (ids come from GET /brands?details=true)"}})
def brand_stock_stats(brand_id: int, db: DB) -> BrandStockStatsOut:
    stats = get_brand_stats(db.conn, brand_id)
    if stats is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Brand {brand_id} not found")
    return BrandStockStatsOut(**stats)
