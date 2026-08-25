-- ============================================================
-- Marla — restrict writes to the service role
-- ============================================================
-- OPTIONAL hardening. Run this in the Supabase SQL Editor when you
-- want the public anon key to be read-only.
--
-- WHY
--   The default schema lets the anon key write, so the scraper can
--   store listings with a single key. That is fine for a private demo,
--   but the anon key is designed to be publicly visible, and with write
--   access anyone holding it can insert junk or DELETE your data.
--
-- AFTER RUNNING THIS you MUST give the server a service-role key,
-- otherwise scraping will fail with a permissions error:
--
--   1. Supabase Dashboard -> Settings -> API -> "service_role" key
--   2. Put it in .env as:      SUPABASE_SERVICE_KEY=eyJ...
--   3. Keep SUPABASE_KEY (anon) as it is
--   4. Restart the app and run: python manage.py health
--
-- The service-role key bypasses RLS entirely. It must ONLY ever live in
-- server environment variables — never in a browser, never in git.
--
-- To undo, re-run database/schema_postgres.sql.
-- ============================================================

-- Drop the permissive anon write policies.
DROP POLICY IF EXISTS "anon write areas"             ON areas;
DROP POLICY IF EXISTS "anon write listings"          ON listings;
DROP POLICY IF EXISTS "anon write price_history"     ON price_history;
DROP POLICY IF EXISTS "anon write investment_scores" ON investment_scores;

-- Public read stays: this is public market data and the site needs it.
DROP POLICY IF EXISTS "public read areas" ON areas;
CREATE POLICY "public read areas" ON areas FOR SELECT USING (true);

DROP POLICY IF EXISTS "public read listings" ON listings;
CREATE POLICY "public read listings" ON listings FOR SELECT USING (true);

DROP POLICY IF EXISTS "public read price_history" ON price_history;
CREATE POLICY "public read price_history" ON price_history FOR SELECT USING (true);

DROP POLICY IF EXISTS "public read investment_scores" ON investment_scores;
CREATE POLICY "public read investment_scores" ON investment_scores FOR SELECT USING (true);

-- With no write policy for anon, RLS denies every anon write by default.
-- The service role bypasses RLS, so the scraper keeps working.
