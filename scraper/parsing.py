"""
parsing.py - Text parsing primitives for scraped property data
============================================================
Pure functions, no network, no state. Everything here is unit
tested in tests/test_parsing.py.

Pakistani real estate uses local units that need normalising:
  Price:  "2.25 Crore" / "95 Lakh" / "1,20,000"
  Area:   "500 Sq. Yd." / "10 Marla" / "2 Kanal" / "1800 Sq. Ft."
  Date:   "Added: 5 hours ago" / "Added: 3 weeks ago"
============================================================
"""

from __future__ import annotations

import re
from datetime import date, timedelta

# --- Unit constants -------------------------------------------------
# Standard Pakistani conversions. 1 Marla = 225 sq ft = 25 sq yd.
SQFT_PER_MARLA = 225.0
SQYD_PER_MARLA = 25.0
MARLA_PER_KANAL = 20.0
SQFT_PER_ACRE = 43560.0

CRORE = 10_000_000
LAKH = 100_000
ARAB = 1_000_000_000

_MULTIPLIERS = {
    "arab": ARAB,
    "crore": CRORE,
    "cr": CRORE,
    "karor": CRORE,
    "lakh": LAKH,
    "lac": LAKH,
    "lakhs": LAKH,
    "thousand": 1_000,
    "k": 1_000,
}

# Prices outside this band are almost always parse errors (phone numbers,
# listing IDs, sq ft values) rather than genuine Karachi property prices.
MIN_SANE_PRICE = 200_000          # 2 Lakh
MAX_SANE_PRICE = 50_000_000_000   # 5000 Crore

MIN_SANE_RENT = 3_000
MAX_SANE_RENT = 10_000_000


def parse_pkr(value) -> float | None:
    """
    Parses a Pakistani price string into a float number of PKR.

    >>> parse_pkr("22.5 Crore")
    225000000.0
    >>> parse_pkr("6.5 Lakh")
    650000.0
    >>> parse_pkr("PKR 95,000")
    95000.0
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None

    text = str(value).strip().lower()
    if not text:
        return None

    # Strip currency markers and separators
    text = text.replace("pkr", " ").replace("rs.", " ").replace("rs", " ")
    text = text.replace(",", "").replace("−", "-").strip()

    match = re.search(r"(-?\d+(?:\.\d+)?)\s*([a-z.]*)", text)
    if not match:
        return None

    try:
        number = float(match.group(1))
    except ValueError:
        return None

    unit = match.group(2).replace(".", "").strip()
    multiplier = _MULTIPLIERS.get(unit, 1)
    result = number * multiplier

    return result if result > 0 else None


def parse_area_to_marla(value) -> float | None:
    """
    Parses an area string into Marla.

    >>> parse_area_to_marla("500 Sq. Yd.")
    20.0
    >>> parse_area_to_marla("2 Kanal")
    40.0
    >>> parse_area_to_marla("1800 Sq. Ft.")
    8.0
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None

    text = str(value).strip().lower().replace(",", "")
    if not text:
        return None

    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return None

    try:
        number = float(match.group(1))
    except ValueError:
        return None
    if number <= 0:
        return None

    # Order matters: check the more specific units first.
    if "kanal" in text:
        marla = number * MARLA_PER_KANAL
    elif "marla" in text:
        marla = number
    elif "acre" in text:
        marla = (number * SQFT_PER_ACRE) / SQFT_PER_MARLA
    elif "yd" in text or "yard" in text:
        marla = number / SQYD_PER_MARLA
    elif "ft" in text or "feet" in text or "sqft" in text:
        marla = number / SQFT_PER_MARLA
    elif "sq. m" in text or "sqm" in text or "meter" in text:
        marla = (number * 10.7639) / SQFT_PER_MARLA
    else:
        # Bare number — assume Marla, the most common bare unit on PK portals.
        marla = number

    marla = round(marla, 2)
    # Sanity band: below 0.5 Marla or above 4000 Marla (200 Kanal) is a parse error.
    if marla < 0.5 or marla > 4000:
        return None
    return marla


_REL_DATE_UNITS = {
    "second": 0,
    "minute": 0,
    "hour": 0,
    "day": 1,
    "week": 7,
    "month": 30,
    "year": 365,
}


def parse_relative_date(text, today: date | None = None) -> date:
    """
    Parses Zameen-style relative dates: "Added: 5 hours ago", "3 weeks ago".
    Falls back to today when the format is unrecognised.
    """
    today = today or date.today()
    if not text:
        return today

    lowered = str(text).lower()

    if "just now" in lowered or "today" in lowered:
        return today
    if "yesterday" in lowered:
        return today - timedelta(days=1)

    match = re.search(r"(\d+)\s*(second|minute|hour|day|week|month|year)", lowered)
    if not match:
        return today

    amount = int(match.group(1))
    days_each = _REL_DATE_UNITS.get(match.group(2), 0)
    return today - timedelta(days=amount * days_each)


_TYPE_PATTERNS = [
    ("Plot", (
        "plot", "plots", "residential land", "commercial land", " land ",
        "agricultural", "farm house land",
    )),
    ("Flat", (
        "flat", "apartment", "appartment", "studio", "penthouse", "pent house",
        "portion", "floor for", "duplex",
    )),
    ("House", (
        "house", "bungalow", "banglow", "villa", "kothi", "farm house",
        "town house", "townhouse", "residence",
    )),
]


def classify_property_type(text: str, default: str | None = None) -> str | None:
    """
    Infers House / Flat / Plot from a listing title.

    Plot is checked first because "5 marla plot in a housing scheme" contains
    "hous" — a naive House check would win incorrectly.
    """
    if not text:
        return default

    lowered = f" {str(text).lower()} "
    for prop_type, needles in _TYPE_PATTERNS:
        if any(needle in lowered for needle in needles):
            return prop_type
    return default


def normalise_property_type(value) -> str | None:
    """Maps loose type strings onto the canonical House / Flat / Plot values."""
    if not value:
        return None
    text = str(value).strip().lower()
    canonical = {"house": "House", "flat": "Flat", "plot": "Plot"}
    if text in canonical:
        return canonical[text]
    return classify_property_type(text)


def is_sane_price(price: float | None, listing_kind: str = "sale") -> bool:
    """Rejects prices that are certainly parse noise."""
    if price is None or price <= 0:
        return False
    if listing_kind == "rent":
        return MIN_SANE_RENT <= price <= MAX_SANE_RENT
    return MIN_SANE_PRICE <= price <= MAX_SANE_PRICE


def parse_count_from_heading(text) -> int | None:
    """
    Zameen page headings carry the true market size, e.g.
    "565 Houses for Sale in DHA Phase 6" -> 565.

    This is far more accurate than counting the listings on one page.
    Some category pages use a marketing heading with no number at all
    ("Best Flats & Apartments for Sale in Clifton") — for those, see
    parse_count_from_summary.
    """
    if not text:
        return None
    match = re.match(r"\s*([\d,]+)\s+\D", str(text))
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return None


def parse_count_from_summary(text) -> int | None:
    """
    Reads the market size from Zameen's results summary line, e.g.
    "1 to 25 of 608 Flats" -> 608.

    This is the reliable fallback for category pages whose heading is a
    marketing string rather than a count, which is the case for flats
    and for some plot categories.
    """
    if not text:
        return None
    match = re.search(r"\bof\s+([\d,]+)\b", str(text), re.IGNORECASE)
    if not match:
        return None
    try:
        value = int(match.group(1).replace(",", ""))
    except ValueError:
        return None
    return value if value > 0 else None


def slugify_area(area: str) -> str:
    """Turns 'DHA Phase 6' into 'dha-phase-6' for URL building."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(area).lower()).strip("-")
    return slug


def clean_title(text) -> str:
    """Collapses whitespace and trims a scraped title to a sane length."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()[:300]
