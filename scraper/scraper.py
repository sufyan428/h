"""
scraper.py - Scrape orchestration
============================================================
Fans out across every enabled source, merges and deduplicates the
results, and reports per-source status.

Status reporting matters: an earlier version swallowed failures and
returned an empty list, so a dead portal was indistinguishable from an
area with genuinely no listings. Callers now get told which sources
answered and why the others did not.

SOURCES
-------
Two kinds:

  1. Bespoke parsers (scraper/sources/zameen.py) — fast, precise,
     and able to read fields an LLM cannot infer, such as the true
     market total from the results header. Preferred where they exist.

  2. Config-driven AI sources (scraper/sources/generic.py) — a URL
     pattern plus AI extraction, for portals with no parser. Slower,
     but adding a portal costs one dict entry.

Live today: Zameen and hamariweb (bespoke parsers, both on the request
path) plus OLX (AI-extracted, background only). Graana, ilaan and Zarea
were tested and are currently SPA shells or returning 5xx — see
generic.PORTALS for the per-portal reason, and re-check any time with
`python manage.py check-sources`.
============================================================
"""

from __future__ import annotations

import logging
import math
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed

from config import settings
from scraper.sources import generic, hamariweb, zameen

logger = logging.getLogger(__name__)


def _registry(background: bool = True) -> list[tuple[str, object]]:
    """
    Bespoke parsers first, then any enabled AI-extracted portals.

    background=False drops slow AI portals so a user-facing request is
    never held up by one.
    """
    sources: list[tuple[str, object]] = [
        ("zameen", zameen.scrape),
        ("hamariweb", hamariweb.scrape),
    ]
    for portal in generic.enabled_portals(include_background_only=background):
        sources.append((portal, generic.make_source(portal)))
    return sources


SOURCES = _registry()


def _price_bucket(price) -> int:
    """
    Rounds a price to three significant figures so near-identical prices
    collide but genuinely different ones do not.

    The same property listed on two portals is often a few thousand rupees
    apart after each site's own rounding, so exact matching would miss the
    duplicate. Rounding to a *proportion of the price itself* does not work:
    dividing by `value * 0.001` yields ~1000 for every input, which made
    every price collide and collapsed unrelated listings into one.

    >>> _price_bucket(50_000_000) == _price_bucket(50_010_000)
    True
    >>> _price_bucket(50_000_000) == _price_bucket(90_000_000)
    False
    """
    try:
        value = float(price)
    except (TypeError, ValueError):
        return 0
    if value <= 0:
        return 0

    exponent = math.floor(math.log10(value))
    scale = 10 ** (exponent - 2)  # keep 3 significant figures
    return int(round(value / scale))


def _dedupe(listings: list[dict]) -> tuple[list[dict], int]:
    """
    Removes duplicates within and across sources.

    Returns (unique, cross_source_duplicates) — the second value is how
    many listings were seen on more than one portal, which is a useful
    signal in its own right about how much real inventory exists.
    """
    by_url: dict = {}
    by_shape: dict = {}
    unique: list[dict] = []
    cross_source = 0

    for listing in listings:
        url = listing.get("source_url")
        if url:
            if url in by_url:
                continue
            by_url[url] = True

        # Shape key: same price bucket, size and type is almost certainly
        # the same property even when the URLs differ.
        shape = (
            listing.get("property_type"),
            listing.get("listing_kind", "sale"),
            (listing.get("area") or "").lower(),
            _price_bucket(listing.get("price")),
            listing.get("size_marla"),
        )

        existing = by_shape.get(shape)
        if existing is not None:
            if existing.get("source") != listing.get("source"):
                # Same property, two portals: record the overlap and keep one.
                cross_source += 1
                existing.setdefault("also_on", []).append(listing.get("source"))
                continue

            # Same source with two distinct URLs means two real listings that
            # merely look alike — a block of identical flats, for instance.
            # Collapsing those would understate the market.
            if url and existing.get("source_url") and url != existing.get("source_url"):
                unique.append(listing)
                continue
            continue

        by_shape[shape] = listing
        unique.append(listing)

    return unique, cross_source


def scrape_market(
    area: str,
    property_type: str,
    max_pages: int | None = None,
    background: bool = False,
) -> dict:
    """
    Scrapes every enabled source for one area + property type.

    background=True also runs the slow AI-extracted portals. Leave it
    False on the request path.

    Returns sale listings, rent listings, true market size and a
    per-source status map.
    """
    max_pages = max_pages or settings.scrape_max_pages
    sources = _registry(background=background)

    sale: list[dict] = []
    rent: list[dict] = []
    market_total: int | None = None
    rent_total: int | None = None
    canonical_area: str | None = None
    status: dict[str, str] = {}

    def _run_source(name: str, scrape_fn):
        try:
            return name, scrape_fn(area, property_type, max_pages), None
        except Exception as exc:  # noqa: BLE001 - a broken source must not kill the run
            logger.exception("Source %s raised: %s", name, exc)
            return name, None, exc

    if len(sources) > 1 and not background:
        deadline = 9.0 if os.getenv("VERCEL") else None
        raw_results = []
        pool = ThreadPoolExecutor(max_workers=len(sources))
        futures = {pool.submit(_run_source, name, fn): name for name, fn in sources}
        try:
            for fut in as_completed(futures, timeout=deadline):
                raw_results.append(fut.result())
        except FuturesTimeout:
            for fut, name in futures.items():
                if not fut.done():
                    status[name] = "timeout"
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    else:
        raw_results = [_run_source(name, fn) for name, fn in sources]

    for name, result, exc in raw_results:
        if exc is not None or result is None:
            status[name] = f"error: {type(exc).__name__}" if exc else "error"
            continue

        sale.extend(result.get("listings") or [])
        rent.extend(result.get("rent_listings") or [])
        canonical_area = canonical_area or result.get("canonical_area")

        if result.get("market_total"):
            market_total = max(market_total or 0, result["market_total"])
        if result.get("rent_total"):
            rent_total = max(rent_total or 0, result["rent_total"])

        status[name] = "ok" if result.get("ok") else (result.get("reason") or "no_results")

    sale, sale_dupes = _dedupe(sale)
    rent, _ = _dedupe(rent)

    logger.info(
        "Scrape complete %s/%s: %d sale, %d rent, market_total=%s, cross-source dupes=%d",
        area, property_type, len(sale), len(rent), market_total, sale_dupes,
    )

    return {
        "listings": sale,
        "rent_listings": rent,
        "market_total": market_total,
        "rent_total": rent_total,
        "canonical_area": canonical_area or area,
        "sources": status,
        "cross_source_duplicates": sale_dupes,
    }


def scrape_listings(area: str, property_type: str) -> list[dict]:
    """Backwards-compatible helper returning only sale listings."""
    return scrape_market(area, property_type)["listings"]


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    area_arg = sys.argv[1] if len(sys.argv) > 1 else "DHA Phase 6"
    type_arg = sys.argv[2] if len(sys.argv) > 2 else "House"

    data = scrape_market(area_arg, type_arg)
    print(f"\nSources: {data['sources']}")
    print(f"Market total: {data['market_total']}  Rent total: {data['rent_total']}")
    print(f"\n--- {len(data['listings'])} sale listings ---")
    for row in data["listings"][:10]:
        print(f"  {row['source']:9} PKR {row['price']:>14,.0f} | "
              f"{str(row.get('size_marla') or '?'):>7} marla | {(row.get('title') or '')[:44]}")
    print(f"\n--- {len(data['rent_listings'])} rent listings ---")
    for row in data["rent_listings"][:10]:
        print(f"  {row['source']:9} PKR {row['price']:>14,.0f}/mo | "
              f"{str(row.get('size_marla') or '?'):>7} marla")
