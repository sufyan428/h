"""
hamariweb.py - property.hamariweb.com listing source
============================================================
The third live source, and the second with a bespoke parser.

hamariweb renders results server-side into a clean, stable card
structure, and — unusually for a Pakistani portal — its URLs already
match the slug format this project uses:

    /houses/karachi/dha-phase-6
    /flats/karachi/clifton
    /plots/karachi/bahria-town-karachi

Each card looks like:

    <div class="p_box">
      <div class="content">
        <div class="title"><a href="/houses/...">TITLE</a></div>
        <div class="address">Khayaban-e-Shahbaz, DHA Phase 6 - Karachi</div>
        <ul><li>7</li><li>6</li><li>500 Sq. Yd.</li></ul>   beds, baths, area
        <div class="inline_btns">PKR 22.5 Crore  More Detail</div>
      </div>
    </div>

Because parsing is cheap and deterministic, this source runs on the
request path alongside Zameen rather than being deferred to a
background refresh like the AI-extracted portals.

Note: hamariweb carries no separate rental section, so it contributes
sale listings only. Rental yield still comes from Zameen's rent feed.
============================================================
"""

from __future__ import annotations

import logging

from bs4 import BeautifulSoup

from scraper import parsing
from scraper.http import fetch

logger = logging.getLogger(__name__)

SOURCE = "hamariweb"
BASE = "https://property.hamariweb.com"
CITY = "karachi"

# Path segment per property type.
TYPE_PATHS = {
    "House": "houses",
    "Flat": "flats",
    "Plot": "plots",
}


def _page_url(type_path: str, area_slug: str | None, page: int) -> str:
    path = f"{BASE}/{type_path}/{CITY}"
    if area_slug:
        path += f"/{area_slug}"
    return path if page <= 1 else f"{path}?page={page}"


def _parse_card(card, area: str, property_type: str) -> dict | None:
    """Turns one .p_box card into a normalised listing dict."""
    price_el = card.select_one(".inline_btns")
    price = parsing.parse_pkr(price_el.get_text(" ", strip=True)) if price_el else None
    if not parsing.is_sane_price(price, "sale"):
        return None

    title_el = card.select_one(".title")
    title = parsing.clean_title(title_el.get_text(" ", strip=True)) if title_el else ""

    address_el = card.select_one(".address")
    address = address_el.get_text(" ", strip=True) if address_el else ""

    # The card is only useful if it is genuinely in the area we asked for.
    # The city page mixes every Karachi area, and even the area page can
    # carry a few neighbours.
    if not _matches_area(area, f"{address} {title}"):
        return None

    beds = baths = None
    size_marla = None
    specs = card.select("ul li")
    if specs:
        values = [li.get_text(" ", strip=True) for li in specs]
        # Layout is [beds, baths, area]; plots list the area alone.
        if len(values) >= 3:
            beds = _small_int(values[0])
            baths = _small_int(values[1])
            size_marla = parsing.parse_area_to_marla(values[2])
        else:
            for value in values:
                marla = parsing.parse_area_to_marla(value)
                if marla:
                    size_marla = marla
                    break

    link = card.select_one("a[href]")
    href = link.get("href") if link else None
    source_url = f"{BASE}{href}" if href and href.startswith("/") else href

    return {
        "property_type": property_type,
        "listing_kind": "sale",
        "area": area,
        "sub_location": address or None,
        "price": price,
        "size_marla": size_marla,
        "bedrooms": beds,
        "bathrooms": baths,
        "title": title,
        "source": SOURCE,
        "source_url": source_url,
        "listing_date": None,
        "is_active": True,
    }


def _small_int(text: str) -> int | None:
    try:
        value = int(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if 0 < value < 50 else None


def _matches_area(area: str, haystack: str) -> bool:
    """Normalised containment check, so 'DHA Phase 6' never matches Phase 7."""
    from ai.extract import _mentions_area

    return _mentions_area(area, haystack)


def scrape(area: str, property_type: str, max_pages: int = 3) -> dict:
    """
    Scrapes hamariweb sale listings for one area + property type.

    Tries the area-specific URL first and falls back to the city-wide
    page, filtering by area, when the site has no page for that slug.
    """
    type_path = TYPE_PATHS.get(property_type)
    if not type_path:
        return _empty("bad_type")

    area_slug = parsing.slugify_area(area)
    listings: list[dict] = []

    for page in range(1, max_pages + 1):
        html = fetch(_page_url(type_path, area_slug, page))
        if not html:
            break

        soup = BeautifulSoup(html, "lxml")
        cards = soup.select(".p_box")
        if not cards:
            break

        parsed = [
            row for card in cards
            if (row := _parse_card(card, area, property_type))
        ]
        listings.extend(parsed)
        logger.info(
            "hamariweb %s/%s page %s: %d/%d cards kept",
            type_path, area_slug, page, len(parsed), len(cards),
        )

        # Area pages are short; stop as soon as one comes back small.
        if len(cards) < 12:
            break

    # No area page for this slug — fall back to the city listing.
    if not listings:
        html = fetch(_page_url(type_path, None, 1))
        if html:
            soup = BeautifulSoup(html, "lxml")
            cards = soup.select(".p_box")
            listings = [
                row for card in cards
                if (row := _parse_card(card, area, property_type))
            ]
            logger.info(
                "hamariweb city fallback for %s: %d/%d cards kept",
                area, len(listings), len(cards),
            )

    return {
        "listings": listings,
        "rent_listings": [],   # hamariweb has no separate rental section
        "market_total": None,  # no result count is published
        "rent_total": None,
        "ok": bool(listings),
        "reason": None if listings else "no_results",
    }


def _empty(reason: str) -> dict:
    return {
        "listings": [], "rent_listings": [],
        "market_total": None, "rent_total": None,
        "ok": False, "reason": reason,
    }
