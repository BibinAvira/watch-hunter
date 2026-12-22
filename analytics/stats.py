"""Per-product and per-brand selling-time statistics (pure functions + cached storage)."""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections import Counter
from datetime import UTC, datetime

from analytics.windows import Window, compute_windows
from intel.timeutil import IST, to_utc_text, utc_now

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
PRECISION_NOTE = (
    "Times come from stock checks about every 10 minutes, so they are accurate to roughly ±10 minutes. "
    "A window shorter than that can be missed entirely. Windows already open when tracking began are flagged "
    "start_censored and left out of timing figures."
)
MIN_GAPS_FOR_MEDIAN = 2


def _median(values: list[int]) -> float | None:
    return float(statistics.median(values)) if values else None


def _mean(values: list[int]) -> float | None:
    return round(statistics.fmean(values), 1) if values else None


def _patterns(starts: list[datetime]) -> dict:
    ist = [s.astimezone(IST) for s in starts]
    hours, days = Counter(d.hour for d in ist), Counter(d.weekday() for d in ist)
    return {"timezone": "Asia/Kolkata", "events": len(ist),
            "by_hour_ist": [hours.get(h, 0) for h in range(24)],
            "by_weekday_ist": [days.get(d, 0) for d in range(7)], "weekday_labels": WEEKDAYS}


def window_dict(w: Window) -> dict:
    return {"in_stock_from": to_utc_text(w.start), "in_stock_until": to_utc_text(w.end) if w.end else None,
            "duration_seconds": w.duration_seconds(), "start_censored": w.start_censored, "ongoing": not w.closed}


def product_stats(rows: list[sqlite3.Row], first_seen: str | None) -> dict:
    """Everything the API returns for one product, from its stock_history rows (oldest first)."""
    windows = compute_windows(rows)
    measurable = [w for w in windows if w.measurable]
    durations = [w.duration_seconds() for w in measurable]
    starts = [w.start for w in windows]
    gaps = [int((b.start - a.start).total_seconds()) for a, b in zip(windows, windows[1:])]
    first = windows[0] if windows else None
    return {
        "tracked_since": first_seen,
        "windows": [window_dict(w) for w in windows],
        "summary": {
            "in_stock_windows": len(windows),
            "closed_windows": sum(w.closed for w in windows),
            "restocks": max(0, len(windows) - 1),
            "first_sellout": None if first is None else {
                "seconds": first.duration_seconds() if first.measurable else None,
                "start_censored": first.start_censored, "sold_out": first.closed},
            "measurable_windows": len(durations),
            "median_in_stock_seconds": _median(durations),
            "mean_in_stock_seconds": _mean(durations),
            "restock_gaps": len(gaps),
            "median_seconds_between_restocks": _median(gaps) if len(gaps) >= MIN_GAPS_FOR_MEDIAN else None,
        },
        # When stock appears: every in-stock window whose start we actually observed.
        "stock_up_patterns": _patterns([w.start for w in windows if not w.start_censored]),
        "restock_patterns": _patterns(starts[1:]),
        "precision_note": PRECISION_NOTE,
    }


def _group(product_rows: dict[int, list[sqlite3.Row]]) -> dict:
    windows = [w for rows in product_rows.values() for w in compute_windows(rows)]
    measurable = [w.duration_seconds() for w in windows if w.measurable]
    return {
        "products": len(product_rows),
        "products_with_stock_windows": sum(1 for rows in product_rows.values() if compute_windows(rows)),
        "in_stock_windows": len(windows),
        "measurable_windows": len(measurable),
        "average_sellout_seconds": _mean(measurable),
        "median_sellout_seconds": _median(measurable),
    }


def brand_stats(limited: dict[int, list], regular: dict[int, list]) -> dict:
    all_starts = [w.start for rows in (*limited.values(), *regular.values()) for w in compute_windows(rows) if not w.start_censored]
    return {"limited_editions": _group(limited), "regular_models": _group(regular),
            "stock_up_patterns": _patterns(all_starts), "precision_note": PRECISION_NOTE}


# ----------------------------------------------------------------------- storage

def _history(conn: sqlite3.Connection, product_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, status, checked_at FROM stock_history WHERE product_id = ? ORDER BY checked_at, id", (product_id,)).fetchall()


def product_marker(conn: sqlite3.Connection, product_id: int) -> str:
    row = conn.execute("SELECT COALESCE(MAX(id), 0) AS m, COUNT(*) AS n FROM stock_history WHERE product_id = ?", (product_id,)).fetchone()
    return f"{row['m']}:{row['n']}"


def get_product_stats(conn: sqlite3.Connection, product_id: int, *, write_cache: bool = True) -> dict | None:
    """Cached stats when the cache was computed from the same history, else recomputed (and cached)."""
    product = conn.execute("SELECT id, brand, name, current_status FROM products WHERE id = ?", (product_id,)).fetchone()
    if product is None:
        return None
    marker = product_marker(conn, product_id)
    cached = conn.execute("SELECT marker, computed_at, stats_json FROM product_stock_stats WHERE product_id = ?", (product_id,)).fetchone()
    if cached and cached["marker"] == marker:
        stats, computed_at = json.loads(cached["stats_json"]), cached["computed_at"]
    else:
        rows = _history(conn, product_id)
        stats = product_stats(rows, rows[0]["checked_at"] if rows else None)
        computed_at = to_utc_text(utc_now())
        if write_cache:
            with conn:
                conn.execute("INSERT INTO product_stock_stats (product_id, marker, computed_at, stats_json) VALUES (?, ?, ?, ?) "
                             "ON CONFLICT(product_id) DO UPDATE SET marker = excluded.marker, computed_at = excluded.computed_at, "
                             "stats_json = excluded.stats_json", (product_id, marker, computed_at, json.dumps(stats)))
                conn.execute("DELETE FROM stock_windows WHERE product_id = ?", (product_id,))
                for w in stats["windows"]:
                    conn.execute("INSERT INTO stock_windows (product_id, in_stock_from, in_stock_until, duration_seconds, start_censored) "
                                 "VALUES (?, ?, ?, ?, ?)", (product_id, w["in_stock_from"], w["in_stock_until"], w["duration_seconds"], int(w["start_censored"])))
    # An open window's length depends on 'now', so it is never cached.
    now = utc_now()
    for w in stats["windows"]:
        if w["ongoing"]:
            w["duration_seconds"] = max(0, int((now - datetime.fromisoformat(w["in_stock_from"]).astimezone(UTC)).total_seconds()))
    return {"product_id": product["id"], "brand": product["brand"], "name": product["name"],
            "current_status": product["current_status"], "computed_at": computed_at, **stats}


def get_brand_stats(conn: sqlite3.Connection, brand_id: int, *, write_cache: bool = True) -> dict | None:
    brand = conn.execute("SELECT id, name FROM brands WHERE id = ?", (brand_id,)).fetchone()
    if brand is None:
        return None
    products = [r["id"] for r in conn.execute("SELECT id FROM products WHERE brand = ? COLLATE NOCASE", (brand["name"],))]
    limited_ids = {r["product_id"] for r in conn.execute(
        "SELECT DISTINCT product_id FROM limited_editions WHERE product_id IS NOT NULL")}
    row = conn.execute(f"SELECT COALESCE(MAX(id), 0) AS m, COUNT(*) AS n FROM stock_history WHERE product_id IN ({','.join('?' * len(products)) or 'NULL'})", products).fetchone()
    marker = f"{row['m']}:{row['n']}:{len(products)}:{','.join(map(str, sorted(limited_ids & set(products))))}"
    cached = conn.execute("SELECT marker, computed_at, stats_json FROM brand_stock_stats WHERE brand_id = ?", (brand_id,)).fetchone()
    if cached and cached["marker"] == marker:
        stats, computed_at = json.loads(cached["stats_json"]), cached["computed_at"]
    else:
        rows = {p: _history(conn, p) for p in products}
        stats = brand_stats({p: r for p, r in rows.items() if p in limited_ids}, {p: r for p, r in rows.items() if p not in limited_ids})
        computed_at = to_utc_text(utc_now())
        if write_cache:
            with conn:
                conn.execute("INSERT INTO brand_stock_stats (brand_id, marker, computed_at, stats_json) VALUES (?, ?, ?, ?) "
                             "ON CONFLICT(brand_id) DO UPDATE SET marker = excluded.marker, computed_at = excluded.computed_at, "
                             "stats_json = excluded.stats_json", (brand_id, marker, computed_at, json.dumps(stats)))
    return {"brand_id": brand["id"], "brand": brand["name"], "computed_at": computed_at, **stats}


def refresh_all(conn: sqlite3.Connection) -> dict[str, int]:
    """The daily job: rebuild every product's and brand's stats and stock_windows."""
    products = [r["id"] for r in conn.execute("SELECT id FROM products")]
    for pid in products:
        get_product_stats(conn, pid)
    brands = [r["id"] for r in conn.execute("SELECT id FROM brands")]
    for bid in brands:
        get_brand_stats(conn, bid)
    return {"products": len(products), "brands": len(brands)}
