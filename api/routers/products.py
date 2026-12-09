from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.concurrency import run_in_threadpool

from api.dependencies import DB, require_api_key
from api.schemas import HistoryEntryOut, Page, ProductCreate, ProductDetailOut, ProductOut
from database import StockStatus
from services.monitor import MonitorService, UnsupportedProductError

router = APIRouter(prefix="/products", tags=["products"])

HISTORY_FOR_DETAIL = 500


@router.get("", response_model=Page[ProductOut], summary="List products")
def list_products(
    db: DB,
    brand: Annotated[str | None, Query(description="Exact brand, case-insensitive (e.g. HMT)")] = None,
    status_: Annotated[StockStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search in brand and name")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ProductOut]:
    products = db.get_products(status=status_, brand=brand, search=q, limit=limit, offset=offset)
    return Page(
        items=[ProductOut.from_product(p) for p in products],
        total=db.count_products(status=status_, brand=brand, search=q),
        limit=limit,
        offset=offset,
    )


@router.get("/{product_id}", response_model=ProductDetailOut, summary="Product with price and availability history")
def get_product(product_id: int, db: DB) -> ProductDetailOut:
    product = db.get_product(product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Product {product_id} not found")
    history = db.get_history(product_id=product_id, limit=HISTORY_FOR_DETAIL)
    return ProductDetailOut.from_product_and_history(product, history)


@router.get("/{product_id}/history", response_model=Page[HistoryEntryOut], summary="One product's history")
def get_product_history(
    product_id: int,
    db: DB,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[HistoryEntryOut]:
    if db.get_product(product_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Product {product_id} not found")
    entries = db.get_history(product_id=product_id, limit=limit, offset=offset)
    return Page(
        items=[HistoryEntryOut.from_history(h) for h in entries],
        total=db.count_history(product_id=product_id),
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=ProductOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
    summary="Start watching a product",
    responses={
        200: {"description": "Already watched; the existing product is returned", "model": ProductOut},
        400: {"description": "Unsupported brand or not a product URL"},
        401: {"description": "API_KEY is set and X-API-Key is missing or wrong"},
    },
)
async def create_product(
    body: ProductCreate,
    db: DB,
    response: Response,
    check: Annotated[bool, Query(description="Scrape it now so status and price are filled in")] = False,
) -> ProductOut:
    url = str(body.url)
    existing = db.get_product_by_url(url)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return ProductOut.from_product(existing)

    monitor = MonitorService(db)
    try:
        product = monitor.add_product(url, body.name.strip(), body.brand, body.category)
        if check:
            # Scraping blocks on network I/O; keep it off the event loop.
            # No alert here: the user is looking at the result already.
            result = await run_in_threadpool(monitor.check_product, product, False)
            product = result.product
    except UnsupportedProductError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    finally:
        monitor.close()
    return ProductOut.from_product(product)
