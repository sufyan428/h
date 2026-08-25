"""
nlq.py - Natural-language query parsing
============================================================
Turns "cheap flats in north karachi under 2 crore" into a
structured search: {area, property_type, max_price, ...}.

A deterministic parser runs first and handles the common cases —
property type keywords, "under X crore/lakh", bedroom counts, and
an area matched against the known Karachi location catalogue. The
model is consulted only for what the rules could not resolve, so
the feature keeps working with the AI layer switched off.
============================================================
"""

from __future__ import annotations

import logging
import re

from ai import client
from scraper import parsing

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You extract structured search filters from a property search \
phrase for Karachi, Pakistan.

Respond with ONLY a JSON object, no preamble and no code fence:
{
  "area": "<Karachi area name, or null>",
  "property_type": "House" | "Flat" | "Plot" | null,
  "max_price": <number in PKR, or null>,
  "min_price": <number in PKR, or null>,
  "bedrooms": <integer, or null>,
  "intent": "<one short phrase describing what the user wants>"
}

Notes:
- 1 Crore = 10000000 PKR. 1 Lakh = 100000 PKR.
- "flat", "apartment", "portion" mean Flat. "bungalow", "villa", "house" mean House. \
"plot", "land", "file" mean Plot.
- Return the area exactly as the user wrote it; do not correct spelling.
- Use null for anything not stated. Never guess a price that was not mentioned."""

_BUDGET_RE = re.compile(
    r"(?:under|below|less than|max|upto|up to|within|budget of)\s*"
    r"(?:pkr|rs\.?)?\s*([\d.,]+)\s*(crore|cr|lakh|lac|k|thousand|million)?",
    re.IGNORECASE,
)
_MIN_RE = re.compile(
    r"(?:above|over|more than|at least|starting from|min)\s*"
    r"(?:pkr|rs\.?)?\s*([\d.,]+)\s*(crore|cr|lakh|lac|k|thousand|million)?",
    re.IGNORECASE,
)
_BED_RE = re.compile(r"(\d+)\s*(?:bed|bedroom|bhk|bed-room)", re.IGNORECASE)

_STOPWORDS = {
    "cheap", "cheapest", "best", "good", "affordable", "expensive", "luxury",
    "in", "at", "near", "around", "for", "sale", "buy", "rent", "under",
    "below", "above", "over", "with", "a", "an", "the", "me", "show", "find",
    "karachi", "pakistan", "property", "properties", "investment", "invest",
    "house", "houses", "flat", "flats", "apartment", "apartments", "plot",
    "plots", "bungalow", "villa", "portion", "land", "crore", "lakh", "lac",
    "budget", "price", "prices", "bed", "beds", "bedroom", "bedrooms",
}


def _parse_amount(number_text: str, unit: str | None) -> float | None:
    try:
        value = float(str(number_text).replace(",", ""))
    except (ValueError, TypeError):
        return None
    if value <= 0:
        return None

    unit = (unit or "").lower()
    multipliers = {
        "crore": 10_000_000, "cr": 10_000_000,
        "lakh": 100_000, "lac": 100_000,
        "million": 1_000_000,
        "k": 1_000, "thousand": 1_000,
    }
    if unit in multipliers:
        return value * multipliers[unit]

    # A bare small number in a property context almost always means Crore.
    if value < 100:
        return value * 10_000_000
    return value


def rule_parse(query: str) -> dict:
    """Deterministic extraction. Always runs, never fails."""
    text = (query or "").strip()
    result: dict = {
        "area": None,
        "property_type": None,
        "max_price": None,
        "min_price": None,
        "bedrooms": None,
        "intent": None,
        "parsed_by": "rules",
    }
    if not text:
        return result

    result["property_type"] = parsing.classify_property_type(text)

    match = _BUDGET_RE.search(text)
    if match:
        result["max_price"] = _parse_amount(match.group(1), match.group(2))

    match = _MIN_RE.search(text)
    if match:
        result["min_price"] = _parse_amount(match.group(1), match.group(2))

    match = _BED_RE.search(text)
    if match:
        try:
            beds = int(match.group(1))
            result["bedrooms"] = beds if 0 < beds < 30 else None
        except ValueError:
            pass

    result["area"] = _guess_area(text)
    return result


def _guess_area(text: str) -> str | None:
    """
    Resolves an area by matching leftover words against the known
    Karachi location catalogue.
    """
    from scraper.locations import resolve

    # Try the whole phrase first — resolve() is fuzzy and will often nail it.
    direct = resolve(text)
    if direct:
        return direct[1]

    # Strip filler and retry on the remaining tokens.
    tokens = re.findall(r"[a-zA-Z0-9\-]+", text.lower())
    kept = [t for t in tokens if t not in _STOPWORDS and not t.isdigit()]
    if not kept:
        return None

    # Longest contiguous run first — "north nazimabad" should beat "north".
    for size in range(min(4, len(kept)), 0, -1):
        for start in range(len(kept) - size + 1):
            phrase = " ".join(kept[start : start + size])
            match = resolve(phrase)
            if match:
                return match[1]
    return None


def parse(query: str) -> dict:
    """
    Parses a natural-language property query.

    Rules run first; the model fills only the gaps they left, so a
    query the rules fully resolve costs nothing and never waits on
    the network.
    """
    result = rule_parse(query)

    fully_resolved = result["area"] and result["property_type"]
    if fully_resolved or not client.is_available():
        return result

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": query.strip()[:400]},
    ]
    parsed = client.complete_json(messages, temperature=0.1, max_tokens=1200)
    if not isinstance(parsed, dict):
        return result

    if not result["area"] and parsed.get("area"):
        from scraper.locations import resolve

        match = resolve(str(parsed["area"]))
        result["area"] = match[1] if match else str(parsed["area"]).strip()[:80]

    if not result["property_type"]:
        result["property_type"] = parsing.normalise_property_type(parsed.get("property_type"))

    for key in ("max_price", "min_price", "bedrooms"):
        if result[key] is None and parsed.get(key):
            try:
                value = float(parsed[key])
                result[key] = int(value) if key == "bedrooms" else value
            except (TypeError, ValueError):
                pass

    if parsed.get("intent"):
        result["intent"] = str(parsed["intent"]).strip()[:160]

    result["parsed_by"] = "rules+ai"
    return result
