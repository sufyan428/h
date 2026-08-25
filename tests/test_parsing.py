"""Unit tests for scraper.parsing — the text-to-number layer."""

from datetime import date, timedelta

import pytest

from scraper import parsing


class TestParsePkr:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("22.5 Crore", 225_000_000),
            ("1 Crore", 10_000_000),
            ("6.5 Lakh", 650_000),
            ("95 Lakh", 9_500_000),
            ("PKR 95,000", 95_000),
            ("Rs. 1,20,000", 120_000),
            ("2 Arab", 2_000_000_000),
            ("50000", 50_000),
            (1_500_000, 1_500_000),
        ],
    )
    def test_parses_known_formats(self, raw, expected):
        assert parsing.parse_pkr(raw) == pytest.approx(expected)

    @pytest.mark.parametrize("raw", [None, "", "   ", "Call for price", 0, -5])
    def test_rejects_junk(self, raw):
        assert parsing.parse_pkr(raw) is None


class TestParseAreaToMarla:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("500 Sq. Yd.", 20.0),      # 25 sq yd per marla
            ("125 Sq. Yd.", 5.0),
            ("2 Kanal", 40.0),          # 20 marla per kanal
            ("10 Marla", 10.0),
            ("1800 Sq. Ft.", 8.0),      # 225 sq ft per marla
            ("1 Acre", 193.6),
            ("8", 8.0),                 # bare number means marla
        ],
    )
    def test_converts_units(self, raw, expected):
        assert parsing.parse_area_to_marla(raw) == pytest.approx(expected, rel=0.01)

    @pytest.mark.parametrize("raw", [None, "", "N/A", "0 Marla", "99999 Kanal"])
    def test_rejects_out_of_band(self, raw):
        assert parsing.parse_area_to_marla(raw) is None


class TestParseRelativeDate:
    def test_hours_ago_is_today(self):
        today = date(2026, 8, 22)
        assert parsing.parse_relative_date("Added: 5 hours ago", today) == today

    def test_weeks_ago(self):
        today = date(2026, 8, 22)
        assert parsing.parse_relative_date("3 weeks ago", today) == today - timedelta(days=21)

    def test_months_ago(self):
        today = date(2026, 8, 22)
        assert parsing.parse_relative_date("2 months ago", today) == today - timedelta(days=60)

    def test_yesterday(self):
        today = date(2026, 8, 22)
        assert parsing.parse_relative_date("Yesterday", today) == today - timedelta(days=1)

    def test_unknown_format_falls_back_to_today(self):
        today = date(2026, 8, 22)
        assert parsing.parse_relative_date("sometime", today) == today
        assert parsing.parse_relative_date(None, today) == today


class TestClassifyPropertyType:
    @pytest.mark.parametrize(
        "title,expected",
        [
            ("Beautiful Bungalow for sale", "House"),
            ("2 Bed Apartment in Clifton", "Flat"),
            ("500 Sq Yd Residential Plot", "Plot"),
            ("Luxury Villa with pool", "House"),
            ("Upper Portion for rent", "Flat"),
            ("Commercial Land available", "Plot"),
        ],
    )
    def test_classifies(self, title, expected):
        assert parsing.classify_property_type(title) == expected

    def test_plot_wins_over_substring_house(self):
        # "housing" contains "hous" — Plot must still win here.
        title = "5 Marla Plot in a gated housing scheme"
        assert parsing.classify_property_type(title) == "Plot"

    def test_returns_default_when_unknown(self):
        assert parsing.classify_property_type("Something else", "House") == "House"
        assert parsing.classify_property_type("") is None


class TestSanePrice:
    def test_accepts_realistic_sale_price(self):
        assert parsing.is_sane_price(50_000_000, "sale")

    def test_rejects_phone_number_sized_values(self):
        assert not parsing.is_sane_price(3_000, "sale")

    def test_rent_band_is_separate(self):
        assert parsing.is_sane_price(65_000, "rent")
        assert not parsing.is_sane_price(65_000, "sale")
        assert not parsing.is_sane_price(50_000_000, "rent")


class TestParseCountFromHeading:
    def test_extracts_market_size(self):
        assert parsing.parse_count_from_heading("565 Houses for Sale in DHA Phase 6") == 565

    def test_handles_thousands_separator(self):
        assert parsing.parse_count_from_heading("1,204 Properties for Rent") == 1204

    def test_returns_none_without_leading_count(self):
        assert parsing.parse_count_from_heading("Best Flats & Apartments for Sale") is None
        assert parsing.parse_count_from_heading(None) is None


class TestParseCountFromSummary:
    def test_extracts_total_from_summary_line(self):
        assert parsing.parse_count_from_summary("1 to 25 of 608 Flats") == 608

    def test_handles_thousands_separator(self):
        assert parsing.parse_count_from_summary("26 to 50 of 1,204 Houses") == 1204

    def test_returns_none_without_a_total(self):
        assert parsing.parse_count_from_summary("Showing all results") is None
        assert parsing.parse_count_from_summary(None) is None
