"""Unit tests for the metrics and scoring model."""

import pytest

from processing import metrics, scoring


def listings(prices, sizes=None):
    """Builds minimal listing dicts for the functions under test."""
    sizes = sizes or [None] * len(prices)
    return [{"price": p, "size_marla": s} for p, s in zip(prices, sizes)]


class TestPriceStats:
    def test_empty_input_returns_zeros(self):
        stats = metrics.price_stats([])
        assert stats["avg_price"] == 0
        assert stats["listing_count"] == 0

    def test_median_and_mean(self):
        stats = metrics.price_stats(listings([10, 20, 30, 40]))
        assert stats["median_price"] == 25
        assert stats["listing_count"] == 4

    def test_outlier_is_trimmed_from_mean(self):
        # One absurd listing must not drag the mean.
        normal = [10_000_000] * 10
        stats = metrics.price_stats(listings(normal + [900_000_000]))
        assert stats["avg_price"] == pytest.approx(10_000_000, rel=0.05)
        # listing_count still reports every row we saw.
        assert stats["listing_count"] == 11

    def test_price_per_marla_uses_only_sized_listings(self):
        stats = metrics.price_stats(
            listings([20_000_000, 40_000_000, 30_000_000], [10, 20, None])
        )
        assert stats["sized_count"] == 2
        assert stats["median_price_per_marla"] == pytest.approx(2_000_000)


class TestFormatting:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (225_000_000, "22.5 Crore"),
            (10_000_000, "1 Crore"),
            (6_500_000, "65 Lakh"),
            (95_000, "95,000"),
            (0, "N/A"),
            (None, "N/A"),
        ],
    )
    def test_format_price(self, value, expected):
        assert metrics.format_price(value) == expected

    def test_format_area_switches_to_kanal(self):
        assert metrics.format_area(10) == "10 Marla"
        assert metrics.format_area(40) == "2 Kanal"
        assert metrics.format_area(None) == "N/A"


class TestGrossYield:
    def test_computes_percentage(self):
        assert metrics.gross_yield_pct(1_200_000, 30_000_000) == pytest.approx(4.0)

    def test_zero_price_is_safe(self):
        assert metrics.gross_yield_pct(100_000, 0) == 0.0


class TestGrowthScore:
    def test_neutral_and_flagged_without_history(self):
        sub, growth = scoring.growth_score([])
        assert sub.score == 5.0
        assert sub.is_estimated is True
        assert growth == 0.0

    def test_positive_growth_scores_above_neutral(self):
        history = [
            {"recorded_month": "2023-08-01", "avg_price": 10_000_000},
            {"recorded_month": "2026-08-01", "avg_price": 15_000_000},
        ]
        sub, growth = scoring.growth_score(history)
        assert growth > 40
        assert sub.score > 7.5
        assert sub.is_estimated is False

    def test_short_window_extrapolation_is_capped(self):
        # Two months of 30% growth must not imply a 540% three-year trend.
        history = [
            {"recorded_month": "2026-06-01", "avg_price": 10_000_000},
            {"recorded_month": "2026-08-01", "avg_price": 13_000_000},
        ]
        _, growth = scoring.growth_score(history)
        assert growth <= 40.0

    def test_decline_scores_low(self):
        history = [
            {"recorded_month": "2023-08-01", "avg_price": 20_000_000},
            {"recorded_month": "2026-08-01", "avg_price": 14_000_000},
        ]
        sub, growth = scoring.growth_score(history)
        assert growth < 0
        assert sub.score < 4.0


class TestYieldScore:
    def test_plot_is_neutral_not_zero(self):
        sub = scoring.yield_score(0, 0, "Plot")
        assert sub.score == 5.0
        assert sub.is_estimated is True

    def test_unmeasured_yield_is_neutral(self):
        sub = scoring.yield_score(0, 0, "House")
        assert sub.score == 5.0
        assert sub.is_estimated is True

    def test_high_yield_scores_well(self):
        sub = scoring.yield_score(7.0, 20, "Flat")
        assert sub.score > 9.0
        assert sub.is_estimated is False

    def test_thin_rent_sample_is_pulled_toward_neutral(self):
        many = scoring.yield_score(7.0, 20, "Flat").score
        few = scoring.yield_score(7.0, 2, "Flat").score
        assert 5.0 < few < many


class TestDemandScore:
    def test_uses_market_total_when_available(self):
        sub = scoring.demand_score(565, 75, "DHA Phase 6")
        assert sub.score > 8.5
        assert sub.is_estimated is False
        assert "565" in sub.detail

    def test_falls_back_to_sample_and_flags_it(self):
        sub = scoring.demand_score(None, 12, "Somewhere")
        assert sub.is_estimated is True
        assert sub.score < 5.0

    def test_thin_market_scores_low(self):
        assert scoring.demand_score(3, 3, "Somewhere").score < 2.5


class TestStabilityScore:
    def test_neutral_without_enough_data(self):
        sub = scoring.stability_score([], [])
        assert sub.score == 5.0
        assert sub.is_estimated is True

    def test_tight_spread_scores_higher_than_wide(self):
        tight = scoring.stability_score([], listings([100, 102, 98, 101, 99]))
        wide = scoring.stability_score([], listings([10, 200, 45, 900, 5]))
        assert tight.score > wide.score


class TestComposite:
    def _subs(self, value=8.0):
        return [
            scoring.SubScore("growth", "Price Growth", value, 0.30, ""),
            scoring.SubScore("yield", "Rental Yield", value, 0.25, ""),
            scoring.SubScore("demand", "Market Demand", value, 0.25, ""),
            scoring.SubScore("stability", "Market Stability", value, 0.20, ""),
        ]

    def test_weights_sum_to_one(self):
        assert sum(scoring.WEIGHTS.values()) == pytest.approx(1.0)

    def test_large_sample_keeps_full_score(self):
        result = scoring.composite(self._subs(8.0), listing_count=80)
        assert result.total == pytest.approx(8.0, abs=0.1)
        assert result.confidence == "high"

    def test_thin_sample_is_shrunk_toward_neutral(self):
        result = scoring.composite(self._subs(9.0), listing_count=2)
        assert result.total < 9.0
        assert result.total > 5.0
        assert result.confidence == "low"

    def test_score_is_clamped_to_range(self):
        assert scoring.composite(self._subs(10.0), 100).total <= 10.0
        assert scoring.composite(self._subs(0.0), 100).total >= 1.0

    @pytest.mark.parametrize(
        "score,label",
        [(9.0, "Excellent"), (7.5, "Very Good"), (6.0, "Good"),
         (4.5, "Fair"), (3.0, "Below Average"), (1.5, "Poor")],
    )
    def test_labels(self, score, label):
        assert scoring.score_label(score) == label
