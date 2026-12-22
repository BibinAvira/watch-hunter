from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from analytics.stats import PRECISION_NOTE, get_brand_stats, get_product_stats, product_stats, refresh_all
from analytics.windows import compute_windows
from api.app import create_app
from database import Database
from database.repos.brands import sync_brands, sync_sources
from editions.curated import CuratedEntry, import_entry
from editions.lifecycle import link_products
from intel.config import load_sources
from intel.timeutil import to_utc_text

CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")
T0 = datetime(2026, 12, 21, 19, 0, tzinfo=UTC)  # Mon 21 Dec 19:00 UTC == Tue 22 Dec 00:30 IST


def at(**delta) -> str:
    return to_utc_text(T0 + timedelta(**delta))


def rows(*pairs):
    return [{"id": i, "status": s, "checked_at": t} for i, (s, t) in enumerate(pairs, 1)]


# ------------------------------------------------------------------ windows

def test_normal_drop_and_sellout():
    w = compute_windows(rows(("UNKNOWN", at()), ("OUT_OF_STOCK", at(minutes=10)), ("IN_STOCK", at(hours=1)), ("OUT_OF_STOCK", at(hours=1, minutes=20))))
    assert len(w) == 1 and not w[0].start_censored and w[0].closed and w[0].duration_seconds() == 1200 and w[0].measurable


def test_already_in_stock_when_tracking_began_is_censored_and_not_measurable():
    w = compute_windows(rows(("UNKNOWN", at()), ("IN_STOCK", at(minutes=10)), ("OUT_OF_STOCK", at(hours=3))))
    assert w[0].start_censored and w[0].closed and not w[0].measurable


def test_open_window_has_no_end_and_is_not_measurable():
    w = compute_windows(rows(("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1))))
    assert w[0].end is None and w[0].duration_seconds() is None and not w[0].measurable


def test_price_only_rows_and_unknown_do_not_split_or_end_a_window():
    w = compute_windows(rows(("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1)), ("IN_STOCK", at(hours=2)),
                             ("UNKNOWN", at(hours=3)), ("IN_STOCK", at(hours=4)), ("OUT_OF_STOCK", at(hours=5))))
    assert len(w) == 1 and w[0].duration_seconds() == 4 * 3600


def test_never_in_stock_and_empty():
    assert compute_windows(rows(("OUT_OF_STOCK", at()))) == [] and compute_windows([]) == []


# ------------------------------------------------------------------ stats

def test_restocks_gaps_and_median_need_two_gaps():
    h = rows(("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1)), ("OUT_OF_STOCK", at(hours=2)),
             ("IN_STOCK", at(hours=25)), ("OUT_OF_STOCK", at(hours=26)))
    s = product_stats(h, at())["summary"]
    assert s["in_stock_windows"] == 2 and s["restocks"] == 1 and s["restock_gaps"] == 1
    assert s["median_seconds_between_restocks"] is None            # one gap is not a median
    assert s["median_in_stock_seconds"] == 3600.0 and s["first_sellout"] == {"seconds": 3600, "start_censored": False, "sold_out": True}
    h += rows(("IN_STOCK", at(hours=50)), ("OUT_OF_STOCK", at(hours=52)))[0:2]
    h = [dict(r, id=i) for i, r in enumerate(h, 1)]
    s = product_stats(h, at())["summary"]
    assert s["restock_gaps"] == 2 and s["median_seconds_between_restocks"] == float(statistics.median([24 * 3600, 25 * 3600]))
    assert s["median_in_stock_seconds"] == 3600.0 and s["mean_in_stock_seconds"] == round((3600 + 3600 + 7200) / 3, 1)


def test_censored_first_window_is_excluded_from_timing_but_counted():
    s = product_stats(rows(("IN_STOCK", at()), ("OUT_OF_STOCK", at(hours=9)), ("IN_STOCK", at(hours=20)), ("OUT_OF_STOCK", at(hours=21))), at())["summary"]
    assert s["in_stock_windows"] == 2 and s["measurable_windows"] == 1 and s["median_in_stock_seconds"] == 3600.0
    assert s["first_sellout"] == {"seconds": None, "start_censored": True, "sold_out": True}


def test_patterns_use_india_time_and_weekday():
    # 19:00 UTC Mon 21 Dec == 00:30 IST Tue 22 Dec
    p = product_stats(rows(("OUT_OF_STOCK", at(days=-1)), ("IN_STOCK", at()), ("OUT_OF_STOCK", at(minutes=5))), at())["stock_up_patterns"]
    assert p["timezone"] == "Asia/Kolkata" and p["events"] == 1
    assert p["by_hour_ist"][0] == 1 and sum(p["by_hour_ist"]) == 1
    assert p["by_weekday_ist"] == [0, 1, 0, 0, 0, 0, 0] and p["weekday_labels"][1] == "Tue"


def test_restock_patterns_skip_the_first_drop():
    h = rows(("OUT_OF_STOCK", at(days=-9)), ("IN_STOCK", at(days=-8)), ("OUT_OF_STOCK", at(days=-7)), ("IN_STOCK", at()), ("OUT_OF_STOCK", at(hours=1)))
    s = product_stats(h, at(days=-9))
    assert s["restock_patterns"]["events"] == 1 and s["stock_up_patterns"]["events"] == 2


def test_no_history_gives_empty_not_invented_numbers():
    s = product_stats([], None)
    assert s["windows"] == [] and s["summary"]["first_sellout"] is None and s["summary"]["median_in_stock_seconds"] is None
    assert s["precision_note"] == PRECISION_NOTE


# ------------------------------------------------------------------ storage + API

def seed_history(conn, pid, pairs):
    conn.execute("DELETE FROM stock_history WHERE product_id = ?", (pid,))
    for status, when in pairs:
        conn.execute("INSERT INTO stock_history (product_id, status, price, checked_at) VALUES (?, ?, 1, ?)", (pid, status, when))
    conn.execute("UPDATE products SET current_status = ? WHERE id = ?", (pairs[-1][0], pid))
    conn.commit()


@pytest.fixture
def conn(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    return db.conn


def test_cache_is_reused_until_the_history_changes(conn, db):
    pid = db.add_product("DWC", "Terra", "https://delhiwatchcompany.com/products/dwc-terra").id
    seed_history(conn, pid, [("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1)), ("OUT_OF_STOCK", at(hours=2))])
    first = get_product_stats(conn, pid)
    conn.execute("UPDATE product_stock_stats SET computed_at = '2020-01-01T00:00:00+00:00'")  # fingerprint the cached row
    assert get_product_stats(conn, pid)["computed_at"].startswith("2020-01-01")               # served from cache
    conn.execute("INSERT INTO stock_history (product_id, status, price, checked_at) VALUES (?, 'IN_STOCK', 1, ?)", (pid, at(hours=5)))
    conn.commit()
    fresh = get_product_stats(conn, pid)
    assert not fresh["computed_at"].startswith("2020") and fresh["summary"]["in_stock_windows"] == 2
    assert first["summary"]["in_stock_windows"] == 1
    assert [r["in_stock_until"] for r in conn.execute("SELECT * FROM stock_windows ORDER BY in_stock_from")] == [at(hours=2), None]


def test_open_window_duration_is_live_not_cached(conn, db):
    pid = db.add_product("DWC", "Terra", "https://delhiwatchcompany.com/products/dwc-terra").id
    start = to_utc_text(datetime.now(UTC) - timedelta(hours=2))
    seed_history(conn, pid, [("OUT_OF_STOCK", to_utc_text(datetime.now(UTC) - timedelta(days=1))), ("IN_STOCK", start)])
    w = get_product_stats(conn, pid)["windows"][0]
    assert w["ongoing"] and w["in_stock_until"] is None and 7190 <= w["duration_seconds"] <= 7300


def test_brand_stats_split_limited_from_regular(conn, db):
    reg = db.add_product("DWC", "Regular", "https://delhiwatchcompany.com/products/regular").id
    ltd = db.add_product("DWC", "Limited", "https://delhiwatchcompany.com/products/limited").id
    seed_history(conn, reg, [("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1)), ("OUT_OF_STOCK", at(hours=11))])
    seed_history(conn, ltd, [("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1)), ("OUT_OF_STOCK", at(hours=1, minutes=30))])
    import_entry(conn, CONFIG, CuratedEntry(brand="DWC", title="DWC Limited", edition_size=50, source_url="https://delhiwatchcompany.com/l",
                                            confidence="confirmed", product_url="https://delhiwatchcompany.com/products/limited"))
    link_products(conn)
    brand_id = conn.execute("SELECT id FROM brands WHERE name = 'DWC'").fetchone()["id"]
    s = get_brand_stats(conn, brand_id)
    assert s["limited_editions"]["median_sellout_seconds"] == 1800.0 and s["limited_editions"]["products"] == 1
    assert s["regular_models"]["median_sellout_seconds"] == 36000.0 and s["regular_models"]["measurable_windows"] == 1
    empty = get_brand_stats(conn, conn.execute("SELECT id FROM brands WHERE name = 'HMT'").fetchone()["id"])
    assert empty["limited_editions"]["average_sellout_seconds"] is None and empty["regular_models"]["products"] == 0


def test_refresh_all_fills_the_cache(conn, db):
    pid = db.add_product("DWC", "Terra", "https://delhiwatchcompany.com/products/dwc-terra").id
    seed_history(conn, pid, [("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1))])
    counts = refresh_all(conn)
    assert counts["products"] == 1 and counts["brands"] >= 6
    assert conn.execute("SELECT COUNT(*) FROM product_stock_stats").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM brand_stock_stats").fetchone()[0] == counts["brands"]


def test_api_endpoints(settings):
    with Database(settings.database_path) as d:
        sync_brands(d.conn, CONFIG)
        pid = d.add_product("DWC", "Terra", "https://delhiwatchcompany.com/products/dwc-terra").id
        seed_history(d.conn, pid, [("OUT_OF_STOCK", at()), ("IN_STOCK", at(hours=1)), ("OUT_OF_STOCK", at(hours=1, minutes=20))])
        bid = d.conn.execute("SELECT id FROM brands WHERE name = 'DWC'").fetchone()["id"]
    with TestClient(create_app(settings)) as c:
        body = c.get(f"/products/{pid}/stock-stats").json()
        assert body["brand"] == "DWC" and body["windows"][0]["duration_seconds"] == 1200 and body["windows"][0]["in_stock_from"].endswith("Z")
        assert body["summary"]["first_sellout"]["seconds"] == 1200 and "±10 minutes" in body["precision_note"]
        assert len(body["stock_up_patterns"]["by_hour_ist"]) == 24 and len(body["stock_up_patterns"]["by_weekday_ist"]) == 7
        brand = c.get(f"/brands/{bid}/stock-stats").json()
        assert brand["regular_models"]["products"] == 1 and brand["limited_editions"]["products"] == 0
        assert c.get("/products/999/stock-stats").status_code == 404 and c.get("/brands/999/stock-stats").status_code == 404
        assert c.get(f"/products/{pid}").status_code == 200  # Phase 1 detail route unaffected
