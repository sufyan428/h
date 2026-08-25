"""
locations.py - Zameen location catalogue for Karachi
============================================================
Zameen addresses every neighbourhood by a numeric location ID:

    /Houses_Property/Karachi_DHA_Phase_6-1483-1.html
                                          ^^^^ location ID

The previous version of this project hardcoded ~50 of these IDs.
Several had gone stale (Korangi was listed as 1485; the live ID is
255), which silently returned the wrong area's listings.

This module discovers the catalogue from Zameen's own Karachi index
pages and caches it to disk, so the map is self-healing. The bundled
snapshot in data/zameen_locations.json is used when the network is
unavailable.
============================================================
"""

from __future__ import annotations

import json
import logging
import re
import threading
from difflib import SequenceMatcher

from config import BASE_DIR
from scraper.http import fetch

logger = logging.getLogger(__name__)

CACHE_PATH = BASE_DIR / "data" / "zameen_locations.json"
KARACHI_ROOT_ID = "2"

# Index pages that list Karachi sub-locations.
_INDEX_URLS = [
    "https://www.zameen.com/Homes/Karachi-2-1.html",
    "https://www.zameen.com/Houses_Property/Karachi-2-1.html",
    "https://www.zameen.com/Flats_Apartments/Karachi-2-1.html",
    "https://www.zameen.com/Plots/Karachi-2-1.html",
]

_LOC_LINK_RE = re.compile(
    r"/(?:Homes|Houses_Property|Flats_Apartments|Plots|Residential_Plots|Rentals)"
    r"/(Karachi[^\"']*?)-(\d+)-1\.html"
)

_lock = threading.Lock()
_catalogue: dict[str, str] | None = None
# area name -> 0 for a top-level Karachi area, 1 for a sub-area.
_ranks: dict[str, int] = {}
CACHE_VERSION = 2


def _pretty_name(url_fragment: str) -> str:
    """'Karachi_D.H.A_DHA_Phase_6' -> 'DHA Phase 6'."""
    parts = url_fragment.split("_")
    if parts and parts[0] == "Karachi":
        parts = parts[1:]
    if not parts:
        return "Karachi"

    # Zameen nests parent areas in the slug ("D.H.A_DHA_Phase_6"); the
    # trailing segments are the specific area, so drop a leading parent
    # when the remainder already repeats it.
    name = " ".join(parts).replace(".", "").strip()
    name = re.sub(r"\s+", " ", name)

    # Collapse "DHA DHA Phase 6" -> "DHA Phase 6"
    words = name.split()
    deduped: list[str] = []
    for word in words:
        if deduped and deduped[-1].lower() == word.lower():
            continue
        deduped.append(word)
    name = " ".join(deduped)

    return name or "Karachi"


def _parse_index(html: str) -> dict[str, str]:
    """Extracts {area_name: location_id} from a Zameen listing page."""
    found: dict[str, str] = {}
    for fragment, loc_id in _LOC_LINK_RE.findall(html):
        if loc_id == KARACHI_ROOT_ID:
            continue
        name = _pretty_name(fragment)
        if name and name.lower() != "karachi":
            found.setdefault(name, loc_id)
    return found


def discover(depth: int = 1, max_children: int = 40) -> tuple[dict[str, str], dict[str, int]]:
    """
    Crawls Karachi index pages to build the location catalogue.

    Returns (locations, ranks) where rank 0 marks an area listed directly
    on Zameen's Karachi index — the well-known ones — and rank 1 marks a
    sub-area found by drilling into one of those pages.

    The rank exists to break ties during lookup. "gulshan" matches both
    "Gulshan E Iqbal" and "Gulshan E Rabia" equally on string similarity;
    rank lets the major area win instead of whichever happened to sort first.

    depth=1 also visits each top-level area page to pick up its sub-areas
    (DHA Defence -> DHA Phase 1..8), which is where the useful granularity lives.
    """
    catalogue: dict[str, str] = {}
    ranks: dict[str, int] = {}

    for url in _INDEX_URLS:
        html = fetch(url)
        if html:
            for name, loc_id in _parse_index(html).items():
                catalogue.setdefault(name, loc_id)
                ranks.setdefault(name, 0)

    if not catalogue:
        logger.warning("Location discovery found nothing — network blocked?")
        return catalogue, ranks

    if depth > 0:
        # Visit the largest areas to harvest their sub-locations.
        for name, loc_id in list(catalogue.items())[:max_children]:
            slug = name.replace(" ", "_")
            child_url = f"https://www.zameen.com/Homes/Karachi_{slug}-{loc_id}-1.html"
            html = fetch(child_url)
            if html:
                for child_name, child_id in _parse_index(html).items():
                    if catalogue.setdefault(child_name, child_id) == child_id:
                        ranks.setdefault(child_name, 1)

    logger.info("Discovered %d Karachi locations from Zameen", len(catalogue))
    return catalogue, ranks


def _load_cache() -> tuple[dict[str, str], dict[str, int]]:
    """
    Reads the cache file, accepting both the v2 format and the flat
    v1 {name: id} mapping written by earlier versions.
    """
    if not CACHE_PATH.exists():
        return {}, {}
    try:
        with CACHE_PATH.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read location cache: %s", exc)
        return {}, {}

    if isinstance(data, dict) and data.get("version") == CACHE_VERSION:
        entries = data.get("locations", {})
        catalogue = {str(k): str(v.get("id")) for k, v in entries.items() if v.get("id")}
        ranks = {str(k): int(v.get("rank", 1)) for k, v in entries.items()}
        return catalogue, ranks

    # v1 fallback: no ranks were recorded, so treat everything equally.
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}, {}
    return {}, {}


def save_cache(catalogue: dict[str, str], ranks: dict[str, int] | None = None) -> None:
    ranks = ranks or {}
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": CACHE_VERSION,
        "locations": {
            name: {"id": loc_id, "rank": ranks.get(name, 1)}
            for name, loc_id in sorted(catalogue.items())
        },
    }
    with CACHE_PATH.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    logger.info("Saved %d locations to %s", len(catalogue), CACHE_PATH)


def get_catalogue(refresh: bool = False) -> dict[str, str]:
    """Returns the cached catalogue, discovering it once if needed."""
    global _catalogue, _ranks
    with _lock:
        if _catalogue is not None and not refresh:
            return _catalogue

        if refresh:
            catalogue, ranks = {}, {}
        else:
            catalogue, ranks = _load_cache()

        if not catalogue:
            catalogue, ranks = discover()
            if catalogue:
                save_cache(catalogue, ranks)

        _catalogue = catalogue
        _ranks = ranks
        return _catalogue


def rank_of(area_name: str) -> int:
    """0 for a top-level Karachi area, 1 for a sub-area or unknown."""
    get_catalogue()
    return _ranks.get(area_name, 1)


def _normalise(text: str) -> str:
    """Aggressive normalisation for matching: 'DHA Phase-6' -> 'dhaphase6'."""
    text = str(text).lower()
    text = text.replace("defence", "dha").replace("d.h.a", "dha")
    text = re.sub(r"\b(block|phase|sector|scheme)\b", r"\1", text)
    return re.sub(r"[^a-z0-9]", "", text)


def resolve(area: str) -> tuple[str, str] | None:
    """
    Maps a user-supplied area name onto (location_id, canonical_name).

    Matching is progressively looser: exact -> normalised exact ->
    containment -> fuzzy ratio. Returns None if nothing scores above 0.72.
    """
    catalogue = get_catalogue()
    if not catalogue or not area:
        return None

    query = str(area).strip()

    # 1. Exact, case-insensitive
    for name, loc_id in catalogue.items():
        if name.lower() == query.lower():
            return loc_id, name

    # 2. Normalised exact
    query_norm = _normalise(query)
    normalised = {_normalise(name): (loc_id, name) for name, loc_id in catalogue.items()}
    if query_norm in normalised:
        return normalised[query_norm]

    # 3. Containment, in two directions with different tie-breaks.
    #
    #    a) A catalogue name inside the query: the user typed extra words
    #       ("5 bed bungalow dha phase 6"), so the LONGEST match wins —
    #       "DHA Phase 6" should beat the bare "DHA".
    #
    #    b) The query inside a catalogue name: the user was less specific
    #       than the catalogue ("bahria town"), so the SHORTEST match wins.
    #       Taking the longest here returned absurd results such as
    #       "Bahria Town Karachi Dolce Mall Signature Residency".
    inside_query = [
        (len(key), value) for key, value in normalised.items()
        if key and key in query_norm
    ]
    if inside_query:
        inside_query.sort(key=lambda item: item[0], reverse=True)
        return inside_query[0][1]

    #    Ties on length are broken by rank, so a bare "gulshan" prefers a
    #    top-level area over a sub-area, then case-insensitively by name for
    #    determinism. The lower() matters: a case-sensitive sort put
    #    "Gulshan E Rabia" ahead of "Gulshan e Iqbal" purely on byte order.
    contains_query = [
        (len(key), _ranks.get(value[1], 1), value[1].lower(), value)
        for key, value in normalised.items()
        if key and query_norm and query_norm in key
    ]
    if contains_query:
        contains_query.sort(key=lambda item: (item[0], item[1], item[2]))
        return contains_query[0][3]

    # 4. Fuzzy, with the same rank tie-break.
    scored = []
    for key, value in normalised.items():
        ratio = SequenceMatcher(None, query_norm, key).ratio()
        if ratio >= 0.72:
            scored.append((-round(ratio, 3), _ranks.get(value[1], 1), value[1].lower(), value))

    if scored:
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return scored[0][3]
    return None


def all_area_names() -> list[str]:
    """Sorted list of every known Karachi area name."""
    return sorted(get_catalogue().keys())
