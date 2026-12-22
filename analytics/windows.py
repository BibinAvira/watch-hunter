"""In-stock windows from stock_history rows.

stock_history has a row only when status or price changes, stamped when the monitor noticed it, so every time here
is accurate to about the monitor interval (10 min). Two consequences are made explicit:

* start_censored: the first known status was IN_STOCK, so when it went into stock is unknown.
* a window shorter than the interval can be missed entirely.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from intel.timeutil import parse_utc


@dataclass(frozen=True, slots=True)
class Window:
    start: datetime
    end: datetime | None          # None = still in stock
    start_censored: bool

    @property
    def closed(self) -> bool:
        return self.end is not None

    def duration_seconds(self, now: datetime | None = None) -> int | None:
        end = self.end or now
        return None if end is None else max(0, int((end - self.start).total_seconds()))

    @property
    def measurable(self) -> bool:
        """Both ends observed: usable for sell-out timing."""
        return self.closed and not self.start_censored


def status_sequence(rows: Iterable[Mapping]) -> list[tuple[str, datetime]]:
    """Distinct consecutive statuses, oldest first. UNKNOWN is 'could not tell' and is skipped; price-only rows collapse."""
    seq: list[tuple[str, datetime]] = []
    for r in rows:
        status = r["status"]
        if status == "UNKNOWN" or (seq and seq[-1][0] == status):
            continue
        seq.append((status, parse_utc(r["checked_at"])))
    return seq


def compute_windows(rows: Iterable[Mapping]) -> list[Window]:
    seq = status_sequence(rows)
    windows = []
    for i, (status, at) in enumerate(seq):
        if status == "IN_STOCK":
            end = seq[i + 1][1] if i + 1 < len(seq) else None
            windows.append(Window(start=at, end=end, start_censored=(i == 0)))
    return windows
