"""RSS/Atom watch-news feeds and Titan's press-release pages -> ItemText for the limited-edition pipeline."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from time import struct_time
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup

from editions.pipeline import ItemText
from intel.timeutil import to_utc_text


def _plain(markup: str) -> str:
    text = BeautifulSoup(markup or "", "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _published(entry) -> str | None:
    parsed: struct_time | None = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return to_utc_text(datetime(*parsed[:6], tzinfo=UTC))  # feedparser normalises to UTC


def parse_feed(raw: bytes | str, source_id: str, brand: str | None = None) -> list[ItemText]:
    """Entries of an RSS/Atom document. Tolerates junk before the XML declaration (Time+Tide sends blank lines)."""
    data = raw.lstrip() if isinstance(raw, (bytes, str)) else raw
    feed = feedparser.parse(data)
    items = []
    for entry in feed.entries:
        url, title = entry.get("link"), _plain(entry.get("title", ""))
        if not url or not title:
            continue
        body = " ".join(c.get("value", "") for c in entry.get("content", [])) or entry.get("summary", "")
        items.append(ItemText(
            source_id=source_id, source_type="news", url=url, title=title,
            text=_plain(body), brand_hint=brand, published_at=_published(entry)))
    return items


# ----------------------------------------------------------------- Titan press releases

def titan_article_links(listing_html: str, base: str = "https://www.titancompany.in/") -> list[str]:
    """Press-release URLs (/news/<slug>) on https://www.titancompany.in/media/news, in page order."""
    soup = BeautifulSoup(listing_html, "html.parser")
    seen: list[str] = []
    for a in soup.find_all("a", href=True):
        m = re.match(r"^(?:https://www\.titancompany\.in)?/(?:index\.php/)?news/([A-Za-z0-9%_.\-']+)/?$", a["href"])
        if m:
            url = urljoin(base, f"/news/{m.group(1)}")
            if url not in seen:
                seen.append(url)
    return seen


def parse_titan_article(page_html: str, url: str, source_id: str = "titan-news") -> ItemText | None:
    """Title and body of one press release. The page shows no publication date, so published_at stays None."""
    soup = BeautifulSoup(page_html, "html.parser")
    article = soup.find("article")
    if article is None or soup.title is None or not soup.title.string:
        return None
    for tag in article(["script", "style", "noscript"]):
        tag.decompose()
    title = re.sub(r"\s*\|\s*Titan Company\s*$", "", soup.title.string).strip()
    text = re.sub(r"\s+", " ", article.get_text(" ")).strip()
    # The article ends with teasers for other stories ("... Read more >"). Cut them, back to the last full sentence.
    teaser = text.find("Read more >")
    if teaser != -1:
        text = text[:teaser]
        text = text[: text.rfind(". ") + 1] if ". " in text else text
    return ItemText(source_id=source_id, source_type="official", url=url, title=title,
                    text=text, brand_hint="Titan", published_at=None)


WATCH_WORDS = re.compile(r"watch|timepiece|tourbillon|stellar|raga|edge|nebula|karigari|horolog", re.I)


def looks_like_watch_release(title: str, url: str) -> bool:
    """Titan's press page also lists jewellery, eyecare and saris; keep watch-related ones only."""
    return bool(WATCH_WORDS.search(title + " " + url))
