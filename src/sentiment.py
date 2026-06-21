"""
Turns the raw analyst figures and news headlines from data_fetcher into
the two human-facing sections the dashboard shows: analyst sentiment, and
probable reasons for the recent price weakness.

Both are explicitly best-effort summaries of *available signals*, not a
verified causal explanation. No public data source can reliably tell you
the one true reason a stock dropped -- the goal here is useful context to
sanity-check a candidate, not a definitive answer.
"""
from __future__ import annotations

from src.models import StockMetrics

# Yahoo's recommendationMean convention: 1.0 = Strong Buy ... 5.0 = Strong Sell
_RATING_BANDS = (
    (1.5, "Strong Buy"),
    (2.5, "Buy"),
    (3.5, "Hold"),
    (4.5, "Sell"),
)

_NEGATIVE_KEYWORDS = (
    "downgrade", "miss", "misses", "lawsuit", "probe", "fraud", "decline",
    "weak", "cuts", "cut", "fall", "falls", "drop", "drops", "loss",
    "scandal", "investigation", "recall", "ban", "fine", "slump", "plunge",
    "concern", "warns", "warning", "layoff", "default",
)
_POSITIVE_KEYWORDS = (
    "upgrade", "beats", "beat", "surge", "rally", "growth", "strong",
    "expansion", "record", "wins", "win", "approval", "buyback", "dividend",
    "outperform", "raises", "raise", "bullish",
)


def analyst_sentiment_label(mean_rating: float | None) -> str:
    if mean_rating is None:
        return "No analyst coverage"
    for threshold, label in _RATING_BANDS:
        if mean_rating <= threshold:
            return label
    return "Strong Sell"


def analyst_summary(metrics: StockMetrics) -> str:
    """One-line human-readable summary for the per-stock detail panel."""
    label = analyst_sentiment_label(metrics.analyst_mean_rating)
    if metrics.analyst_mean_rating is None:
        return label

    parts = [f"{label} (avg score {metrics.analyst_mean_rating:.1f}/5"]
    if metrics.analyst_count:
        parts[0] += f", {metrics.analyst_count} analysts"
    parts[0] += ")"

    if metrics.target_mean_price and metrics.current_price:
        upside = (metrics.target_mean_price / metrics.current_price - 1) * 100
        direction = "upside" if upside >= 0 else "downside"
        parts.append(
            f"mean target \u20b9{metrics.target_mean_price:.0f} "
            f"({abs(upside):.0f}% {direction} from current price)"
        )
    return "; ".join(parts)


def probable_drop_reasons(metrics: StockMetrics) -> list[str]:
    """
    Best-effort: surfaces recent headlines that look negative by keyword
    match, plus a generic technical fallback. Always returns at least one
    line so the UI never shows a blank section.
    """
    reasons = []
    for headline in metrics.recent_headlines:
        lower = headline.lower()
        if any(kw in lower for kw in _NEGATIVE_KEYWORDS):
            reasons.append(headline)

    if not reasons and metrics.recent_headlines:
        reasons.append(
            "No clearly negative headlines in recent news -- the dip may be "
            "technical (sector rotation, profit-booking, a broad market move) "
            "rather than company-specific. Worth checking sector peers."
        )
    elif not metrics.recent_headlines:
        reasons.append("No recent news available for this stock via yfinance.")

    return reasons[:3]
