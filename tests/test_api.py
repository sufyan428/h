"""
API and end-to-end pipeline tests.

These run entirely offline: SCRAPE_ON_MISS is disabled in conftest and
data is inserted directly, so no test touches Zameen or OpenRouter.
"""

import pytest

from database import db


@pytest.fixture()
def seeded(store, sample_listings, sample_rentals):
    db.upsert_areas([{"area_name": "DHA Phase 6", "is_popular": True}])
    db.insert_listings(sample_listings + sample_rentals)
    return store


class TestHealthEndpoint:
    def test_reports_healthy(self, client):
        response = client.get("/api/health")
        assert response.status_code == 200
        body = response.get_json()
        assert body["status"] == "healthy"
        assert body["storage"]["backend"] == "sqlite"
        assert body["ai"]["configured"] is False


class TestPages:
    def test_home_renders(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert b"Marla" in response.data
        assert b"area-input" in response.data

    def test_brand_mark_is_inlined(self, client):
        # The logo is inline SVG, so it must not cost an extra request
        # and must render even before the stylesheet loads.
        response = client.get("/")
        assert b"logo-mark" in response.data
        assert b"<svg" in response.data

    def test_about_renders(self, client):
        # This route 500'd in the previous version: it rendered an
        # about.html template that did not exist.
        response = client.get("/about")
        assert response.status_code == 200
        assert b"Methodology" in response.data

    def test_unknown_page_is_404_not_500(self, client):
        assert client.get("/does-not-exist").status_code == 404

    def test_security_headers_present(self, client):
        response = client.get("/")
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert "Content-Security-Policy" in response.headers


class TestAreasEndpoints:
    def test_lists_areas(self, client, store):
        db.upsert_areas([{"area_name": "Clifton"}, {"area_name": "DHA Phase 6"}])
        body = client.get("/api/areas").get_json()
        assert body["count"] == 2

    def test_autocomplete(self, client, store):
        db.upsert_areas([{"area_name": "DHA Phase 6"}])
        body = client.get("/api/areas/search?q=dha").get_json()
        assert body["count"] == 1

    def test_autocomplete_ignores_one_character(self, client, store):
        assert client.get("/api/areas/search?q=d").get_json()["results"] == []


class TestSearchEndpoint:
    def test_returns_full_analysis(self, client, seeded):
        response = client.post("/api/search", json={
            "area": "DHA Phase 6", "property_type": "House"
        })
        assert response.status_code == 200
        body = response.get_json()

        assert body["has_data"] is True
        assert 1.0 <= body["investment_score"] <= 10.0
        assert body["listing_count"] == 20
        assert len(body["breakdown"]) == 4
        assert body["explanation_points"]

        # Rent came from real rental rows, so yield must be measured.
        assert body["rent_is_observed"] is True
        assert body["annual_yield_pct"] > 0

    def test_breakdown_weights_sum_to_100(self, client, seeded):
        body = client.post("/api/search", json={
            "area": "DHA Phase 6", "property_type": "House"
        }).get_json()
        assert sum(item["weight"] for item in body["breakdown"]) == 100

    def test_chart_data_is_present(self, client, seeded):
        body = client.post("/api/search", json={
            "area": "DHA Phase 6", "property_type": "House"
        }).get_json()
        charts = body["chart_data"]
        assert len(charts["radar"]) == 4
        assert len(charts["bars"]) == 4
        assert isinstance(charts["distribution"], list)

    def test_second_call_is_served_from_cache(self, client, seeded):
        client.post("/api/search", json={"area": "DHA Phase 6", "property_type": "House"})
        body = client.post("/api/search", json={
            "area": "DHA Phase 6", "property_type": "House"
        }).get_json()
        assert body.get("from_cache") is True

    @pytest.mark.parametrize("payload", [
        {},
        {"area": ""},
        {"area": "DHA Phase 6", "property_type": "Castle"},
        {"area": "   "},
    ])
    def test_rejects_bad_input(self, client, seeded, payload):
        response = client.post("/api/search", json=payload)
        assert response.status_code == 400
        assert response.get_json()["error"] == "invalid_request"

    def test_no_data_area_returns_structured_response(self, client, store):
        db.upsert_areas([{"area_name": "Empty Area"}])
        response = client.post("/api/search", json={
            "area": "Empty Area", "property_type": "House"
        })
        body = response.get_json()
        assert body["has_data"] is False
        assert "message" in body

    def test_malformed_json_does_not_500(self, client, seeded):
        response = client.post("/api/search", data="not json",
                               content_type="application/json")
        assert response.status_code == 400


class TestAiEndpointsDegradeGracefully:
    def test_analysis_reports_unavailable_when_ai_off(self, client, seeded):
        response = client.post("/api/analysis", json={
            "area": "DHA Phase 6", "property_type": "House"
        })
        assert response.status_code == 200
        assert response.get_json()["available"] is False

    def test_nl_search_works_without_ai(self, client, seeded):
        # Rule-based parsing must resolve this with the model switched off.
        response = client.post("/api/nl-search", json={
            "query": "flats in DHA Phase 6 under 3 crore"
        })
        body = response.get_json()
        assert body["understood"] is True
        assert body["property_type"] == "Flat"
        assert body["parsed"]["max_price"] == 30_000_000
        assert body["parsed"]["parsed_by"] == "rules"

    def test_nl_search_requires_a_query(self, client, seeded):
        assert client.post("/api/nl-search", json={}).status_code == 400


class TestCompareEndpoint:
    def test_compares_two_areas(self, client, seeded, sample_listings):
        clifton = [
            dict(row, area="Clifton", source_url=f"https://example.test/c/{i}")
            for i, row in enumerate(sample_listings)
        ]
        db.upsert_areas([{"area_name": "Clifton"}])
        db.insert_listings(clifton)

        response = client.post("/api/compare", json={
            "areas": ["DHA Phase 6", "Clifton"], "property_type": "House"
        })
        assert response.status_code == 200
        assert response.get_json()["count"] == 2

    @pytest.mark.parametrize("areas", [["one"], [], ["a", "b", "c", "d", "e"]])
    def test_rejects_wrong_area_count(self, client, seeded, areas):
        response = client.post("/api/compare", json={
            "areas": areas, "property_type": "House"
        })
        assert response.status_code == 400


class TestRefreshEndpoint:
    def test_queues_a_refresh(self, client, seeded, monkeypatch):
        from processing import processing

        monkeypatch.setattr(processing, "queue_refresh", lambda *a, **k: True)
        response = client.post("/api/refresh", json={
            "area": "DHA Phase 6", "property_type": "House"
        })
        assert response.status_code == 202


class TestBackgroundRefreshPreservesMarketTotal:
    """
    Regression: a background refresh used to delete the cached score row,
    which is also where the market total lived. Market size is only
    observable while scraping, so the next request fell back to counting
    our own sample and quietly lowered the demand score.
    """

    def test_recompute_keeps_market_total(self, store, sample_listings, sample_rentals):
        from processing import processing

        db.upsert_areas([{"area_name": "DHA Phase 6"}])
        db.insert_listings(sample_listings + sample_rentals)

        processing._recompute_and_store("DHA Phase 6", "House", market_total=565)

        cached = db.get_cached_score("DHA Phase 6", "House")
        assert cached is not None
        assert int(cached["market_total"]) == 565
        assert db.last_known_market_total("DHA Phase 6", "House") == 565

    def test_recompute_falls_back_to_last_known_total(self, store, sample_listings):
        from processing import processing

        db.upsert_areas([{"area_name": "DHA Phase 6"}])
        db.insert_listings(sample_listings)

        processing._recompute_and_store("DHA Phase 6", "House", market_total=565)
        # A later refresh that could not read the total must not lose it.
        processing._recompute_and_store("DHA Phase 6", "House", market_total=None)

        assert db.last_known_market_total("DHA Phase 6", "House") == 565

    def test_recompute_with_no_listings_clears_the_cache(self, store):
        from processing import processing

        db.upsert_areas([{"area_name": "Empty Area"}])
        processing._recompute_and_store("Empty Area", "House", market_total=10)
        assert db.get_cached_score("Empty Area", "House") is None


class TestComparePageAndModels:
    def test_rankings_and_compare_render(self, client):
        assert client.get("/rankings").status_code == 200
        res = client.get("/compare")
        assert res.status_code == 200
        assert b"Compare Karachi areas" in res.data

    def test_retired_model_names_remap_to_live_models(self, monkeypatch):
        from config import _model
        monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "openai/gpt-oss-20b:free")
        monkeypatch.setenv("OPENROUTER_EXTRACT_MODEL", "nvidia/nemotron-nano-9b-v2:free")
        assert _model("OPENROUTER_FALLBACK_MODEL", "fallback") == "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        assert _model("OPENROUTER_EXTRACT_MODEL", "extract") == "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
