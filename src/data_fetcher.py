"""
All yfinance access funnels through this module so rate-limit safety
(batching, pacing, retries, concurrency limits) lives in exactly one place.

v2 architecture: every stock in the universe gets fully enriched (no more
"only enrich the small shortlist that survived hard gates" -- see
CLAUDE.md for why that changed). Two passes:
  - fetch_bulk_history(): batched OHLCV history for all tickers, used to
    populate the technical fields on StockMetrics.
  - fetch_all_details(): per-ticker fundamentals/analyst/news calls for
    the WHOLE universe, run through a small bounded thread pool (not
    unlimited concurrency) so this stays safe to run against Yahoo's
    backend.
"""
from __future__ import annotations

import concurrent.futures
import logging
import random
import time

import pandas as pd
import yfinance as yf

import config
from src.indicators import (
    compute_rsi,
    fifty_two_week_range,
    is_gradual_volume_spike,
    pct_above_52w_low,
    pct_below_52w_high,
    volume_ratio,
)
from src.models import StockMetrics
from src.rate_limit import polite_sleep, with_retry

logger = logging.getLogger("screener.data_fetcher")


# --------------------------------------------------------------------------- #
# Stage A: bulk technical history (cheap, batched, runs on the full universe)
# --------------------------------------------------------------------------- #

def fetch_bulk_history(
    tickers: list[str],
    period: str = None,
    batch_size: int = None,
    batch_pause: float = None,
) -> dict[str, pd.DataFrame]:
    """Returns {ticker: OHLCV DataFrame}. Tickers that fail (delisted, no
    data, transient error) are silently skipped rather than killing the
    whole run."""
    period = period or config.HISTORY_PERIOD
    batch_size = batch_size or config.BULK_BATCH_SIZE
    batch_pause = batch_pause if batch_pause is not None else config.BULK_BATCH_PAUSE_SECONDS

    results: dict[str, pd.DataFrame] = {}
    batches = [tickers[i: i + batch_size] for i in range(0, len(tickers), batch_size)]
    logger.info("Fetching history for %d tickers in %d batches of <=%d",
                len(tickers), len(batches), batch_size)

    for i, batch in enumerate(batches):
        def _download(_batch=batch):
            return yf.download(
                tickers=_batch, period=period, group_by="ticker",
                threads=True, progress=False, auto_adjust=False,
            )

        data = with_retry(_download, max_retries=config.MAX_RETRIES,
                           base_delay=config.RETRY_BASE_DELAY_SECONDS)

        if data is not None and not data.empty:
            for ticker in batch:
                try:
                    df = data[ticker].dropna(how="all")
                    if not df.empty:
                        results[ticker] = df
                except (KeyError, IndexError):
                    continue

        logger.info("Batch %d/%d done (%d/%d tickers with data so far)",
                    i + 1, len(batches), len(results), len(tickers))
        if i < len(batches) - 1:
            polite_sleep(batch_pause)

    return results


def build_technical_metrics(ticker: str, df: pd.DataFrame) -> StockMetrics | None:
    """Turns one ticker's OHLCV history into a StockMetrics with the
    technical fields populated. Returns None if there isn't enough
    history to compute RSI/volume meaningfully (e.g. a recent listing)."""
    close = df["Close"].dropna()
    volume = df["Volume"].dropna()
    min_rows = max(config.RSI_PERIOD + 1, config.VOLUME_LOOKBACK_DAYS + 1)
    if len(close) < min_rows or len(volume) < min_rows:
        return None

    rsi_series = compute_rsi(close, config.RSI_PERIOD)
    latest_rsi = rsi_series.iloc[-1]
    if pd.isna(latest_rsi):
        return None

    ratio = volume_ratio(volume, config.VOLUME_LOOKBACK_DAYS)
    gradual, _ = is_gradual_volume_spike(
        volume, lookback=config.VOLUME_LOOKBACK_DAYS,
        spike_ratio=config.GRADUAL_SPIKE_RATIO, trend_days=config.GRADUAL_SPIKE_TREND_DAYS,
    )

    price = float(close.iloc[-1])
    high_52w, low_52w = fifty_two_week_range(close)

    sparkline_window = min(90, len(close))
    recent = df.iloc[-sparkline_window:]

    return StockMetrics(
        ticker=ticker,
        current_price=price,
        rsi=float(latest_rsi),
        volume_ratio=None if pd.isna(ratio) else float(ratio),
        volume_buildup_gradual=bool(gradual),
        fifty_two_week_high=high_52w,
        fifty_two_week_low=low_52w,
        pct_below_52w_high=pct_below_52w_high(price, high_52w),
        pct_above_52w_low=pct_above_52w_low(price, low_52w),
        recent_dates=[d.strftime("%Y-%m-%d") for d in recent.index],
        recent_close=[float(v) for v in recent["Close"]],
        recent_volume=[float(v) for v in recent["Volume"]],
    )


# --------------------------------------------------------------------------- #
# Stage B: per-ticker fundamentals/analyst/news (the expensive pass).
# v2 runs this across the WHOLE universe, via a small bounded thread pool,
# since the full scan is now a deliberate, manual, once-a-day action rather
# than something firing automatically every few minutes.
# --------------------------------------------------------------------------- #

def _extract_peg(info: dict) -> tuple[float | None, bool]:
    """Prefers yfinance's own pegRatio when present and sane; otherwise
    approximates PEG = trailingPE / (quarterly YoY earnings growth %).
    This is a real but imperfect proxy -- textbook PEG normally uses a
    multi-year forward growth estimate, not one quarter's figure. The
    second return value flags when this fallback was used, so the UI can
    show "(est.)" next to it."""
    peg = info.get("pegRatio")
    if peg and peg > 0:
        return float(peg), False

    trailing_pe = info.get("trailingPE")
    growth = info.get("earningsQuarterlyGrowth")  # decimal, e.g. 0.15 = 15%
    if trailing_pe and trailing_pe > 0 and growth and growth > 0:
        return float(trailing_pe / (growth * 100)), True

    return None, False


def _qoq_sales_growth(q_fin: pd.DataFrame | None) -> tuple[float | None, bool]:
    if q_fin is None or q_fin.empty:
        return None, False
    revenue_row = None
    for label in ("Total Revenue", "Operating Revenue", "Revenue"):
        if label in q_fin.index:
            revenue_row = q_fin.loc[label]
            break
    if revenue_row is None:
        return None, False
    revenue_row = revenue_row.dropna()
    if len(revenue_row) < 2:
        return None, False
    latest, previous = revenue_row.iloc[0], revenue_row.iloc[1]
    if not previous:
        return None, False
    return float(((latest - previous) / abs(previous)) * 100), True


def _extract_headlines(news_items: list[dict], limit: int = 5) -> list[str]:
    headlines = []
    for item in news_items[:limit]:
        title = item.get("title") or (item.get("content") or {}).get("title")
        if title:
            headlines.append(title)
    return headlines


def enrich_with_fundamentals(metrics: StockMetrics) -> StockMetrics:
    """Mutates and returns `metrics` with fundamental/analyst/news fields
    filled in. Never raises -- on total failure, sets fetch_error and
    leaves the technical fields (already populated) intact, so one bad
    ticker degrades gracefully instead of disappearing."""
    tk = yf.Ticker(metrics.ticker)
    jitter_lo, jitter_hi = config.DETAIL_CALL_JITTER_SECONDS
    polite_sleep(random.uniform(jitter_lo, jitter_hi))

    info = with_retry(lambda: tk.info, max_retries=config.MAX_RETRIES,
                       base_delay=config.RETRY_BASE_DELAY_SECONDS, on_failure_return=None)
    if info is None:
        metrics.fetch_error = "Could not fetch fundamentals/analyst data for this ticker"
        return metrics
    info = info or {}

    metrics.pe_ratio = info.get("trailingPE")
    metrics.peg_ratio, metrics.peg_is_estimated = _extract_peg(info)
    metrics.company_name = info.get("shortName") or info.get("longName")
    metrics.sector = info.get("sector")
    metrics.analyst_mean_rating = info.get("recommendationMean")
    metrics.analyst_count = info.get("numberOfAnalystOpinions")
    metrics.target_mean_price = info.get("targetMeanPrice")
    if metrics.target_mean_price and metrics.current_price:
        metrics.analyst_upside_pct = (metrics.target_mean_price / metrics.current_price - 1) * 100
    # .info's price fields are sometimes stale/missing for less-liquid names;
    # prefer the bulk-history close we already computed, only filling the gap.
    if metrics.current_price is None:
        metrics.current_price = info.get("currentPrice") or info.get("regularMarketPrice")

    q_fin = with_retry(lambda: tk.quarterly_income_stmt, max_retries=config.MAX_RETRIES,
                        base_delay=config.RETRY_BASE_DELAY_SECONDS, on_failure_return=None)
    if q_fin is None or q_fin.empty:
        q_fin = with_retry(lambda: tk.quarterly_financials, max_retries=config.MAX_RETRIES,
                            base_delay=config.RETRY_BASE_DELAY_SECONDS, on_failure_return=None)
    metrics.sales_growth_qoq_pct, metrics.has_sales_data = _qoq_sales_growth(q_fin)

    news = with_retry(lambda: tk.news, max_retries=config.MAX_RETRIES,
                       base_delay=config.RETRY_BASE_DELAY_SECONDS, on_failure_return=[])
    metrics.recent_headlines = _extract_headlines(news or [])

    return metrics


def fetch_all_details(
    metrics_list: list[StockMetrics],
    max_workers: int = None,
    progress_callback=None,
) -> list[StockMetrics]:
    """
    Enriches every StockMetrics in `metrics_list` with fundamentals via a
    bounded thread pool (default config.DETAIL_MAX_WORKERS threads, NOT
    unlimited concurrency -- this is the safety control that keeps a
    full-universe pull from looking like a burst attack to Yahoo's
    backend). `progress_callback(done, total)` is called after each
    completion if provided, so a UI can show a progress bar during what
    is a multi-minute operation across ~500 stocks.
    """
    max_workers = max_workers or config.DETAIL_MAX_WORKERS
    total = len(metrics_list)
    done = 0
    results: list[StockMetrics] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_metrics = {
            executor.submit(enrich_with_fundamentals, m): m for m in metrics_list
        }
        for future in concurrent.futures.as_completed(future_to_metrics):
            try:
                results.append(future.result())
            except Exception as exc:  # belt-and-suspenders; enrich_with_fundamentals
                m = future_to_metrics[future]                # shouldn't raise, but never let
                m.fetch_error = f"Unexpected error: {exc}"     # one bad ticker kill the run
                results.append(m)
            done += 1
            if progress_callback:
                progress_callback(done, total)

    return results
