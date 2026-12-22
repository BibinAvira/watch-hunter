"""Telegram alerts for new listings and pre-orders from followed brands."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Sequence
from datetime import timedelta

from editions.alerts import _mark
from editions.pipeline import now_text
from intel.timeutil import to_utc_text, utc_now
from notifier.base import Notifier
from notifier.messages import AlertMessage, inr

ALERT_TYPE = "new_release"
RECENT_DAYS = 3
MAX_PER_RUN = 10


def _message(r: sqlite3.Row) -> AlertMessage:
    kind = {"new_listing": "New listing", "preorder_open": "Pre-order", "announced": "Coming soon"}.get(r["type"], r["type"])
    lines = [f"Brand: {r['brand'] or 'unknown'}", f"Confidence: {r['confidence']}"]
    if r["detail"]:
        lines.append(r["detail"])
    return AlertMessage(event_key=f"re:{r['id']}", alert_type=ALERT_TYPE,
                        title=f"🆕 {kind} [{r['confidence'].upper()}]: {r['title']}", body="\n".join(lines),
                        url=r["source_url"], confidence=r["confidence"])


def send_new_release_alerts(conn: sqlite3.Connection, notifiers: Sequence[Notifier], followed: Collection[str] = (),
                            disabled: Collection[str] = ()) -> int:
    """New listings / pre-orders found by store discovery. `followed` empty = every brand. Limited editions have their own alert."""
    if not notifiers or ALERT_TYPE in disabled:
        return 0
    cutoff = to_utc_text(utc_now() - timedelta(days=RECENT_DAYS))
    follow = {b.lower() for b in followed}
    rows = [r for r in conn.execute(
        """SELECT e.*, b.name AS brand FROM release_events e LEFT JOIN brands b ON b.id = e.brand_id
           WHERE e.type IN ('new_listing', 'preorder_open') AND e.detected_at >= ?
             AND NOT EXISTS (SELECT 1 FROM limited_edition_sources s WHERE s.source_url = e.source_url)
           ORDER BY e.id""", (cutoff,)) if not follow or (r["brand"] or "").lower() in follow]
    delivered = 0
    for notifier in notifiers:
        channel, recipient = notifier.name, getattr(notifier, "recipient", "")
        pending = [r for r in rows if not conn.execute(
            "SELECT 1 FROM alerts_sent WHERE event_key = ? AND alert_type = ? AND channel = ? AND recipient = ?",
            (f"re:{r['id']}", ALERT_TYPE, channel, recipient)).fetchone()]
        if not pending:
            continue
        if len(pending) > MAX_PER_RUN:
            lines = [f"{len(pending)} new listings / pre-orders:"] + [f"• [{r['confidence']}] {r['brand']}: {r['title'][:80]}" for r in pending[:25]]
            if len(pending) > 25:
                lines.append(f"…and {len(pending) - 25} more (GET /releases)")
            if notifier.send(AlertMessage(f"re-summary:{pending[0]['id']}-{pending[-1]['id']}", ALERT_TYPE, "📋 New releases", "\n".join(lines))):
                for r in pending:
                    _mark(conn, f"re:{r['id']}", channel, recipient, ALERT_TYPE)
                delivered += 1
            continue
        for r in pending:
            if notifier.send(_message(r)):
                _mark(conn, f"re:{r['id']}", channel, recipient, ALERT_TYPE)
                delivered += 1
    return delivered
