"""
metrics.py - Statistical helpers for listing data
============================================================
Pure numeric functions over lists of listing dicts. No DB, no
network — unit tested in tests/test_metrics.py.
============================================================
"""

from __future__ import annotations

import statistics
from typing import Iterable

CRORE = 10_000_000
LAKH = 100_000


def _prices(listings: Iterable[dict]) -> list[float]:
    values = []
    for listing in listings or []:
        price = listing.get("price")
        try:
            price = float(price)
        except (TypeError, ValueError):
            continue
        if price > 0:
            values.append(price)
    return values


def remove_outliers(values: list[float], k: float = 1.5) -> list[float]:
    """
    Robust outlier trim. Property portals carry both placeholder listings
    ("PKR 1") and trophy assets that drag a mean far from what a buyer
    would actually pay, so the mean is always computed post-trim.

    Primary method is the IQR fence. When the interquartile range collapses
    to zero — which happens whenever most listings share a price, a common
    pattern in uniform plot markets — the fence degenerates to a single
    point and lets every outlier through. In that case we fall back to a
    median absolute deviation fence, which stays meaningful with a
    concentrated distribution.
    """
    if len(values) < 4:
        return list(values)

    ordered = sorted(values)
    q1 = statistics.quantiles(ordered, n=4)[0]
    q3 = statistics.quantiles(ordered, n=4)[2]
    iqr = q3 - q1

    if iqr > 0:
        low, high = q1 - k * iqr, q3 + k * iqr
    else:
        median = statistics.median(ordered)
        deviations = [abs(v - median) for v in ordered]
        mad = statistics.median(deviations)
        if mad > 0:
            # 1.4826 rescales MAD to be comparable with a standard deviation.
            spread = 1.4826 * mad * (k * 2)
            low, high = median - spread, median + spread
        else:
            # Every value in the bulk is identical: keep exactly those.
            low = high = median

    trimmed = [v for v in ordered if low <= v <= high]
    return trimmed or list(values)


def price_stats(listings: list[dict]) -> dict:
    """
    Summary price statistics for a set of listings.

    Median is reported alongside the mean because Karachi listing
    prices are strongly right-skewed; median is the more honest
    headline number and is what the UI leads with.
    """
    empty = {
        "avg_price": 0, "median_price": 0, "min_price": 0, "max_price": 0,
        "price_std": 0, "avg_price_per_marla": 0, "median_price_per_marla": 0,
        "listing_count": 0, "sized_count": 0,
    }

    values = _prices(listings)
    if not values:
        return empty

    trimmed = remove_outliers(values)

    per_marla = []
    for listing in listings:
        size = listing.get("size_marla")
        price = listing.get("price")
        try:
            size = float(size)
            price = float(price)
        except (TypeError, ValueError):
            continue
        if size > 0 and price > 0:
            per_marla.append(price / size)
    per_marla_trimmed = remove_outliers(per_marla) if per_marla else []

    return {
        "avg_price": round(statistics.fmean(trimmed)),
        "median_price": round(statistics.median(trimmed)),
        "min_price": round(min(trimmed)),
        "max_price": round(max(trimmed)),
        "price_std": round(statistics.pstdev(trimmed)) if len(trimmed) > 1 else 0,
        "avg_price_per_marla": round(statistics.fmean(per_marla_trimmed)) if per_marla_trimmed else 0,
        "median_price_per_marla": round(statistics.median(per_marla_trimmed)) if per_marla_trimmed else 0,
        "listing_count": len(values),
        "sized_count": len(per_marla),
    }


def rent_stats(rent_listings: list[dict]) -> dict:
    """Same summary over observed monthly rent listings."""
    stats = price_stats(rent_listings)
    return {
        "avg_rent": stats["avg_price"],
        "median_rent": stats["median_price"],
        "min_rent": stats["min_price"],
        "max_rent": stats["max_price"],
        "rent_count": stats["listing_count"],
        "median_rent_per_marla": stats["median_price_per_marla"],
    }


def gross_yield_pct(annual_rent: float, price: float) -> float:
    """Gross annual rental yield as a percentage of purchase price."""
    if not price or price <= 0 or not annual_rent or annual_rent <= 0:
        return 0.0
    return round((annual_rent / price) * 100, 2)


def format_price(price: float | None) -> str:
    """
    Formats PKR into Pakistani notation.

    >>> format_price(225000000)
    '22.5 Crore'
    >>> format_price(6500000)
    '65 Lakh'
    """
    if not price or price <= 0:
        return "N/A"

    if price >= CRORE:
        value = price / CRORE
        text = f"{value:.2f}".rstrip("0").rstrip(".")
        return f"{text} Crore"
    if price >= LAKH:
        value = price / LAKH
        text = f"{value:.1f}".rstrip("0").rstrip(".")
        return f"{text} Lakh"
    return f"{int(price):,}"


def format_price_display(price: float | None) -> str:
    """format_price with an explicit PKR suffix, for headline figures."""
    formatted = format_price(price)
    return formatted if formatted == "N/A" else f"{formatted} PKR"


def format_rent_display(rent: float | None) -> str:
    if not rent or rent <= 0:
        return "N/A"
    return f"{format_price(rent)} PKR/month"


def format_area(marla: float | None) -> str:
    """Renders Marla, switching to Kanal above 20 for readability."""
    if not marla or marla <= 0:
        return "N/A"
    if marla >= 20:
        kanal = marla / 20
        text = f"{kanal:.2f}".rstrip("0").rstrip(".")
        return f"{text} Kanal"
    text = f"{marla:.2f}".rstrip("0").rstrip(".")
    return f"{text} Marla"
