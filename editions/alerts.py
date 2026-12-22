"""Alerts for newly detected limited editions, de-duplicated through `alerts_sent`."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Collection, Sequence

from notifier.base import Notifier
from notifier.messages import AlertMessage, inr, new_limited_edition_message
from editions.pipeline import now_text

logger = logging.getLogger(__name__)
ALERT_TYPE = "new_limited_edition"
BASELINE_KEY = "limited_edition_alerts_baseline"
MAX_PER_RUN = 10  # a burst beyond this is summarised so a chat is never flooded


def _pending(conn: sqlite3.Connection, channel: str, recipient: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT le.*, b.name AS brand FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id
           WHERE NOT EXISTS (SELECT 1 FROM alerts_sent a WHERE a.event_key = 'le:' || le.id AND a.alert_type = ?
                             AND a.channel = ? AND a.recipient = ?)
           ORDER BY le.id""", (ALERT_TYPE, channel, recipient)).fetchall()


def _mark(conn: sqlite3.Connection, event_key: str, channel: str, recipient: str, alert_type: str = ALERT_TYPE) -> None:
    with conn:
        conn.execute("INSERT OR IGNORE INTO alerts_sent (event_key, alert_type, channel, recipient, sent_at) "
                     "VALUES (?, ?, ?, ?, ?)", (event_key, alert_type, channel, recipient, now_text()))


def deliver_once(conn: sqlite3.Connection, notifiers: Sequence[Notifier], message: AlertMessage,
                 disabled: Collection[str] = ()) -> int:
    """Send `message` on every channel that has not had it yet. A failed send is not recorded (retried next run)."""
    if message.alert_type in disabled:
        return 0
    sent = 0
    for notifier in notifiers:
        channel, recipient = notifier.name, getattr(notifier, "recipient", "")
        if conn.execute("SELECT 1 FROM alerts_sent WHERE event_key = ? AND alert_type = ? AND channel = ? AND recipient = ?",
                        (message.event_key, message.alert_type, channel, recipient)).fetchone():
            continue
        if notifier.send(message):
            _mark(conn, message.event_key, channel, recipient, message.alert_type)
            sent += 1
    return sent


def _summary(rows: Sequence[sqlite3.Row], intro: str) -> AlertMessage:
    lines = [intro]
    for r in rows[:25]:
        size = f"{r['edition_size']} pcs" if r["edition_size"] is not None else "size unknown"
        lines.append(f"• [{r['confidence']}] {r['title'][:90]} ({size}, {inr(r['price_inr'])})")
    if len(rows) > 25:
        lines.append(f"…and {len(rows) - 25} more (python -m intel.run --show)")
    return AlertMessage(event_key=f"le-summary:{rows[0]['id']}-{rows[-1]['id']}", alert_type=ALERT_TYPE,
                        title="📋 Limited editions", body="\n".join(lines))


def send_new_limited_edition_alerts(conn: sqlite3.Connection, notifiers: Sequence[Notifier],
                                    disabled: Collection[str] = ()) -> int:
    """Send alerts for editions not yet announced on each channel. Returns messages delivered.

    The first run per database sends ONE summary of what is already known (instead of one message each)
    and marks those editions as sent. A failed send is not recorded, so it is retried on the next run.
    """
    if not notifiers or ALERT_TYPE in disabled:
        logger.info("No notifier configured (or alert type disabled): limited-edition alerts skipped")
        return 0
    delivered = 0
    for notifier in notifiers:
        channel, recipient = notifier.name, getattr(notifier, "recipient", "")
        pending = _pending(conn, channel, recipient)
        if not pending:
            continue
        baseline_key = f"{BASELINE_KEY}:{channel}:{recipient}"
        first_run = conn.execute("SELECT 1 FROM meta WHERE key = ?", (baseline_key,)).fetchone() is None
        if first_run or len(pending) > MAX_PER_RUN:
            intro = (f"Watch Hunter is now tracking {len(pending)} limited edition(s). Newer ones will be sent one by one."
                     if first_run else f"{len(pending)} new limited editions:")
            if notifier.send(_summary(pending, intro)):
                for r in pending:
                    _mark(conn, f"le:{r['id']}", channel, recipient)
                conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (baseline_key, now_text()))
                conn.commit()
                delivered += 1
            continue
        for r in pending:
            sources = conn.execute("SELECT source_url FROM limited_edition_sources WHERE limited_edition_id = ? ORDER BY id",
                                   (r["id"],)).fetchall()
            if notifier.send(new_limited_edition_message(r, sources)):
                _mark(conn, f"le:{r['id']}", channel, recipient)
                delivered += 1
    return delivered
