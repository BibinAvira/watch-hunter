"""Notification channel interface.

Telegram implements it today. A future push-notification channel (e.g.
Firebase Cloud Messaging for the Flutter app) only needs to implement
notify() and be passed to MonitorService.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from notifier.messages import AlertMessage
    from services.alerts import StockAlert


class Notifier(ABC):
    name: str = "notifier"

    @abstractmethod
    def notify(self, alert: StockAlert) -> bool:
        """Deliver one alert. Return True on success; never raise for delivery failures."""

    def send(self, message: AlertMessage) -> bool:
        """Deliver a Phase 2 message (limited editions, reminders, digests). Channels that cannot return False."""
        return False

    def close(self) -> None:  # noqa: B027 - optional hook
        pass
