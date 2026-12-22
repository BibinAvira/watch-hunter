from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from api.dependencies import DB
from api.schemas_intel import (
    CalendarItem, CalendarOut, CursorPage, LimitedEditionDetailOut, LimitedEditionOut, LimitedStatus, ReleaseOut,
    ReleaseType, SourceOut, StatusChangeOut, decode_cursor,
)
from database.repos import editions as repo
from editions.lifecycle import lasted_seconds
from intel.config import SourcesConfigError, load_sources
from intel.timeutil import IST, parse_utc, to_utc_text, utc_now

router = APIRouter(tags=["releases & limited editions"])

Limit = Annotated[int, Query(ge=1, le=200)]


def _offset(offset: int, cursor: str | None) -> int:
    decoded = decode_cursor(cursor)
    if cursor and decoded is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor")
    return decoded if decoded is not None else offset


def _utc_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return to_utc_text(value if value.tzinfo else value.replace(tzinfo=parse_utc("2000-01-01T00:00:00Z").tzinfo))


@router.get("/limited-editions", response_model=CursorPage[LimitedEditionOut], summary="Limited editions")
def list_limited_editions(
    db: DB,
    status_: Annotated[LimitedStatus | None, Query(alias="status")] = None,
    brand: Annotated[str | None, Query(description="Brand name, case-insensitive (e.g. Titan)")] = None,
    upcoming: Annotated[bool, Query(description="Only editions with a known future sale date or status 'upcoming', soonest first")] = False,
    limit: Limit = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    cursor: Annotated[str | None, Query(description="`next_cursor` from the previous page; overrides offset")] = None,
) -> CursorPage[LimitedEditionOut]:
    off = _offset(offset, cursor)
    rows, total = repo.list_limited_editions(db.conn, status=status_, brand=brand, upcoming=upcoming, limit=limit, offset=off)
    sources = repo.sources_for(db.conn, [r["id"] for r in rows])
    return CursorPage.build([LimitedEditionOut.from_row(r, sources[r["id"]]) for r in rows], total, limit, off)


@router.get(
    "/limited-editions/{edition_id}", response_model=LimitedEditionDetailOut,
    summary="One limited edition with its sources, status history and linked community posts",
    responses={404: {"description": "No such limited edition"}},
)
def get_limited_edition(edition_id: int, db: DB) -> LimitedEditionDetailOut:
    row = repo.get_limited_edition(db.conn, edition_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Limited edition {edition_id} not found")
    base = LimitedEditionOut.from_row(row, repo.sources_for(db.conn, [edition_id])[edition_id])
    history = [StatusChangeOut(old_status=h["old_status"], new_status=h["new_status"], changed_at=h["changed_at"])
               for h in repo.status_history(db.conn, edition_id)]
    return LimitedEditionDetailOut(**base.model_dump(), status_history=history, community_posts=[],
                                   lasted_seconds=lasted_seconds(db.conn, edition_id))


@router.get("/releases", response_model=CursorPage[ReleaseOut], summary="New releases and announcements, newest first")
def list_releases(
    db: DB,
    brand: Annotated[str | None, Query(description="Brand name, case-insensitive")] = None,
    type_: Annotated[ReleaseType | None, Query(alias="type")] = None,
    since: Annotated[datetime | None, Query(description="ISO-8601; times without a zone are UTC")] = None,
    limit: Limit = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    cursor: Annotated[str | None, Query()] = None,
) -> CursorPage[ReleaseOut]:
    off = _offset(offset, cursor)
    since_text = to_utc_text(since if since.tzinfo else since.replace(tzinfo=utc_now().tzinfo)) if since else None
    rows, total = repo.list_release_events(db.conn, brand=brand, type_=type_, since=since_text, limit=limit, offset=off)
    try:
        trust = {s.id: s.trust for s in load_sources().sources}
    except SourcesConfigError:
        trust = {}
    items = []
    for r in rows:
        kind = db.conn.execute("SELECT source_type FROM limited_edition_sources WHERE source_url = ? LIMIT 1", (r["source_url"],)).fetchone()
        if kind:
            source_type = kind["source_type"]
        else:
            news = db.conn.execute("SELECT source_id FROM news_items WHERE url = ?", (r["source_url"],)).fetchone()
            source_type = trust.get(news["source_id"], "news") if news else "news"
        items.append(ReleaseOut.from_row(r, source_type))
    return CursorPage.build(items, total, limit, off)


@router.get("/calendar", response_model=CalendarOut, response_model_by_alias=True,
            summary="Upcoming limited-edition sale dates (India time) for a calendar view")
def calendar(
    db: DB,
    from_: Annotated[date | None, Query(alias="from", description="First day, India date. Default: today")] = None,
    to: Annotated[date | None, Query(description="Last day, India date. Default: 90 days after `from`")] = None,
) -> CalendarOut:
    start = from_ or utc_now().astimezone(IST).date()
    end = to or start + timedelta(days=90)
    if end < start:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "`to` must not be before `from`")
    if (end - start).days > 366:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Range is limited to 366 days")
    candidates = []
    for r in repo.calendar_rows(db.conn, start, end):
        sale_utc = parse_utc(r["sale_datetime_utc"]) if r["sale_datetime_utc"] else None
        day = sale_utc.astimezone(IST).date() if sale_utc else date.fromisoformat(r["sale_date"])
        if start <= day <= end:
            candidates.append((day, sale_utc, r))
    candidates.sort(key=lambda c: (c[0], c[1] is None, c[1] or parse_utc("2000-01-01T00:00:00Z"), c[2]["id"]))  # timed first; unknown time last
    sources = repo.sources_for(db.conn, [c[2]["id"] for c in candidates])
    items = [
        CalendarItem(
            limited_edition_id=r["id"], title=r["title"], brand=r["brand"], date_ist=day,
            sale_datetime_ist=sale_utc.astimezone(IST) if sale_utc else None, sale_datetime_utc=sale_utc,
            time_known=sale_utc is not None, status=r["status"], confidence=r["confidence"], sale_channel=r["sale_channel"],
            sources=[SourceOut.from_row(s) for s in sources[r["id"]]])
        for day, sale_utc, r in candidates]
    return CalendarOut(**{"from": start}, to=end, items=items)
