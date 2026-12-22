"""Add a limited edition from a page you read yourself (for sites that block automated access).

    python -m tools.add_url --url https://www.casio.com/in/... --brand Casio --title "<name as the page shows it>" \\
        --text-file page.txt            # or pipe the copied page text on stdin
    ... add --save to append the entry to curated_releases.json

How it works:
* This tool NEVER fetches the URL. You open the page in your own browser, select and copy the relevant text, and paste it
  into a file or stdin. Nothing is bypassed.
* Edition size, INR price, reference and sale date are read from that text by the same rules as the news pipeline. A value is
  used only when the text states exactly one candidate; if the text gives several (two prices, two sizes) it is left unknown
  and listed, and you pick with --size / --price / --reference / --sale-date.
* The evidence quote is an exact phrase from your text, or absent. Nothing is estimated.
* Without --save you only get a preview. With --save the entry is validated and appended to curated_releases.json; commit and
  push that file and the scheduled job imports it and sends the usual Telegram alert.
* --community: for a Reddit/forum thread you read yourself. Stored as source type `community` and always `rumoured`.
* confidence: default `reported`. `confirmed` is kept only on the brand's own domain (the importer lowers it otherwise, and so
  does this tool, so the preview shows the real value).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pydantic import ValidationError

from editions.curated import DEFAULT_CURATED_PATH, CuratedEntry, CuratedError, load_curated_file
from editions.extract import analyse, find_references, find_sale_date
from intel.config import load_sources


class AddUrlError(Exception):
    pass


def _one(found: list, label: str, notes: list[str]):
    """The single candidate, or None (with a note) when there are none or several."""
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        notes.append(f"{label}: the text gives several ({', '.join(str(f.value) for f in found)}); left unknown, choose with the flag")
    return None


def build_entry(*, url: str, brand: str, title: str, text: str, confidence: str = "reported", config=None,
                size: int | None = None, price: float | None = None, reference: str | None = None,
                sale_date: str | None = None, channel: str | None = None, notes: str | None = None,
                source_type: str = "curated") -> tuple[CuratedEntry, list[str]]:
    config = config or load_sources()
    brand_cfg = config.brand(brand)
    if brand_cfg is None:
        raise AddUrlError(f"Unknown brand {brand!r}: add it to sources.json first")
    text = re.sub(r"\s+", " ", text or "").strip()
    messages: list[str] = []
    if not text and None in (size, price):
        messages.append("no page text given: only the values you pass as flags are stored")
    signals = analyse(text) if text else None
    if signals is not None and not signals.is_limited:
        messages.append("the text does not say 'limited edition' or give a piece count; check you copied the right part")

    if size is None and signals:
        f = _one(signals.sizes, "edition size", messages)
        size = f.value if f else None
    if price is None and signals:
        f = _one(signals.prices_inr, "price", messages)
        price = f.value if f else None
    if reference is None and text:
        refs = find_references(text)
        if len(refs) == 1:
            reference = refs[0]
        elif refs:
            messages.append(f"reference: the text has several codes ({', '.join(refs)}); left unknown, choose with --reference")
    if sale_date is None and text:
        hit = find_sale_date(text)
        sale_date = hit.value if hit else None

    quote = None
    if signals:
        for cand in [f.quote for f in signals.sizes if f.value == size] + signals.quotes:
            if cand and cand in text:          # must be an exact phrase of the pasted text
                quote = cand[:500]
                break

    if source_type == "community" and confidence != "rumoured":
        messages.append(f"confidence set to 'rumoured': community talk is never more than a rumour (you passed '{confidence}')")
        confidence = "rumoured"
    if confidence == "confirmed" and not config.is_official_url(brand_cfg.name, url):
        messages.append(f"confidence lowered from 'confirmed' to 'reported': {url} is not an official {brand_cfg.name} domain")
        confidence = "reported"
    try:
        entry = CuratedEntry(brand=brand_cfg.name, title=title, reference=reference, edition_size=size, price_inr=price,
                             sale_date=sale_date, sale_channel=channel, source_url=url, confidence=confidence,
                             evidence_quote=quote, notes=notes, source_type=source_type)
    except ValidationError as exc:
        raise AddUrlError(str(exc)) from exc
    return entry, messages


def save_entry(entry: CuratedEntry, path: Path = DEFAULT_CURATED_PATH) -> bool:
    """Append to curated_releases.json (keeping its other content). False if the same source_url + title is already there."""
    existing = load_curated_file(path)          # validates what is already in the file
    if any(e.source_url == entry.source_url and e.title.lower() == entry.title.lower() for e in existing):
        return False
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"entries": []}
    data.setdefault("entries", []).append(entry.model_dump(mode="json", exclude_none=True))
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def render(entry: CuratedEntry) -> str:
    rows = [("brand", entry.brand), ("title", entry.title), ("reference", entry.reference), ("edition size", entry.edition_size),
            ("price (INR)", entry.price_inr), ("sale date (IST)", entry.sale_date), ("channel", entry.sale_channel),
            ("confidence", entry.confidence), ("source type", entry.source_type), ("source", entry.source_url), ("evidence", entry.evidence_quote)]
    return "\n".join(f"  {k:<16}{'unknown' if v is None else v}" for k, v in rows)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", required=True, help="the page you read (https)")
    p.add_argument("--brand", required=True)
    p.add_argument("--title", required=True, help="the watch's name exactly as the page shows it")
    p.add_argument("--text-file", help="file with the text you copied from the page (default: read stdin if piped)")
    p.add_argument("--confidence", choices=["confirmed", "reported", "rumoured"], help="default: reported (rumoured with --community)")
    p.add_argument("--size", type=int)
    p.add_argument("--price", type=float)
    p.add_argument("--reference")
    p.add_argument("--sale-date", help="YYYY-MM-DD, India date")
    p.add_argument("--channel", choices=["brand_site", "boutique", "retailer", "raffle", "pre_order", "other"])
    p.add_argument("--notes")
    p.add_argument("--community", action="store_true",
                   help="the source is a forum / Reddit thread you read: stored as source type 'community', confidence 'rumoured'")
    p.add_argument("--save", action="store_true", help="append to curated_releases.json (default: preview only)")
    p.add_argument("--curated-file", default=str(DEFAULT_CURATED_PATH))
    args = p.parse_args(argv)
    text = Path(args.text_file).read_text(encoding="utf-8") if args.text_file else ("" if sys.stdin.isatty() else sys.stdin.read())
    try:
        entry, messages = build_entry(url=args.url, brand=args.brand, title=args.title, text=text,
                                      confidence=args.confidence or ("rumoured" if args.community else "reported"),
                                      size=args.size, price=args.price, reference=args.reference, sale_date=args.sale_date,
                                      channel=args.channel, notes=args.notes,
                                      source_type="community" if args.community else "curated")
        print(render(entry))
        for m in messages:
            print(f"  note: {m}")
        if not args.save:
            print("\nPreview only. Add --save to write it to curated_releases.json.")
            return 0
        saved = save_entry(entry, Path(args.curated_file))
    except (AddUrlError, CuratedError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print("\nSaved. Commit and push curated_releases.json." if saved else "\nAlready in the file; nothing changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
