"""
zameen.py - Zameen.com listing source
============================================================
Zameen renders search results server-side and annotates every field
with an aria-label, which makes for a stable, accessible-by-design
extraction target:

    <li aria-label="Listing">
      <a aria-label="Listing link" href="/Property/...">
      <span aria-label="Price">22.5 Crore</span>
      <div  aria-label="Location">Khayaban-e-Shahbaz, DHA Phase 6</div>
      <span aria-label="Beds">6</span>
      <span aria-label="Area">500 Sq. Yd.</span>
      <h2   aria-label="Title">...</h2>
      <span aria-label="Listing creation date">Added: 5 hours ago</span>

The previous implementation looked for a __NEXT_DATA__ blob that no
longer exists, silently fell through to a regex price grab, and so
produced listings with no size, no URL and no date.

This module also scrapes the /Rentals/ section, which means rental
yield is computed from actual asking rents rather than a flat
assumed percentage of the sale price.
============================================================
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from bs4 import BeautifulSoup

from scraper import parsing
from scraper.http import fetch
from scraper.locations import resolve

logger = logging.getLogger(__name__)

SOURCE = "zameen"
BASE = "https://www.zameen.com"

# Zameen URL slug per property type. Verified against the live site —
# unrecognised slugs silently redirect to the generic "all properties"
# page, so only these four are safe to use.
SALE_SLUGS = {
    "House": "Houses_Property",
    "Flat": "Flats_Apartments",
    "Plot": "Residential_Plots",
}
RENT_SLUG = "Rentals"


def _page_url(slug: str, area_name: str, loc_id: str, page: int) -> str:
    area_slug = area_name.replace(" ", "_")
    return f"{BASE}/{slug}/Karachi_{area_slug}-{loc_id}-{page}.html"


def _text_of(card, label: str) -> str | None:
    element = card.select_one(f'[aria-label="{label}"]')
    if element is None:
        return None
    text = element.get_text(" ", strip=True)
    return text or None


def _parse_card(card, area: str, property_type: str, listing_kind: str) -> dict | None:
    """Turns one <li aria-label="Listing"> into a normalised listing dict."""
    price = parsing.parse_pkr(_text_of(card, "Price"))
    if not parsing.is_sane_price(price, listing_kind):
        return None

    title = parsing.clean_title(_text_of(card, "Title"))

    # Rental pages mix all property types, so classify from the title.
    if listing_kind == "rent":
        detected = parsing.classify_property_type(title)
        if detected and detected != property_type:
            return None
        if not detected:
            return None

    link = card.select_one('a[aria-label="Listing link"]')
    href = link.get("href") if link else None
    source_url = f"{BASE}{href}" if href and href.startswith("/") else href

    listing = {
        "property_type": property_type,
        "area": area,
        "price": price,
        "size_marla": parsing.parse_area_to_marla(_text_of(card, "Area")),
        "bedrooms": parsing.parse_pkr(_text_of(card, "Beds")),
        "bathrooms": parsing.parse_pkr(_text_of(card, "Baths")),
        "title": title,
        "source": SOURCE,
        "source_url": source_url,
        "listing_date": parsing.parse_relative_date(
            _text_of(card, "Listing creation date")
        ).isoformat(),
        "listing_kind": listing_kind,
        "sub_location": _text_of(card, "Location"),
        "is_active": True,
    }

    # Bed/bath come back as floats from the numeric parser; store as ints.
    for key in ("bedrooms", "bathrooms"):
        value = listing[key]
        listing[key] = int(value) if value and 0 < value < 50 else None

    return listing


def _scrape_section(
    slug: str,
    area: str,
    canonical: str,
    loc_id: str,
    property_type: str,
    listing_kind: str,
    max_pages: int,
) -> tuple[list[dict], int | None]:
    """
    Scrapes up to max_pages of one Zameen section.

    Returns (listings, market_total) where market_total is the true
    number of listings in that market, taken from the page heading
    ("565 Houses for Sale in DHA Phase 6"). That is a far better
    demand signal than however many rows we happened to fetch.
    """
    listings: list[dict] = []
    market_total: int | None = None

    for page in range(1, max_pages + 1):
        url = _page_url(slug, canonical, loc_id, page)
        html = fetch(url)
        if not html:
            break

        soup = BeautifulSoup(html, "lxml")

        if market_total is None:
            # The results summary ("1 to 25 of 608 Flats") is present on every
            # category page; the <h1> only carries a count on some of them.
            summary = soup.select_one('[aria-label="Summary text"]')
            market_total = parsing.parse_count_from_summary(
                summary.get_text(" ", strip=True) if summary else None
            )

        if market_total is None:
            heading = soup.select_one("h1")
            market_total = parsing.parse_count_from_heading(
                heading.get_text(" ", strip=True) if heading else None
            )

        cards = soup.select('li[aria-label="Listing"]')
        if not cards:
            logger.info("Zameen %s page %s: no listing cards", slug, page)
            break

        page_listings = [
            parsed
            for card in cards
            if (parsed := _parse_card(card, area, property_type, listing_kind))
        ]
        listings.extend(page_listings)
        logger.info(
            "Zameen %s/%s page %s: %d/%d cards parsed",
            slug, listing_kind, page, len(page_listings), len(cards),
        )

        # Last page reached.
        if len(cards) < 25:
            break

    return listings, market_total


def scrape(area: str, property_type: str, max_pages: int = 3) -> dict:
    """
    Scrapes sale listings, rent listings and market depth for one
    area + property type.

    Returns:
        {
          "listings":      [...],  # sale listings
          "rent_listings": [...],  # rent listings (empty for Plot)
          "market_total":  565,    # true count of sale listings in market
          "rent_total":    791,
          "ok":            True,
        }
    """
    resolved = resolve(area)
    if not resolved:
        logger.info("Zameen: no location ID for '%s'", area)
        return {"listings": [], "rent_listings": [], "market_total": None,
                "rent_total": None, "ok": False, "reason": "unknown_area"}

    loc_id, canonical = resolved
    slug = SALE_SLUGS.get(property_type)
    if not slug:
        return {"listings": [], "rent_listings": [], "market_total": None,
                "rent_total": None, "ok": False, "reason": "bad_type"}

    logger.info("Zameen: '%s' -> id=%s canonical='%s' type=%s", area, loc_id, canonical, property_type)

    # Plots produce no rental income, so skip the rent pass entirely.
    rent_listings: list[dict] = []
    rent_total: int | None = None
    if property_type != "Plot" and max_pages == 1:
        with ThreadPoolExecutor(max_workers=2) as pool:
            sale_fut = pool.submit(
                _scrape_section, slug, area, canonical, loc_id, property_type, "sale", max_pages
            )
            rent_fut = pool.submit(
                _scrape_section, RENT_SLUG, area, canonical, loc_id, property_type, "rent", 1
            )
            sale_listings, market_total = sale_fut.result()
            rent_listings, rent_total = rent_fut.result()
    else:
        sale_listings, market_total = _scrape_section(
            slug, area, canonical, loc_id, property_type, "sale", max_pages
        )
        if property_type != "Plot":
            rent_listings, rent_total = _scrape_section(
                RENT_SLUG, area, canonical, loc_id, property_type, "rent",
                max(1, max_pages - 1),
            )

    return {
        "listings": sale_listings,
        "rent_listings": rent_listings,
        "market_total": market_total,
        "rent_total": rent_total,
        "canonical_area": canonical,
        "ok": bool(sale_listings or rent_listings),
    }
