-- News items, release events, limited editions. Additive only.

CREATE TABLE IF NOT EXISTS news_items (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id            TEXT NOT NULL REFERENCES sources(id),
    url                  TEXT NOT NULL UNIQUE,
    title                TEXT NOT NULL,
    published_at         TEXT,                 -- NULL = the source gives no date
    excerpt              TEXT,
    brand_id             INTEGER REFERENCES brands(id),
    is_release_candidate INTEGER NOT NULL DEFAULT 0,
    fetched_at           TEXT NOT NULL,
    first_seen_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_news_published ON news_items (published_at);

CREATE TABLE IF NOT EXISTS limited_editions (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id                    INTEGER REFERENCES brands(id),
    product_id                  INTEGER REFERENCES products(id),
    title                       TEXT NOT NULL,
    model                       TEXT,
    reference                   TEXT,
    edition_size                INTEGER,
    price_inr                   REAL,
    currency                    TEXT NOT NULL DEFAULT 'INR',
    announce_date               TEXT,          -- date or timestamp the source gives; NULL = unknown
    sale_date                   TEXT,          -- YYYY-MM-DD (India) when only a date is stated
    sale_datetime_utc           TEXT,          -- only when a time is stated
    sale_channel                TEXT,
    region_available_in_india   INTEGER,       -- NULL = unknown
    status                      TEXT NOT NULL DEFAULT 'announced',
    confidence                  TEXT NOT NULL CHECK (confidence IN ('confirmed','reported','rumoured')),
    origin                      TEXT NOT NULL DEFAULT 'scraped',
    notes                       TEXT,
    created_at                  TEXT NOT NULL,
    updated_at                  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_le_brand ON limited_editions (brand_id);
CREATE INDEX IF NOT EXISTS idx_le_status ON limited_editions (status);
CREATE INDEX IF NOT EXISTS idx_le_sale ON limited_editions (sale_datetime_utc);

CREATE TABLE IF NOT EXISTS limited_edition_sources (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    limited_edition_id  INTEGER NOT NULL REFERENCES limited_editions(id) ON DELETE CASCADE,
    source_url          TEXT NOT NULL,
    source_type         TEXT NOT NULL,         -- official | retailer | news | community | curated
    source_id           TEXT,
    fetched_at          TEXT NOT NULL,
    evidence_quote      TEXT,
    UNIQUE (limited_edition_id, source_url)
);
CREATE INDEX IF NOT EXISTS idx_les_url ON limited_edition_sources (source_url);

CREATE TABLE IF NOT EXISTS limited_edition_status_history (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    limited_edition_id  INTEGER NOT NULL REFERENCES limited_editions(id) ON DELETE CASCADE,
    old_status          TEXT,
    new_status          TEXT NOT NULL,
    changed_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS release_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id     INTEGER REFERENCES brands(id),
    product_id   INTEGER REFERENCES products(id),
    type         TEXT NOT NULL CHECK (type IN
                 ('new_listing','announced','preorder_open','sale_start','restock','sold_out','price_change')),
    title        TEXT,
    occurred_at  TEXT,                         -- NULL = the source does not say when
    detected_at  TEXT NOT NULL,
    confidence   TEXT NOT NULL CHECK (confidence IN ('confirmed','reported','rumoured')),
    source_url   TEXT NOT NULL,
    dedupe_key   TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_release_events_detected ON release_events (detected_at);

CREATE TABLE IF NOT EXISTS alerts_sent (
    event_key   TEXT NOT NULL,
    alert_type  TEXT NOT NULL,
    channel     TEXT NOT NULL,
    recipient   TEXT NOT NULL DEFAULT '',
    sent_at     TEXT NOT NULL,
    PRIMARY KEY (event_key, alert_type, channel, recipient)
);
