"""Notifier construction shared by the Phase 2 jobs."""

from __future__ import annotations

import logging

from notifier import Notifier, TelegramNotifier

logger = logging.getLogger(__name__)


def build_notifiers(settings) -> list[Notifier]:
    if not settings.telegram_enabled:
        logger.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set: alerts are skipped")
        return []
    return [TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id, settings.request_timeout)]
