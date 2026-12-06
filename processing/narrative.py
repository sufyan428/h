"""
narrative.py - Human-readable score explanations
============================================================
Deterministic, rule-based bullet points derived from the metrics.
This is the always-available baseline; the optional AI analyst
layer in ai/analysis.py builds on top of it and never replaces it.

Every bullet cites a number that appears elsewhere in the payload,
so the explanation can always be checked against the data.
============================================================
"""

from __future__ import annotations

from processing import metrics

# Local market context. Kept small and factual — this is background
# colour for a reader, not part of the score.
AREA_CONTEXT = {
    "dha": "DHA: gated, well-serviced, and the most liquid resale market in Karachi.",
    "clifton": "Clifton: established elite address with a sea-proximity premium.",
    "bahria": "Bahria Town: master-planned with modern amenities; resale depends heavily on possession status.",
    "gulshan": "Gulshan-e-Iqbal: central, transit-friendly, with consistently strong rental demand.",
    "pechs": "PECHS: mature inner-city area with strong commercial adjacency.",
    "nazimabad": "Nazimabad: affordable entry point with steady end-user demand.",
    "malir": "Malir: airport-corridor location, largely driven by new development.",
    "korangi": "Korangi: industrial-adjacent, with affordable housing stock.",
    "scheme 33": "Scheme 33: fast-developing corridor, quality varies sharply between societies.",
    "gulistan": "Gulistan-e-Johar: dense mid-market area with heavy apartment supply.",
}

TYPE_CONTEXT = {
    "House": "Houses hold value best in gated areas and attract long-tenure family renters.",
    "Flat": "Flats trade liquidity and higher yield against slower capital appreciation.",
    "Plot": "Plots carry no holding income and depend entirely on capital appreciation and development timing.",
}


def build_explanation(
    area: str,
    property_type: str,
    result,
    stats: dict,
    rents: dict,
    annual_yield: float,
    growth_pct: float,
    market_total: int | None,
) -> list[str]:
    """Returns an ordered list of explanation bullets."""
    points: list[str] = []

    # --- Headline pricing ---
    median = stats.get("median_price") or 0
    if median:
        line = f"Median asking price is {metrics.format_price_display(median)}"
        if stats.get("median_price_per_marla"):
            line += f" ({metrics.format_price_display(stats['median_price_per_marla'])} per Marla)"
        line += f", from {stats['listing_count']} live listings."
        points.append(line)

    # --- Rent and yield ---
    if rents.get("rent_count"):
        points.append(
            f"Measured gross rental yield is {annual_yield:.2f}% a year, based on "
            f"{rents['rent_count']} actual rental listing"
            f"{'s' if rents['rent_count'] != 1 else ''} at a median of "
            f"{metrics.format_rent_display(rents['median_rent'])}."
        )
    elif property_type != "Plot":
        points.append(
            "No rental listings were found for this area and type, so yield could not "
            "be measured and is not being estimated."
        )

    # --- Each sub-score's own evidence ---
    for sub in result.sub_scores:
        points.append(f"{sub.label} ({sub.score:.1f}/10): {sub.detail}")

    # --- Market depth ---
    if market_total:
        if market_total >= 300:
            depth = "a deep, liquid market that is easy to enter and exit"
        elif market_total >= 80:
            depth = "reasonable liquidity"
        elif market_total >= 25:
            depth = "a thin market with longer expected selling times"
        else:
            depth = "a very thin market where pricing is harder to verify and exit may be slow"
        points.append(f"{market_total:,} listings are on the market here, indicating {depth}.")

    # --- Price spread as a negotiation signal ---
    if stats.get("min_price") and stats.get("max_price") and stats["min_price"] > 0:
        spread = stats["max_price"] / stats["min_price"]
        if spread >= 6:
            points.append(
                f"Asking prices range from {metrics.format_price_display(stats['min_price'])} to "
                f"{metrics.format_price_display(stats['max_price'])} (a {spread:.0f}x spread), so "
                "compare plot size and condition carefully before relying on the average."
            )

    # --- Confidence caveat ---
    if result.confidence == "low":
        points.append(
            f"Confidence is low: only {stats['listing_count']} listings were available, so this "
            "score has been pulled toward neutral and should be treated as indicative."
        )
    elif result.confidence == "high":
        points.append(
            f"Confidence is high: {stats['listing_count']} listings gave a solid sample for this market."
        )

    # --- Local context ---
    area_lower = area.lower()
    for needle, note in AREA_CONTEXT.items():
        if needle in area_lower:
            points.append(note)
            break

    if property_type in TYPE_CONTEXT:
        points.append(TYPE_CONTEXT[property_type])

    # --- Verdict ---
    points.append(_verdict(result.total, result.label))

    return points


def _verdict(score: float, label: str) -> str:
    if score >= 8.0:
        return (
            f"Overall {score}/10 ({label}): strong across growth, yield, and liquidity. "
            "A well-rounded position for most buyers."
        )
    if score >= 7.0:
        return (
            f"Overall {score}/10 ({label}): above-average fundamentals, with one or two "
            "softer metrics worth checking against your own goals."
        )
    if score >= 5.5:
        return (
            f"Overall {score}/10 ({label}): balanced risk and return. Reasonable, "
            "though not a standout versus higher-scoring Karachi areas."
        )
    if score >= 4.0:
        return (
            f"Overall {score}/10 ({label}): below average on the measured metrics. "
            "Worth comparing against nearby areas before committing."
        )
    return (
        f"Overall {score}/10 ({label}): weak on the measured metrics. Either the market is "
        "thin, prices are volatile, or returns are poor relative to alternatives."
    )
