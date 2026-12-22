"""Turn a piece of source text (news item, press release, curated entry) into limited editions.

Rules: nothing is invented. A field is filled only from text that states it,
with the exact quote stored as evidence. Records about the same watch merge,
and confidence only ever goes up.
"""

from __future__ import annotations

import difflib
import re
import sqlite3
from dataclasses import dataclass

from editions.extract import analyse, find_prices_inr, find_references, find_sizes
from intel.config import SourcesConfig
from intel.timeutil import to_utc_text, utc_now

CONF_RANK = {"rumoured": 0, "reported": 1, "confirmed": 2}
_RELEASE_WORDS = re.compile(
    r"\b(launch|launches|launched|introduc\w*|unveil\w*|announc\w*|new release|debut\w*|limited|collection|pre-?order)\b", re.I)


@dataclass(frozen=True, slots=True)
class ItemText:
    source_id: str
    source_type: str        # official | retailer | news | community | curated
    url: str
    title: str
    text: str
    brand_hint: str | None = None
    published_at: str | None = None   # ISO-8601 with offset, or None when the source gives no date
    product_url: str | None = None    # the shop page selling it (links stock history later)
    sale_date: str | None = None      # stated by the source's own markup (e.g. a countdown), India date
    sale_datetime_utc: str | None = None


def now_text() -> str:
    return to_utc_text(utc_now())


def detect_brand(config: SourcesConfig, item: ItemText) -> str | None:
    if item.brand_hint and config.brand(item.brand_hint):
        return config.brand(item.brand_hint).name
    best, best_score = None, 0
    for brand in config.brands:
        pat = re.compile(rf"(?<![A-Za-z]){re.escape(brand.name)}(?![A-Za-z])", re.I)
        score = 5 * len(pat.findall(item.title)) + len(pat.findall(item.text[:6000]))
        if score > best_score:
            best, best_score = brand.name, score
    return best


def confidence_for(config: SourcesConfig, brand: str | None, item: ItemText) -> str:
    if item.source_type == "community":
        return "rumoured"
    if item.source_type == "official" and brand and config.is_official_url(brand, item.url):
        return "confirmed"
    return "reported"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z“\"'‘])", text) if s.strip()]


_NAME = re.compile(r"\b(?:[A-Z][\w’'-]*\s+){0,2}[A-Z][\w’'-]*(?:\s+(?:[A-Z0-9][\w’'.-]*)){0,3}")


_NAME_STOP = {"company", "has", "is", "was", "and", "the", "launches", "introduces", "at", "in", "for", "x"}


def _model_name(brand: str, sentences: list[str], index: int, lookback: int = 6) -> str | None:
    """A model name such as 'Titan Caelum Tiger Eye Automatic', read from this sentence or the few before it.

    Only the closest "<Brand> <Capitalised words>" mention is used; None when there is none (never guessed).
    """
    pattern = re.compile(rf"\b{re.escape(brand)}\s+((?:[A-Z][\w’'-]*)(?:\s+[A-Z][\w’'-]*){{0,3}})")
    for i in range(index, max(-1, index - lookback - 1), -1):
        matches = [m for m in pattern.finditer(sentences[i]) if m.group(1).split()[0].lower() not in _NAME_STOP]
        if matches:
            return f"{brand} {matches[-1].group(1)}".strip()
    return None


@dataclass(slots=True)
class Candidate:
    title: str
    model: str | None
    reference: str | None
    size: int | None
    price: float | None
    sale_date: str | None
    quote: str
    notes: str | None = None
    sale_datetime_utc: str | None = None
    sale_channel: str | None = None
    announce_date: str | None = None
    region_in_india: int | None = None
    status: str | None = None        # explicit, reviewed status (curated/admin only)
    product_url: str | None = None   # Phase 1 product page this edition is sold on


def candidates_from(item: ItemText, brand: str | None) -> list[Candidate]:
    signals = analyse(item.title + ". " + item.text)
    if not signals.is_limited:
        return []
    out: list[Candidate] = []
    seen_sizes: set[tuple[int, str]] = set()
    sentences = _sentences(item.text)
    for index, sentence in enumerate(sentences):
        sizes = find_sizes(sentence)
        if len(sizes) != 1:
            continue  # zero: not an edition statement; several: ambiguous, handled at article level
        prices = find_prices_inr(sentence)
        name = _model_name(brand, sentences, index) if brand else None
        key = (sizes[0].value, _norm(name or sentence[:80]))
        if key in seen_sizes:
            continue
        seen_sizes.add(key)
        refs = find_references(sentence)
        out.append(Candidate(
            title=name or f"Model not named in source: limited to {sizes[0].value} (\u201c{item.title}\u201d)",
            model=name,
            reference=refs[0] if len(refs) == 1 else None,
            size=int(sizes[0].value),
            price=prices[0].value if len(prices) == 1 else None,
            sale_date=signals.sale_date.value if signals.sale_date else None,
            quote=sentence[:400],
        ))
    for c in out:  # facts the page itself carried (countdown, product page) apply to the editions found in it
        c.product_url = c.product_url or item.product_url
        c.sale_date = c.sale_date or item.sale_date
        c.sale_datetime_utc = c.sale_datetime_utc or item.sale_datetime_utc
    # A limited-edition release whose size is not stated: keep it, with size unknown.
    if not out or (not any(c.model for c in out) and any(re.search(r"limited[\s-]+edition", s, re.I) and not find_sizes(s) for s in sentences)):
        quote = next((q for q in signals.quotes), item.title)
        refs = find_references(item.title)
        out.append(Candidate(
            title=item.title, model=None, reference=refs[0] if len(refs) == 1 else None,
            size=None, price=signals.prices_inr[0].value if len(signals.prices_inr) == 1 else None,
            sale_date=signals.sale_date.value if signals.sale_date else item.sale_date,
            quote=quote, notes="Edition size not stated in this source",
            product_url=item.product_url, sale_datetime_utc=item.sale_datetime_utc,
        ))
    return out


def _find_existing(conn: sqlite3.Connection, brand_id: int | None, cand: Candidate, exclude: set[int]) -> sqlite3.Row | None:
    rows = [r for r in conn.execute("SELECT * FROM limited_editions WHERE brand_id IS ?", (brand_id,)).fetchall()
            if r["id"] not in exclude]
    if cand.reference:
        for r in rows:
            if r["reference"] and r["reference"].lower() == cand.reference.lower():
                return r
    for r in rows:
        if cand.size is not None and r["edition_size"] is not None and cand.size != r["edition_size"]:
            continue  # a different size is a different edition
        ratio = difflib.SequenceMatcher(None, _norm(cand.title), _norm(r["title"])).ratio()
        if ratio >= 0.85 and (cand.size is None or r["edition_size"] is None or cand.size == r["edition_size"]):
            return r
    return None


STATUS_RANK = {"announced": 0, "upcoming": 1, "on_sale": 2, "sold_out": 3, "ended": 3}
_STATUS_EVENT = {"on_sale": "sale_start", "sold_out": "sold_out"}


def _set_status(conn, le_id: int, old: str | None, new: str, now: str) -> None:
    conn.execute("INSERT INTO limited_edition_status_history (limited_edition_id, old_status, new_status, changed_at) "
                 "VALUES (?, ?, ?, ?)", (le_id, old, new, now))


def move_status(conn: sqlite3.Connection, le_id: int, new: str, changed_at: str, *, source_url: str, confidence: str,
                detected_at: str | None = None) -> bool:
    """Move an edition forward to `new` (never backwards). Writes the history row and a release event. True if moved."""
    row = conn.execute("SELECT status, brand_id, title FROM limited_editions WHERE id = ?", (le_id,)).fetchone()
    if row is None or STATUS_RANK[new] <= STATUS_RANK[row["status"]]:
        return False
    conn.execute("UPDATE limited_editions SET status = ?, updated_at = ? WHERE id = ?", (new, detected_at or changed_at, le_id))
    _set_status(conn, le_id, row["status"], new, changed_at)
    if new in _STATUS_EVENT:
        conn.execute(
            "INSERT OR IGNORE INTO release_events (brand_id, type, title, occurred_at, detected_at, confidence, source_url, "
            "dedupe_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (row["brand_id"], _STATUS_EVENT[new], row["title"], changed_at, detected_at or changed_at, confidence,
             source_url, f"{_STATUS_EVENT[new]}:le:{le_id}"))
    return True


@dataclass(slots=True)
class Outcome:
    created: list[int]
    merged: list[int]


def record_item(conn: sqlite3.Connection, config: SourcesConfig, item: ItemText, is_india_brand_required: bool = False) -> Outcome:
    """Store the news item, then create/merge limited editions found in it."""
    now = now_text()
    brand = detect_brand(config, item)
    brand_id = None
    if brand:
        row = conn.execute("SELECT id FROM brands WHERE name = ?", (brand,)).fetchone()
        brand_id = row["id"] if row else None

    already = conn.execute("SELECT 1 FROM news_items WHERE url = ?", (item.url,)).fetchone()
    with conn:
        if not already:
            conn.execute(
                "INSERT INTO news_items (source_id, url, title, published_at, excerpt, brand_id, is_release_candidate, "
                "fetched_at, first_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item.source_id, item.url, item.title, item.published_at, item.text[:500], brand_id,
                 int(bool(_RELEASE_WORDS.search(item.title))), now, now))
    if already:
        return Outcome([], [])

    signals = analyse(item.title + ". " + item.text)
    # Only editions we can tie to India: a tracked brand, or text that mentions India / INR / ₹.
    if brand is None and not signals.mentions_india:
        return Outcome([], [])

    confidence = confidence_for(config, brand, item)
    brand_cfg = config.brand(brand) if brand else None
    india_flag = 1 if (item.source_type == "official" and brand_cfg and brand_cfg.is_indian) or signals.prices_inr else None
    out = Outcome([], [])
    with conn:
        for cand in candidates_from(item, brand):
            le_id, created = store_candidate(
                conn, brand_id, cand, source_url=item.url, source_type=item.source_type, source_id=item.source_id,
                confidence=confidence, india_flag=india_flag, announce_date=item.published_at, now=now,
                exclude=set(out.created) | set(out.merged))
            (out.created if created else out.merged).append(le_id)
    if not out.created and not out.merged and brand_id and _RELEASE_WORDS.search(item.title):
        # A release/announcement about a tracked brand with no limited edition in it: still a release event.
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO release_events (brand_id, type, title, occurred_at, detected_at, confidence, "
                "source_url, dedupe_key) VALUES (?, 'announced', ?, ?, ?, ?, ?, ?)",
                (brand_id, item.title, item.published_at, now, confidence, item.url, f"news:{item.url}"))
    return out


_MERGE_FIELDS = (("edition_size", "size"), ("price_inr", "price"), ("reference", "reference"), ("sale_date", "sale_date"),
                 ("sale_datetime_utc", "sale_datetime_utc"), ("sale_channel", "sale_channel"))


def store_candidate(
    conn: sqlite3.Connection, brand_id: int | None, cand: Candidate, *, source_url: str, source_type: str,
    source_id: str | None, confidence: str, india_flag: int | None, announce_date: str | None, now: str,
    exclude: set[int] = frozenset(), origin: str = "scraped",
) -> tuple[int, bool]:
    """Create a limited edition or merge into an existing one. Returns (id, created). Caller holds the transaction.

    Merging fills unknown fields only and never overwrites a stated value; a differing value is noted instead.
    Confidence only goes up.
    """
    existing = _find_existing(conn, brand_id, cand, set(exclude))
    if existing is None:
        status = cand.status or "announced"
        if cand.status is None and (cand.sale_datetime_utc and cand.sale_datetime_utc > now) or (cand.sale_date and cand.sale_date >= now[:10]):
            status = "upcoming"
        cur = conn.execute(
            "INSERT INTO limited_editions (brand_id, title, model, reference, edition_size, price_inr, announce_date, "
            "sale_date, sale_datetime_utc, sale_channel, region_available_in_india, status, confidence, origin, notes, "
            "product_url, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (brand_id, cand.title, cand.model, cand.reference, cand.size, cand.price, announce_date or cand.announce_date,
             cand.sale_date, cand.sale_datetime_utc, cand.sale_channel,
             cand.region_in_india if cand.region_in_india is not None else india_flag, status, confidence, origin,
             cand.notes, cand.product_url, now, now))
        le_id = cur.lastrowid
        _set_status(conn, le_id, None, status, now)
        conn.execute(
            "INSERT OR IGNORE INTO release_events (brand_id, type, title, occurred_at, detected_at, confidence, "
            "source_url, dedupe_key) VALUES (?, 'announced', ?, ?, ?, ?, ?, ?)",
            (brand_id, cand.title, announce_date or cand.announce_date, now, confidence, source_url, f"announced:le:{le_id}"))
        created = True
    else:
        le_id, created = existing["id"], False
        updates, conflicts = {}, []
        for col, attr in _MERGE_FIELDS:
            val = getattr(cand, attr)
            if val is None:
                continue
            if existing[col] is None:
                updates[col] = val
            elif existing[col] != val:
                conflicts.append(f"{col}: {val} ({source_url}) vs stored {existing[col]}")
        if existing["product_url"] is None and cand.product_url:
            updates["product_url"] = cand.product_url
        if existing["announce_date"] is None and (announce_date or cand.announce_date):
            updates["announce_date"] = announce_date or cand.announce_date
        if CONF_RANK[confidence] > CONF_RANK[existing["confidence"]]:
            updates["confidence"] = confidence
        region = cand.region_in_india if cand.region_in_india is not None else india_flag
        if region is not None and existing["region_available_in_india"] is None:
            updates["region_available_in_india"] = region
        if conflicts:
            note = "Conflicting value from another source: " + "; ".join(conflicts)
            if not existing["notes"] or note not in existing["notes"]:
                updates["notes"] = f"{existing['notes']} | {note}" if existing["notes"] else note
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE limited_editions SET {sets}, updated_at = ? WHERE id = ?", (*updates.values(), now, le_id))
        if cand.status:
            move_status(conn, le_id, cand.status, now, source_url=source_url, confidence=confidence)
    conn.execute(
        "INSERT OR IGNORE INTO limited_edition_sources (limited_edition_id, source_url, source_type, source_id, "
        "fetched_at, evidence_quote) VALUES (?, ?, ?, ?, ?, ?)",
        (le_id, source_url, source_type, source_id, now, cand.quote))
    return le_id, created
