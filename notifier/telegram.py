"""Telegram notifications via the Telegram Bot API."""

from __future__ import annotations

import logging

import requests

from notifier.base import Notifier
from services.alerts import AlertKind, StockAlert

logger = logging.getLogger(__name__)

TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/sendMessage"
MAX_MESSAGE_LENGTH = 4096  # Telegram's hard limit per message


def format_alert(alert: StockAlert) -> str:
    product = alert.product
    icon = "🟢" if alert.kind is AlertKind.BACK_IN_STOCK else "✅"
    price = f"₹{product.price:,.0f}" if product.price is not None else "price unknown"
    return f"{icon} {alert.title}: {product.brand} {product.name}\n💰 {price}\n🔗 {product.url}"


class TelegramNotifier(Notifier):
    """Sends messages to a single Telegram chat using a bot token."""

    name = "telegram"

    def __init__(self, bot_token: str, chat_id: str, timeout: int = 10) -> None:
        if not bot_token:
            raise ValueError("bot_token is required")
        if not chat_id:
            raise ValueError("chat_id is required")
        self._url = TELEGRAM_API_URL.format(token=bot_token)
        self._chat_id = chat_id
        self._timeout = timeout
        self._session = requests.Session()

    def notify(self, alert: StockAlert) -> bool:
        return self.send_message(format_alert(alert))

    def send(self, message) -> bool:
        return self.send_message(message.as_text())

    def send_message(self, message: str) -> bool:
        """Send a text message. Returns True on success, False on any failure."""
        if not message or not message.strip():
            logger.warning("Refusing to send an empty Telegram message")
            return False

        if len(message) > MAX_MESSAGE_LENGTH:
            logger.warning(
                "Message is %d chars; truncating to %d", len(message), MAX_MESSAGE_LENGTH
            )
            message = message[: MAX_MESSAGE_LENGTH - 1] + "…"

        payload = {
            "chat_id": self._chat_id,
            "text": message,
            "disable_web_page_preview": True,
        }

        try:
            response = self._session.post(self._url, json=payload, timeout=self._timeout)
        except requests.Timeout:
            logger.error("Telegram request timed out after %ss", self._timeout)
            return False
        except requests.RequestException as exc:
            # Don't log the exception's URL: it contains the bot token.
            logger.error("Telegram request failed: %s", type(exc).__name__)
            return False

        try:
            data = response.json()
        except ValueError:
            logger.error(
                "Telegram returned a non-JSON response (HTTP %s)", response.status_code
            )
            return False

        if response.ok and data.get("ok"):
            logger.info("Telegram message sent (message_id=%s)",
                        data.get("result", {}).get("message_id"))
            return True

        logger.error(
            "Telegram API error (HTTP %s, code %s): %s",
            response.status_code,
            data.get("error_code"),
            data.get("description", "no description"),
        )
        return False

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> TelegramNotifier:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
