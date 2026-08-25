"""
generic.py - Config-driven source using AI extraction
============================================================
Adds a property portal without writing a parser for it. A source is
just an entry in PORTALS: a name, URL templates, and whether it is
currently believed to work.

    "examplepk": {
        "label": "Example.pk",
        "sale":  "https://example.pk/for-sale/karachi/{slug}",
        "rent":  "https://example.pk/for-rent/karachi/{slug}",
        "enabled": True,
    }

Pages are fetched, reduced to visible text, and passed to
ai/extract.py, which validates every value against the page before
accepting it. See that module for why the model cannot fabricate prices.

CURRENT STATUS (verified, not assumed)
--------------------------------------
Every non-Zameen Pakistani portal tested is currently unusable, so all
entries below ship disabled. They are kept, with the reason recorded,
so the next person does not repeat the investigation — and so a portal
can be switched back on with a one-line change if it recovers.

Re-check them any time with:  python manage.py check-sources
============================================================
"""

from __future__ import annotations

import logging
import re

from scraper import parsing
from scraper.http import fetch

logger = logging.getLogger(__name__)

PORTALS: dict[str, dict] = {
    "graana": {
        "label": "Graana",
        "sale": "https://www.graana.com/sale/residential-properties-sale-karachi-169/",
        "rent": "https://www.graana.com/rent/residential-properties-rent-karachi-169/",
        "enabled": False,
        "reason": "Every search page returns HTTP 500 (their backend, not ours).",
    },
    "ilaan": {
        "label": "ilaan.com",
        "sale": "https://www.ilaan.com/property-for-sale/karachi",
        "rent": "https://www.ilaan.com/property-for-rent/karachi",
        "enabled": False,
        "reason": "Client-rendered SPA: server returns ~2KB of chrome, no listings.",
    },
    "olx": {
        "label": "OLX Pakistan",
        # Category and city URLs all 404 now; only the plain keyword feed
        # survives, and it is server-rendered. It returns every category
        # (cars, phones, livestock) for every city that has an area of the
        # same name, so both gates below are mandatory, not optional.
        #
        # Putting the purpose and city into the query itself does most of
        # the filtering up front: the bare "dha-phase-6" query returned 12
        # Karachi mentions against 27 Lahore, while
        # "house-for-sale-dha-phase-6-karachi" returns 40 against 0.
        "sale": "https://www.olx.com.pk/items/q-{type}-for-sale-{slug}-karachi",
        "rent": "https://www.olx.com.pk/items/q-{type}-for-rent-{slug}-karachi",
        "enabled": True,
        "mixed_feed": True,
        "require_city": "Karachi",
        # The keyword query also returns neighbouring phases, so listings
        # must name the requested area itself.
        "require_area": True,
        # AI extraction on this feed takes minutes and yields only a
        # handful of usable rows, so it never runs inside a request.
        # Background refreshes pick it up and top up the stored data.
        "background_only": True,
        "reason": (
            "Keyword feed only — mixed categories and mixed cities, so every "
            "row is city- and category-gated before use."
        ),
    },
    "zarea": {
        "label": "Zarea.pk",
        "sale": "https://zarea.pk/property-for-sale/karachi",
        "rent": None,
        "enabled": False,
        "reason": "Redirects to a marketing homepage; no Karachi listing route.",
    },
}


def enabled_portals(include_background_only: bool = True) -> list[str]:
    """
    Names of portals that should run.

    include_background_only=False excludes slow AI-extracted portals, which
    is what a user-facing request wants: they must never wait minutes for a
    source that contributes a handful of rows.
    """
    return [
        name for name, cfg in PORTALS.items()
        if cfg.get("enabled")
        and (include_background_only or not cfg.get("background_only"))
    ]


# OLX-style queries use everyday words, not our canonical type names.
_TYPE_WORD = {"House": "house", "Flat": "flat", "Plot": "plot"}


def _build_url(template: str | None, area: str, property_type: str = "House") -> str | None:
    if not template:
        return None
    return (
        template
        .replace("{slug}", parsing.slugify_area(area))
        .replace("{type}", _TYPE_WORD.get(property_type, "house"))
    )


def scrape_portal(
    portal: str, area: str, property_type: str, max_pages: int = 1
) -> dict:
    """Scrapes one configured portal via AI extraction."""
    config = PORTALS.get(portal)
    if not config:
        return _empty("unknown_portal")
    if not config.get("enabled"):
        return _empty("disabled")

    from ai import extract as ai_extract

    sale_listings: list[dict] = []
    rent_listings: list[dict] = []

    mixed = bool(config.get("mixed_feed"))
    city = config.get("require_city")
    strict_area = bool(config.get("require_area"))

    sale_url = _build_url(config.get("sale"), area, property_type)
    rent_url = _build_url(config.get("rent"), area, property_type)

    if sale_url:
        html = fetch(sale_url)
        if html:
            sale_listings = ai_extract.extract(
                html, area, property_type, portal, "sale",
                require_city=city, require_area=strict_area, mixed_feed=mixed,
            )
            # A mixed feed serves sale and rent from the same page, so the
            # second pass reuses the HTML instead of refetching it.
            if mixed and rent_url == sale_url and property_type != "Plot":
                rent_listings = ai_extract.extract(
                    html, area, property_type, portal, "rent",
                    require_city=city, require_area=strict_area, mixed_feed=mixed,
                )
                rent_url = None

    if rent_url and property_type != "Plot":
        html = fetch(rent_url)
        if html:
            rent_listings = ai_extract.extract(
                html, area, property_type, portal, "rent",
                require_city=city, require_area=strict_area, mixed_feed=mixed,
            )

    return {
        "listings": sale_listings,
        "rent_listings": rent_listings,
        "market_total": None,
        "rent_total": None,
        "ok": bool(sale_listings or rent_listings),
        "reason": None if (sale_listings or rent_listings) else "no_results",
    }


def make_source(portal: str):
    """Builds a scrape(area, property_type, max_pages) callable for a portal."""
    def _scrape(area: str, property_type: str, max_pages: int = 1) -> dict:
        return scrape_portal(portal, area, property_type, max_pages)

    _scrape.__name__ = f"scrape_{portal}"
    return _scrape


def _empty(reason: str) -> dict:
    return {
        "listings": [], "rent_listings": [],
        "market_total": None, "rent_total": None,
        "ok": False, "reason": reason,
    }


def check_all() -> list[dict]:
    """
    Re-tests every configured portal and reports whether it is usable.

    Used by `python manage.py check-sources` so the disabled list can be
    re-validated instead of trusted forever.
    """
    from ai import extract as ai_extract

    results = []
    for name, config in PORTALS.items():
        url = _build_url(config.get("sale"), "DHA Phase 6", "House")
        entry = {
            "portal": name,
            "label": config["label"],
            "enabled": bool(config.get("enabled")),
            "url": url,
            "reason": config.get("reason"),
        }

        if not url:
            entry.update(status="no_url", text_chars=0)
            results.append(entry)
            continue

        html = fetch(url)
        if not html:
            entry.update(status="unreachable", text_chars=0)
            results.append(entry)
            continue

        text = ai_extract.page_text(html)
        entry["text_chars"] = len(text)
        entry["price_count"] = count_price_signals(text)

        # Raw text length is a bad signal on its own: OLX serves 7,400
        # characters of pure category navigation and no listings at all,
        # which a length threshold happily called "server rendered".
        # What actually distinguishes a results page is a run of distinct
        # prices attached to properties.
        if entry["price_count"] >= 8:
            entry["status"] = "has_listings"
        elif len(text) > 3000:
            entry["status"] = "chrome_only"
        else:
            entry["status"] = "spa_shell"
        results.append(entry)

    return results


# Price-range filter options ("50 Lac - 1 Crore") look like prices but are
# navigation, so ranges are excluded before counting.
_PRICE_RE = re.compile(r"\b\d[\d.,]*\s*(?:Crore|Lakh|Lac|crore|lakh|lac)\b")
_RANGE_RE = re.compile(
    r"\b\d[\d.,]*\s*(?:Crore|Lakh|Lac|crore|lakh|lac)?\s*[-–—]\s*"
    r"\d[\d.,]*\s*(?:Crore|Lakh|Lac|crore|lakh|lac)\b"
)


def count_price_signals(text: str) -> int:
    """
    Counts distinct listing-like prices in visible page text.

    Used to tell a real results page from an SPA shell or a page that
    only contains filter dropdowns.
    """
    if not text:
        return 0
    without_ranges = _RANGE_RE.sub(" ", text)
    return len(set(_PRICE_RE.findall(without_ranges)))
