"""Alerts driven by the lifecycle: went on sale, sold out (with how long it lasted), sale reminders."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Sequence
from datetime import timedelta

from editions.alerts import deliver_once
from editions.lifecycle import lasted_seconds
from notifier.base import Notifier
from notifier.messages import on_sale_message, sale_reminder_message, sold_out_message
from intel.timeutil import parse_utc, to_utc_text, utc_now

RECENT_DAYS = 3  # ignore transitions older than this, so an outage does not trigger a burst of stale alerts


def _source_url(conn: sqlite3.Connection, le) -> str | None:
    row = conn.execute("SELECT source_url FROM limited_edition_sources WHERE limited_edition_id = ? ORDER BY id LIMIT 1", (le["id"],)).fetchone()
    return (le["product_url"] if le["product_url"] else None) or (row["source_url"] if row else None)


def send_lifecycle_alerts(conn: sqlite3.Connection, notifiers: Sequence[Notifier], disabled: Collection[str] = ()) -> int:
    if not notifiers:
        return 0
    cutoff = to_utc_text(utc_now() - timedelta(days=RECENT_DAYS))
    sent = 0
    rows = conn.execute(
        """SELECT h.new_status, h.changed_at, le.*, b.name AS brand FROM limited_edition_status_history h
           JOIN limited_editions le ON le.id = h.limited_edition_id LEFT JOIN brands b ON b.id = le.brand_id
           WHERE h.new_status IN ('on_sale', 'sold_out') AND h.old_status IS NOT NULL AND h.changed_at >= ?
           ORDER BY h.id""", (cutoff,)).fetchall()
    for r in rows:
        url = _source_url(conn, r)
        if r["new_status"] == "on_sale":
            message = on_sale_message(r, r["changed_at"], url)
        else:
            message = sold_out_message(r, r["changed_at"], lasted_seconds(conn, r["id"]), url)
        sent += deliver_once(conn, notifiers, message, disabled)
    return sent


def send_sale_reminders(conn: sqlite3.Connection, notifiers: Sequence[Notifier], disabled: Collection[str] = (),
                        now=None) -> int:
    """24 h and 1 h before a known sale time. Event key includes the sale time, so a rescheduled sale reminds again.

    1 h: sent when 0 < time left <= 1 h. 24 h: sent when 1 h < time left <= 24 h (a stale 24 h reminder is never sent
    in the last hour). Cron can run late, so messages state the actual sale time, not "in 1 hour".
    """
    if not notifiers:
        return 0
    now = now or utc_now()
    sent = 0
    rows = conn.execute(
        """SELECT le.*, b.name AS brand FROM limited_editions le LEFT JOIN brands b ON b.id = le.brand_id
           WHERE le.sale_datetime_utc IS NOT NULL AND le.status IN ('announced', 'upcoming')""").fetchall()
    for r in rows:
        left = parse_utc(r["sale_datetime_utc"]) - now
        if left <= timedelta(0) or left > timedelta(hours=24):
            continue
        kind = "1h" if left <= timedelta(hours=1) else "24h"
        sent += deliver_once(conn, notifiers, sale_reminder_message(r, kind, _source_url(conn, r)), disabled)
    return sent
