"""
processing.py - Market analysis orchestration
============================================================
Ties storage, scraping and scoring together into the single
result object the API returns.

Read path (cache-first):
  1. Fresh cached score?          -> return it immediately
  2. Listings in the DB?          -> score them, queue a background
                                     refresh if the data is stale
  3. Nothing stored at all?       -> scrape synchronously once, then score

This keeps the common case fast (a search is a few DB reads) while
still self-healing when data goes stale, and it never leaves the
user staring at a spinner because a portal is slow.
============================================================
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import date

from config import settings
from database import db
from processing import metrics, scoring
from processing.narrative import build_explanation

logger = logging.getLogger(__name__)

VALID_TYPES = ("House", "Flat", "Plot")

# Areas currently being refreshed, so concurrent requests for the
# same area queue exactly one background scrape.
_refreshing: set[tuple[str, str]] = set()
_refresh_lock = threading.Lock()


# ============================================================
# PUBLIC API
# ============================================================

def canonical_area(area: str) -> str:
    """
    Maps a user-typed area onto the catalogue's canonical spelling.

    Returns the input unchanged when nothing matches, so an unknown area
    still flows through to the normal not-found handling.
    """
    if not area:
        return area
    try:
        from scraper.locations import resolve

        match = resolve(area)
    except Exception as exc:  # noqa: BLE001 - never block a search on this
        logger.debug("canonical_area failed for %r: %s", area, exc)
        return area
    return match[1] if match else area

def analyse(area: str, property_type: str, force_refresh: bool = False) -> dict:
    """
    Produces the full analysis payload for one area + property type.

    Returns a dict with `has_data` False when no listings could be
    obtained, rather than raising or inventing numbers.
    """
    area = (area or "").strip()
    if property_type not in VALID_TYPES:
        raise ValueError(f"property_type must be one of {VALID_TYPES}")

    # Normalise onto the catalogue's spelling before anything touches storage.
    # Without this, "clifton block 4", "Clifton Block 4" and "CLIFTON BLOCK 4"
    # each become their own area row with their own listings and cache entry,
    # fragmenting the data for what is one market.
    area = canonical_area(area)

    if force_refresh:
        db.invalidate_score_cache(area, property_type)
    else:
        cached = db.get_cached_score(area, property_type)
        if cached and cached.get("payload"):
            payload = cached["payload"]
            if isinstance(payload, dict):
                payload["from_cache"] = True
                payload["cache_age_hours"] = cached.get("_cache_age_hours", 0)
                return payload

    listings = db.query_listings(area, property_type, "sale")
    rent_listings = db.query_listings(area, property_type, "rent")
    age_hours = db.data_age_hours(area, property_type)

    scrape_status: dict[str, str] = {}
    market_total: int | None = None

    needs_sync_scrape = not listings and settings.scrape_on_miss
    if force_refresh:
        needs_sync_scrape = True

    if needs_sync_scrape:
        logger.info("No stored listings for %s/%s: scraping now", area, property_type)
        scraped = _scrape_and_store(area, property_type)
        scrape_status = scraped["sources"]
        market_total = scraped["market_total"]
        listings = db.query_listings(area, property_type, "sale")
        rent_listings = db.query_listings(area, property_type, "rent")
        # If the storage backend is read-only (e.g. locked-down anon key on
        # serverless), score the freshly scraped rows directly in memory so
        # the user still gets a full live report instead of an empty state.
        if not listings and scraped.get("listings"):
            listings = list(scraped["listings"])
        if not rent_listings and scraped.get("rent_listings"):
            rent_listings = list(scraped["rent_listings"])
    elif age_hours is not None and age_hours > settings.data_max_age_hours:
        logger.info("Data for %s/%s is %.1fh old — refreshing in background", area, property_type, age_hours)
        queue_refresh(area, property_type)

    # Market size is only observable during a scrape. When this request was
    # served from stored listings, carry forward the last figure we recorded
    # rather than letting the demand score fall back to our own sample size.
    if market_total is None:
        market_total = db.last_known_market_total(area, property_type)

    if not listings:
        return {
            "found": True,
            "has_data": False,
            "area": area,
            "property_type": property_type,
            "sources": scrape_status,
            "message": (
                f"No live {property_type.lower()} listings are available for {area} right now. "
                "Zameen may have no current listings for this combination."
            ),
            "suggestions": [
                "Try a different property type (House / Flat / Plot)",
                "Try a nearby or larger area",
            ],
        }

    result = _score(area, property_type, listings, rent_listings, market_total)
    result["sources"] = scrape_status or {"zameen": "cached"}
    result["data_age_hours"] = round(age_hours, 1) if age_hours is not None else 0.0

    _persist(area, property_type, result)
    return result


def queue_refresh(area: str, property_type: str) -> bool:
    """
    Schedules a background scrape. Returns False if one is already
    running for this area + type.
    """
    key = (area.lower(), property_type)
    with _refresh_lock:
        if key in _refreshing:
            return False
        _refreshing.add(key)

    def worker() -> None:
        try:
            scraped = _scrape_and_store(area, property_type, background=True)

            # Recompute and persist here, carrying the freshly observed
            # market total with it. Simply deleting the cached row would
            # throw that number away — it is only observable during a
            # scrape — and the next request would fall back to counting
            # our own sample, quietly lowering the demand score.
            _recompute_and_store(area, property_type, scraped.get("market_total"))
            logger.info("Background refresh complete: %s/%s", area, property_type)
        except Exception as exc:  # noqa: BLE001 - background thread must not die loudly
            logger.exception("Background refresh failed for %s/%s: %s", area, property_type, exc)
        finally:
            with _refresh_lock:
                _refreshing.discard(key)

    threading.Thread(target=worker, name=f"refresh-{area}", daemon=True).start()
    return True


def refresh_in_progress(area: str, property_type: str) -> bool:
    with _refresh_lock:
        return (area.lower(), property_type) in _refreshing


# ============================================================
# INTERNALS
# ============================================================

def _can_write_db() -> bool:
    """True when the active backend accepts writes (avoids wasted RLS failures)."""
    if settings.resolved_backend == "supabase" and os.getenv("VERCEL"):
        return bool(settings.supabase_service_key)
    return True


def _scrape_and_store(area: str, property_type: str, background: bool = False) -> dict:
    """
    Scrapes one market and writes both sale and rent listings.

    background=True additionally runs the slow AI-extracted portals,
    which take minutes and so must never run inside a request.
    """
    from scraper.scraper import scrape_market

    scraped = scrape_market(area, property_type, background=background)

    all_rows = list(scraped["listings"]) + list(scraped["rent_listings"])
    if all_rows and _can_write_db():
        db.insert_listings(all_rows)
        # Retire listings that no longer appear on the portal.
        db.deactivate_stale_listings(area, property_type, older_than_hours=72)

    return scraped


def source_breakdown(listings: list[dict], rent_listings: list[dict]) -> list[dict]:
    """
    How many listings each feed actually contributed.

    Surfaced in the UI so the data provenance is verifiable rather than
    a marketing claim. Sale and rental listings are counted separately
    because they are genuinely distinct feeds — the rental feed is what
    makes yield measurable instead of assumed.
    """
    feeds: dict[str, dict] = {}

    def _tally(rows: list[dict], kind: str) -> None:
        for row in rows or []:
            name = row.get("source") or "unknown"
            entry = feeds.setdefault(name, {"source": name, "sale": 0, "rent": 0})
            entry[kind] += 1

    _tally(listings, "sale")
    _tally(rent_listings, "rent")

    for entry in feeds.values():
        entry["total"] = entry["sale"] + entry["rent"]

    return sorted(feeds.values(), key=lambda e: -e["total"])


def _recompute_and_store(
    area: str, property_type: str, market_total: int | None = None
) -> None:
    """
    Rescores an area from stored listings and writes the result to cache.

    Called after a background scrape so the cached score reflects the new
    data immediately, rather than being deleted and rebuilt on the next
    request with less information than the scrape had.
    """
    listings = db.query_listings(area, property_type, "sale")
    rent_listings = db.query_listings(area, property_type, "rent")
    if not listings:
        db.invalidate_score_cache(area, property_type)
        return

    if market_total is None:
        market_total = db.last_known_market_total(area, property_type)

    result = _score(area, property_type, listings, rent_listings, market_total)
    result["sources"] = {"zameen": "cached"}
    result["data_age_hours"] = 0.0
    _persist(area, property_type, result)


def _score(
    area: str,
    property_type: str,
    listings: list[dict],
    rent_listings: list[dict],
    market_total: int | None,
) -> dict:
    """Computes every metric and sub-score for a stored market."""
    stats = metrics.price_stats(listings)
    rents = metrics.rent_stats(rent_listings)

    headline_price = stats["median_price"] or stats["avg_price"]

    # Prefer a like-for-like yield: compare rent per marla against
    # price per marla so a 5-marla rental is not measured against
    # a 20-marla sale. Fall back to headline figures when sizes are absent.
    rent_is_observed = rents["rent_count"] > 0
    if rent_is_observed and rents["median_rent_per_marla"] and stats["median_price_per_marla"]:
        annual_yield = metrics.gross_yield_pct(
            rents["median_rent_per_marla"] * 12, stats["median_price_per_marla"]
        )
    elif rent_is_observed:
        annual_yield = metrics.gross_yield_pct(rents["median_rent"] * 12, headline_price)
    else:
        annual_yield = 0.0

    monthly_rent = rents["median_rent"] if rent_is_observed else 0

    # Persist this month's snapshot so growth becomes measurable over time.
    if headline_price > 0 and _can_write_db():
        db.upsert_price_history(
            area, property_type, stats["avg_price"], stats["listing_count"],
            median_price=stats["median_price"], month=date.today(),
        )

    price_history = db.get_price_history(area, property_type)

    growth, growth_pct = scoring.growth_score(price_history)
    yield_sub = scoring.yield_score(annual_yield, rents["rent_count"], property_type)
    demand = scoring.demand_score(market_total, stats["listing_count"], area)
    stability = scoring.stability_score(price_history, listings)

    result = scoring.composite([growth, yield_sub, demand, stability], stats["listing_count"])

    explanation = build_explanation(
        area=area,
        property_type=property_type,
        result=result,
        stats=stats,
        rents=rents,
        annual_yield=annual_yield,
        growth_pct=growth_pct,
        market_total=market_total,
    )

    return {
        "found": True,
        "has_data": True,
        "area": area,
        "property_type": property_type,
        **result.as_dict(),

        # Prices
        "median_price": stats["median_price"],
        "avg_price": stats["avg_price"],
        "median_price_display": metrics.format_price_display(stats["median_price"]),
        "avg_price_display": metrics.format_price_display(stats["avg_price"]),
        "min_price_display": metrics.format_price_display(stats["min_price"]),
        "max_price_display": metrics.format_price_display(stats["max_price"]),
        "price_per_marla": stats["median_price_per_marla"],
        "price_per_marla_display": metrics.format_price_display(stats["median_price_per_marla"]),

        # Rent
        "monthly_rent": monthly_rent,
        "monthly_rent_display": metrics.format_rent_display(monthly_rent),
        "rent_listing_count": rents["rent_count"],
        "rent_is_observed": rent_is_observed,
        "annual_yield_pct": annual_yield,

        # Growth & activity
        "growth_pct": growth_pct,
        "growth_pct_display": f"{growth_pct:+.1f}%" if len(price_history) >= 2 else "N/A",
        "listing_count": stats["listing_count"],
        "market_total": market_total,
        "price_history_points": len(price_history),

        # Provenance
        "source_breakdown": source_breakdown(listings, rent_listings),

        # Narrative
        "explanation_points": explanation,
        "chart_data": _chart_data(result, price_history, listings),
    }


def _persist(area: str, property_type: str, result: dict) -> None:
    """Writes the computed result into the score cache."""
    if not _can_write_db():
        return
    db.save_investment_score(
        {
            "area": area,
            "property_type": property_type,
            "investment_score": result["investment_score"],
            "price_growth_score": _sub(result, "growth"),
            "demand_score": _sub(result, "demand"),
            "stability_score": _sub(result, "stability"),
            "yield_score": _sub(result, "yield"),
            "avg_price": result["avg_price"],
            "median_price": result["median_price"],
            "avg_rent_estimate": result["monthly_rent"],
            "rent_is_observed": result["rent_is_observed"],
            "listing_count": result["listing_count"],
            "market_total": result["market_total"],
            "price_growth_pct": result["growth_pct"],
            "score_explanation": " | ".join(result["explanation_points"]),
            "payload": result,
        }
    )


def _sub(result: dict, key: str) -> float:
    for item in result.get("breakdown", []):
        if item["key"] == key:
            return item["score"]
    return 0.0


def _chart_data(result, price_history: list[dict], listings: list[dict]) -> dict:
    """
    Chart series consumed by the frontend.

    The server sends data, not Plotly layout objects — v1 embedded
    dark-theme colours in the API response, which meant restyling the
    UI required editing the backend.
    """
    breakdown = result.as_dict()["breakdown"]

    trend = [
        {
            "month": str(row.get("recorded_month"))[:7],
            "price": float(row.get("avg_price") or 0),
        }
        for row in (price_history or [])
        if row.get("avg_price")
    ]

    prices = sorted(
        float(l["price"]) for l in listings if l.get("price") and float(l["price"]) > 0
    )
    buckets: list[dict] = []
    if prices:
        low, high = prices[0], prices[-1]
        if high > low:
            bucket_count = min(12, max(5, len(prices) // 4))
            width = (high - low) / bucket_count
            counts = [0] * bucket_count
            for price in prices:
                index = min(bucket_count - 1, int((price - low) / width))
                counts[index] += 1
            buckets = [
                {
                    "label": metrics.format_price(low + i * width),
                    "from": round(low + i * width),
                    "to": round(low + (i + 1) * width),
                    "count": count,
                }
                for i, count in enumerate(counts)
            ]

    return {
        "radar": [
            {"axis": item["label"], "value": item["score"], "weight": item["weight"]}
            for item in breakdown
        ],
        "bars": [
            {"label": item["label"], "value": item["score"], "weight": item["weight"]}
            for item in breakdown
        ],
        "trend": trend,
        "distribution": buckets,
    }


# ============================================================
# BACKWARDS-COMPATIBLE HELPERS
# ============================================================

format_price_display = metrics.format_price_display
format_rent_display = metrics.format_rent_display


def calculate_investment_score(area: str, property_type: str) -> dict:
    """Legacy entry point retained for the CLI and older callers."""
    return analyse(area, property_type)
