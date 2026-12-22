"""Channel-neutral alert messages (Telegram today, push notifications later)."""

from __future__ import annotations

from dataclasses import dataclass

from intel.timeutil import format_ist


@dataclass(frozen=True, slots=True)
class AlertMessage:
    event_key: str      # unique per real-world event, e.g. "le:12"; with alert_type it is the de-dupe key
    alert_type: str     # e.g. "new_limited_edition"
    title: str
    body: str
    url: str | None = None
    confidence: str | None = None

    def as_text(self) -> str:
        parts = [self.title, self.body]
        if self.url:
            parts.append(f"🔗 {self.url}")
        return "\n".join(p for p in parts if p)


def inr(value: float | None) -> str:
    """₹1,29,995 (Indian digit grouping), or 'unknown'."""
    if value is None:
        return "unknown"
    digits = f"{int(round(value))}"
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "₹" + ",".join(groups + [tail])


def new_limited_edition_message(row, sources: list) -> AlertMessage:
    """`row` is a limited_editions row joined with brand name; times are shown in IST."""
    size = f"{row['edition_size']} pieces" if row["edition_size"] is not None else "unknown"
    if row["sale_datetime_utc"]:
        sale = format_ist(row["sale_datetime_utc"])
    else:
        sale = row["sale_date"] or "unknown"
    lines = [
        f"Brand: {row['brand'] or 'unknown'}",
        f"Edition size: {size}",
        f"Price: {inr(row['price_inr'])}",
        f"Sale: {sale}",
        f"Announced: {format_ist(row['announce_date']) if row['announce_date'] else 'unknown'}",
        f"Status: {row['status']}",
        f"Confidence: {row['confidence']}",
    ]
    if row["notes"]:
        lines.append(f"Note: {row['notes']}")
    url = sources[0]["source_url"] if sources else None
    return AlertMessage(
        event_key=f"le:{row['id']}", alert_type="new_limited_edition",
        title=f"🆕 Limited edition [{row['confidence'].upper()}]: {row['title']}",
        body="\n".join(lines), url=url, confidence=row["confidence"])


def _duration(seconds: int) -> str:
    minutes = max(1, round(seconds / 60))
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    parts = [f"{days} d" if days else "", f"{hours} h" if hours else "", f"{mins} min" if mins and not days else ""]
    return " ".join(p for p in parts if p) or "under 1 min"


def _facts(row, source_url: str | None) -> list[str]:
    size = f"{row['edition_size']} pieces" if row["edition_size"] is not None else "unknown"
    return [f"Brand: {row['brand'] or 'unknown'}", f"Edition size: {size}", f"Price: {inr(row['price_inr'])}",
            f"Confidence: {row['confidence']}"]


def on_sale_message(row, changed_at: str, source_url: str | None) -> AlertMessage:
    lines = _facts(row, source_url) + [f"Went on sale: {format_ist(changed_at)} (seen by Watch Hunter's checks)"]
    return AlertMessage(event_key=f"le:{row['id']}:on_sale", alert_type="limited_on_sale",
                        title=f"🟢 Limited edition ON SALE [{row['confidence'].upper()}]: {row['title']}",
                        body="\n".join(lines), url=source_url, confidence=row["confidence"])


def sold_out_message(row, changed_at: str, lasted_seconds: int | None, source_url: str | None) -> AlertMessage:
    lasted = (f"Lasted about {_duration(lasted_seconds)} (measured by Watch Hunter's checks, roughly ±10 min)"
              if lasted_seconds is not None else "Time on sale: unknown")
    lines = _facts(row, source_url) + [f"Sold out: {format_ist(changed_at)}", lasted]
    return AlertMessage(event_key=f"le:{row['id']}:sold_out", alert_type="limited_sold_out",
                        title=f"🔴 Limited edition SOLD OUT [{row['confidence'].upper()}]: {row['title']}",
                        body="\n".join(lines), url=source_url, confidence=row["confidence"])


def sale_reminder_message(row, kind: str, source_url: str | None) -> AlertMessage:
    """kind: '24h' or '1h'. The message states the actual sale time, because cron can run a few minutes late."""
    when = "tomorrow" if kind == "24h" else "within the hour"
    channel = f"\nWhere: {row['sale_channel'].replace('_', ' ')}" if row["sale_channel"] else ""
    lines = _facts(row, source_url) + [f"Sale starts: {format_ist(row['sale_datetime_utc'])}{channel}"]
    return AlertMessage(event_key=f"le:{row['id']}:{row['sale_datetime_utc']}", alert_type=f"sale_reminder_{kind}",
                        title=f"⏰ Sale {when} [{row['confidence'].upper()}]: {row['title']}",
                        body="\n".join(lines), url=source_url, confidence=row["confidence"])
