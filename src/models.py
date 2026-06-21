"""
Shared data model. One StockMetrics record per ticker, populated in two
passes (technical fields from the bulk OHLCV pull, fundamental/analyst
fields from the per-ticker detail pull -- see data_fetcher.py), then
scored by scoring.py and filtered/ranked by screener.py.

Kept in its own module so data_fetcher.py, scoring.py, and screener.py can
all import it without circular-import issues.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class StockMetrics:
    ticker: str
    company_name: str | None = None
    sector: str | None = None
    current_price: float | None = None

    # --- technical (from the bulk OHLCV pull; cheap, runs on full universe) ---
    rsi: float | None = None
    volume_ratio: float | None = None              # today vs 20-day average
    volume_buildup_gradual: bool = False             # see indicators.is_gradual_volume_spike;
                                                       # a badge, not a gate
    fifty_two_week_high: float | None = None
    fifty_two_week_low: float | None = None
    pct_below_52w_high: float | None = None           # the "currently at a lower price" signal
    pct_above_52w_low: float | None = None
    recent_dates: list[str] = field(default_factory=list)      # last ~90 sessions, for sparkline
    recent_close: list[float] = field(default_factory=list)     # charts in the per-stock detail
    recent_volume: list[float] = field(default_factory=list)     # panel -- not used for scoring

    # --- fundamental (per-ticker call; runs on the whole universe in v2,
    #     since the full scan is now a deliberate manual once-a-day action) ---
    pe_ratio: float | None = None
    peg_ratio: float | None = None
    peg_is_estimated: bool = False     # True if yfinance didn't provide pegRatio
                                        # directly and this was computed as
                                        # trailingPE / quarterly-YoY-earnings-growth
    sales_growth_qoq_pct: float | None = None
    has_sales_data: bool = False

    # --- analyst sentiment ---
    analyst_mean_rating: float | None = None    # Yahoo convention: 1=Strong Buy .. 5=Strong Sell
    analyst_count: int | None = None
    target_mean_price: float | None = None
    analyst_upside_pct: float | None = None       # (target_mean_price / current_price - 1) * 100
    recent_headlines: list[str] = field(default_factory=list)

    # --- derived, filled in by scoring.py ---
    opportunity_score: float = 0.0
    bucket_scores: dict[str, float | None] = field(default_factory=dict)

    # --- bookkeeping ---
    fetch_error: str | None = None     # set if the per-ticker detail call failed entirely;
                                        # the stock still appears with whatever technical
                                        # data is available, just flagged in the UI
