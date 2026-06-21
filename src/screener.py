"""
The v2 pipeline: collect once, filter/sort instantly afterward.

This replaces v1's hard staged AND-gate pipeline (RSI<30 AND volume-spike
AND P/E<20 AND sales-growth>0, applied sequentially) which frequently
produced an empty result set -- that intersection is narrow, and once a
stock was cut at an early stage it was gone for good, even if it was a
near-miss worth seeing.

v2 separates two concerns:
  1. collect_universe() -- the expensive part. Pulls technical history for
     the whole universe (Stage A) then fundamentals/analyst/news for the
     whole universe (Stage B), and computes an Opportunity Score for every
     stock. Nothing is dropped here except stocks yfinance has no usable
     data for at all. Meant to be run once (a button click), not on a timer.
  2. apply_filters() -- the cheap part. Takes the already-collected list
     and a FilterParams, and returns the subset matching every active
     threshold, sorted by Opportunity Score. Runs in milliseconds against
     in-memory data, so a UI can call this on every slider movement.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import config
from src.data_fetcher import build_technical_metrics, fetch_all_details, fetch_bulk_history
from src.models import StockMetrics
from src.nifty500_list import fetch_nifty500_symbols
from src.scoring import compute_opportunity_score
from src.sentiment import analyst_summary, probable_drop_reasons

logger = logging.getLogger("screener.pipeline")


@dataclass
class FilterParams:
    """Every threshold here is a *display filter* over already-collected
    data, not a re-fetch trigger. Defaults are deliberately permissive
    (see config.py's *_DEFAULT_* values) so the out-of-the-box view isn't
    empty; tighten via the UI sliders as needed."""
    max_pe: float = config.PE_DEFAULT_MAX_FILTER
    max_peg: float = config.PEG_DEFAULT_MAX_FILTER
    max_rsi: float = config.RSI_DEFAULT_MAX_FILTER
    min_volume_ratio: float = config.VOLUME_DEFAULT_MIN_FILTER
    min_sales_growth_pct: float = config.SALES_GROWTH_DEFAULT_MIN_FILTER
    min_pct_below_52w_high: float = config.PULLBACK_DEFAULT_MIN_FILTER
    min_analyst_upside_pct: float = config.ANALYST_UPSIDE_DEFAULT_MIN_FILTER
    require_sales_data: bool = config.REQUIRE_SALES_DATA_DEFAULT
    require_gradual_volume_buildup: bool = False
    require_analyst_coverage: bool = False


@dataclass
class UniverseSnapshot:
    """The result of one full collect_universe() run: every stock with
    usable technical data (and fundamentals/analyst data layered on top
    where available), plus a funnel showing data availability at each
    stage -- not a pass/fail funnel anymore, just "how much data did we
    actually get," since v2 doesn't drop stocks for failing thresholds."""
    stocks: list[StockMetrics]
    funnel: dict[str, int]
    generated_at: float = field(default_factory=time.time)


def collect_universe(progress_callback=None) -> UniverseSnapshot:
    """
    Runs the full, expensive collection pass across the entire Nifty 500
    universe. `progress_callback(stage: str, done: int, total: int)` is
    called periodically so a UI can render a progress bar -- this
    typically takes several minutes (1 batched call per ~50 tickers for
    history, then 1 bounded-concurrency call per ticker for fundamentals).
    """
    funnel: dict[str, int] = {}

    symbols = fetch_nifty500_symbols()
    funnel["Nifty 500 universe"] = len(symbols)
    if progress_callback:
        progress_callback("Fetching price/volume history", 0, len(symbols))

    histories = fetch_bulk_history(symbols)
    funnel["Has price/volume history"] = len(histories)

    technical_metrics: list[StockMetrics] = []
    for ticker, df in histories.items():
        m = build_technical_metrics(ticker, df)
        if m is not None:
            technical_metrics.append(m)
    funnel["Enough history for RSI/volume/52w range"] = len(technical_metrics)

    if progress_callback:
        progress_callback("Fetching fundamentals & analyst data", 0, len(technical_metrics))

    def _wrapped_progress(done, total):
        if progress_callback:
            progress_callback("Fetching fundamentals & analyst data", done, total)

    enriched = fetch_all_details(technical_metrics, progress_callback=_wrapped_progress)
    funnel["Fundamentals/analyst data fetched OK"] = sum(1 for m in enriched if m.fetch_error is None)

    for m in enriched:
        m.opportunity_score, m.bucket_scores = compute_opportunity_score(m)

    enriched.sort(key=lambda m: m.opportunity_score, reverse=True)
    return UniverseSnapshot(stocks=enriched, funnel=funnel)


def _passes_filters(m: StockMetrics, f: FilterParams) -> bool:
    if m.pe_ratio is not None and m.pe_ratio > f.max_pe:
        return False
    if m.peg_ratio is not None and m.peg_ratio > f.max_peg:
        return False
    if m.rsi is not None and m.rsi > f.max_rsi:
        return False
    if m.volume_ratio is not None and m.volume_ratio < f.min_volume_ratio:
        return False
    if m.pct_below_52w_high is not None and m.pct_below_52w_high < f.min_pct_below_52w_high:
        return False
    if m.analyst_upside_pct is not None and m.analyst_upside_pct < f.min_analyst_upside_pct:
        return False

    if f.require_sales_data and not m.has_sales_data:
        return False
    if m.has_sales_data and m.sales_growth_qoq_pct is not None:
        if m.sales_growth_qoq_pct < f.min_sales_growth_pct:
            return False

    if f.require_gradual_volume_buildup and not m.volume_buildup_gradual:
        return False
    if f.require_analyst_coverage and m.analyst_mean_rating is None:
        return False

    return True


def apply_filters(stocks: list[StockMetrics], filters: FilterParams) -> list[StockMetrics]:
    """Instant, in-memory filtering + sorting -- safe to call on every UI
    interaction. Stocks are already sorted by Opportunity Score from
    collect_universe(); this just narrows the list."""
    return [m for m in stocks if _passes_filters(m, filters)]


def attach_sentiment_text(stocks: list[StockMetrics]) -> list[tuple[StockMetrics, str, list[str]]]:
    """Convenience for the UI/CLI: pairs each stock with its analyst
    summary string and probable-drop-reason list, computed on demand
    (cheap, no network -- pure text from already-fetched fields)."""
    return [(m, analyst_summary(m), probable_drop_reasons(m)) for m in stocks]
