# Marla

**Karachi property, scored.**

Marla scores any Karachi neighbourhood out of 10 using live listings from
**three portals — Zameen.com, hamariweb and OLX Pakistan** — merged and
deduplicated. Enter an area and a
property type; get a score backed by real asking prices, **measured** rental
yields, and true market depth — with every number traceable to the data
behind it, and the per-source contribution shown on screen.

The name is the unit: a Marla is how property is measured, priced and
argued over in Pakistan.

```
┌─ DHA Phase 6 — House ───────────────────────────────────┐
│  Score            6.3/10  (Good, high confidence)       │
│  Median price     23 Crore PKR                          │
│  Per Marla        90 Lakh PKR                           │
│  Monthly rent     6.8 Lakh PKR                          │
│  Gross yield      3.61%                                 │
│  Listings         75 sampled of 565 on market           │
│                                                         │
│  Price Growth       5.0/10  (30%)  [not measured]       │
│  Rental Yield       5.2/10  (25%)                       │
│  Market Demand      9.2/10  (25%)                       │
│  Market Stability   5.9/10  (20%)                       │
└─────────────────────────────────────────────────────────┘
```

---

## Quick start

```bash
git clone <your-repo-url> && cd marla
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env        # works as-is; no credentials needed
python manage.py init       # applies schema, discovers 570+ Karachi areas
python app.py
```

Open **http://localhost:5000**.

There is nothing else to configure. With no `.env` values set, the app runs
on a local SQLite database and its own rule-based analysis. Supabase and the
AI layer are both optional upgrades.

To pre-warm a few areas so the demo is instant:

```bash
python manage.py seed-data --areas 6
```

---

## How the score works

Four weighted measures, each scored 0–10 before weighting:

| Measure | Weight | Source |
|---|---|---|
| **Price Growth** | 30% | Change in monthly average asking price, normalised to 3 years |
| **Rental Yield** | 25% | Gross annual yield from **actual rental listings** |
| **Market Demand** | 25% | Total listings in the market, as reported by the source site |
| **Market Stability** | 20% | Dispersion of asking prices + month-to-month volatility |

Anything that cannot be measured scores a neutral 5.0 and is **labelled as
unmeasured** rather than quietly guessed at. Thin samples are shrunk toward
neutral, so an area with three listings cannot present a confident 9.1.

Full write-up at `/about`.

### What it does not claim

- **Asking prices, not sale prices.** Pakistan has no public transaction
  register. Negotiated prices are typically lower.
- **Gross yields, not net.** No deduction for maintenance, vacancy, fees or tax.
- **Not investment advice.** A comparison tool, not a recommendation.

---

## Architecture

```
app.py                    Flask app factory, routes, rate limiting, CSP
config.py                 All environment config in one typed dataclass
manage.py                 Ops CLI (init, seed, refresh, analyse, health)

scraper/
  http.py                 Shared session: retries, backoff, polite throttle
  parsing.py              Price / area / date parsers  (pure, unit tested)
  locations.py            Self-healing Zameen location-ID catalogue
  sources/zameen.py       Bespoke parser: sale, rent, market totals
  sources/hamariweb.py    Bespoke parser: sale listings, area-filtered
  sources/generic.py      Config-driven portals read via AI extraction
  scraper.py              Multi-source orchestration, cross-source dedupe

processing/
  metrics.py              Robust statistics  (pure, unit tested)
  scoring.py              The four-factor score model  (pure, unit tested)
  narrative.py            Deterministic explanation bullets
  processing.py           Cache-first orchestration, background refresh

database/
  db.py                   Public data-access API
  backends/               Interchangeable SQLite / Supabase implementations
  schema_postgres.sql     Supabase schema (tables, indexes, RLS)
  schema_sqlite.sql       Local mirror, applied automatically

ai/                       Optional layer — every feature degrades to rules
  client.py               OpenRouter client: model fallback, circuit breaker, cache
  analysis.py             Analyst verdict from measured metrics
  nlq.py                  Natural-language query parsing
  enrich.py               Listing-title enrichment
  extract.py              Listing extraction from any HTML, verbatim-validated

templates/_logo.html      Inline SVG brand mark (theme-aware, no extra request)
static/js/charts.js       Dependency-free SVG charts (radar, bars, histogram, trend)
tests/                    190 tests, fully offline
```

### Design decisions

**Storage is pluggable.** `database/db.py` talks to a backend protocol, not to
Supabase. If Supabase credentials are missing *or the project is unreachable*,
the app logs it and falls back to SQLite rather than serving a broken page.
This project's original Supabase instance was deleted after a period of
inactivity, which took the whole site down — the fallback exists so that
cannot happen twice.

**Cache-first reads.** A search hits cached data and returns in milliseconds.
Data older than 24 hours triggers a background refresh; only an area that has
never been analysed blocks on a live scrape. One in-flight refresh per area,
so concurrent requests do not stampede the source site.

**AI is strictly additive.** Scores, charts and the full written analysis are
computed deterministically. The model interprets numbers the app already
measured and is instructed never to introduce its own. If it is rate-limited,
down, or not configured, the page renders completely without it.

**No heavyweight dependencies.** pandas and numpy were removed — roughly 250 MB
of wheels to compute a median and a standard deviation over a few hundred rows,
both of which the stdlib `statistics` module does. Plotly was replaced by
hand-built SVG that follows the CSS theme and loads no CDN.

---

## Configuration

Everything is optional; sensible defaults are in `.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `DB_BACKEND` | `auto` | `auto` \| `supabase` \| `sqlite` |
| `SUPABASE_URL` / `SUPABASE_KEY` | — | Enables the Supabase backend |
| `SQLITE_PATH` | `data/karachi.db` | Local database file |
| `FLASK_SECRET_KEY` | — | **Required** when `FLASK_DEBUG=False` |
| `FLASK_DEBUG` | `False` | Never enable in production |
| `FLASK_HOST` | `127.0.0.1` | Bind address |
| `PORT` | `5000` | Bind port |
| `CORS_ORIGINS` | *(empty)* | Comma-separated; empty disables CORS |
| `SCRAPE_DELAY` | `1.5` | Seconds between requests |
| `SCRAPE_MAX_PAGES` | `3` | Pages per source (25 listings/page) |
| `DATA_MAX_AGE_HOURS` | `24` | Age that triggers a background refresh |
| `OPENROUTER_API_KEY` | — | Enables the AI layer |
| `OPENROUTER_MODEL` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | Analyst / NL search |
| `OPENROUTER_FALLBACK_MODEL` | `nvidia/nemotron-3-ultra-550b-a55b:free` | Fallback analyst model |
| `OPENROUTER_EXTRACT_MODEL` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | Bulk listing extraction |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per IP, per endpoint |

### Using Supabase

1. Create a project at [supabase.com](https://supabase.com).
2. **SQL Editor → New Query** → paste `database/schema_postgres.sql` → **Run**.
   It is idempotent, so re-running is safe.
3. **Settings → API** → copy the Project URL and the `anon` public key into `.env`.
4. `python manage.py health` — should print `Backend active supabase`.

---

## CLI

```bash
python manage.py init                    # schema + area catalogue
python manage.py seed-areas --refresh    # re-discover Karachi locations
python manage.py seed-data --areas 8     # warm the cache for the demo
python manage.py analyse "Clifton" --type Flat --ai
python manage.py refresh "DHA Phase 6" --type House
python manage.py health
python manage.py migrate                 # copy local SQLite data into Supabase
python manage.py dedupe-areas --yes      # re-file data stored under old spellings
```

---

## API

All endpoints return JSON.

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/search` | POST | Full analysis for an area and type |
| `/api/analysis` | POST | AI analyst verdict (separate: ~20s on free models) |
| `/api/nl-search` | POST | Parse a natural-language query |
| `/api/compare` | POST | Compare 2–4 areas |
| `/api/rankings` | GET | Every analysed area, ranked |
| `/api/areas` | GET | All known Karachi areas |
| `/api/areas/search?q=` | GET | Autocomplete |
| `/api/refresh` | POST | Queue a background re-scrape |
| `/api/health` | GET | Storage and AI status |

```bash
curl -X POST http://localhost:5000/api/search \
  -H 'Content-Type: application/json' \
  -d '{"area": "DHA Phase 6", "property_type": "House"}'
```

```bash
curl -X POST http://localhost:5000/api/nl-search \
  -H 'Content-Type: application/json' \
  -d '{"query": "cheap flats in Clifton under 3 crore"}'
# -> {"understood": true, "area": "Clifton", "property_type": "Flat",
#     "parsed": {"max_price": 30000000, "parsed_by": "rules"}}
```

---

## Tests

```bash
pip install pytest
python -m pytest
# 190 passed
```

The suite is fully offline — no network, no Supabase, no OpenRouter quota.
Each test gets an isolated temporary SQLite database.

---

## Deployment

**Docker**

```bash
docker build -t marla .
docker run -p 8000:8000 --env-file .env marla
```

Runs as a non-root user with a `/api/health` healthcheck.

**Render** — `render.yaml` is a ready blueprint; set `SUPABASE_*` and
`OPENROUTER_API_KEY` as dashboard secrets.

**Anywhere else** — the `Procfile` works on Railway, Heroku and Fly:

```bash
gunicorn --workers 2 --threads 4 --timeout 120 --bind 0.0.0.0:$PORT "app:create_app()"
```

Threads matter: background refreshes run in-process. The rate limiter is
per-process, so behind multiple workers put a shared limiter or the
platform's own in front.

---

## Notes on scraping

Zameen renders search results server-side and annotates every field with an
`aria-label`, giving a stable, accessible-by-design extraction target. Requests
are throttled and retried with backoff. Location IDs are discovered from
Zameen's own index pages and cached to `data/zameen_locations.json`, so a
renamed or re-IDed area heals on the next refresh instead of silently
returning another area's listings.

### Sources

| Portal | State | How it is read |
|---|---|---|
| **Zameen.com** | Live | Bespoke parser — sale, rent, and true market totals |
| **hamariweb** | Live | Bespoke parser — sale listings, area-filtered |
| **OLX Pakistan** | Live (background) | AI extraction from the keyword feed, city- and category-gated |
| Graana | Down | HTTP 500 on every search page |
| ilaan.com | Unusable | Client-rendered; server returns no listings |
| Zarea / aarz.pk / lamudi.pk | Unusable | No working Karachi listing route |

Re-check any time — the disabled list is tested, not assumed:

```bash
python manage.py check-sources
```

An earlier version of this project *claimed* OLX and Graana as sources while
both silently returned zero listings. Naming what actually works, and showing
the state of the rest, is more useful than advertising three dead portals.

### Reading a portal with no parser

Hand-written selectors are the fragile part of any scraper: one redesign and
they fail silently. For a portal with no parser, `ai/extract.py` reduces the
page to visible text and has a model propose the rows. Adding a portal is then
one entry in `scraper/sources/generic.py`:

```python
"examplepk": {
    "label": "Example.pk",
    "sale": "https://example.pk/for-sale/karachi/{slug}",
    "enabled": True,
}
```

**The model is an untrusted proposer, never a source of facts.** Every price
and size it returns must appear *verbatim* in the page before it is accepted,
numbers are re-parsed by the same deterministic code that handles Zameen, and
anything outside the sanity bands is dropped. A price the model invents will
not be found in the page, so it cannot survive validation. Its only real job
is segmentation — deciding which numbers belong to the same listing.

OLX is the live example, and it shows why the gates matter: its feed mixes
categories (cars, phones, livestock) and cities — "DHA Phase 6" exists in both
Karachi and Lahore — so each row is filtered by stated city and re-classified
by property type before it counts. Extraction takes ~90s, so it runs only
during background refreshes and never on the request path.

Scraping is subject to each site's terms of service. This project is for
educational and portfolio use.

---

## Licence

MIT.
