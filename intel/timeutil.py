"""Times are stored in UTC and shown in IST (Asia/Kolkata)."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_utc_text(value: datetime) -> str:
    """Storage format, identical to Phase 1: ISO-8601 UTC, seconds precision."""
    if value.tzinfo is None:
        raise ValueError("Refusing to store a naive datetime; attach a time zone first")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def parse_utc(text: str) -> datetime:
    """Parse any ISO-8601 timestamp with an offset (or 'Z') into aware UTC."""
    parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp has no time zone: {text!r}")
    return parsed.astimezone(UTC)


def to_ist(value: datetime) -> datetime:
    return value.astimezone(IST)


def format_ist(value: datetime | str | None) -> str:
    """'Sat 12 Dec 2026, 6:30 PM IST', or 'unknown' when there is no value."""
    if value is None:
        return "unknown"
    if isinstance(value, str):
        value = parse_utc(value)
    ist = to_ist(value)
    return f"{ist:%a} {ist.day} {ist:%b %Y}, {ist.hour % 12 or 12}:{ist:%M %p} IST"
