"""Rule-based limited-edition signals and field extraction.

Nothing here guesses: a field is returned only when the text states it, with
the exact quote it came from. Everything else stays None (shown as "unknown").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

_NUM = r"(\d{1,3}(?:,\d{2,3})+|\d+)"
_UNIT = r"(?:pieces?|pcs|watches|watch|units?|timepieces?|examples?|numbered)"

# "limited to 1000 numbered watches", "limited edition of 500", "a 300-piece limited edition", "only 50 pieces"
_SIZE_PATTERNS = [
    re.compile(rf"limited\s+(?:to|of)\s+(?:a\s+total\s+of\s+|just\s+|only\s+)?{_NUM}\s*(?:{_UNIT})?", re.I),
    re.compile(rf"limited[\s-]+(?:edition|run|series|production)\s+(?:of|to)\s+{_NUM}", re.I),
    re.compile(rf"\b{_NUM}[\s-]+(?:piece|pcs|unit)s?[\s-]+(?:limited|edition|run)", re.I),
    re.compile(rf"\bonly\s+{_NUM}\s+(?:pieces?|watches|units?|examples?)", re.I),
    re.compile(rf"\b(?:one\s+of|no\.?\s*\d+\s*(?:of|/))\s*{_NUM}\b", re.I),
    # "123/500" serial numbers, but not "1/20 second" chronograph precision or "1/100 mm" style fractions
    re.compile(r"\b\d{1,5}\s*/\s*(\d{2,5})\b(?!\s*(?:seconds?|secs?|minutes?|hours?|mm|cm|m\b|bar|atm|inch|sec\b))", re.I),
]
_WORD_SIZES = {"ten": 10, "twenty": 20, "fifty": 50, "hundred": 100, "four": 4, "five": 5, "six": 6, "eight": 8}
_WORD_SIZE = re.compile(r"limited\s+to\s+(%s)\s+(?:pieces?|watches|units?)" % "|".join(_WORD_SIZES), re.I)

# Rupee amounts: INR 26,00,000 / ₹1,29,995 / Rs. 40,000/- (Indian digit grouping accepted)
_PRICE = re.compile(r"(?:₹|\bINR\b|\bRs\.?|\bRupees)\s*(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?", re.I)

# "Limited warranty" / "limited time offer" are not limited editions.
_FALSE_LIMITED = re.compile(r"limited\s+(?:warranty|time|period|stock|liability|offer|availability)", re.I)
_STRONG = re.compile(
    r"limited[\s-]+(?:edition|run|series|production|release|collection)|limited\s+to\s+\d|numbered\s+(?:edition|watch|piece|series)|"
    r"individually\s+numbered|\bone\s+of\s+\d", re.I)
_WEAK = re.compile(r"special\s+edition|collectors?['’]?\s*(?:edition|item|piece|series)|anniversary\s+edition|commemorative", re.I)

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], 1)}
_DATE = (r"(\d{1,2})(?:st|nd|rd|th)?\s+(%s)[a-z]*,?\s+(20\d\d)" % "|".join(m[:3] for m in _MONTHS))
_SALE_DATE = re.compile(
    r"(?:available|on\s+sale|goes\s+on\s+sale|go\s+on\s+sale|launch(?:es|ing)?|pre-?orders?\s+(?:open|start|begin)|sale\s+(?:starts|begins))"
    r"[^.]{0,40}?\b(?:from|on|starting)\s+" + _DATE, re.I)


@dataclass(frozen=True, slots=True)
class Found:
    value: float | int | str
    quote: str


@dataclass(slots=True)
class LimitedSignals:
    is_limited: bool = False
    strength: str = "none"  # strong | weak | none
    sizes: list[Found] = field(default_factory=list)
    prices_inr: list[Found] = field(default_factory=list)
    sale_date: Found | None = None
    mentions_india: bool = False
    quotes: list[str] = field(default_factory=list)


def _int(text: str) -> int:
    return int(text.replace(",", ""))


def _quote(text: str, start: int, end: int, pad: int = 60) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - pad): end + pad]).strip()


def find_sizes(text: str) -> list[Found]:
    found: dict[int, Found] = {}
    for pattern in _SIZE_PATTERNS:
        for m in pattern.finditer(text):
            size = _int(m.group(1))
            if 1 < size <= 100_000:
                found.setdefault(size, Found(size, _quote(text, m.start(), m.end())))
    for m in _WORD_SIZE.finditer(text):
        found.setdefault(_WORD_SIZES[m.group(1).lower()], Found(_WORD_SIZES[m.group(1).lower()], _quote(text, m.start(), m.end())))
    return list(found.values())


def find_prices_inr(text: str) -> list[Found]:
    found: dict[float, Found] = {}
    for m in _PRICE.finditer(text):
        value = float(_int(m.group(1)))
        if value >= 100:  # skips stray "Rs 5" style fragments
            found.setdefault(value, Found(value, _quote(text, m.start(), m.end(), 40)))
    return list(found.values())


def find_sale_date(text: str) -> Found | None:
    m = _SALE_DATE.search(text)
    if not m:
        return None
    month = next(v for k, v in _MONTHS.items() if k.startswith(m.group(2).lower()[:3]))
    try:
        d = date(int(m.group(3)), month, int(m.group(1)))
    except ValueError:
        return None
    return Found(d.isoformat(), _quote(text, m.start(), m.end(), 20))


def analyse(text: str) -> LimitedSignals:
    cleaned = _FALSE_LIMITED.sub(" ", text)
    sizes = find_sizes(cleaned)
    strong = bool(_STRONG.search(cleaned)) or bool(sizes)
    weak = bool(_WEAK.search(cleaned))
    signals = LimitedSignals(
        is_limited=strong,
        strength="strong" if strong else ("weak" if weak else "none"),
        sizes=sizes,
        prices_inr=find_prices_inr(text),
        sale_date=find_sale_date(text),
        mentions_india=bool(re.search(r"\bIndia(?:n)?\b|₹|\bINR\b|\bRs\.?\s*\d", text)),
    )
    for m in list(_STRONG.finditer(cleaned))[:3]:
        signals.quotes.append(_quote(cleaned, m.start(), m.end()))
    return signals


_REF = re.compile(r"\b(?=[A-Z0-9-]*[A-Z])(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{4,15}\b")


def find_references(text: str) -> list[str]:
    """Model/reference codes such as SRPL83K1, GA-2100-1A, 1807YM01 (needs letters and digits)."""
    refs = []
    for m in _REF.finditer(text):
        ref = m.group(0).strip("-")
        if not re.fullmatch(r"20\d\d|\d+", ref) and ref not in refs:
            refs.append(ref)
    return refs
