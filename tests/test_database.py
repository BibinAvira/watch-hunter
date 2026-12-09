from __future__ import annotations

import main


def test_database_self_test():
    assert main.run_database_test()


def test_search_escapes_like_wildcards(db):
    db.add_product("HMT", "100% Steel", "https://hmtwatches.in/product-1-a")
    db.add_product("HMT", "Plain", "https://hmtwatches.in/product-2-b")
    assert [p.name for p in db.get_products(search="%")] == ["100% Steel"]
    assert db.count_products(search="_") == 0
