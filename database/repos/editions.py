"""Read queries for limited editions, release events and the calendar."""

from __future__ import annotations

import sqlite3
from datetime import date

from intel.timeutil import IST, to_utc_text, utc_now

MAX_PAGE = 200
_ACTIVE = "le.status NOT IN ('sold_out', 'ended')"
UPCOMING_SQL = f"""(le.sale_datetime_utc > :now OR le.sale_date >= :today OR le.status = 'upcoming') AND {_ACTIVE}"""


def _limit(limit: int) -> int:
    return max(1, min(limit, MAX_PAGE))


def list_limited_editions(
    conn: sqlite3.Connection, *, status: str | None = None, brand: str | None = None, upcoming: bool = False,
    limit: int = 50, offset: int = 0,
) -> tuple[list[sqlite3.Row], int]:
    where, params = ["1=1"], {"now": to_utc_text(utc_now()), "today": utc_now().astimezone(IST).date().isoformat()}
    if status:
        where.append("le.status = :status")
        params["status"] = status
    if brand:
        where.append("b.name = :brand COLLATE NOCASE")
        params["brand"] = brand.strip()
    if upcoming:
        where.append(UPCOMING_SQL)
    clause = " AND ".join(where)
    order = ("COALESCE(le.sale_date, substr(le.sale_datetime_utc, 1, 10), '9999') ASC, le.sale_datetime_utc IS NULL, le.sale_datetime_utc, le.id" if upcoming else "le.created_at DESC, le.id DESC")
    base = f"FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id WHERE {clause}"
    total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
    rows = conn.execute(f"SELECT le.*, b.name AS brand {base} ORDER BY {order} LIMIT :limit OFFSET :offset",
                        {**params, "limit": _limit(limit), "offset": max(0, offset)}).fetchall()
    return rows, total


def get_limited_edition(conn: sqlite3.Connection, le_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT le.*, b.name AS brand FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id "
                        "WHERE le.id = ?", (le_id,)).fetchone()


def sources_for(conn: sqlite3.Connection, le_ids: list[int]) -> dict[int, list[sqlite3.Row]]:
    out: dict[int, list[sqlite3.Row]] = {i: [] for i in le_ids}
    if not le_ids:
        return out
    marks = ",".join("?" * len(le_ids))
    for r in conn.execute(f"SELECT * FROM limited_edition_sources WHERE limited_edition_id IN ({marks}) ORDER BY id", le_ids):
        out[r["limited_edition_id"]].append(r)
    return out


def status_history(conn: sqlite3.Connection, le_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM limited_edition_status_history WHERE limited_edition_id = ? ORDER BY id", (le_id,)).fetchall()


def list_release_events(
    conn: sqlite3.Connection, *, brand: str | None, type_: str | None, since: str | None, limit: int, offset: int,
) -> tuple[list[sqlite3.Row], int]:
    where, params = ["1=1"], {}
    if brand:
        where.append("b.name = :brand COLLATE NOCASE")
        params["brand"] = brand.strip()
    if type_:
        where.append("e.type = :type")
        params["type"] = type_
    if since:
        where.append("COALESCE(e.occurred_at, e.detected_at) >= :since")
        params["since"] = since
    base = f"FROM release_events e LEFT JOIN brands b ON b.id = e.brand_id WHERE {' AND '.join(where)}"
    total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT e.*, b.name AS brand {base} ORDER BY COALESCE(e.occurred_at, e.detected_at) DESC, e.id DESC LIMIT :limit OFFSET :offset",
        {**params, "limit": _limit(limit), "offset": max(0, offset)}).fetchall()
    return rows, total


def calendar_rows(conn: sqlite3.Connection, start: date, end: date) -> list[sqlite3.Row]:
    """Editions whose known sale date (India) falls in [start, end], not yet sold out/ended."""
    rows = conn.execute(
        f"SELECT le.*, b.name AS brand FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id "
        f"WHERE {_ACTIVE} AND (le.sale_datetime_utc IS NOT NULL OR le.sale_date IS NOT NULL)").fetchall()
    return rows  # date filtering happens in Python: it needs the IST conversion of sale_datetime_utc


def brand_details(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {r["name"].lower(): r for r in conn.execute("SELECT * FROM brands")}
