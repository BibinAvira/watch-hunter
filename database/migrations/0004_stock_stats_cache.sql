-- Cached analytics. `marker` identifies the data a row was computed from, so a stale row is never served.
CREATE TABLE IF NOT EXISTS product_stock_stats (
    product_id   INTEGER PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,
    marker       TEXT NOT NULL,
    computed_at  TEXT NOT NULL,
    stats_json   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS brand_stock_stats (
    brand_id     INTEGER PRIMARY KEY REFERENCES brands(id) ON DELETE CASCADE,
    marker       TEXT NOT NULL,
    computed_at  TEXT NOT NULL,
    stats_json   TEXT NOT NULL
);

-- Derived in-stock windows (rebuilt by the analytics job; nothing else writes here).
CREATE TABLE IF NOT EXISTS stock_windows (
    product_id        INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    in_stock_from     TEXT NOT NULL,
    in_stock_until    TEXT,                 -- NULL = still in stock
    duration_seconds  INTEGER,              -- NULL while open
    start_censored    INTEGER NOT NULL,     -- 1 = already in stock when tracking began
    PRIMARY KEY (product_id, in_stock_from)
);
