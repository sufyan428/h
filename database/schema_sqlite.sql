-- ============================================================
-- Marla — SQLite schema
-- ============================================================
-- Mirror of schema_postgres.sql for local development, tests and
-- offline demos. Applied automatically on first run.
-- ============================================================

CREATE TABLE IF NOT EXISTS areas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    area_name   TEXT NOT NULL,
    city        TEXT NOT NULL DEFAULT 'Karachi',
    district    TEXT,
    zameen_id   TEXT,
    is_popular  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (area_name, city)
);

CREATE INDEX IF NOT EXISTS idx_areas_name ON areas (area_name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS listings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    property_type TEXT NOT NULL CHECK (property_type IN ('House', 'Flat', 'Plot')),
    listing_kind  TEXT NOT NULL DEFAULT 'sale' CHECK (listing_kind IN ('sale', 'rent')),
    area          TEXT NOT NULL,
    sub_location  TEXT,
    size_marla    REAL,
    price         REAL NOT NULL CHECK (price > 0),
    bedrooms      INTEGER,
    bathrooms     INTEGER,
    title         TEXT,
    listing_date  TEXT,
    source        TEXT NOT NULL,
    source_url    TEXT UNIQUE,
    is_active     INTEGER NOT NULL DEFAULT 1,
    scraped_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_listings_lookup
    ON listings (area COLLATE NOCASE, property_type, listing_kind, is_active);

CREATE TABLE IF NOT EXISTS price_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    area           TEXT NOT NULL,
    property_type  TEXT NOT NULL,
    recorded_month TEXT NOT NULL,
    avg_price      REAL NOT NULL,
    median_price   REAL,
    listing_count  INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (area, property_type, recorded_month)
);

CREATE INDEX IF NOT EXISTS idx_price_history_lookup
    ON price_history (area COLLATE NOCASE, property_type, recorded_month);

CREATE TABLE IF NOT EXISTS investment_scores (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    area               TEXT NOT NULL,
    property_type      TEXT NOT NULL,
    investment_score   REAL NOT NULL,
    price_growth_score REAL,
    demand_score       REAL,
    stability_score    REAL,
    yield_score        REAL,
    avg_price          REAL,
    median_price       REAL,
    avg_rent_estimate  REAL,
    rent_is_observed   INTEGER NOT NULL DEFAULT 0,
    listing_count      INTEGER NOT NULL DEFAULT 0,
    market_total       INTEGER,
    price_growth_pct   REAL,
    score_explanation  TEXT,
    ai_analysis        TEXT,
    payload            TEXT,
    calculated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (area, property_type)
);

CREATE INDEX IF NOT EXISTS idx_scores_lookup
    ON investment_scores (area COLLATE NOCASE, property_type);
