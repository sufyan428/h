"""
db.py - Public data-access API
============================================================
The rest of the app imports only from this module. It selects a
storage backend once at startup (Supabase when credentials are
present, SQLite otherwise) and exposes a small, stable surface.

Every function here is safe to call: storage failures are logged
and turned into empty results rather than exceptions, so a database
hiccup degrades the page instead of 500-ing it.
============================================================
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone

from config import settings
from database.backends.sqlite_backend import SQLiteBackend

logger = logging.getLogger(__name__)

_backend = None
_backend_lock = threading.Lock()


def get_backend():
    """Returns the active storage backend, creating it on first use."""
    global _backend
    if _backend is not None:
        return _backend

    with _backend_lock:
        if _backend is not None:
            return _backend

        choice = settings.resolved_backend
        if choice == "supabase":
            try:
                from database.backends.supabase_backend import SupabaseBackend

                candidate = SupabaseBackend()
                ok, detail = candidate.healthcheck()
                if ok:
                    _backend = candidate
                    logger.info("Storage backend: Supabase (%s)", detail)
                else:
                    logger.error(
                        "Supabase unreachable (%s) — falling back to SQLite at %s",
                        detail, settings.sqlite_path,
                    )
                    _backend = SQLiteBackend()
            except Exception as exc:  # noqa: BLE001
                logger.error("Supabase init failed (%s) — falling back to SQLite", exc)
                _backend = SQLiteBackend()
        else:
            _backend = SQLiteBackend()
            logger.info("Storage backend: SQLite (%s)", settings.sqlite_path)

        _backend.init_schema()
        return _backend


def reset_backend(backend=None) -> None:
    """Swaps the backend. Used by the test suite and the seeding CLI."""
    global _backend
    with _backend_lock:
        _backend = backend


def backend_name() -> str:
    try:
        return get_backend().name
    except Exception:  # noqa: BLE001
        return "unavailable"


def healthcheck() -> tuple[bool, str]:
    try:
        return get_backend().healthcheck()
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


# ============================================================
# AREAS
# ============================================================

def get_all_areas() -> list[str]:
    return get_backend().get_all_areas()


def search_areas(partial: str, limit: int = 10) -> list[dict]:
    if not partial or len(partial.strip()) < 2:
        return []
    return get_backend().search_areas(partial.strip(), limit)


def area_exists(area: str) -> bool:
    return bool(area) and get_backend().area_exists(area.strip())


def upsert_areas(areas: list[dict]) -> int:
    return get_backend().upsert_areas(areas)


def insert_area_if_missing(area_name: str, city: str = "Karachi") -> bool:
    if not area_name:
        return False
    return get_backend().upsert_areas([{"area_name": area_name, "city": city}]) > 0


# ============================================================
# LISTINGS
# ============================================================

def insert_listings(listings: list[dict]) -> int:
    cleaned = [row for row in (_clean_listing(l) for l in listings) if row]
    if not cleaned:
        return 0

    # Register any newly discovered areas in one call.
    areas = {row["area"] for row in cleaned if row.get("area")}
    if areas:
        get_backend().upsert_areas([{"area_name": a} for a in sorted(areas)])

    written = get_backend().insert_listings(cleaned)
    logger.info("Stored %d/%d listings", written, len(cleaned))
    return written


def query_listings(area: str, property_type: str, listing_kind: str = "sale") -> list[dict]:
    return get_backend().query_listings(area, property_type, listing_kind)


def latest_scrape_at(area: str, property_type: str) -> datetime | None:
    raw = get_backend().latest_scrape_at(area, property_type)
    return _parse_timestamp(raw)


def data_age_hours(area: str, property_type: str) -> float | None:
    """Hours since this area was last scraped, or None if never."""
    stamp = latest_scrape_at(area, property_type)
    if stamp is None:
        return None
    return (datetime.now(timezone.utc) - stamp).total_seconds() / 3600


def deactivate_stale_listings(area: str, property_type: str, older_than_hours: int = 72) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=older_than_hours)).isoformat()
    return get_backend().deactivate_stale_listings(area, property_type, cutoff)


VALID_TYPES = ("House", "Flat", "Plot")


def _clean_listing(raw: dict) -> dict | None:
    """Validates and normalises one scraped listing before storage."""
    if not raw or not raw.get("area"):
        return None

    from scraper import parsing

    property_type = parsing.normalise_property_type(raw.get("property_type"))
    if property_type not in VALID_TYPES:
        return None

    listing_kind = raw.get("listing_kind", "sale")
    if listing_kind not in ("sale", "rent"):
        listing_kind = "sale"

    price = parsing.parse_pkr(raw.get("price"))
    if not parsing.is_sane_price(price, listing_kind):
        return None

    listing_date = raw.get("listing_date")
    if isinstance(listing_date, (datetime, date)):
        listing_date = listing_date.isoformat()

    size_marla = parsing.parse_area_to_marla(raw.get("size_marla"))

    return {
        "property_type": property_type,
        "listing_kind": listing_kind,
        "area": str(raw["area"]).strip(),
        "sub_location": raw.get("sub_location"),
        "size_marla": size_marla,
        "price": price,
        "bedrooms": raw.get("bedrooms"),
        "bathrooms": raw.get("bathrooms"),
        "title": parsing.clean_title(raw.get("title")),
        "listing_date": listing_date,
        "source": raw.get("source", "unknown"),
        "source_url": raw.get("source_url"),
        "is_active": bool(raw.get("is_active", True)),
    }


# ============================================================
# PRICE HISTORY
# ============================================================

def get_price_history(area: str, property_type: str) -> list[dict]:
    return get_backend().get_price_history(area, property_type)


def upsert_price_history(
    area: str,
    property_type: str,
    avg_price: float,
    listing_count: int,
    median_price: float | None = None,
    month: date | None = None,
) -> bool:
    today = month or date.today()
    return get_backend().upsert_price_history(
        {
            "area": area,
            "property_type": property_type,
            "recorded_month": date(today.year, today.month, 1).isoformat(),
            "avg_price": avg_price,
            "median_price": median_price,
            "listing_count": listing_count,
        }
    )


# ============================================================
# SCORE CACHE
# ============================================================

def get_cached_score(area: str, property_type: str, max_age_hours: int | None = None) -> dict | None:
    """Returns a cached score only if it is fresh and backed by real listings."""
    cached = get_backend().get_cached_score(area, property_type)
    if not cached:
        return None

    if (cached.get("listing_count") or 0) <= 0:
        return None

    max_age = max_age_hours if max_age_hours is not None else settings.data_max_age_hours
    stamp = _parse_timestamp(cached.get("calculated_at"))
    if stamp is None:
        return None

    age_hours = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600

    # `>=`, not `>`: max_age_hours=0 means "never serve the cache", and the
    # Windows clock has ~16ms resolution, so a row written and read within the
    # same tick reports an age of exactly 0.0 and a `>` comparison would serve it.
    if max_age <= 0 or age_hours >= max_age:
        logger.info("Score cache expired for %s/%s (%.2fh)", area, property_type, age_hours)
        return None

    cached["_cache_age_hours"] = round(age_hours, 2)
    return cached


def last_known_market_total(area: str, property_type: str) -> int | None:
    """
    The most recent market size recorded for this market, regardless of
    cache freshness.

    Market size is only observable while scraping. When a request is served
    from stored listings no scrape happens, so without this the demand
    sub-score would silently fall back to counting our own sample — which
    measures the scraper's page limit, not the market.
    """
    try:
        cached = get_backend().get_cached_score(area, property_type)
    except Exception as exc:  # noqa: BLE001
        logger.debug("last_known_market_total failed: %s", exc)
        return None

    if not cached:
        return None
    value = cached.get("market_total")
    try:
        value = int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
    return value if value and value > 0 else None


def save_investment_score(row: dict) -> bool:
    return get_backend().save_score(row)


def invalidate_score_cache(area: str, property_type: str) -> None:
    get_backend().delete_score(area, property_type)


def list_scores(property_type: str | None = None, limit: int = 200) -> list[dict]:
    """
    Every cached score, best first. Powers the rankings view.

    Reads only the cache, never scrapes, so the rankings page stays
    fast no matter how many areas have been analysed.
    """
    try:
        return get_backend().list_scores(property_type, limit)
    except Exception as exc:  # noqa: BLE001
        logger.error("list_scores failed: %s", exc)
        return []


def clear_empty_score_cache() -> int:
    try:
        return get_backend().clear_empty_scores()
    except Exception as exc:  # noqa: BLE001
        logger.debug("clear_empty_score_cache: %s", exc)
        return 0


# ============================================================
# HELPERS
# ============================================================

def _parse_timestamp(raw) -> datetime | None:
    """Parses an ISO timestamp from either backend into aware UTC."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        stamp = raw
    else:
        text = str(raw).replace("Z", "+00:00")
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError:
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)
