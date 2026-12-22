"""Rule tests for tools.add_url. Page text here is SYNTHETIC and only exercises the rules."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from database.repos.brands import sync_brands, sync_sources
from editions.curated import import_curated_file
from intel.config import load_sources
from tools import add_url as au

CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")
URL = "https://www.casio.com/in/watches/gshock/synthetic-page"
TEXT = "Synthetic Test Edition. Limited to 1,500 pieces worldwide. Priced at Rs. 12,995. Reference XX-1000-1A."


def build(**kw):
    args = dict(url=URL, brand="Casio", title="Synthetic Test Edition", text=TEXT, config=CONFIG)
    return au.build_entry(**(args | kw))


def test_values_come_only_from_the_text_and_quote_is_exact():
    entry, notes = build()
    assert (entry.edition_size, entry.price_inr, entry.reference) == (1500, 12995.0, "XX-1000-1A")
    assert entry.confidence == "reported" and entry.sale_date is None
    assert entry.evidence_quote and entry.evidence_quote in TEXT


def test_ambiguous_values_are_left_unknown_with_a_note():
    entry, notes = build(text=TEXT + " Also Rs. 15,995 for the metal version.")
    assert entry.price_inr is None and any("price" in n for n in notes)
    entry, _ = build(text=TEXT + " Also Rs. 15,995 for the metal version.", price=12995)
    assert entry.price_inr == 12995


def test_confirmed_only_on_official_domain():
    entry, notes = build(confidence="confirmed", url="https://example-retailer.test/x")
    assert entry.confidence == "reported" and any("lowered" in n for n in notes)
    entry, _ = build(confidence="confirmed", url="https://www.casio.com/in/x")
    assert entry.confidence == "confirmed"


def test_unknown_brand_and_non_https_and_non_limited_text():
    with pytest.raises(au.AddUrlError, match="Unknown brand"):
        build(brand="Nonexistent")
    with pytest.raises(au.AddUrlError):
        build(url="http://www.casio.com/x")
    _, notes = build(text="A regular watch with a steel case.")
    assert any("does not say" in n for n in notes)


def test_no_text_stores_nothing_invented():
    entry, notes = build(text="")
    assert entry.edition_size is None and entry.price_inr is None and entry.evidence_quote is None and notes


def test_save_appends_once_and_importer_accepts_it(tmp_path, db):
    path = tmp_path / "curated.json"
    path.write_text(json.dumps({"_help": "keep me", "entries": []}))
    entry, _ = build()
    assert au.save_entry(entry, path) is True
    assert au.save_entry(entry, path) is False
    data = json.loads(path.read_text())
    assert data["_help"] == "keep me" and len(data["entries"]) == 1
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    assert import_curated_file(db.conn, CONFIG, path) == {"created": 1, "merged": 0}
    row = db.conn.execute("SELECT edition_size, confidence, origin FROM limited_editions").fetchone()
    assert tuple(row) == (1500, "reported", "curated")


def test_cli_preview_does_not_write_and_save_does(tmp_path, capsys):
    path, page = tmp_path / "c.json", tmp_path / "page.txt"
    page.write_text(TEXT)
    base = ["--url", URL, "--brand", "Casio", "--title", "Synthetic Test Edition", "--text-file", str(page), "--curated-file", str(path)]
    assert au.main(base) == 0 and not path.exists()
    assert "Preview only" in capsys.readouterr().out
    path.write_text('{"entries": []}')
    assert au.main(base + ["--save"]) == 0 and len(json.loads(path.read_text())["entries"]) == 1
    assert au.main(["--url", URL, "--brand", "Nope", "--title", "abc", "--text-file", str(page)]) == 1


def test_community_post_is_always_rumoured_and_typed_community(tmp_path, db):
    entry, notes = build(url="https://forum.example.test/thread/1", source_type="community", confidence="confirmed")
    assert entry.confidence == "rumoured" and entry.source_type == "community" and any("rumour" in n for n in notes)
    path = tmp_path / "c.json"
    path.write_text('{"entries": []}')
    au.save_entry(entry, path)
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    import_curated_file(db.conn, CONFIG, path)
    assert db.conn.execute("SELECT confidence FROM limited_editions").fetchone()[0] == "rumoured"
    assert db.conn.execute("SELECT source_type FROM limited_edition_sources").fetchone()[0] == "community"


def test_importer_forces_rumoured_for_community_entries(db):
    from editions.curated import CuratedEntry, import_entry
    sync_brands(db.conn, CONFIG)
    e = CuratedEntry(brand="Casio", title="Synthetic community entry", source_url="https://www.casio.com/in/x",
                     source_type="community", confidence="confirmed")
    _, _, used = import_entry(db.conn, CONFIG, e)
    assert used == "rumoured"
