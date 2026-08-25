"""Storage layer tests — SQLite backend and the db.py facade."""

from datetime import date


from database import db


class TestAreas:
    def test_upsert_and_list(self, store):
        db.upsert_areas([
            {"area_name": "DHA Phase 6", "is_popular": True},
            {"area_name": "Clifton"},
        ])
        areas = db.get_all_areas()
        assert "DHA Phase 6" in areas
        assert "Clifton" in areas

    def test_upsert_is_idempotent(self, store):
        db.upsert_areas([{"area_name": "Clifton"}])
        db.upsert_areas([{"area_name": "Clifton"}])
        assert db.get_all_areas().count("Clifton") == 1

    def test_exists_is_case_insensitive(self, store):
        db.upsert_areas([{"area_name": "DHA Phase 6"}])
        assert db.area_exists("dha phase 6")
        assert db.area_exists("DHA PHASE 6")
        assert not db.area_exists("Atlantis")

    def test_search_needs_two_characters(self, store):
        db.upsert_areas([{"area_name": "Clifton"}])
        assert db.search_areas("C") == []
        assert len(db.search_areas("Cli")) == 1


class TestListings:
    def test_insert_and_query(self, store, sample_listings):
        written = db.insert_listings(sample_listings)
        assert written == 20
        assert len(db.query_listings("DHA Phase 6", "House", "sale")) == 20

    def test_sale_and_rent_are_separate(self, store, sample_listings, sample_rentals):
        db.insert_listings(sample_listings + sample_rentals)
        assert len(db.query_listings("DHA Phase 6", "House", "sale")) == 20
        assert len(db.query_listings("DHA Phase 6", "House", "rent")) == 8

    def test_reinsert_same_url_does_not_duplicate(self, store, sample_listings):
        db.insert_listings(sample_listings)
        db.insert_listings(sample_listings)
        assert len(db.query_listings("DHA Phase 6", "House", "sale")) == 20

    def test_cleaning_normalises_and_rejects(self, store):
        rows = [
            # Parsed from strings, valid.
            {"property_type": "bungalow", "area": "Clifton", "price": "2.5 Crore",
             "size_marla": "500 Sq. Yd.", "source": "zameen", "source_url": "u1"},
            # Price is nonsense — must be dropped.
            {"property_type": "House", "area": "Clifton", "price": "call us",
             "source": "zameen", "source_url": "u2"},
            # No area — must be dropped.
            {"property_type": "House", "price": 5_000_000, "source": "zameen", "source_url": "u3"},
        ]
        assert db.insert_listings(rows) == 1

        stored = db.query_listings("Clifton", "House", "sale")
        assert len(stored) == 1
        assert stored[0]["price"] == 25_000_000
        assert stored[0]["size_marla"] == 20.0

    def test_data_age_is_none_when_never_scraped(self, store):
        assert db.data_age_hours("Nowhere", "House") is None

    def test_data_age_is_fresh_after_insert(self, store, sample_listings):
        db.insert_listings(sample_listings)
        age = db.data_age_hours("DHA Phase 6", "House")
        assert age is not None and age < 1


class TestPriceHistory:
    def test_upsert_then_read(self, store):
        db.upsert_price_history("DHA Phase 6", "House", 200_000_000, 20,
                                median_price=195_000_000, month=date(2026, 8, 1))
        history = db.get_price_history("DHA Phase 6", "House")
        assert len(history) == 1
        assert history[0]["avg_price"] == 200_000_000

    def test_same_month_updates_rather_than_duplicates(self, store):
        for price in (100_000_000, 150_000_000):
            db.upsert_price_history("Clifton", "Flat", price, 10, month=date(2026, 8, 1))
        history = db.get_price_history("Clifton", "Flat")
        assert len(history) == 1
        assert history[0]["avg_price"] == 150_000_000


class TestScoreCache:
    def _row(self, **overrides):
        row = {
            "area": "DHA Phase 6", "property_type": "House",
            "investment_score": 7.5, "listing_count": 40,
            "avg_price": 200_000_000, "payload": {"hello": "world"},
        }
        row.update(overrides)
        return row

    def test_save_then_read(self, store):
        assert db.save_investment_score(self._row())
        cached = db.get_cached_score("DHA Phase 6", "House")
        assert cached is not None
        assert cached["investment_score"] == 7.5
        assert cached["payload"] == {"hello": "world"}

    def test_zero_listing_cache_is_never_served(self, store):
        db.save_investment_score(self._row(listing_count=0))
        assert db.get_cached_score("DHA Phase 6", "House") is None

    def test_expired_cache_is_not_served(self, store):
        db.save_investment_score(self._row())
        assert db.get_cached_score("DHA Phase 6", "House", max_age_hours=0) is None

    def test_invalidate_removes_entry(self, store):
        db.save_investment_score(self._row())
        db.invalidate_score_cache("DHA Phase 6", "House")
        assert db.get_cached_score("DHA Phase 6", "House") is None

    def test_clear_empty_scores(self, store):
        db.save_investment_score(self._row(listing_count=0))
        db.save_investment_score(self._row(area="Clifton", listing_count=30))
        db.clear_empty_score_cache()
        assert db.get_cached_score("Clifton", "House") is not None


class TestHealth:
    def test_reports_sqlite(self, store):
        ok, detail = db.healthcheck()
        assert ok
        assert db.backend_name() == "sqlite"


class TestMarketTotalPersistence:
    def test_last_known_total_survives_cache_expiry(self, store):
        db.save_investment_score({
            "area": "Clifton", "property_type": "Flat",
            "investment_score": 6.1, "listing_count": 75, "market_total": 608,
        })
        # Even though the freshness check would reject this row, the market
        # size must still be recoverable for the demand sub-score.
        assert db.get_cached_score("Clifton", "Flat", max_age_hours=0) is None
        assert db.last_known_market_total("Clifton", "Flat") == 608

    def test_returns_none_when_never_recorded(self, store):
        assert db.last_known_market_total("Nowhere", "House") is None
