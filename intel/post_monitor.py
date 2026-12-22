"""Work that must run right after each 10-minute stock check: lifecycle, on-sale/sold-out alerts, sale reminders.

Called from main.py inside try/except, so a failure here can never change the stock job's result.
Cheap: database only, no network except Telegram.
"""

from __future__ import annotations

import logging

from config import Config
from database import Database
from editions.lifecycle import advance_statuses, link_products
from editions.lifecycle_alerts import send_lifecycle_alerts, send_sale_reminders
from intel.notify import build_notifiers

logger = logging.getLogger(__name__)


def run_post_monitor(config: Config, notifiers=None) -> dict[str, int]:
    own = notifiers is None
    notifiers = build_notifiers(config) if own else notifiers
    try:
        with Database(config.database_path) as db:
            linked = link_products(db.conn)
            moved = advance_statuses(db.conn)
            disabled = config.disabled_alert_types
            result = {
                "linked": linked, "transitions": len(moved),
                "lifecycle_alerts": send_lifecycle_alerts(db.conn, notifiers, disabled),
                "reminders": send_sale_reminders(db.conn, notifiers, disabled),
            }
    finally:
        if own:
            for notifier in notifiers:
                notifier.close()
    if any(result.values()):
        logger.info("Phase 2 post-monitor: %s", result)
    return result
