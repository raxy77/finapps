"""
The composite "Opportunity Score" engine.

This is the core of the v2 redesign: instead of hard-gating stocks out of
the result set (v1's approach, which made the final list frequently
empty), every stock gets a 0-1 score per metric, metrics are averaged into
4 buckets (valuation, growth, technical, analyst), and buckets are averaged
into one overall score. Missing data points are skipped and the remaining
weights renormalized to sum back to 1.0, rather than punishing a stock for
a field yfinance simply doesn't have.

Nothing here decides "in vs out" -- filtering by threshold (e.g. "PEG below
2") is a separate, instant, client-side step applied to the already-scored
data (see screener.py: apply_filters / app.py's sidebar sliders).
"""
from __future__ import annotations

import config
from src.models import StockMetrics


def _clip01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _weighted_avg(components: dict[str, float | None], weights: dict[str, float]) -> float | None:
    """For averaging *sub*-components within one bucket (e.g. P/E and PEG
    within "valuation"). Renormalizes over whatever isn't None -- this is
    fine here because PE and PEG are two measurements of the same kind of
    evidence (valuation), so "we only have one of two related signals" is
    a reasonable case to lean on the one we've got. Returns None only if
    every component is missing."""
    present = {k: v for k, v in components.items() if v is not None}
    if not present:
        return None
    total_weight = sum(weights[k] for k in present)
    if total_weight <= 0:
        return None
    return sum(present[k] * weights[k] for k in present) / total_weight


def _weighted_avg_neutral_fallback(
    components: dict[str, float | None], weights: dict[str, float], neutral: float = 0.5,
) -> float:
    """For averaging the 4 TOP-LEVEL buckets (valuation/growth/technical/
    analyst) into the overall score. Deliberately does NOT renormalize
    over present buckets -- unlike sub-components, these are different
    *kinds* of evidence (cheapness vs growth vs momentum vs analyst
    opinion), so a stock with zero fundamental or analyst data shouldn't
    have its score determined entirely by technicals just because that's
    all that's available. A missing bucket instead contributes a neutral
    0.5 ("no opinion either way") at its normal weight, so data-complete
    stocks aren't systematically out-ranked by data-sparse ones with one
    extreme reading."""
    total = 0.0
    for key, weight in weights.items():
        value = components.get(key)
        total += weight * (value if value is not None else neutral)
    return total


def pe_score(pe: float | None) -> float | None:
    if pe is None or pe <= 0:
        return None  # loss-making / no earnings -- not scoreable as "cheap"
    return _clip01((config.PE_SOFT_CAP - pe) / config.PE_SOFT_CAP)


def peg_score(peg: float | None) -> float | None:
    if peg is None or peg <= 0:
        return None
    return _clip01((config.PEG_SOFT_CAP - peg) / config.PEG_SOFT_CAP)


def growth_score(sales_growth_qoq_pct: float | None) -> float | None:
    if sales_growth_qoq_pct is None:
        return None
    return _clip01(sales_growth_qoq_pct / config.SALES_GROWTH_SOFT_CAP)


def rsi_score(rsi: float | None) -> float | None:
    if rsi is None:
        return None
    return _clip01((config.RSI_SOFT_CAP - rsi) / config.RSI_SOFT_CAP)


def volume_score(volume_ratio: float | None) -> float | None:
    if volume_ratio is None:
        return None
    return _clip01((volume_ratio - 1) / (config.VOLUME_SOFT_CAP_RATIO - 1))


def pullback_score(pct_below_high: float | None) -> float | None:
    if pct_below_high is None:
        return None
    return _clip01(pct_below_high / config.PULLBACK_SOFT_CAP_PCT)


def analyst_rating_score(mean_rating: float | None) -> float | None:
    if mean_rating is None:
        return None
    # Yahoo convention: 1.0 = Strong Buy ... 5.0 = Strong Sell
    return _clip01((5.0 - mean_rating) / 4.0)


def analyst_upside_score(upside_pct: float | None) -> float | None:
    if upside_pct is None:
        return None
    return _clip01(upside_pct / config.ANALYST_UPSIDE_SOFT_CAP_PCT)


def compute_opportunity_score(metrics: StockMetrics) -> tuple[float, dict[str, float | None]]:
    """
    Returns (overall_score, bucket_scores) where overall_score is in
    [0, 1] (higher = more attractive on this composite) and bucket_scores
    has one entry per top-level bucket (valuation/growth/technical/analyst),
    each either a float in [0,1] or None if that whole bucket had no data.
    """
    valuation = _weighted_avg(
        {"pe": pe_score(metrics.pe_ratio), "peg": peg_score(metrics.peg_ratio)},
        config.VALUATION_SUB_WEIGHTS,
    )
    growth = growth_score(metrics.sales_growth_qoq_pct)
    technical = _weighted_avg(
        {
            "rsi": rsi_score(metrics.rsi),
            "volume": volume_score(metrics.volume_ratio),
            "pullback": pullback_score(metrics.pct_below_52w_high),
        },
        config.TECHNICAL_SUB_WEIGHTS,
    )
    analyst = _weighted_avg(
        {
            "rating": analyst_rating_score(metrics.analyst_mean_rating),
            "upside": analyst_upside_score(metrics.analyst_upside_pct),
        },
        config.ANALYST_SUB_WEIGHTS,
    )

    buckets = {"valuation": valuation, "growth": growth, "technical": technical, "analyst": analyst}
    overall = _weighted_avg_neutral_fallback(buckets, config.SCORE_BUCKET_WEIGHTS)
    return overall, buckets
