"""
extract.py - AI-assisted listing extraction from arbitrary HTML
============================================================
Writing a bespoke DOM parser per portal is the fragile part of any
scraper: one redesign and the selectors die silently. This module
extracts listings from a page the app has no parser for, by handing
the page's *visible text* to a language model and asking for
structured rows.

THE TRUST MODEL
---------------
The model is treated as an untrusted proposer, never as a source of
facts. Every field it returns is verified against the page text
before being accepted:

  * price and size must appear VERBATIM in the source text
  * numbers are re-parsed by scraper.parsing, not by the model
  * anything outside the sanity bands is dropped
  * a title must be a real substring of the page

So the model's only real job is segmentation — deciding which numbers
belong to the same listing. It cannot invent a price, because a price
it invents will not be found in the page and gets discarded.

This is what makes adding a portal cheap: give it a URL pattern and,
if it is server-rendered, extraction usually works with no selectors.
It is slower and costlier than a hand-written parser, so bespoke
parsers (see scraper/sources/zameen.py) stay preferred where they exist.
============================================================
"""

from __future__ import annotations

import logging
import re

from ai import client
from scraper import parsing

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You extract property listings from the visible text of a \
Pakistani classifieds or real-estate search page.

Return ONLY a JSON array, no preamble and no code fence:
[
  {
    "price": "<the price EXACTLY as written on the page, e.g. '2.25 Crore'>",
    "area_text": "<the size EXACTLY as written, e.g. '500 Sq. Yd.', or null>",
    "title": "<the listing title exactly as written, or null>",
    "location": "<the location line exactly as written, or null>",
    "city": "<the city named on that listing, e.g. 'Karachi' or 'Lahore', or null>",
    "beds": <integer or null>,
    "is_property": <true only if this is a house, flat, apartment, plot or land \
listing; false for cars, phones, animals, furniture, jobs, services or any \
other category>,
    "is_rent": <true if the listing is for RENT, false if it is for SALE>
  }
]

Critical rules:
- Copy values CHARACTER FOR CHARACTER from the page text. Never reformat, \
round, convert units, or compute anything.
- If a value is not present for a listing, use null. Never guess.
- Some pages mix categories and cities. Set "is_property" to false for anything \
that is not real estate, and always report the city exactly as that listing \
states it.
- Ignore filter options, price-range dropdowns ("50 Lac - 1 Crore"), navigation \
menus and adverts.
- If the page contains no real listings, return an empty array [].
"""

MAX_TEXT_CHARS = 14000


def page_text(html: str) -> str:
    """Strips a page down to visible text, dropping chrome and scripts."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "head", "nav", "footer"]):
        tag.decompose()

    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)


def _normalise_area(text: str) -> str:
    """'DHA Phase 6' -> 'dhaphase6' for tolerant comparison."""
    text = str(text or "").lower()
    text = text.replace("defence", "dha").replace("d.h.a", "dha")
    return re.sub(r"[^a-z0-9]", "", text)


def _mentions_area(area: str, haystack: str) -> bool:
    """
    True when the text really refers to this area and not a neighbour.

    Comparison is on normalised strings so "DHA Phase 6" matches
    "D.H.A Phase-6" but not "DHA Phase 7".
    """
    target = _normalise_area(area)
    if not target:
        return False
    return target in _normalise_area(haystack)


def _appears_verbatim(value: str | None, haystack: str) -> bool:
    """True when the model's value really occurs in the page text."""
    if not value:
        return False
    needle = re.sub(r"\s+", " ", str(value)).strip()
    return bool(needle) and needle.lower() in haystack.lower()


def extract(
    html: str,
    area: str,
    property_type: str,
    source: str,
    listing_kind: str = "sale",
    max_listings: int = 40,
    require_city: str | None = None,
    require_area: bool = False,
    mixed_feed: bool = False,
) -> list[dict]:
    """
    Extracts listings from a page with no bespoke parser.

    require_city
        Drop any listing whose stated city is not this one. Needed for
        keyword feeds like OLX, where "DHA Phase 6" matches both the
        Karachi and the Lahore neighbourhood of that name and silently
        mixing them would corrupt every price statistic.

    require_area
        Drop any listing whose stated location is not the requested area.
        Keyword feeds return neighbouring areas too — a "DHA Phase 6" query
        also returns Phase 5, 7 and 8 — and mixing them in would shift the
        median for the area actually being scored.

    mixed_feed
        The page lists more than just property (OLX returns cars, phones
        and livestock alongside houses). Enforces the property-type gate
        and derives sale/rent per listing rather than per page.

    Returns normalised listing dicts, or [] when the AI layer is
    unavailable or nothing survives validation.
    """
    if not client.is_available() or not html:
        return []

    text = page_text(html)
    if len(text) < 400:
        # A shell page from a client-rendered SPA: nothing to extract.
        logger.info("AI extract: %s page has only %d chars of text — skipping",
                    source, len(text))
        return []

    truncated = text[:MAX_TEXT_CHARS]

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Page is a {listing_kind} search for {property_type} "
                f"properties in {area}, Karachi.\n\nPAGE TEXT:\n{truncated}"
            ),
        },
    ]

    from config import settings

    rows = client.complete_json(
        messages,
        temperature=0.0,
        max_tokens=9000,
        models=[settings.openrouter_extract_model, settings.openrouter_model],
        timeout=settings.openrouter_extract_timeout,
    )
    if not isinstance(rows, list):
        logger.info("AI extract: %s returned no usable array", source)
        return []

    listings: list[dict] = []
    rejected = 0

    for row in rows[:max_listings]:
        if not isinstance(row, dict):
            continue

        raw_price = row.get("price")
        # The model must have copied the price from the page, not invented it.
        if not _appears_verbatim(raw_price, truncated):
            rejected += 1
            continue

        title = row.get("title")

        if mixed_feed:
            # Category gate. The model's is_property flag is only a hint;
            # the title is re-classified with the deterministic parser and
            # both must agree that this is the requested property type.
            if row.get("is_property") is False:
                rejected += 1
                continue
            detected = parsing.classify_property_type(title or "")
            if detected != property_type:
                rejected += 1
                continue

        # City gate. A wrong-city listing is worse than a missing one,
        # because it silently shifts the median.
        if require_city:
            stated = str(row.get("city") or "")
            location = str(row.get("location") or "")
            if require_city.lower() not in f"{stated} {location}".lower():
                rejected += 1
                continue

        # Area gate. Keyword search happily returns the neighbouring
        # phases and blocks of the same scheme.
        if require_area:
            location = str(row.get("location") or "")
            haystack = f"{location} {title or ''}"
            if not _mentions_area(area, haystack):
                rejected += 1
                continue

        kind = listing_kind
        if mixed_feed:
            kind = "rent" if row.get("is_rent") else "sale"
            if kind != listing_kind:
                rejected += 1
                continue

        price = parsing.parse_pkr(raw_price)
        if not parsing.is_sane_price(price, kind):
            rejected += 1
            continue

        size_marla = None
        raw_size = row.get("area_text")
        if raw_size and _appears_verbatim(raw_size, truncated):
            size_marla = parsing.parse_area_to_marla(raw_size)

        if title and not _appears_verbatim(title, truncated):
            title = None

        beds = row.get("beds")
        try:
            beds = int(beds) if beds is not None else None
            if beds is not None and not 0 < beds < 30:
                beds = None
        except (TypeError, ValueError):
            beds = None

        listings.append({
            "property_type": property_type,
            "listing_kind": kind,
            "area": area,
            "sub_location": row.get("location") if _appears_verbatim(
                row.get("location"), truncated) else None,
            "price": price,
            "size_marla": size_marla,
            "bedrooms": beds,
            "bathrooms": None,
            "title": parsing.clean_title(title),
            "source": source,
            "source_url": None,
            "listing_date": None,
            "is_active": True,
            "extracted_by": "ai",
        })

    logger.info(
        "AI extract %s: %d accepted, %d rejected as unverifiable",
        source, len(listings), rejected,
    )
    return listings
