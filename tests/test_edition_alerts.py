from __future__ import annotations

import pytest

from database.repos.brands import sync_brands, sync_sources
from editions.alerts import MAX_PER_RUN, send_new_limited_edition_alerts
from editions.pipeline import ItemText, record_item
from intel.config import load_sources
from notifier.base import Notifier
from notifier.messages import inr, new_limited_edition_message
from pathlib import Path

CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")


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


def add(conn, n, size=100, brand="Titan"):
    record_item(conn, CONFIG, ItemText("titan-news", "official", f"https://www.titancompany.in/news/w{n}", f"Titan Model{n} Edition",
                                       f"Titan Model{n} is limited to {size + n} pieces and priced at INR 1,29,995.", brand))


def test_inr_uses_indian_grouping():
    assert inr(129995) == "₹1,29,995" and inr(2600000) == "₹26,00,000" and inr(999) == "₹999" and inr(None) == "unknown"


def test_message_shows_confidence_unknowns_and_source(conn):
    record_item(conn, CONFIG, ItemText("titan-news", "official", "https://www.titancompany.in/news/x", "Titan Edge Limited Edition",
                                       "The limited edition watch is made in India.", "Titan"))
    row = conn.execute("SELECT le.*, b.name AS brand FROM limited_editions le JOIN brands b ON b.id = le.brand_id").fetchone()
    msg = new_limited_edition_message(row, [{"source_url": "https://www.titancompany.in/news/x"}])
    text = msg.as_text()
    assert "[CONFIRMED]" in text and "Edition size: unknown" in text and "Price: unknown" in text
    assert "Sale: unknown" in text and "https://www.titancompany.in/news/x" in text


def test_first_run_sends_one_summary_then_one_alert_per_new_edition(conn):
    for i in range(3):
        add(conn, i)
    chan = Chan()
    assert send_new_limited_edition_alerts(conn, [chan]) == 1
    assert len(chan.sent) == 1 and "tracking 3 limited edition" in chan.sent[0].body
    assert send_new_limited_edition_alerts(conn, [chan]) == 0  # nothing new
    add(conn, 9)
    assert send_new_limited_edition_alerts(conn, [chan]) == 1
    assert len(chan.sent) == 2 and "Model9" in chan.sent[1].title
    assert send_new_limited_edition_alerts(conn, [chan]) == 0  # never twice


def test_failed_send_records_nothing_and_is_retried_next_run(conn):
    add(conn, 1)
    chan = Chan(ok=False)
    send_new_limited_edition_alerts(conn, [chan])
    assert conn.execute("SELECT COUNT(*) FROM alerts_sent").fetchone()[0] == 0
    chan.ok = True
    assert send_new_limited_edition_alerts(conn, [chan]) == 1
    assert conn.execute("SELECT COUNT(*) FROM alerts_sent").fetchone()[0] == 1


def test_a_burst_is_summarised_not_flooded(conn):
    chan = Chan()
    add(conn, 0)
    send_new_limited_edition_alerts(conn, [chan])  # baseline
    for i in range(1, MAX_PER_RUN + 3):
        add(conn, i)
    assert send_new_limited_edition_alerts(conn, [chan]) == 1
    assert len(chan.sent) == 2 and "new limited editions" in chan.sent[1].body


def test_no_notifier_records_nothing(conn):
    add(conn, 1)
    assert send_new_limited_edition_alerts(conn, []) == 0
    assert conn.execute("SELECT COUNT(*) FROM alerts_sent").fetchone()[0] == 0
