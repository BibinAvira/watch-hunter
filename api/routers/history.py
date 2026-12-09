from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query

from api.dependencies import DB
from api.schemas import HistoryEntryOut, Page

router = APIRouter(tags=["history"])


@router.get("/history", response_model=Page[HistoryEntryOut], summary="Stock and price history, newest first")
def list_history(
    db: DB,
    product_id: int | None = None,
    brand: Annotated[str | None, Query(description="Only products of this brand")] = None,
    since: Annotated[datetime | None, Query(description="ISO-8601; times without a zone are UTC")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[HistoryEntryOut]:
    since_text = None
    if since is not None:
        since_utc = since.replace(tzinfo=UTC) if since.tzinfo is None else since.astimezone(UTC)
        since_text = since_utc.isoformat(timespec="seconds")
    entries = db.get_history(product_id=product_id, brand=brand, since=since_text, limit=limit, offset=offset)
    return Page(
        items=[HistoryEntryOut.from_history(h) for h in entries],
        total=db.count_history(product_id=product_id, brand=brand, since=since_text),
        limit=limit,
        offset=offset,
    )
