from __future__ import annotations

import re
from pathlib import Path

import pytest

from database.repos.brands import sync_brands, sync_sources
from discovery.news import parse_feed, parse_titan_article, titan_article_links, looks_like_watch_release
from editions.extract import analyse, find_prices_inr, find_references, find_sale_date, find_sizes
from editions.pipeline import ItemText, record_item
from intel.config import load_sources

FIX = Path(__file__).resolve().parent / "fixtures"
CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")


def read(path):
    return (FIX / path).read_bytes()


@pytest.fixture
def conn(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    return db.conn


# --- rule unit tests: short synthetic strings, not stand-ins for source data -------------------

@pytest.mark.parametrize("text,size", [
    ("Limited to 1000 numbered watches", 1000),
    ("this variant is limited to 300 pieces", 300),
    ("a limited edition of 50 watches", 50),
    ("limited-edition of 1,500", 1500),
    ("a 250-piece limited edition", 250),
    ("Only 99 pieces will be made", 99),
    ("limited to four pieces", 4),
])
def test_edition_size_patterns(text, size):
    assert [f.value for f in find_sizes(text)] == [size]


@pytest.mark.parametrize("text", [
    "comes with a limited warranty", "limited time offer", "while stock is limited", "Limited period sale on all watches"])
def test_false_limited_phrases_are_not_limited_editions(text):
    assert analyse(text).is_limited is False


def test_prices_with_indian_grouping_and_no_stray_numbers():
    got = [p.value for p in find_prices_inr("Price: INR 26,00,000. Now ₹1,29,995 or Rs. 40,000/- but Rs 5 is ignored")]
    assert got == [2600000.0, 129995.0, 40000.0]


def test_sale_date_only_when_stated():
    assert find_sale_date("Available from 5 January 2027 online").value == "2027-01-05"
    assert find_sale_date("It will be available soon") is None
    assert find_sale_date("Pre-orders open on 31 Feb 2027") is None  # impossible date is dropped, not fixed


def test_references():
    assert find_references("the SRPL83K1 and GA-2100-1A1 models, 2026, 12345") == ["SRPL83K1", "GA-2100-1A1"]


# --- parsers against recorded real responses ---------------------------------------------------

def test_titan_listing_links_are_press_release_urls():
    links = titan_article_links(read("titan-news/www_titancompany_in_media_news.html").decode())
    assert links and all(l.startswith("https://www.titancompany.in/news/") for l in links)
    assert len(links) == len(set(links))


def test_titan_article_parse_has_no_invented_date():
    item = parse_titan_article(
        read("titan-news/www_titancompany_in_news_titan_launches_india_first_flying_tourbillon_timepiece.html").decode(),
        "https://www.titancompany.in/news/titan-launches-india-first-flying-tourbillon-timepiece")
    assert item.title == "Titan Launches India’s First Flying Tourbillon Watch"
    assert item.published_at is None and item.source_type == "official"
    assert "Limited to 1000 numbered watches" in item.text
    assert "Newspaper publication" not in item.text  # sidebar/nav is excluded
    assert "Read more" not in item.text              # teasers for other stories are cut


def test_watch_release_filter():
    assert looks_like_watch_release("Titan Launches Stellar 2.0", "/news/x")
    assert not looks_like_watch_release("Her imprint, her sparkle", "/news/her-imprint-her-sparkle")


@pytest.mark.parametrize("fixture,source", [
    ("ablogtowatch-rss/www_ablogtowatch_com_feed.xml", "ablogtowatch-rss"),
    ("fratello-rss/www_fratellowatches_com_feed.xml", "fratello-rss"),
    ("monochrome-rss/monochrome_watches_com_feed.xml", "monochrome-rss"),
    ("timeandtide-rss/timeandtidewatches_com_feed.xml", "timeandtide-rss"),  # starts with blank lines
])
def test_feeds_parse(fixture, source):
    items = parse_feed(read(fixture), source)
    assert len(items) >= 10
    assert all(i.url.startswith("https://") and i.title and i.source_type == "news" for i in items)
    assert all(i.published_at is None or i.published_at.endswith("+00:00") for i in items)


# --- pipeline on real Titan press releases -----------------------------------------------------

def titan_item(name, slug):
    return parse_titan_article(read(f"titan-news/www_titancompany_in_news_{name}.html").decode(),
                               f"https://www.titancompany.in/news/{slug}")


def rows(conn):
    return conn.execute("SELECT * FROM limited_editions ORDER BY id").fetchall()


def test_stellar_press_release_creates_confirmed_editions_with_stated_facts(conn):
    out = record_item(conn, CONFIG, titan_item(
        "titan_launches_stellar_20_cosmic_inspired_watch_collection", "titan-launches-stellar-20-cosmic-inspired-watch-collection"))
    assert out.created
    by_title = {r["title"]: (r["edition_size"], r["price_inr"]) for r in rows(conn)}
    assert by_title["Titan Astra Meteorite Automatic"] == (300, 129995.0)
    assert by_title["Titan Caelum Tiger Eye Automatic"] == (500, 64999.0)
    assert by_title["Titan Caelum Multifunction Automatic"] == (500, None)  # price is not in that sentence: unknown
    for r in rows(conn):
        assert r["confidence"] == "confirmed" and r["region_available_in_india"] == 1
        assert r["announce_date"] is None  # the page gives no date
    sources = conn.execute("SELECT * FROM limited_edition_sources").fetchall()
    assert all(s["source_url"].startswith("https://www.titancompany.in/") and s["evidence_quote"] for s in sources)
    # every stored quote really is in the page text
    page = titan_item("titan_launches_stellar_20_cosmic_inspired_watch_collection", "x").text
    for s in sources:
        assert re.sub(r"\s+", " ", s["evidence_quote"])[:60] in page


def test_reprocessing_same_item_creates_nothing_new(conn):
    item = titan_item("titan_launches_india_first_flying_tourbillon_timepiece", "titan-launches-india-first-flying-tourbillon-timepiece")
    first = record_item(conn, CONFIG, item)
    count = len(rows(conn))
    second = record_item(conn, CONFIG, item)
    assert first.created and not second.created and not second.merged and len(rows(conn)) == count
    sized = {r["edition_size"]: r for r in rows(conn) if r["edition_size"]}
    assert sorted(sized) == [900, 1000]
    # the page does not name these two models near their sizes, so we do not name them either
    assert all(r["model"] is None and "not named" in r["title"] for r in sized.values())
    unsized = [r for r in rows(conn) if r["edition_size"] is None]
    assert len(unsized) == 1 and "Tourbillon" in unsized[0]["title"] and "not stated" in unsized[0]["notes"]
    assert conn.execute("SELECT COUNT(*) FROM limited_edition_status_history").fetchone()[0] == count
    assert conn.execute("SELECT COUNT(*) FROM release_events").fetchone()[0] == count


def test_news_report_of_same_edition_merges_and_never_downgrades(conn):
    official = ItemText("titan-news", "official", "https://www.titancompany.in/news/a", "Titan Caelum limited edition",
                        "Titan Caelum Tiger Eye is limited to 500 pieces and priced at INR 64,999.", "Titan")
    news = ItemText("fratello-rss", "news", "https://example-news.test/titan-caelum", "Titan Caelum limited edition arrives in India",
                    "Titan Caelum Tiger Eye is limited to 500 pieces and costs Rs. 65,000 in India.")
    record_item(conn, CONFIG, news)  # reported first
    assert rows(conn)[0]["confidence"] == "reported"
    out = record_item(conn, CONFIG, official)
    assert out.merged and len(rows(conn)) == 1
    r = rows(conn)[0]
    assert r["confidence"] == "confirmed"          # upgraded by the official source
    assert r["price_inr"] == 65000.0                # a stated value is not overwritten by a later one
    assert conn.execute("SELECT COUNT(*) FROM limited_edition_sources").fetchone()[0] == 2
    record_item(conn, CONFIG, ItemText("fratello-rss", "news", "https://example-news.test/again", "Titan Caelum Tiger Eye",
                                       "Titan Caelum Tiger Eye is limited to 500 pieces, a rumour says.", "Titan"))
    assert rows(conn)[0]["confidence"] == "confirmed"


def test_different_edition_size_is_a_different_edition(conn):
    for url, size in (("https://x.test/1", 300), ("https://x.test/2", 500)):
        record_item(conn, CONFIG, ItemText("fratello-rss", "news", url, "Titan Caelum", f"Titan Caelum is limited to {size} pieces.", "Titan"))
    assert len(rows(conn)) == 2


def test_global_limited_edition_without_india_link_is_not_recorded(conn):
    out = record_item(conn, CONFIG, ItemText("fratello-rss", "news", "https://x.test/belza", "LA.B Belza Twin Limited Editions",
                                             "Limited to 300 pieces each, priced at 900 euros."))
    assert not out.created and not rows(conn)
    assert conn.execute("SELECT COUNT(*) FROM news_items").fetchone()[0] == 1  # still kept as a news item


def test_unknown_size_stays_null_with_a_note(conn):
    record_item(conn, CONFIG, ItemText("titan-news", "official", "https://www.titancompany.in/news/z", "Titan Edge Limited Edition",
                                       "The new limited edition watch is made in India.", "Titan"))
    r = rows(conn)[0]
    assert r["edition_size"] is None and r["price_inr"] is None and "not stated" in r["notes"]


def test_future_sale_date_makes_it_upcoming(conn):
    record_item(conn, CONFIG, ItemText("titan-news", "official", "https://www.titancompany.in/news/f", "Titan Raga Limited Edition",
                                       "Titan Raga is limited to 100 pieces. Available from 5 January 2099 at Titan stores.", "Titan"))
    r = rows(conn)[0]
    assert r["status"] == "upcoming" and r["sale_date"] == "2099-01-05" and r["sale_datetime_utc"] is None


# --- runner, with a fake client that serves the recorded responses ----------------------------

class FakeClient:
    """Serves recorded fixtures instead of the network."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, accept="*/*", etag=None, last_modified=None):
        from intel.http import FetchResult, PoliteFetchError
        self.calls.append((url, etag))
        if url not in self.routes:
            raise PoliteFetchError(f"no route {url}")
        body = self.routes[url]
        if isinstance(body, FetchResult):
            return body
        return FetchResult(url, 200, body, {"etag": '"v1"'})


def test_run_news_end_to_end_with_recorded_titan_pages_and_feeds(db):
    from intel.run import run_news

    t = "titan-news/www_titancompany_in_news_"
    routes = {
        "https://www.titancompany.in/media/news": read("titan-news/www_titancompany_in_media_news.html"),
        "https://www.ablogtowatch.com/feed/": read("ablogtowatch-rss/www_ablogtowatch_com_feed.xml"),
        "https://www.fratellowatches.com/feed/": read("fratello-rss/www_fratellowatches_com_feed.xml"),
        "https://monochrome-watches.com/feed/": read("monochrome-rss/monochrome_watches_com_feed.xml"),
        "https://timeandtidewatches.com/feed/": read("timeandtide-rss/timeandtidewatches_com_feed.xml"),
    }
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    client = FakeClient(routes)
    report = run_news(db, CONFIG, client, force=True)
    assert report["ablogtowatch-rss"].startswith("ok") and report["titan-news"].startswith("ok")
    assert db.conn.execute("SELECT COUNT(*) FROM news_items").fetchone()[0] >= 40
    # second run: not due, nothing polled again
    assert run_news(db, CONFIG, FakeClient({})) == {}


def test_failed_source_is_counted_and_does_not_stop_the_others(db):
    from intel.run import run_news

    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    report = run_news(db, CONFIG, FakeClient({"https://monochrome-watches.com/feed/": read("monochrome-rss/monochrome_watches_com_feed.xml")}), force=True)
    assert report["monochrome-rss"].startswith("ok") and report["fratello-rss"].startswith("FAILED (1 in a row)")
    run_news(db, CONFIG, FakeClient({}), force=True)
    assert db.conn.execute("SELECT consecutive_failures FROM sources WHERE id='fratello-rss'").fetchone()[0] == 2
