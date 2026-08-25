"""
Tests for area-name resolution.

These use a hand-built catalogue rather than the live one, so they stay
deterministic regardless of what Zameen currently lists.
"""

import pytest

from scraper import locations


@pytest.fixture()
def catalogue(monkeypatch):
    """Installs a fixed catalogue with known ranks."""
    entries = {
        "Clifton": ("5", 0),
        "Clifton Block 4": ("1452", 1),
        "DHA Defence": ("3", 0),
        "DHA Phase 6": ("1483", 1),
        "Gulshan e Iqbal": ("233", 0),
        "Gulshan E Rabia": ("999", 0),
        "Bahria Town Karachi": ("8298", 0),
        "Bahria Town Karachi Dolce Mall Signature Residency": ("9999", 1),
        "North Nazimabad": ("11", 0),
    }
    monkeypatch.setattr(locations, "_catalogue", {k: v[0] for k, v in entries.items()})
    monkeypatch.setattr(locations, "_ranks", {k: v[1] for k, v in entries.items()})
    return entries


class TestResolve:
    def test_exact_match(self, catalogue):
        assert locations.resolve("DHA Phase 6")[1] == "DHA Phase 6"

    def test_is_case_insensitive(self, catalogue):
        assert locations.resolve("dha phase 6")[1] == "DHA Phase 6"
        assert locations.resolve("DHA PHASE 6")[1] == "DHA Phase 6"

    def test_extra_words_in_query_pick_the_longest_match(self, catalogue):
        # "5 bed bungalow dha phase 6" must beat the bare "DHA Defence".
        assert locations.resolve("5 bed bungalow dha phase 6")[1] == "DHA Phase 6"

    def test_vague_query_picks_the_shortest_match(self, catalogue):
        # Regression: this used to return the longest containing name,
        # "Bahria Town Karachi Dolce Mall Signature Residency".
        assert locations.resolve("bahria town")[1] == "Bahria Town Karachi"

    def test_tie_prefers_top_level_area_case_insensitively(self, catalogue):
        # Regression: a case-sensitive sort put "Gulshan E Rabia" ahead of
        # "Gulshan e Iqbal" purely because uppercase E sorts before lowercase e.
        assert locations.resolve("gulshan")[1] == "Gulshan e Iqbal"

    def test_sub_area_still_resolvable(self, catalogue):
        assert locations.resolve("clifton block 4")[1] == "Clifton Block 4"

    def test_bare_parent_resolves_to_parent(self, catalogue):
        assert locations.resolve("clifton")[1] == "Clifton"

    def test_defence_is_an_alias_for_dha(self, catalogue):
        assert locations.resolve("defence phase 6")[1] == "DHA Phase 6"

    def test_unknown_returns_none(self, catalogue):
        assert locations.resolve("Zzzznowhere") is None
        assert locations.resolve("") is None

    def test_resolution_is_deterministic(self, catalogue):
        results = {locations.resolve("gulshan")[1] for _ in range(20)}
        assert len(results) == 1


class TestCanonicalArea:
    def test_normalises_user_spelling(self, catalogue):
        from processing.processing import canonical_area

        # Regression: the raw string used to be stored verbatim, so
        # "clifton block 4" and "Clifton Block 4" became separate markets.
        assert canonical_area("clifton block 4") == "Clifton Block 4"
        assert canonical_area("CLIFTON BLOCK 4") == "Clifton Block 4"

    def test_passes_unknown_through_unchanged(self, catalogue):
        from processing.processing import canonical_area

        assert canonical_area("Zzzznowhere") == "Zzzznowhere"


class TestCacheFormat:
    def test_reads_v2_format(self, tmp_path, monkeypatch):
        import json

        path = tmp_path / "loc.json"
        path.write_text(json.dumps({
            "version": 2,
            "locations": {"Clifton": {"id": "5", "rank": 0}},
        }), encoding="utf-8")
        monkeypatch.setattr(locations, "CACHE_PATH", path)

        catalogue, ranks = locations._load_cache()
        assert catalogue == {"Clifton": "5"}
        assert ranks == {"Clifton": 0}

    def test_reads_legacy_v1_format(self, tmp_path, monkeypatch):
        import json

        path = tmp_path / "loc.json"
        path.write_text(json.dumps({"Clifton": "5"}), encoding="utf-8")
        monkeypatch.setattr(locations, "CACHE_PATH", path)

        catalogue, ranks = locations._load_cache()
        assert catalogue == {"Clifton": "5"}
        assert ranks == {}

    def test_missing_file_is_not_an_error(self, tmp_path, monkeypatch):
        monkeypatch.setattr(locations, "CACHE_PATH", tmp_path / "nope.json")
        assert locations._load_cache() == ({}, {})
