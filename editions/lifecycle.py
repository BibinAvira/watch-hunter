"""Limited-edition status lifecycle: announced -> upcoming -> on_sale -> sold_out / ended.

Evidence only. An edition moves to on_sale / sold_out in two ways:
  * its linked Phase 1 product's stock history says so (this module), or
  * a reviewed curated/admin entry states it (editions.curated).
A sale date passing is NOT evidence that a sale started, so it changes nothing. Statuses never move backwards.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass

from editions.pipeline import STATUS_RANK, move_status, now_text

logger = logging.getLogger(__name__)
MIN_REFERENCE_LEN = 5


@dataclass(frozen=True, slots=True)
class Transition:
    limited_edition_id: int
    old_status: str
    new_status: str
    changed_at: str


def link_products(conn: sqlite3.Connection) -> int:
    """Attach limited editions to Phase 1 products. Returns links made.

    1. `product_url` equal to a watched product's URL (explicit).
    2. Otherwise the edition's reference appears in exactly one product's URL or name, same brand.
    Anything ambiguous stays unlinked.
    """
    linked = 0
    with conn:
        for le in conn.execute("SELECT le.*, b.name AS brand FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id "
                               "WHERE le.product_id IS NULL").fetchall():
            product_id = None
            if le["product_url"]:
                row = conn.execute("SELECT id FROM products WHERE url = ?", (le["product_url"],)).fetchone()
                product_id = row["id"] if row else None
            elif le["reference"] and len(le["reference"]) >= MIN_REFERENCE_LEN and le["brand"]:
                ref = f"%{le['reference'].lower()}%"
                rows = conn.execute("SELECT id FROM products WHERE brand = ? COLLATE NOCASE AND (lower(url) LIKE ? OR lower(name) LIKE ?)",
                                    (le["brand"], ref, ref)).fetchall()
                product_id = rows[0]["id"] if len(rows) == 1 else None
            if product_id is not None:
                conn.execute("UPDATE limited_editions SET product_id = ?, updated_at = ? WHERE id = ?", (product_id, now_text(), le["id"]))
                linked += 1
    return linked


def _history(conn, product_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT status, checked_at FROM stock_history WHERE product_id = ? AND status != 'UNKNOWN' "
                        "ORDER BY checked_at, id", (product_id,)).fetchall()


def advance_statuses(conn: sqlite3.Connection, now: str | None = None) -> list[Transition]:
    """Move linked editions forward using their product's stock history. Safe to run every 10 minutes."""
    now = now or now_text()
    moved: list[Transition] = []
    rows = conn.execute("SELECT le.*, p.current_status AS stock, p.url AS product_page FROM limited_editions le "
                        "JOIN products p ON p.id = le.product_id WHERE le.status IN ('announced', 'upcoming', 'on_sale')").fetchall()
    for le in rows:
        history = _history(conn, le["product_id"])
        url = le["product_page"]
        status = le["status"]

        def go(new: str, at: str) -> None:
            nonlocal status
            if move_status(conn, le["id"], new, at, source_url=url, confidence=le["confidence"], detected_at=now):
                moved.append(Transition(le["id"], status, new, at))
                status = new

        with conn:
            on_sale_at = None
            if status in ("announced", "upcoming"):
                first_in = next((h for h in history if h["status"] == "IN_STOCK" and h["checked_at"] >= le["created_at"]), None)
                if first_in:
                    on_sale_at = first_in["checked_at"]
                elif le["stock"] == "IN_STOCK":
                    on_sale_at = now  # already in stock when we linked it: start is when we noticed
                if on_sale_at is None:
                    continue
                go("on_sale", on_sale_at)
            else:
                row = conn.execute("SELECT changed_at FROM limited_edition_status_history WHERE limited_edition_id = ? AND "
                                   "new_status = 'on_sale' ORDER BY id DESC LIMIT 1", (le["id"],)).fetchone()
                on_sale_at = row["changed_at"] if row else le["created_at"]
            gone = next((h for h in history if h["status"] == "OUT_OF_STOCK" and h["checked_at"] > on_sale_at), None)
            if status == "on_sale" and gone:
                go("sold_out", gone["checked_at"])
    return moved


def lasted_seconds(conn: sqlite3.Connection, le_id: int) -> int | None:
    """Seconds between going on sale and selling out, as seen by our checks (about ±10 min). None if either is unknown."""
    from intel.timeutil import parse_utc
    rows = {r["new_status"]: r["changed_at"] for r in conn.execute(
        "SELECT new_status, changed_at FROM limited_edition_status_history WHERE limited_edition_id = ? "
        "AND new_status IN ('on_sale', 'sold_out') ORDER BY id", (le_id,))}
    if "on_sale" not in rows or "sold_out" not in rows:
        return None
    return max(0, int((parse_utc(rows["sold_out"]) - parse_utc(rows["on_sale"])).total_seconds()))
