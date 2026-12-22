from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main as main_module
from api.app import create_app
from database import Database
from database.repos.brands import sync_brands, sync_sources
from editions.alerts import deliver_once
from editions.curated import CuratedEntry, import_entry
from editions.lifecycle import advance_statuses, lasted_seconds, link_products
from editions.lifecycle_alerts import send_lifecycle_alerts, send_sale_reminders
from intel.config import load_sources
from intel.post_monitor import run_post_monitor
from notifier.base import Notifier
from notifier.messages import AlertMessage, _duration
from intel.timeutil import to_utc_text

CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")
PAGE = "https://delhiwatchcompany.com/products/dwc-terra"
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def t(**delta) -> str:
    return to_utc_text(NOW + timedelta(**delta))


class Chan(Notifier):
    name = "fake"

    def __init__(self, ok=True):
        self.ok, self.sent = ok, []

    def notify(self, alert):
        return False

    def send(self, message):
        self.sent.append(message)
        return self.ok


@pytest.fixture
def conn(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    return db.conn


def make_le(conn, db, *, product=True, created=t(days=-1), **fields):
    pid = db.add_product("DWC", "Terra", PAGE).id if product else None
    entry = CuratedEntry(brand="DWC", title="DWC Terra Limited", edition_size=100, price_inr=9999,
                         source_url="https://delhiwatchcompany.com/pages/terra", confidence="confirmed",
                         product_url=PAGE if product else None, **fields)
    le_id, _, _ = import_entry(conn, CONFIG, entry)
    conn.execute("UPDATE limited_editions SET created_at = ? WHERE id = ?", (created, le_id))
    conn.execute("UPDATE stock_history SET checked_at = ? WHERE product_id = ?", (t(days=-5), pid))  # the add_product row
    conn.commit()
    return le_id, pid


def stock(conn, pid, status, at):
    conn.execute("INSERT INTO stock_history (product_id, status, price, checked_at) VALUES (?, ?, 9999, ?)", (pid, status, at))
    conn.execute("UPDATE products SET current_status = ? WHERE id = ?", (status, pid))
    conn.commit()


def le(conn, id=1):
    return conn.execute("SELECT * FROM limited_editions WHERE id = ?", (id,)).fetchone()


# ------------------------------------------------------------------ linking

def test_link_by_explicit_product_url(conn, db):
    le_id, pid = make_le(conn, db)
    assert link_products(conn) == 1 and le(conn)["product_id"] == pid
    assert link_products(conn) == 0


def test_link_by_unique_reference_only(conn, db):
    a = db.add_product("DWC", "Terra SRPL83K1 blue", "https://delhiwatchcompany.com/products/srpl83k1-blue").id
    import_entry(conn, CONFIG, CuratedEntry(brand="DWC", title="Ref edition", reference="SRPL83K1", source_url="https://delhiwatchcompany.com/x", confidence="reported"))
    assert link_products(conn) == 1 and le(conn)["product_id"] == a
    db.add_product("DWC", "Terra SRPL99X9 one", "https://delhiwatchcompany.com/products/srpl99x9-one")
    db.add_product("DWC", "Terra SRPL99X9 two", "https://delhiwatchcompany.com/products/srpl99x9-two")
    import_entry(conn, CONFIG, CuratedEntry(brand="DWC", title="Ambiguous edition", reference="SRPL99X9", source_url="https://delhiwatchcompany.com/y", confidence="reported"))
    import_entry(conn, CONFIG, CuratedEntry(brand="DWC", title="Short ref edition", reference="A1", source_url="https://delhiwatchcompany.com/z", confidence="reported"))
    link_products(conn)
    rows = {r["title"]: r["product_id"] for r in conn.execute("SELECT title, product_id FROM limited_editions")}
    assert rows["Ambiguous edition"] is None and rows["Short ref edition"] is None


# ------------------------------------------------------------------ lifecycle

def test_on_sale_then_sold_out_from_stock_history_with_real_times(conn, db):
    le_id, pid = make_le(conn, db)
    stock(conn, pid, "OUT_OF_STOCK", t(days=-2))
    stock(conn, pid, "IN_STOCK", t(hours=-5))
    stock(conn, pid, "OUT_OF_STOCK", t(hours=-3, minutes=-30))
    link_products(conn)
    moved = advance_statuses(conn, now=t())
    assert [(m.old_status, m.new_status, m.changed_at) for m in moved] == [
        ("announced", "on_sale", t(hours=-5)), ("on_sale", "sold_out", t(hours=-3, minutes=-30))]
    assert le(conn)["status"] == "sold_out"
    hist = conn.execute("SELECT old_status, new_status, changed_at FROM limited_edition_status_history ORDER BY id").fetchall()
    assert [h["new_status"] for h in hist] == ["announced", "on_sale", "sold_out"]
    assert lasted_seconds(conn, le_id) == int(timedelta(hours=1, minutes=30).total_seconds())
    kinds = {r["type"] for r in conn.execute("SELECT type FROM release_events")}
    assert {"sale_start", "sold_out"} <= kinds
    assert advance_statuses(conn, now=t()) == []  # idempotent


def test_edition_already_in_stock_when_linked_goes_on_sale_at_detection_time(conn, db):
    le_id, pid = make_le(conn, db)
    stock(conn, pid, "IN_STOCK", t(days=-3))  # in stock BEFORE the edition was recorded
    link_products(conn)
    assert [m.changed_at for m in advance_statuses(conn, now=t())] == [t()]
    assert lasted_seconds(conn, le_id) is None  # not sold out yet


def test_no_stock_evidence_means_no_change_and_a_passed_sale_date_proves_nothing(conn, db):
    le_id, pid = make_le(conn, db, sale_datetime="2026-12-01T10:00:00+05:30")
    stock(conn, pid, "OUT_OF_STOCK", t(days=-2))
    link_products(conn)
    assert advance_statuses(conn, now=t()) == [] and le(conn)["status"] == "announced"


def test_unlinked_edition_is_never_moved_by_the_clock(conn, db):
    make_le(conn, db, product=False)
    assert advance_statuses(conn, now=t()) == [] and le(conn)["status"] == "announced"


def test_sold_out_is_final_even_if_the_product_restocks(conn, db):
    le_id, pid = make_le(conn, db)
    stock(conn, pid, "IN_STOCK", t(hours=-5))
    stock(conn, pid, "OUT_OF_STOCK", t(hours=-4))
    link_products(conn)
    advance_statuses(conn, now=t())
    stock(conn, pid, "IN_STOCK", t(hours=-1))
    assert advance_statuses(conn, now=t()) == [] and le(conn)["status"] == "sold_out"


def test_explicit_reviewed_status_moves_forward_only(conn, db):
    le_id, _ = make_le(conn, db, product=False)
    again = lambda **kw: import_entry(conn, CONFIG, CuratedEntry(brand="DWC", title="DWC Terra Limited", edition_size=100,
                                       source_url="https://delhiwatchcompany.com/pages/terra-sold", confidence="reported", **kw))
    again(status="sold_out")
    assert le(conn)["status"] == "sold_out"
    again(status="on_sale")
    assert le(conn)["status"] == "sold_out"
    assert conn.execute("SELECT COUNT(*) FROM limited_edition_status_history").fetchone()[0] == 2


# ------------------------------------------------------------------ alerts

def test_duration_text():
    assert _duration(30) == "1 min" and _duration(5400) == "1 h 30 min" and _duration(3 * 86400 + 7200) == "3 d 2 h"


def lifecycle_setup(conn, db):
    le_id, pid = make_le(conn, db)
    stock(conn, pid, "IN_STOCK", t(hours=-5))
    stock(conn, pid, "OUT_OF_STOCK", t(hours=-3, minutes=-30))
    link_products(conn)
    advance_statuses(conn)  # real clock is used for 'detected'; history times are the fixed ones above
    conn.execute("UPDATE limited_edition_status_history SET changed_at = changed_at")  # no-op, keeps rows as written
    return le_id


def test_on_sale_and_sold_out_alerts_with_duration_are_sent_once(conn, db, monkeypatch):
    le_id = lifecycle_setup(conn, db)
    monkeypatch.setattr("editions.lifecycle_alerts.utc_now", lambda: NOW)
    chan = Chan()
    assert send_lifecycle_alerts(conn, [chan]) == 2
    by_type = {m.alert_type: m for m in chan.sent}
    assert "ON SALE" in by_type["limited_on_sale"].title and "[CONFIRMED]" in by_type["limited_on_sale"].title
    sold = by_type["limited_sold_out"].body
    assert "Lasted about 1 h 30 min" in sold and "±10 min" in sold and "IST" in sold
    assert send_lifecycle_alerts(conn, [chan]) == 0 and len(chan.sent) == 2


def test_disabled_alert_types_and_failed_sends(conn, db, monkeypatch):
    lifecycle_setup(conn, db)
    monkeypatch.setattr("editions.lifecycle_alerts.utc_now", lambda: NOW)
    chan = Chan()
    assert send_lifecycle_alerts(conn, [chan], disabled={"limited_on_sale", "limited_sold_out"}) == 0 and not chan.sent
    bad = Chan(ok=False)
    send_lifecycle_alerts(conn, [bad])
    assert conn.execute("SELECT COUNT(*) FROM alerts_sent").fetchone()[0] == 0
    assert send_lifecycle_alerts(conn, [Chan()]) == 2  # retried


def test_old_transitions_do_not_alert(conn, db, monkeypatch):
    lifecycle_setup(conn, db)
    monkeypatch.setattr("editions.lifecycle_alerts.utc_now", lambda: NOW + timedelta(days=30))
    assert send_lifecycle_alerts(conn, [Chan()]) == 0


# ------------------------------------------------------------------ reminders

def reminder_le(conn, db, sale_dt: datetime, title="DWC Terra Limited"):
    entry = CuratedEntry(brand="DWC", title=title, source_url="https://delhiwatchcompany.com/pages/r", confidence="confirmed",
                         sale_datetime=sale_dt.astimezone(UTC), sale_channel="brand_site", price_inr=9999)
    return import_entry(conn, CONFIG, entry)[0]


def kinds(chan):
    return [m.alert_type for m in chan.sent]


def test_24h_and_1h_reminders_windows(conn, db):
    chan = Chan()
    reminder_le(conn, db, NOW + timedelta(hours=25))
    assert send_sale_reminders(conn, [chan], now=NOW) == 0                       # too early
    assert send_sale_reminders(conn, [chan], now=NOW + timedelta(hours=2)) == 1  # 23 h left
    assert kinds(chan) == ["sale_reminder_24h"]
    assert send_sale_reminders(conn, [chan], now=NOW + timedelta(hours=3)) == 0  # not twice
    assert send_sale_reminders(conn, [chan], now=NOW + timedelta(hours=24, minutes=10)) == 1  # 50 min left
    assert kinds(chan) == ["sale_reminder_24h", "sale_reminder_1h"]
    assert send_sale_reminders(conn, [chan], now=NOW + timedelta(hours=24, minutes=20)) == 0
    assert send_sale_reminders(conn, [chan], now=NOW + timedelta(hours=26)) == 0  # sale already started


def test_late_run_never_sends_a_stale_24h_reminder_in_the_last_hour(conn, db):
    chan = Chan()
    reminder_le(conn, db, NOW + timedelta(minutes=40))
    send_sale_reminders(conn, [chan], now=NOW)
    assert kinds(chan) == ["sale_reminder_1h"]


def test_reminder_text_has_ist_time_confidence_and_channel(conn, db):
    chan = Chan()
    reminder_le(conn, db, datetime(2026, 12, 23, 6, 30, tzinfo=UTC))  # 12:00 PM IST
    send_sale_reminders(conn, [chan], now=NOW)
    body = chan.sent[0].body
    assert "Wed 23 Dec 2026, 12:00 PM IST" in body and "brand site" in body and "Confidence: confirmed" in body


def test_rescheduled_sale_reminds_again(conn, db):
    chan = Chan()
    le_id = reminder_le(conn, db, NOW + timedelta(hours=5))
    send_sale_reminders(conn, [chan], now=NOW)
    conn.execute("UPDATE limited_editions SET sale_datetime_utc = ? WHERE id = ?", (to_utc_text(NOW + timedelta(hours=8)), le_id))
    conn.commit()
    send_sale_reminders(conn, [chan], now=NOW)
    assert len(chan.sent) == 2


def test_no_reminder_for_sold_out_or_unknown_time(conn, db):
    chan = Chan()
    le_id = reminder_le(conn, db, NOW + timedelta(hours=5))
    conn.execute("UPDATE limited_editions SET status = 'sold_out' WHERE id = ?", (le_id,))
    import_entry(conn, CONFIG, CuratedEntry(brand="DWC", title="Date only", source_url="https://delhiwatchcompany.com/d", confidence="reported", sale_date="2026-12-22"))
    conn.commit()
    assert send_sale_reminders(conn, [chan], now=NOW) == 0


def test_reminder_type_can_be_switched_off(conn, db):
    chan = Chan()
    reminder_le(conn, db, NOW + timedelta(hours=5))
    assert send_sale_reminders(conn, [chan], {"sale_reminder_24h"}, now=NOW) == 0   # 5 h left = the 24 h type
    assert send_sale_reminders(conn, [chan], {"sale_reminder_1h"}, now=NOW) == 1


# ------------------------------------------------------------------ main.py hook + API

def test_post_monitor_runs_and_the_main_hook_can_never_raise(settings, monkeypatch):
    with Database(settings.database_path) as d:
        sync_brands(d.conn, CONFIG)
    assert run_post_monitor(settings, notifiers=[]) == {"linked": 0, "transitions": 0, "lifecycle_alerts": 0, "reminders": 0}

    def boom(config, notifiers=None):
        raise RuntimeError("phase 2 exploded")

    monkeypatch.setattr("intel.post_monitor.run_post_monitor", boom)
    main_module.run_phase2_hooks(settings)  # must not raise
    called = []
    monkeypatch.setattr("intel.post_monitor.run_post_monitor", lambda c, notifiers=None: called.append(1))
    monkeypatch.setenv("PHASE2_HOOKS", "0")
    main_module.run_phase2_hooks(settings)
    assert called == []
    monkeypatch.setenv("PHASE2_HOOKS", "1")
    main_module.run_phase2_hooks(settings)
    assert called == [1]


def test_api_detail_shows_product_link_and_lasted_seconds(settings):
    with Database(settings.database_path) as d:
        sync_brands(d.conn, CONFIG)
        sync_sources(d.conn, CONFIG)
        le_id, pid = make_le(d.conn, d)
        stock(d.conn, pid, "IN_STOCK", t(hours=-5))
        stock(d.conn, pid, "OUT_OF_STOCK", t(hours=-3))
        link_products(d.conn)
        advance_statuses(d.conn)
    with TestClient(create_app(settings)) as c:
        body = c.get(f"/limited-editions/{le_id}").json()
        assert body["status"] == "sold_out" and body["product_id"] == pid and body["lasted_seconds"] == 7200
        assert [h["new_status"] for h in body["status_history"]] == ["announced", "on_sale", "sold_out"]
        assert c.get("/releases", params={"type": "sold_out"}).json()["total"] == 1
