"""'Coming soon' / pre-order signals and countdown target dates.

Rule-based. A date is returned only when the text or markup states it; an ambiguous clock time (no UTC offset) is
kept as a date only, never converted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

from editions.extract import find_sale_date
from intel.timeutil import IST, to_utc_text

_TAG_PREORDER = re.compile(r"^(pre[\s_-]?order|preorder|pre[\s_-]?booking)$", re.I)
_TAG_SOON = re.compile(r"^(coming[\s_-]?soon|upcoming|launching[\s_-]?soon|new[\s_-]?launch[\s_-]?soon)$", re.I)
_TITLE_PREORDER = re.compile(r"pre[\s-]?order", re.I)
_TITLE_SOON = re.compile(r"coming\s+soon|launching\s+soon", re.I)
# Body text: only phrases that announce something, so a refund-policy sentence does not trigger it.
_BODY_SOON = re.compile(r"\bcoming\s+soon\b|\blaunch(?:es|ing)\s+(?:on|soon)\b|\bavailable\s+for\s+pre-?order\b|"
                        r"\bpre-?orders?\s+(?:are\s+)?(?:now\s+)?(?:open|start|begin|live)\b", re.I)
_BODY_PREORDER = re.compile(r"\bavailable\s+for\s+pre-?order\b|\bpre-?orders?\s+(?:are\s+)?(?:now\s+)?(?:open|start|begin|live)\b", re.I)


@dataclass(frozen=True, slots=True)
class ComingSoon:
    kind: str                     # 'preorder' | 'coming_soon'
    evidence: str                 # what triggered it (tag, title or quote)
    date: str | None = None       # India date when one is stated
    datetime_utc: str | None = None


def detect(title: str, tags: tuple[str, ...] | list[str], body_text: str) -> ComingSoon | None:
    """Pre-order / coming-soon signal from a product's title, tags and description, or None."""
    date_hit = find_sale_date(body_text or "")
    when = {"date": date_hit.value} if date_hit else {}
    for tag in tags:
        if _TAG_PREORDER.match(tag.strip()):
            return ComingSoon("preorder", f"tag '{tag}'", **when)
    for tag in tags:
        if _TAG_SOON.match(tag.strip()):
            return ComingSoon("coming_soon", f"tag '{tag}'", **when)
    if _TITLE_PREORDER.search(title):
        return ComingSoon("preorder", f"title '{title}'", **when)
    if _TITLE_SOON.search(title):
        return ComingSoon("coming_soon", f"title '{title}'", **when)
    m = _BODY_SOON.search(body_text or "")
    if m:
        kind = "preorder" if _BODY_PREORDER.search(m.group(0)) else "coming_soon"
        return ComingSoon(kind, re.sub(r"\s+", " ", body_text[max(0, m.start() - 40): m.end() + 60]).strip(), **when)
    return None


@dataclass(frozen=True, slots=True)
class Countdown:
    date: str                     # India date (from the instant when an offset is given, else as written)
    datetime_utc: str | None      # only when the markup gives an explicit UTC offset
    snippet: str


_ISO = r"(20\d\d-\d\d-\d\d)(?:[T ](\d\d:\d\d(?::\d\d)?(?:\.\d+)?)\s*(Z|[+-]\d\d:?\d\d)?)?"
_COUNTDOWN_PATTERNS = [
    re.compile(r"data-(?:countdown|count-down|launch|target|end|date)[a-z-]*\s*=\s*[\"']" + _ISO + r"[\"']", re.I),
    re.compile(r"new\s+Date\(\s*[\"']" + _ISO + r"[\"']\s*\)", re.I),
    re.compile(r"(?:countdown|launch|target|end)[a-z_]*(?:date|time)?\s*[:=]\s*[\"']" + _ISO + r"[\"']", re.I),
]


def find_countdown_target(html: str) -> Countdown | None:
    """Target of a countdown timer in a page's markup or scripts. Without an explicit UTC offset only the date is kept."""
    for pattern in _COUNTDOWN_PATTERNS:
        m = pattern.search(html or "")
        if not m:
            continue
        day, clock, offset = m.group(1), m.group(2), m.group(3)
        snippet = re.sub(r"\s+", " ", m.group(0))[:160]
        if clock and offset:
            tz = "+00:00" if offset == "Z" else (offset if ":" in offset else offset[:3] + ":" + offset[3:])
            try:
                instant = datetime.fromisoformat(f"{day}T{clock}{tz}")
            except ValueError:
                continue
            return Countdown(instant.astimezone(IST).date().isoformat(), to_utc_text(instant), snippet)
        try:
            date.fromisoformat(day)
        except ValueError:
            continue
        return Countdown(day, None, snippet)
    return None
