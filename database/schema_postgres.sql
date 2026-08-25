-- ============================================================
-- Marla — Supabase / Postgres schema
-- ============================================================
-- Run this once in the Supabase SQL Editor (SQL Editor → New Query
-- → paste → Run). It is idempotent: safe to re-run.
--
-- Security model: this app only ever reads and writes public market
-- data through the anon key, so RLS is enabled with a read-only
-- policy for anon and writes are expected to use the service role
-- (or the seeding CLI). Never ship the service role key to a browser.
-- ============================================================

-- ------------------------------------------------------------
-- areas
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS areas (
    id          BIGSERIAL PRIMARY KEY,
    area_name   TEXT NOT NULL,
    city        TEXT NOT NULL DEFAULT 'Karachi',
    district    TEXT,
    zameen_id   TEXT,
    is_popular  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT areas_name_city_unique UNIQUE (area_name, city)
);

CREATE INDEX IF NOT EXISTS idx_areas_name ON areas (LOWER(area_name));
CREATE INDEX IF NOT EXISTS idx_areas_popular ON areas (is_popular DESC, area_name);

-- ------------------------------------------------------------
-- listings
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS listings (
    id            BIGSERIAL PRIMARY KEY,
    property_type TEXT NOT NULL CHECK (property_type IN ('House', 'Flat', 'Plot')),
    listing_kind  TEXT NOT NULL DEFAULT 'sale' CHECK (listing_kind IN ('sale', 'rent')),
    area          TEXT NOT NULL,
    sub_location  TEXT,
    size_marla    NUMERIC(10, 2),
    price         NUMERIC(16, 2) NOT NULL CHECK (price > 0),
    bedrooms      INTEGER,
    bathrooms     INTEGER,
    title         TEXT,
    listing_date  DATE,
    source        TEXT NOT NULL,
    source_url    TEXT,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    scraped_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT listings_source_url_unique UNIQUE (source_url)
);

CREATE INDEX IF NOT EXISTS idx_listings_lookup
    ON listings (LOWER(area), property_type, listing_kind, is_active);
CREATE INDEX IF NOT EXISTS idx_listings_scraped_at ON listings (scraped_at DESC);

-- ------------------------------------------------------------
-- price_history — monthly snapshots powering the growth score
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_history (
    id             BIGSERIAL PRIMARY KEY,
    area           TEXT NOT NULL,
    property_type  TEXT NOT NULL,
    recorded_month DATE NOT NULL,
    avg_price      NUMERIC(16, 2) NOT NULL,
    median_price   NUMERIC(16, 2),
    listing_count  INTEGER NOT NULL DEFAULT 0,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT price_history_unique UNIQUE (area, property_type, recorded_month)
);

CREATE INDEX IF NOT EXISTS idx_price_history_lookup
    ON price_history (LOWER(area), property_type, recorded_month);

-- ------------------------------------------------------------
-- investment_scores — computed score cache
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS investment_scores (
    id                 BIGSERIAL PRIMARY KEY,
    area               TEXT NOT NULL,
    property_type      TEXT NOT NULL,
    investment_score   NUMERIC(4, 2) NOT NULL,
    price_growth_score NUMERIC(4, 2),
    demand_score       NUMERIC(4, 2),
    stability_score    NUMERIC(4, 2),
    yield_score        NUMERIC(4, 2),
    avg_price          NUMERIC(16, 2),
    median_price       NUMERIC(16, 2),
    avg_rent_estimate  NUMERIC(16, 2),
    rent_is_observed   BOOLEAN NOT NULL DEFAULT FALSE,
    listing_count      INTEGER NOT NULL DEFAULT 0,
    market_total       INTEGER,
    price_growth_pct   NUMERIC(8, 2),
    score_explanation  TEXT,
    ai_analysis        TEXT,
    payload            JSONB,
    calculated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT investment_scores_unique UNIQUE (area, property_type)
);

CREATE INDEX IF NOT EXISTS idx_scores_lookup
    ON investment_scores (LOWER(area), property_type);

-- ------------------------------------------------------------
-- Row Level Security
-- ------------------------------------------------------------
ALTER TABLE areas             ENABLE ROW LEVEL SECURITY;
ALTER TABLE listings          ENABLE ROW LEVEL SECURITY;
ALTER TABLE price_history     ENABLE ROW LEVEL SECURITY;
ALTER TABLE investment_scores ENABLE ROW LEVEL SECURITY;

-- Public read access (this is public market data).
DROP POLICY IF EXISTS "public read areas" ON areas;
CREATE POLICY "public read areas" ON areas FOR SELECT USING (true);

DROP POLICY IF EXISTS "public read listings" ON listings;
CREATE POLICY "public read listings" ON listings FOR SELECT USING (true);

DROP POLICY IF EXISTS "public read price_history" ON price_history;
CREATE POLICY "public read price_history" ON price_history FOR SELECT USING (true);

DROP POLICY IF EXISTS "public read investment_scores" ON investment_scores;
CREATE POLICY "public read investment_scores" ON investment_scores FOR SELECT USING (true);

-- The app writes scraped market data with the anon key. If you would
-- rather lock writes down to the service role only, drop the four
-- policies below and set SUPABASE_KEY to a service role key on the
-- server (never in a browser).
DROP POLICY IF EXISTS "anon write areas" ON areas;
CREATE POLICY "anon write areas" ON areas FOR ALL USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "anon write listings" ON listings;
CREATE POLICY "anon write listings" ON listings FOR ALL USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "anon write price_history" ON price_history;
CREATE POLICY "anon write price_history" ON price_history FOR ALL USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "anon write investment_scores" ON investment_scores;
CREATE POLICY "anon write investment_scores" ON investment_scores FOR ALL USING (true) WITH CHECK (true);
