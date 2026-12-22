"""Telegram alert when a source keeps failing, so a silently broken feed or store does not go unnoticed."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Sequence

from editions.alerts import deliver_once
from notifier.base import Notifier
from notifier.messages import AlertMessage

ALERT_TYPE = "source_down"
DEFAULT_THRESHOLD = 5


def send_source_health_alerts(conn: sqlite3.Connection, notifiers: Sequence[Notifier], threshold: int = DEFAULT_THRESHOLD,
                              disabled: Collection[str] = ()) -> int:
    """One alert per outage: keyed on the last successful poll, so it fires again only after a recovery and a new outage."""
    if not notifiers or ALERT_TYPE in disabled:
        return 0
    sent = 0
    for r in conn.execute("SELECT id, url, consecutive_failures, last_error, last_success_at FROM sources "
                          "WHERE consecutive_failures >= ? ORDER BY id", (threshold,)):
        since = r["last_success_at"] or "never"
        body = [f"Failed {r['consecutive_failures']} polls in a row.",
                f"Last success: {r['last_success_at'] or 'never'} (UTC)",
                f"Last error: {r['last_error'] or 'unknown'}"]
        sent += deliver_once(conn, notifiers, AlertMessage(
            event_key=f"source-down:{r['id']}:{since}", alert_type=ALERT_TYPE,
            title=f"⚠️ Source failing: {r['id']}", body="\n".join(body), url=r["url"]), disabled)
    return sent
