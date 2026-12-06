"""
analysis.py - AI investment analyst
============================================================
Turns the computed metrics into a short analyst-style verdict.

Design rule: the model is given only numbers this app measured,
and is explicitly instructed not to introduce figures of its own.
Its job is interpretation, not data. The deterministic bullets from
processing/narrative.py are always present regardless of whether
this succeeds, so the page never depends on the model being up.
============================================================
"""

from __future__ import annotations

import logging

from ai import client

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a Karachi real-estate investment analyst writing for a \
retail buyer who is not a finance professional.

Rules you must follow:
- Use ONLY the figures provided in the user message. Never invent or recall \
prices, yields, growth rates, or area facts that are not given to you.
- If a metric is marked as unmeasured or neutral, say so plainly instead of \
guessing at it.
- Be concrete and direct. No hedging filler, no marketing language, no emoji, no em-dashes.
- Write in plain British English. Short sentences.
- You are describing asking prices from listings, not transaction prices. \
Do not claim to know what properties actually sold for.

Respond with ONLY a JSON object, no preamble and no code fence:
{
  "verdict": "<one sentence, max 25 words, the bottom line>",
  "suits": "<one sentence on which kind of buyer this fits>",
  "strengths": ["<short phrase>", "<short phrase>"],
  "risks": ["<short phrase>", "<short phrase>"],
  "watch": "<one sentence on the single most important thing to verify before buying>"
}"""


def _fmt(value, suffix: str = "") -> str:
    if value in (None, "", 0):
        return "not measured"
    return f"{value}{suffix}"


def build_prompt(result: dict) -> str:
    """Renders the measured metrics into a compact factual brief."""
    lines = [
        f"Area: {result['area']}, Karachi",
        f"Property type: {result['property_type']}",
        f"Investment score: {result['investment_score']}/10 ({result['score_label']}), "
        f"confidence {result['confidence']}",
        "",
        "Measured figures:",
        f"- Median asking price: {result.get('median_price_display', 'not measured')}",
        f"- Price per Marla: {result.get('price_per_marla_display', 'not measured')}",
        f"- Asking price range: {result.get('min_price_display')} to {result.get('max_price_display')}",
        f"- Sale listings analysed: {result.get('listing_count', 0)}",
        f"- Total listings on the market: {_fmt(result.get('market_total'))}",
    ]

    if result.get("rent_is_observed"):
        lines.append(
            f"- Median monthly rent: {result.get('monthly_rent_display')} "
            f"(from {result.get('rent_listing_count')} real rental listings)"
        )
        lines.append(f"- Gross annual rental yield: {result.get('annual_yield_pct')}%")
    else:
        lines.append("- Rental yield: not measured (no rental listings found)")

    if result.get("price_history_points", 0) >= 2:
        lines.append(f"- 3-year normalised price growth: {result.get('growth_pct_display')}")
    else:
        lines.append("- Price growth: not measured (insufficient price history)")

    lines.append("")
    lines.append("Score breakdown:")
    for item in result.get("breakdown", []):
        flag = " [neutral placeholder, not measured]" if item.get("is_estimated") else ""
        lines.append(
            f"- {item['label']}: {item['score']}/10 at {item['weight']}% weight{flag}: {item['detail']}"
        )

    return "\n".join(lines)


def analyse(result: dict) -> dict | None:
    """
    Produces the AI analyst block, or None when unavailable.

    Shape:
        {"verdict": str, "suits": str, "strengths": [str],
         "risks": [str], "watch": str, "model": str}
    """
    if not client.is_available() or not result.get("has_data"):
        return None

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_prompt(result)},
    ]

    parsed = client.complete_json(messages, temperature=0.25, max_tokens=2400)
    if not isinstance(parsed, dict):
        return None

    verdict = str(parsed.get("verdict") or "").strip()
    if not verdict:
        return None

    def _clean(text: str, limit: int = 400) -> str:
        return (
            str(text or "")
            .replace("\u2014", ", ")
            .replace("\u2013", " to ")
            .strip()[:limit]
        )

    def _string_list(value, limit: int = 4) -> list[str]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        cleaned = [_clean(v, 180) for v in value if _clean(v, 180)]
        return cleaned[:limit]

    from config import settings

    return {
        "verdict": _clean(verdict),
        "suits": _clean(parsed.get("suits")),
        "strengths": _string_list(parsed.get("strengths")),
        "risks": _string_list(parsed.get("risks")),
        "watch": _clean(parsed.get("watch")),
        "model": settings.openrouter_model,
    }
