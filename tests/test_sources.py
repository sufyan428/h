"""
Tests for the multi-source layer: dedupe, portal config, and the
validation that keeps AI extraction honest.
"""


from ai import extract as ai_extract
from scraper import scraper
from scraper.sources import generic


class TestDedupe:
    def _row(self, **kw):
        row = {
            "property_type": "House", "listing_kind": "sale", "area": "Clifton",
            "price": 50_000_000, "size_marla": 10.0, "source": "zameen",
            "source_url": None,
        }
        row.update(kw)
        return row

    def test_identical_urls_collapse(self):
        rows = [self._row(source_url="u1"), self._row(source_url="u1")]
        unique, _ = scraper._dedupe(rows)
        assert len(unique) == 1

    def test_different_urls_are_kept(self):
        rows = [self._row(source_url="u1"), self._row(source_url="u2", price=90_000_000)]
        unique, _ = scraper._dedupe(rows)
        assert len(unique) == 2

    def test_same_property_across_sources_is_counted_once(self):
        # Same price and size on two portals is the same listing.
        rows = [
            self._row(source="zameen", source_url="z1"),
            self._row(source="olx", source_url="o1"),
        ]
        unique, cross = scraper._dedupe(rows)
        assert len(unique) == 1
        assert cross == 1
        assert "olx" in unique[0]["also_on"]

    def test_near_identical_prices_collapse(self):
        # Portals round differently; 0.1% apart is still one property.
        rows = [
            self._row(source="zameen", source_url="z1", price=50_000_000),
            self._row(source="olx", source_url="o1", price=50_010_000),
        ]
        unique, cross = scraper._dedupe(rows)
        assert len(unique) == 1
        assert cross == 1

    def test_sale_and_rent_never_collapse(self):
        rows = [
            self._row(listing_kind="sale", source_url="s"),
            self._row(listing_kind="rent", source_url="r"),
        ]
        unique, _ = scraper._dedupe(rows)
        assert len(unique) == 2


class TestPortalRegistry:
    def test_zameen_is_always_first(self):
        names = [name for name, _ in scraper._registry()]
        assert names[0] == "zameen"

    def test_background_only_portals_excluded_from_request_path(self):
        request_names = {n for n, _ in scraper._registry(background=False)}
        background_names = {n for n, _ in scraper._registry(background=True)}
        assert request_names <= background_names

        slow = {
            name for name, cfg in generic.PORTALS.items()
            if cfg.get("enabled") and cfg.get("background_only")
        }
        assert not (slow & request_names)

    def test_disabled_portal_returns_a_reason(self):
        result = generic.scrape_portal("graana", "Clifton", "House")
        assert result["ok"] is False
        assert result["reason"] == "disabled"

    def test_unknown_portal_is_handled(self):
        assert generic.scrape_portal("nope", "Clifton", "House")["reason"] == "unknown_portal"

    def test_every_portal_documents_why_it_is_off(self):
        for name, config in generic.PORTALS.items():
            if not config.get("enabled"):
                assert config.get("reason"), f"{name} is disabled without a reason"

    def test_url_templates_fill_type_and_area(self):
        url = generic._build_url(
            "https://x.test/q-{type}-for-sale-{slug}-karachi", "DHA Phase 6", "Flat"
        )
        assert url == "https://x.test/q-flat-for-sale-dha-phase-6-karachi"


class TestPriceSignalCounting:
    def test_counts_distinct_listing_prices(self):
        text = "Rs 2.5 Crore House Rs 90 Lakh Flat Rs 2.5 Crore Plot"
        assert generic.count_price_signals(text) == 2

    def test_ignores_filter_ranges(self):
        # OLX and ilaan render budget dropdowns that look like prices.
        text = "Budget 50 Lac - 1 Crore 1 Crore - 2 Crore 2 Crore - 3 Crore"
        assert generic.count_price_signals(text) == 0

    def test_empty_text(self):
        assert generic.count_price_signals("") == 0


class TestExtractionTrustModel:
    """The model may propose; only the page may confirm."""

    def test_verbatim_check_accepts_real_substring(self):
        page = "Beautiful house Rs 2.25 Crore in Clifton"
        assert ai_extract._appears_verbatim("Rs 2.25 Crore", page)

    def test_verbatim_check_is_whitespace_tolerant(self):
        assert ai_extract._appears_verbatim("Rs  2.25   Crore", "x Rs 2.25 Crore y")

    def test_verbatim_check_rejects_invented_value(self):
        page = "Beautiful house Rs 2.25 Crore in Clifton"
        assert not ai_extract._appears_verbatim("Rs 9.99 Crore", page)

    def test_verbatim_check_rejects_empty(self):
        assert not ai_extract._appears_verbatim(None, "anything")
        assert not ai_extract._appears_verbatim("", "anything")

    def test_page_text_strips_scripts_and_styles(self):
        html = "<html><head><style>.a{color:red}</style></head><body>" \
               "<script>var x=1</script><p>Rs 2 Crore</p></body></html>"
        text = ai_extract.page_text(html)
        assert "Rs 2 Crore" in text
        assert "color:red" not in text
        assert "var x" not in text

    def test_extract_returns_nothing_when_ai_is_off(self):
        # AI_ENABLED is False for the whole suite.
        assert ai_extract.extract("<p>Rs 2 Crore</p>", "Clifton", "House", "test") == []


class TestAreaGate:
    """Keyword feeds return neighbouring areas; they must not count."""

    def test_matches_the_requested_area(self):
        assert ai_extract._mentions_area("DHA Phase 6", "DHA Phase 6, Karachi")

    def test_rejects_a_neighbouring_phase(self):
        # The bug this guards: a Phase 6 search pulling in Phase 5/7/8
        # prices, which shifts the median for the area being scored.
        assert not ai_extract._mentions_area("DHA Phase 6", "DHA Phase 7, Karachi")
        assert not ai_extract._mentions_area("DHA Phase 6", "DHA Phase 5, Karachi")
        assert not ai_extract._mentions_area("DHA Phase 6", "DHA Phase 8, Karachi")

    def test_tolerates_punctuation_and_case(self):
        assert ai_extract._mentions_area("DHA Phase 6", "d.h.a phase-6, karachi")

    def test_treats_defence_as_dha(self):
        assert ai_extract._mentions_area("DHA Phase 6", "Defence Phase 6, Karachi")

    def test_empty_inputs_are_rejected(self):
        assert not ai_extract._mentions_area("", "DHA Phase 6")
        assert not ai_extract._mentions_area("DHA Phase 6", "")


class TestThreeSources:
    def test_two_bespoke_parsers_run_on_the_request_path(self):
        names = [name for name, _ in scraper._registry(background=False)]
        assert names == ["zameen", "hamariweb"]

    def test_all_three_sources_run_in_background(self):
        names = [name for name, _ in scraper._registry(background=True)]
        assert names == ["zameen", "hamariweb", "olx"]
