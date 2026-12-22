from __future__ import annotations

import json
from pathlib import Path

import pytest

from intel.config import SourcesConfigError, load_sources

ROOT = Path(__file__).resolve().parent.parent


def write(tmp_path, data):
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(data))
    return p


def good_source(**over):
    base = {"id": "a-shop", "type": "shopify", "brand": "HMT", "url": "https://example.com",
            "poll_interval_minutes": 30, "enabled": True, "trust": "official", "verified_on": "2026-12-21"}
    return {**base, **over}


def cfg(*sources):
    return {"brands": [{"name": "HMT", "official_domains": ["hmtwatches.in"]}], "sources": list(sources)}


def test_repo_sources_json_is_valid_and_every_enabled_source_is_verified():
    config = load_sources(ROOT / "sources.json")
    assert config.enabled_sources()
    for source in config.enabled_sources():
        assert source.type == "manual" or source.verified_on is not None


def test_enabled_source_needs_verified_on(tmp_path):
    with pytest.raises(SourcesConfigError, match="verified_on"):
        load_sources(write(tmp_path, cfg(good_source(verified_on=None))))


def test_disabled_unverified_source_is_allowed(tmp_path):
    load_sources(write(tmp_path, cfg(good_source(verified_on=None, enabled=False))))


@pytest.mark.parametrize("change,match", [
    ({"url": "http://example.com"}, "https"),
    ({"brand": "Nope"}, "unknown brand"),
    ({"poll_interval_minutes": 1}, "poll_interval"),
    ({"type": "rss", "auto_watch": True}, "auto_watch"),
    ({"type": "ftp"}, "type"),
])
def test_invalid_sources_are_rejected(tmp_path, change, match):
    with pytest.raises(SourcesConfigError, match=match):
        load_sources(write(tmp_path, cfg(good_source(**change))))


def test_duplicate_ids_rejected(tmp_path):
    with pytest.raises(SourcesConfigError, match="Duplicate"):
        load_sources(write(tmp_path, cfg(good_source(), good_source())))


def test_missing_and_malformed_files(tmp_path):
    with pytest.raises(SourcesConfigError, match="not found"):
        load_sources(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    with pytest.raises(SourcesConfigError, match="not valid JSON"):
        load_sources(bad)


def test_is_official_url(tmp_path):
    c = load_sources(write(tmp_path, cfg(good_source())))
    assert c.is_official_url("HMT", "https://hmtwatches.in/product-1")
    assert c.is_official_url("hmt", "https://shop.hmtwatches.in/x")
    assert not c.is_official_url("HMT", "https://evilhmtwatches.in/x")
    assert not c.is_official_url("HMT", "https://reddit.com/r/watches")
    assert not c.is_official_url("Unknown", "https://hmtwatches.in/")
