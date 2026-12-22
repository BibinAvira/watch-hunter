from __future__ import annotations

from datetime import UTC, datetime

import pytest

from intel.timeutil import format_ist, parse_utc, to_ist, to_utc_text


def test_store_utc_show_ist():
    dt = parse_utc("2026-12-12T13:00:00Z")
    assert to_utc_text(dt) == "2026-12-12T13:00:00+00:00"
    assert to_ist(dt).isoformat() == "2026-12-12T18:30:00+05:30"
    assert format_ist(dt) == "Sat 12 Dec 2026, 6:30 PM IST"


def test_offsets_are_normalised_to_utc():
    assert to_utc_text(parse_utc("2026-12-06T23:33:54+05:30")) == "2026-12-06T18:03:54+00:00"


def test_unknown_and_naive_values():
    assert format_ist(None) == "unknown"
    with pytest.raises(ValueError):
        to_utc_text(datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        parse_utc("2026-01-01T00:00:00")


def test_midnight_and_noon_use_12_hour_clock():
    assert format_ist(datetime(2026, 12, 11, 18, 30, tzinfo=UTC)) == "Sat 12 Dec 2026, 12:00 AM IST"
    assert format_ist(datetime(2026, 12, 12, 6, 30, tzinfo=UTC)) == "Sat 12 Dec 2026, 12:00 PM IST"
