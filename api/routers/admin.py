from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from api.dependencies import DB, require_admin_key
from database.repos.brands import sync_brands, sync_sources
from editions.curated import CuratedEntry, CuratedError, import_entry
from intel.config import SourcesConfigError, load_sources

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_key)])


class ReleaseResult(BaseModel):
    id: int
    created: bool
    confidence: str
    note: str | None = None


@router.post(
    "/releases", response_model=ReleaseResult, status_code=status.HTTP_201_CREATED,
    summary="Add a reviewed limited edition / release (merges with scraped records)",
    responses={
        200: {"description": "Merged into an existing record", "model": ReleaseResult},
        400: {"description": "Unknown brand"},
        401: {"description": "Missing or wrong X-Admin-Key"},
        503: {"description": "ADMIN_API_KEY is not set, so the admin API is disabled"},
    },
)
def add_release(entry: CuratedEntry, db: DB, response: Response) -> ReleaseResult:
    """`source_url` and `confidence` are required. Unknown facts: leave the field out (stored as unknown).

    A `confirmed` entry whose source_url is not on the brand's official domains is stored as `reported`.
    """
    try:
        config = load_sources()
    except SourcesConfigError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, str(exc)) from exc
    sync_brands(db.conn, config)
    sync_sources(db.conn, config)
    try:
        le_id, created, confidence = import_entry(db.conn, config, entry)
    except CuratedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    note = None
    if confidence != entry.confidence:
        note = f"confidence lowered to {confidence}: source_url is not on the brand's official domains"
    return ReleaseResult(id=le_id, created=created, confidence=confidence, note=note)
