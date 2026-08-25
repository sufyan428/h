"""
enrich.py - Listing title enrichment
============================================================
Scraped titles carry details the structured fields miss:

    "ULTRALUXE SIGNATURE LIVING: PROPER 2-UNIT 500 SQ YD
     BUNGALOW FOR SALE ON KHAYABAN-E-SHAHBAZ, DHA PHASE 6"

That tells us the size (500 sq yd), that it is a bungalow, that it
is a two-unit property, and the exact street — none of which is in
the listing's own size/type columns when those come back empty.

A regex pass extracts the reliable parts (size, unit count, obvious
condition keywords). The model is used only in batch, and only to
label condition and standout features, which resist clean regexing.
Enrichment is strictly additive: it never overwrites a value the
scraper already captured.
============================================================
"""

from __future__ import annotations

import logging
import re

from ai import client
from scraper import parsing

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You label Pakistani property listing titles.

For each numbered title, return one object with:
  "i": <the number given>,
  "condition": "new" | "renovated" | "used" | "under_construction" | null,
  "features": [<up to 3 short lowercase keywords, e.g. "corner", "west open", \
"basement", "furnished", "park facing">]

Rules:
- Use null for condition when the title does not clearly state it.
- Only list features that literally appear in the title. Never infer.
- A feature is a SELLING POINT of the property: aspect, position, or amenity.
  Good: "corner", "west open", "park facing", "basement", "furnished",
  "servant quarter", "sea facing", "main road", "gated".
- NOT features: the property type ("bungalow", "flat"), the size
  ("500 sq yd", "10 marla"), the unit count, the area name, or marketing
  adjectives ("luxury", "ultraluxe", "beautiful"). Return an empty list
  rather than padding it with these.
- Respond with ONLY a JSON array, no preamble and no code fence."""

_SIZE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(sq\.?\s*(?:yd|yard|ft|feet)s?|marla|kanal|yards?)",
    re.IGNORECASE,
)
_UNITS_RE = re.compile(r"(\d+)\s*[-\s]?unit", re.IGNORECASE)

_CONDITION_PATTERNS = [
    ("new", ("brand new", "newly built", "fresh construction", "new construction")),
    ("renovated", ("renovated", "refurbished", "upgraded")),
    ("under_construction", ("under construction", "grey structure", "gray structure")),
    ("used", ("used", "well maintained", "well-maintained", "maintained")),
]

_FEATURE_KEYWORDS = (
    "corner", "west open", "park facing", "main road", "furnished",
    "basement", "servant quarter", "double storey", "single storey",
    "gated", "sea facing", "boulevard", "possession",
)


def rule_enrich(title: str) -> dict:
    """Deterministic extraction from one title. Always available."""
    result: dict = {
        "size_marla": None,
        "units": None,
        "condition": None,
        "features": [],
        "property_type": None,
    }
    if not title:
        return result

    lowered = title.lower()

    match = _SIZE_RE.search(title)
    if match:
        result["size_marla"] = parsing.parse_area_to_marla(f"{match.group(1)} {match.group(2)}")

    match = _UNITS_RE.search(title)
    if match:
        try:
            units = int(match.group(1))
            result["units"] = units if 0 < units < 20 else None
        except ValueError:
            pass

    for condition, needles in _CONDITION_PATTERNS:
        if any(needle in lowered for needle in needles):
            result["condition"] = condition
            break

    result["features"] = [kw for kw in _FEATURE_KEYWORDS if kw in lowered][:3]
    result["property_type"] = parsing.classify_property_type(title)
    return result


def enrich_listings(listings: list[dict], use_ai: bool = True, ai_batch: int = 25) -> list[dict]:
    """
    Enriches listings in place and returns them.

    Fills `size_marla` when the scraper found none, and adds
    `condition`, `features` and `units`. Existing values are never
    overwritten.
    """
    if not listings:
        return listings

    for listing in listings:
        extracted = rule_enrich(listing.get("title", ""))
        if listing.get("size_marla") in (None, 0) and extracted["size_marla"]:
            listing["size_marla"] = extracted["size_marla"]
            listing["size_from_title"] = True
        if extracted["units"]:
            listing["units"] = extracted["units"]
        if extracted["condition"]:
            listing["condition"] = extracted["condition"]
        if extracted["features"]:
            listing["features"] = extracted["features"]

    if not use_ai or not client.is_available():
        return listings

    # Only ask the model about listings the rules could not label.
    unlabelled = [
        (index, listing)
        for index, listing in enumerate(listings)
        if not listing.get("condition") and listing.get("title")
    ][:ai_batch]

    if not unlabelled:
        return listings

    numbered = "\n".join(
        f"{index}. {listing['title'][:160]}" for index, listing in unlabelled
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": numbered},
    ]

    parsed = client.complete_json(messages, temperature=0.1, max_tokens=3000)
    if not isinstance(parsed, list):
        return listings

    by_index = {index: listing for index, listing in unlabelled}
    valid_conditions = {"new", "renovated", "used", "under_construction"}

    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("i"))
        except (TypeError, ValueError):
            continue

        listing = by_index.get(index)
        if listing is None:
            continue

        condition = item.get("condition")
        if condition in valid_conditions and not listing.get("condition"):
            listing["condition"] = condition
            listing["condition_from_ai"] = True

        features = item.get("features")
        if isinstance(features, list) and not listing.get("features"):
            listing["features"] = [str(f).strip().lower()[:30] for f in features if str(f).strip()][:3]

    return listings


def summarise_enrichment(listings: list[dict]) -> dict:
    """Aggregate counts used by the UI to describe the sample."""
    conditions: dict[str, int] = {}
    features: dict[str, int] = {}
    recovered_sizes = 0

    for listing in listings or []:
        condition = listing.get("condition")
        if condition:
            conditions[condition] = conditions.get(condition, 0) + 1
        for feature in listing.get("features") or []:
            features[feature] = features.get(feature, 0) + 1
        if listing.get("size_from_title"):
            recovered_sizes += 1

    top_features = sorted(features.items(), key=lambda kv: kv[1], reverse=True)[:6]
    return {
        "conditions": conditions,
        "top_features": [{"name": name, "count": count} for name, count in top_features],
        "sizes_recovered_from_titles": recovered_sizes,
    }
