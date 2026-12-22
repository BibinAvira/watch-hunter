-- Phase 2 foundation. Additive only: no Phase 1 table is altered.
-- Timestamps are ISO-8601 UTC text, like Phase 1.

CREATE TABLE IF NOT EXISTS brands (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- matches products.brand
    country     TEXT,
    is_indian   INTEGER,                              -- NULL = unknown
    website     TEXT,
    created_at  TEXT NOT NULL
);

-- Runtime state of each source. sources.json is the source of truth for the
-- configuration; this table only stores what changes between runs.
CREATE TABLE IF NOT EXISTS sources (
    id                    TEXT PRIMARY KEY,
    type                  TEXT NOT NULL,
    brand_id              INTEGER REFERENCES brands(id),
    url                   TEXT NOT NULL,
    enabled               INTEGER NOT NULL DEFAULT 1,
    last_polled_at        TEXT,
    last_success_at       TEXT,
    last_status           TEXT,
    last_error            TEXT,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    etag                  TEXT,
    last_modified         TEXT
);

-- What each source listed last time, to detect new handles / pages.
CREATE TABLE IF NOT EXISTS catalogue_snapshots (
    source_id       TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    handle_or_url   TEXT NOT NULL,
    first_seen_at   TEXT NOT NULL,
    last_seen_at    TEXT NOT NULL,
    raw_json        TEXT,
    PRIMARY KEY (source_id, handle_or_url)
);
CREATE INDEX IF NOT EXISTS idx_snapshots_first_seen ON catalogue_snapshots (source_id, first_seen_at);
