"""
Tests for the hamariweb source parser and the HTTP payload guard.

Card fixtures mirror the live DOM exactly, so a site redesign shows up
here as a failure rather than as silently zero listings.
"""

from bs4 import BeautifulSoup

from scraper.sources import hamariweb

CARD = """
<div class="p_box">
  <div class="image"><a href="/houses/ultraluxe-bungalow_1456814"></a></div>
  <div class="content">
    <div class="title"><a href="/houses/ultraluxe-bungalow_1456814">
      ULTRALUXE 2-UNIT 500 SQ YD BUNGALOW FOR SALE, DHA PHASE 6</a></div>
    <div class="address">Khayaban-e-Shahbaz, DHA Phase 6 - Karachi</div>
    <ul><li>7</li><li>6</li><li>500 Sq. Yd.</li></ul>
    <div class="inline_btns">PKR 22.5 Crore More Detail</div>
  </div>
</div>
"""

NEIGHBOUR_CARD = CARD.replace("DHA Phase 6 - Karachi", "DHA Phase 7 - Karachi") \
                     .replace("DHA PHASE 6", "DHA PHASE 7")

JUNK_PRICE_CARD = CARD.replace("PKR 22.5 Crore", "Call for price")


def _card(html):
    return BeautifulSoup(html, "lxml").select_one(".p_box")


class TestCardParsing:
    def test_extracts_every_field(self):
        row = hamariweb._parse_card(_card(CARD), "DHA Phase 6", "House")
        assert row is not None
        assert row["price"] == 225_000_000
        assert row["size_marla"] == 20.0          # 500 sq yd / 25
        assert row["bedrooms"] == 7
        assert row["bathrooms"] == 6
        assert row["source"] == "hamariweb"
        assert row["listing_kind"] == "sale"
        assert row["source_url"].startswith("https://property.hamariweb.com/houses/")
        assert "DHA Phase 6" in row["sub_location"]

    def test_rejects_a_neighbouring_area(self):
        # The city page mixes areas; Phase 7 must not count toward Phase 6.
        assert hamariweb._parse_card(_card(NEIGHBOUR_CARD), "DHA Phase 6", "House") is None

    def test_rejects_unparseable_price(self):
        assert hamariweb._parse_card(_card(JUNK_PRICE_CARD), "DHA Phase 6", "House") is None

    def test_plot_card_without_bed_counts(self):
        html = CARD.replace("<ul><li>7</li><li>6</li><li>500 Sq. Yd.</li></ul>",
                            "<ul><li>10 Marla</li></ul>")
        row = hamariweb._parse_card(_card(html), "DHA Phase 6", "Plot")
        assert row["size_marla"] == 10.0
        assert row["bedrooms"] is None


class TestUrlBuilding:
    def test_area_page(self):
        assert hamariweb._page_url("houses", "dha-phase-6", 1) == \
            "https://property.hamariweb.com/houses/karachi/dha-phase-6"

    def test_city_page_when_no_area(self):
        assert hamariweb._page_url("flats", None, 1) == \
            "https://property.hamariweb.com/flats/karachi"

    def test_pagination(self):
        assert hamariweb._page_url("plots", "clifton", 3).endswith("?page=3")

    def test_type_paths_cover_every_type(self):
        assert set(hamariweb.TYPE_PATHS) == {"House", "Flat", "Plot"}

    def test_unknown_type_is_rejected(self):
        result = hamariweb.scrape("Clifton", "Castle")
        assert result["ok"] is False
        assert result["reason"] == "bad_type"


class TestSmallInt:
    def test_parses_plausible_counts(self):
        assert hamariweb._small_int("7") == 7

    def test_rejects_implausible_and_junk(self):
        assert hamariweb._small_int("0") is None
        assert hamariweb._small_int("500") is None
        assert hamariweb._small_int("Sq. Yd.") is None
        assert hamariweb._small_int(None) is None


class TestHttpPayloadGuard:
    """
    Regression: the guard rejected any page not starting with '<'.
    hamariweb serves a UTF-8 BOM before its doctype, so every page from
    a working source was thrown away as "binary".
    """

    def test_bom_prefixed_html_is_accepted(self):
        from scraper import http as scraper_http

        class FakeResponse:
            status_code = 200
            text = "\ufeff<!DOCTYPE html><html><body>ok</body></html>"

        class FakeSession:
            def get(self, *args, **kwargs):
                return FakeResponse()

        original_session = scraper_http.get_session
        original_throttle = scraper_http._throttle
        scraper_http.get_session = lambda: FakeSession()
        scraper_http._throttle = lambda: None
        try:
            result = scraper_http.fetch("https://example.test/")
        finally:
            scraper_http.get_session = original_session
            scraper_http._throttle = original_throttle

        assert result is not None
        assert result.startswith("<!DOCTYPE html>")

    def test_binary_payload_is_still_rejected(self):
        from scraper import http as scraper_http

        class FakeResponse:
            status_code = 200
            text = "\x1f\x8b\x08\x00garbage"

        class FakeSession:
            def get(self, *args, **kwargs):
                return FakeResponse()

        original_session = scraper_http.get_session
        original_throttle = scraper_http._throttle
        scraper_http.get_session = lambda: FakeSession()
        scraper_http._throttle = lambda: None
        try:
            assert scraper_http.fetch("https://example.test/") is None
        finally:
            scraper_http.get_session = original_session
            scraper_http._throttle = original_throttle
