"""
scoring.py - Investment Score model
============================================================
Turns market metrics into a 0–10 Investment Score.

MODEL (v2)
----------
    Score = Growth × 0.30
          + Yield  × 0.25
          + Demand × 0.25
          + Stability × 0.20

v1 used Growth 0.40 / Demand 0.30 / Stability 0.30 and had no
yield term, because rent was assumed to be a fixed 0.5–0.7% of
the sale price — a constant, which carries no information and
cannot differentiate one area from another.

The scraper now collects real asking rents from Zameen's rental
listings, so yield is measured rather than assumed and earns a
weight of its own. Measured DHA Phase 6 yields land near 4.3%
annually; the old assumption implied 6–8.4%, i.e. v1 overstated
rental returns by roughly half again.

Every sub-score is 0–10 and each returns the evidence behind it,
so the UI can show why a score is what it is instead of asking
the user to trust a number.
============================================================
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

WEIGHTS = {
    "growth": 0.30,
    "yield": 0.25,
    "demand": 0.25,
    "stability": 0.20,
}

# Confidence floor: below this many listings the sample is too thin
# to make strong claims, and the score is pulled toward neutral.
MIN_CONFIDENT_LISTINGS = 12


@dataclass
class SubScore:
    key: str
    label: str
    score: float
    weight: float
    detail: str
    is_estimated: bool = False

    def __post_init__(self) -> None:
        # Round once, here, so the API payload, the narrative bullets and
        # the CLI all quote an identical figure. Rounding at each call site
        # instead let a raw 5.9499 render as "5.9" in one place and "6.0"
        # in another for the same sub-score.
        self.score = round(float(self.score), 1)

    @property
    def weighted(self) -> float:
        return self.score * self.weight

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "score": self.score,
            "weight": round(self.weight * 100),
            "detail": self.detail,
            "is_estimated": self.is_estimated,
        }


@dataclass
class ScoreResult:
    total: float
    label: str
    color: str
    confidence: str
    sub_scores: list[SubScore] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "investment_score": round(self.total, 1),
            "score_label": self.label,
            "score_color": self.color,
            "confidence": self.confidence,
            "breakdown": [s.as_dict() for s in self.sub_scores],
        }


def _clamp(value: float, low: float = 0.0, high: float = 10.0) -> float:
    return max(low, min(high, value))


def _interpolate(value: float, points: list[tuple[float, float]]) -> float:
    """
    Piecewise-linear map from a raw metric to a 0–10 score.
    `points` is [(metric, score), ...] sorted ascending by metric.
    """
    if value <= points[0][0]:
        return points[0][1]
    if value >= points[-1][0]:
        return points[-1][1]

    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= value <= x1:
            if x1 == x0:
                return y1
            ratio = (value - x0) / (x1 - x0)
            return y0 + ratio * (y1 - y0)
    return points[-1][1]


# ============================================================
# SUB-SCORES
# ============================================================

def growth_score(price_history: list[dict]) -> tuple[SubScore, float]:
    """
    Scores 3-year-normalised price appreciation.

    Returns (SubScore, growth_pct). With fewer than two monthly
    snapshots there is no trend to measure, so this returns a
    neutral 5.0 flagged as estimated rather than inventing a number.
    """
    points = []
    for row in price_history or []:
        try:
            price = float(row.get("avg_price") or 0)
        except (TypeError, ValueError):
            continue
        month = row.get("recorded_month")
        if price > 0 and month:
            points.append((str(month), price))

    points.sort(key=lambda p: p[0])

    if len(points) < 2:
        return (
            SubScore(
                "growth", "Price Growth", 5.0, WEIGHTS["growth"],
                "Not enough price history yet — this area needs a few monthly "
                "snapshots before a trend can be measured. Scored neutral.",
                is_estimated=True,
            ),
            0.0,
        )

    first_price = points[0][1]
    last_price = points[-1][1]
    total_growth = ((last_price - first_price) / first_price) * 100

    # Normalise to a 3-year figure so short and long histories compare fairly.
    months = max(1.0, _months_between(points[0][0], points[-1][0]))
    growth_3yr = (total_growth / months) * 36 if months > 0 else total_growth
    # Cap extrapolation from very short windows — two months of data
    # should not imply a 400% three-year trend.
    if months < 6:
        growth_3yr = max(-40.0, min(40.0, growth_3yr))

    score = _interpolate(
        growth_3yr,
        [(-30, 0.5), (-10, 2.0), (0, 3.5), (10, 5.0), (20, 6.5), (35, 8.0), (50, 9.2), (70, 10.0)],
    )

    direction = "appreciation" if growth_3yr >= 0 else "correction"
    detail = (
        f"{growth_3yr:+.1f}% 3-year {direction}, from {len(points)} monthly "
        f"snapshots spanning {months:.0f} months."
    )
    return (
        SubScore("growth", "Price Growth", _clamp(score), WEIGHTS["growth"], detail),
        round(growth_3yr, 1),
    )


def yield_score(
    annual_yield_pct: float,
    rent_count: int,
    property_type: str,
) -> SubScore:
    """
    Scores gross rental yield.

    Karachi residential gross yields typically run 3–6%. Plots
    produce no rent at all, so they are scored neutral on this
    axis rather than zero — a plot is a capital-growth instrument,
    and zeroing 25% of its score would unfairly bury every plot.
    """
    if property_type == "Plot":
        return SubScore(
            "yield", "Rental Yield", 5.0, WEIGHTS["yield"],
            "Plots generate no rental income — this is a capital-appreciation "
            "play, so yield is scored neutral rather than zero.",
            is_estimated=True,
        )

    if rent_count == 0 or annual_yield_pct <= 0:
        return SubScore(
            "yield", "Rental Yield", 5.0, WEIGHTS["yield"],
            "No rental listings found for this area and type, so yield could "
            "not be measured. Scored neutral.",
            is_estimated=True,
        )

    score = _interpolate(
        annual_yield_pct,
        [(1.5, 1.0), (2.5, 3.0), (3.5, 5.0), (4.5, 6.8), (5.5, 8.2), (7.0, 9.5), (9.0, 10.0)],
    )

    # A yield computed from a handful of rentals is noisy; pull it
    # toward neutral in proportion to how thin the sample is.
    if rent_count < 5:
        score = 5.0 + (score - 5.0) * (rent_count / 5)

    detail = (
        f"{annual_yield_pct:.2f}% gross annual yield, measured from "
        f"{rent_count} live rental listing{'s' if rent_count != 1 else ''}."
    )
    return SubScore("yield", "Rental Yield", _clamp(score), WEIGHTS["yield"], detail)


def demand_score(market_total: int | None, sample_count: int, area: str) -> SubScore:
    """
    Scores market liquidity from the true number of listings in the
    market — Zameen's result heading — falling back to our sample
    size when the heading is unavailable.

    v1 scored the number of rows the scraper happened to fetch,
    which was capped by pagination and so measured the scraper
    rather than the market.
    """
    total = market_total if market_total and market_total > 0 else sample_count
    used_heading = bool(market_total and market_total > 0)

    score = _interpolate(
        total,
        [(0, 0.5), (5, 2.0), (20, 4.0), (60, 6.0), (150, 7.5), (400, 8.8), (900, 10.0)],
    )

    source = "site-reported market total" if used_heading else "listings we could sample"
    detail = f"{total:,} active listings ({source})."
    return SubScore(
        "demand", "Market Demand", _clamp(score), WEIGHTS["demand"], detail,
        is_estimated=not used_heading,
    )


def stability_score(price_history: list[dict], listings: list[dict]) -> SubScore:
    """
    Scores price predictability from two signals:
      1. Dispersion of current asking prices (coefficient of variation)
      2. Volatility of the monthly price history, when available

    A tight spread of asking prices means comparable properties are
    priced consistently, which makes valuation reliable.
    """
    components: list[float] = []
    notes: list[str] = []

    prices = []
    for listing in listings or []:
        try:
            price = float(listing.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0:
            prices.append(price)

    if len(prices) >= 4:
        mean = statistics.fmean(prices)
        if mean > 0:
            cv = statistics.pstdev(prices) / mean
            dispersion = _interpolate(
                cv, [(0.15, 9.5), (0.30, 8.0), (0.45, 6.5), (0.65, 5.0), (0.90, 3.5), (1.30, 2.0)]
            )
            components.append(dispersion)
            notes.append(f"asking-price spread {cv * 100:.0f}%")

    history_prices = []
    for row in price_history or []:
        try:
            price = float(row.get("avg_price") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0:
            history_prices.append(price)

    if len(history_prices) >= 3:
        mean = statistics.fmean(history_prices)
        if mean > 0:
            cv = statistics.pstdev(history_prices) / mean
            volatility = _interpolate(
                cv, [(0.03, 9.5), (0.08, 8.0), (0.15, 6.5), (0.25, 4.5), (0.40, 2.5)]
            )
            components.append(volatility)
            notes.append(f"month-to-month volatility {cv * 100:.0f}%")

    if not components:
        return SubScore(
            "stability", "Market Stability", 5.0, WEIGHTS["stability"],
            "Too few listings to measure price consistency. Scored neutral.",
            is_estimated=True,
        )

    score = statistics.fmean(components)
    return SubScore(
        "stability", "Market Stability", _clamp(score), WEIGHTS["stability"],
        "Based on " + " and ".join(notes) + ".",
    )


# ============================================================
# COMPOSITE
# ============================================================

def composite(sub_scores: list[SubScore], listing_count: int) -> ScoreResult:
    """
    Combines sub-scores into the headline number.

    Thin samples are shrunk toward 5.0 so an area with three
    listings cannot present a confident 9.1.
    """
    raw = sum(s.weighted for s in sub_scores)

    if listing_count < MIN_CONFIDENT_LISTINGS:
        shrink = max(0.35, listing_count / MIN_CONFIDENT_LISTINGS)
        raw = 5.0 + (raw - 5.0) * shrink

    total = _clamp(round(raw, 1), 1.0, 10.0)

    if listing_count >= 40:
        confidence = "high"
    elif listing_count >= MIN_CONFIDENT_LISTINGS:
        confidence = "medium"
    else:
        confidence = "low"

    return ScoreResult(
        total=total,
        label=score_label(total),
        color=score_color(total),
        confidence=confidence,
        sub_scores=sub_scores,
    )


def score_label(score: float) -> str:
    if score >= 8.5:
        return "Excellent"
    if score >= 7.0:
        return "Very Good"
    if score >= 5.5:
        return "Good"
    if score >= 4.0:
        return "Fair"
    if score >= 2.5:
        return "Below Average"
    return "Poor"


def score_color(score: float) -> str:
    """Score colours, tuned to sit alongside the warm neutral UI palette."""
    if score >= 8.0:
        return "#1a7f52"   # deep green
    if score >= 6.5:
        return "#5c8a3a"   # olive
    if score >= 5.0:
        return "#c67c1e"   # amber
    if score >= 3.5:
        return "#c2410c"   # burnt orange
    return "#b3261e"       # brick red


def _months_between(start_iso: str, end_iso: str) -> float:
    """Approximate month count between two ISO date strings."""
    from datetime import date

    def _parse(text: str) -> date:
        return date.fromisoformat(str(text)[:10])

    try:
        start, end = _parse(start_iso), _parse(end_iso)
    except ValueError:
        return 1.0
    return max(0.0, (end - start).days / 30.44)
