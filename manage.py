#!/usr/bin/env python
"""
manage.py - Marla operations CLI
============================================================
    python manage.py init            Apply schema and seed the area catalogue
    python manage.py seed-areas      Refresh the Karachi area catalogue
    python manage.py seed-data       Scrape and cache the popular areas
    python manage.py refresh AREA    Re-scrape one area
    python manage.py analyse AREA    Print a full analysis to the terminal
    python manage.py migrate         Copy local SQLite data into Supabase
    python manage.py dedupe-areas    Re-file data stored under old area spellings
    python manage.py check-sources   Re-test every configured property portal
    python manage.py health          Check storage and AI connectivity
    python manage.py locations       Re-discover Zameen location IDs

Options:
    --type House|Flat|Plot           Property type (default: House)
    --areas N                        How many areas seed-data covers (default: 6)
============================================================
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("manage")

# Areas worth having warm for a demo: recognisable, and deep enough
# markets to produce a high-confidence score.
POPULAR_AREAS = [
    ("DHA Phase 6", "House"),
    ("Clifton", "Flat"),
    ("Bahria Town Karachi", "Plot"),
    ("Gulshan e Iqbal", "Flat"),
    ("North Nazimabad", "House"),
    ("DHA Phase 8", "House"),
    ("Scheme 33", "Plot"),
    ("Gulistan e Jauhar", "Flat"),
]


def cmd_init(args) -> int:
    from database import db

    backend = db.get_backend()
    print(f"Storage backend: {backend.name}")
    ok, detail = db.healthcheck()
    print(f"Health: {'ok' if ok else 'FAILED'} ({detail})")
    if not ok:
        return 1

    count = cmd_seed_areas(args)
    print(f"\nReady. {count} areas available.")
    return 0


def cmd_seed_areas(args) -> int:
    from database import db
    from scraper.locations import get_catalogue

    catalogue = get_catalogue(refresh=getattr(args, "refresh", False))
    if not catalogue:
        print("Could not build the location catalogue — is the network reachable?")
        return 0

    popular = {name.lower() for name, _ in POPULAR_AREAS}
    rows = [
        {
            "area_name": name,
            "city": "Karachi",
            "zameen_id": loc_id,
            "is_popular": name.lower() in popular,
        }
        for name, loc_id in catalogue.items()
    ]

    written = db.upsert_areas(rows)
    print(f"Seeded {written} Karachi areas.")
    return written


def cmd_seed_data(args) -> int:
    from processing import processing

    limit = getattr(args, "areas", 6) or 6
    targets = POPULAR_AREAS[:limit]

    print(f"Warming {len(targets)} area/type combinations. This takes a few minutes.\n")
    ok = 0
    for index, (area, property_type) in enumerate(targets, 1):
        started = time.time()
        print(f"[{index}/{len(targets)}] {area} / {property_type} ... ", end="", flush=True)
        try:
            result = processing.analyse(area, property_type, force_refresh=True)
        except Exception as exc:  # noqa: BLE001
            print(f"failed ({type(exc).__name__}: {exc})")
            continue

        if result.get("has_data"):
            ok += 1
            print(
                f"score {result['investment_score']}/10, "
                f"{result['listing_count']} listings, "
                f"{time.time() - started:.0f}s"
            )
        else:
            print(f"no data ({time.time() - started:.0f}s)")

    print(f"\n{ok}/{len(targets)} areas cached successfully.")
    return 0 if ok else 1


def cmd_refresh(args) -> int:
    from processing import processing

    result = processing.analyse(args.area, args.type, force_refresh=True)
    if not result.get("has_data"):
        print(f"No data found for {args.area} / {args.type}.")
        return 1
    print(f"{args.area} / {args.type}: {result['investment_score']}/10 "
          f"from {result['listing_count']} listings.")
    return 0


def cmd_analyse(args) -> int:
    from processing import processing

    result = processing.analyse(args.area, args.type)
    if not result.get("has_data"):
        print(result.get("message", "No data."))
        return 1

    print()
    print(f"  {result['area']} — {result['property_type']}")
    print(f"  {'=' * 58}")
    print(f"  Score            {result['investment_score']}/10  "
          f"({result['score_label']}, {result['confidence']} confidence)")
    print(f"  Median price     {result['median_price_display']}")
    print(f"  Per Marla        {result['price_per_marla_display']}")
    print(f"  Monthly rent     {result['monthly_rent_display']}")
    print(f"  Gross yield      {result['annual_yield_pct']}%")
    print(f"  Listings         {result['listing_count']} sampled "
          f"of {result['market_total'] or '?'} on market")
    print()
    for item in result["breakdown"]:
        flag = "  [not measured]" if item["is_estimated"] else ""
        print(f"  {item['label']:<18} {item['score']:>5.1f}/10  ({item['weight']}%){flag}")
    print()
    for point in result["explanation_points"]:
        print(f"  - {point}")
    print()

    if getattr(args, "ai", False):
        from ai import analysis

        print("  Asking the AI analyst...")
        block = analysis.analyse(result)
        if block:
            print(f"\n  Verdict:  {block['verdict']}")
            print(f"  Suits:    {block['suits']}")
            print(f"  Strengths: {', '.join(block['strengths'])}")
            print(f"  Risks:     {', '.join(block['risks'])}")
            print(f"  Check:     {block['watch']}\n")
        else:
            print("  AI analysis unavailable.\n")
    return 0


def cmd_health(args) -> int:
    from ai import client
    from config import settings
    from database import db

    print(f"\n  Backend configured   {settings.resolved_backend}")
    ok, detail = db.healthcheck()
    print(f"  Backend active       {db.backend_name()}")
    print(f"  Storage              {'ok' if ok else 'FAILED'} — {detail}")
    print(f"  Areas loaded         {len(db.get_all_areas())}")

    status = client.status()
    print(f"  AI configured        {status['configured']}")
    print(f"  AI model             {status['model']}")
    print(f"  AI circuit open      {status['circuit_open']}")

    if settings.has_ai:
        print("  AI live check        ", end="", flush=True)
        reply = client.complete(
            [{"role": "user", "content": "Reply with the single word: ok"}],
            max_tokens=1200, use_cache=False,
        )
        print("ok" if reply else "FAILED")

    print()
    return 0 if ok else 1


def cmd_migrate(args) -> int:
    """
    Copies everything from the local SQLite database into Supabase.

    Used when moving from local development to a hosted database, so
    already-scraped listings do not have to be fetched again. Writes are
    upserts, so re-running is safe.
    """
    from config import settings
    from database import db
    from database.backends.sqlite_backend import SQLiteBackend
    from database.backends.supabase_backend import SupabaseBackend

    if not settings.has_supabase:
        print("SUPABASE_URL and SUPABASE_KEY must be set in .env first.")
        return 1

    source = SQLiteBackend(args.source or settings.sqlite_path)
    ok, detail = source.healthcheck()
    if not ok:
        print(f"Local SQLite database unreadable: {detail}")
        return 1

    target = SupabaseBackend()
    ok, detail = target.healthcheck()
    if not ok:
        print(f"Supabase not ready: {detail}")
        print("Run database/schema_postgres.sql in the Supabase SQL Editor first.")
        return 1

    print(f"Migrating {source.path} -> {settings.supabase_url}\n")

    # --- areas ---
    area_names = source.get_all_areas()
    rows = [{"area_name": name, "city": "Karachi"} for name in area_names]
    written = target.upsert_areas(rows)
    print(f"  areas            {written}/{len(rows)}")

    # --- listings, per area/type/kind ---
    db.reset_backend(source)
    total_listings = 0
    for area in area_names:
        for property_type in ("House", "Flat", "Plot"):
            for kind in ("sale", "rent"):
                batch = source.query_listings(area, property_type, kind)
                if not batch:
                    continue
                for row in batch:
                    row.pop("id", None)
                    row["is_active"] = bool(row.get("is_active"))
                total_listings += target.insert_listings(batch)
    print(f"  listings         {total_listings}")

    # --- price history ---
    history_rows = 0
    for area in area_names:
        for property_type in ("House", "Flat", "Plot"):
            for row in source.get_price_history(area, property_type):
                row.pop("id", None)
                row.pop("created_at", None)
                if target.upsert_price_history(row):
                    history_rows += 1
    print(f"  price history    {history_rows}")

    # --- score cache ---
    scores = 0
    for area in area_names:
        for property_type in ("House", "Flat", "Plot"):
            cached = source.get_cached_score(area, property_type)
            if not cached:
                continue
            cached.pop("id", None)
            cached.pop("_cache_age_hours", None)
            if target.save_score(cached):
                scores += 1
    print(f"  cached scores    {scores}")

    db.reset_backend(None)
    print("\nMigration complete. Run `python manage.py health` to confirm.")
    return 0


def cmd_dedupe_areas(args) -> int:
    """
    Rewrites any stored data filed under a non-canonical area spelling.

    Searches used to be stored under whatever the user typed, so
    "clifton block 4" and "Clifton Block 4" became two separate markets
    with separate listings and separate cached scores. Area names are
    canonicalised on the way in now; this repairs data written before that.
    """
    from database import db
    from processing.processing import canonical_area

    backend = db.get_backend()
    stored_areas = backend.get_all_areas()

    renames: list[tuple[str, str]] = []
    for name in stored_areas:
        canonical = canonical_area(name)
        if canonical and canonical != name:
            renames.append((name, canonical))

    if not renames:
        print("No non-canonical area names found. Nothing to do.")
        return 0

    print(f"Found {len(renames)} non-canonical area name(s):\n")
    for old, new in renames:
        print(f"  {old!r} -> {new!r}")

    if not args.yes:
        print("\nRe-run with --yes to apply.")
        return 0

    print()
    for old, new in renames:
        moved = 0
        for property_type in ("House", "Flat", "Plot"):
            for kind in ("sale", "rent"):
                rows = backend.query_listings(old, property_type, kind)
                if not rows:
                    continue
                for row in rows:
                    row.pop("id", None)
                    row["area"] = new
                    row["is_active"] = bool(row.get("is_active"))
                moved += backend.insert_listings(rows)

            # The stale cached score is not worth migrating; drop it so the
            # canonical area recomputes cleanly on the next search.
            backend.delete_score(old, property_type)

        print(f"  {old!r} -> {new!r}: {moved} listings re-filed, score cache cleared")

    print("\nDone. The old area rows remain in `areas` but no longer carry listings;")
    print("re-run `python manage.py seed-areas` to refresh the catalogue.")
    return 0


def cmd_check_sources(args) -> int:
    """
    Re-tests every configured portal and reports whether it is usable.

    The disabled portals in scraper/sources/generic.py are disabled
    because they were tested and found broken, not on a hunch. This
    command re-runs that test so the list can be re-validated rather
    than trusted indefinitely.
    """
    from scraper.sources import generic

    print()
    print("Re-testing configured portals...")
    print()
    header = "  {:<10} {:<6} {:<15} {:<8} {:<7} {}".format(
        "PORTAL", "LIVE", "STATUS", "TEXT", "PRICES", "REASON")
    print(header)
    print("  " + "-" * 80)
    print("  {:<10} {:<6} {:<15} {:<8} {:<7} {}".format(
        "zameen", "yes", "bespoke", "-", "-", "Sale + rent + market totals"))
    print("  {:<10} {:<6} {:<15} {:<8} {:<7} {}".format(
        "hamariweb", "yes", "bespoke", "-", "-", "Sale listings, area-filtered"))

    usable = []
    for row in generic.check_all():
        live = "yes" if row["enabled"] else "no"
        chars = "{:,}".format(row.get("text_chars", 0))
        prices = str(row.get("price_count", 0))
        print("  {:<10} {:<6} {:<15} {:<8} {:<7} {}".format(
            row["portal"], live, row["status"], chars, prices,
            (row.get("reason") or "")[:34]))
        if row["status"] == "has_listings" and not row["enabled"]:
            usable.append(row["portal"])

    live = ["zameen", "hamariweb"] + generic.enabled_portals()
    print()
    print("  Live sources: {} ({})".format(len(live), ", ".join(live)))

    if usable:
        print()
        print("  These look server-rendered and are not enabled yet:")
        for portal in usable:
            print("    - {}: set enabled=True in scraper/sources/generic.py".format(portal))
    else:
        print("  No disabled portal has recovered since it was last checked.")
    print()
    return 0


def cmd_locations(args) -> int:
    from scraper.locations import discover, save_cache

    print("Discovering Karachi locations from Zameen...")
    catalogue, ranks = discover()
    if not catalogue:
        print("Discovery failed.")
        return 1
    save_cache(catalogue, ranks)
    top_level = sum(1 for name in catalogue if ranks.get(name, 1) == 0)
    print(f"Saved {len(catalogue)} locations ({top_level} top-level, "
          f"{len(catalogue) - top_level} sub-areas).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Marla — operations CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="Apply schema and seed areas")
    p.add_argument("--refresh", action="store_true", help="Re-discover locations")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("seed-areas", help="Refresh the Karachi area catalogue")
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_seed_areas)

    p = sub.add_parser("seed-data", help="Scrape and cache popular areas")
    p.add_argument("--areas", type=int, default=6)
    p.set_defaults(func=cmd_seed_data)

    p = sub.add_parser("refresh", help="Re-scrape one area")
    p.add_argument("area")
    p.add_argument("--type", default="House", choices=["House", "Flat", "Plot"])
    p.set_defaults(func=cmd_refresh)

    p = sub.add_parser("analyse", help="Print an analysis")
    p.add_argument("area")
    p.add_argument("--type", default="House", choices=["House", "Flat", "Plot"])
    p.add_argument("--ai", action="store_true", help="Include the AI analyst verdict")
    p.set_defaults(func=cmd_analyse)

    p = sub.add_parser("health", help="Check storage and AI")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("dedupe-areas", help="Re-file data stored under non-canonical area names")
    p.add_argument("--yes", action="store_true", help="Apply the changes (dry run without it)")
    p.set_defaults(func=cmd_dedupe_areas)

    p = sub.add_parser("migrate", help="Copy local SQLite data into Supabase")
    p.add_argument("--source", help="Path to the SQLite file (default: SQLITE_PATH)")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("check-sources", help="Re-test every configured portal")
    p.set_defaults(func=cmd_check_sources)

    p = sub.add_parser("locations", help="Re-discover Zameen location IDs")
    p.set_defaults(func=cmd_locations)

    args = parser.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
