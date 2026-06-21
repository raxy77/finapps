"""
End-to-end pipeline test for the v2 architecture, using mocked yfinance
calls -- no live network needed (this sandbox can't reach Yahoo
Finance/NSE; see README.md).

Key behavioral difference from v1 being tested here: collect_universe()
should never drop a stock just because it fails some threshold -- only
apply_filters() narrows the list, and it does so instantly against
already-collected data. This is the actual fix for the "no data" problem
that prompted the v2 rewrite.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import config
from src import data_fetcher, nifty500_list, screener
from src.models import StockMetrics


def _make_ohlcv(days: int, *, oversold: bool, volume_spike: bool, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    if oversold:
        closes = 100 - np.cumsum(rng.uniform(0.5, 1.5, days))
    else:
        closes = 100 + np.cumsum(rng.normal(0, 0.3, days))
    closes = np.clip(closes, 1, None)

    volumes = np.full(days, 100_000.0)
    if volume_spike:
        volumes[-1] = 250_000
        volumes[-2] = 220_000
        volumes[-3] = 200_000

    idx = pd.bdate_range(end=pd.Timestamp.today(), periods=days)
    return pd.DataFrame({
        "Open": closes, "High": closes * 1.01, "Low": closes * 0.99,
        "Close": closes, "Adj Close": closes, "Volume": volumes,
    }, index=idx)


@pytest.fixture
def synthetic_universe():
    days = 280  # > 252 so the 52-week window logic gets exercised too
    return {
        "CHEAP_OVERSOLD.NS": _make_ohlcv(days, oversold=True, volume_spike=True, seed=1),
        "EXPENSIVE_CALM.NS": _make_ohlcv(days, oversold=False, volume_spike=False, seed=2),
        "NO_FUNDAMENTALS.NS": _make_ohlcv(days, oversold=True, volume_spike=True, seed=3),
        "ANALYST_BEARISH.NS": _make_ohlcv(days, oversold=True, volume_spike=False, seed=4),
    }


@pytest.fixture(autouse=True)
def _patch_network(monkeypatch, synthetic_universe):
    monkeypatch.setattr(screener, "fetch_nifty500_symbols", lambda: list(synthetic_universe.keys()))
    monkeypatch.setattr(
        screener, "fetch_bulk_history",
        lambda tickers, **kw: {t: synthetic_universe[t] for t in tickers},
    )

    fundamentals = {
        "CHEAP_OVERSOLD.NS": dict(pe=12.0, peg=0.8, growth=15.0, rating=1.8, upside=35.0, has_sales=True),
        "EXPENSIVE_CALM.NS": dict(pe=45.0, peg=4.0, growth=2.0, rating=3.0, upside=5.0, has_sales=True),
        "NO_FUNDAMENTALS.NS": None,  # simulates a total fetch failure
        "ANALYST_BEARISH.NS": dict(pe=18.0, peg=1.5, growth=8.0, rating=4.5, upside=-10.0, has_sales=True),
    }

    def fake_fetch_all_details(metrics_list, max_workers=None, progress_callback=None):
        out = []
        for m in metrics_list:
            f = fundamentals.get(m.ticker)
            if f is None:
                m.fetch_error = "Could not fetch fundamentals/analyst data for this ticker"
                out.append(m)
                continue
            m.pe_ratio = f["pe"]
            m.peg_ratio = f["peg"]
            m.sales_growth_qoq_pct = f["growth"]
            m.has_sales_data = f["has_sales"]
            m.analyst_mean_rating = f["rating"]
            m.target_mean_price = m.current_price * (1 + f["upside"] / 100)
            m.analyst_upside_pct = f["upside"]
            m.company_name = m.ticker.replace(".NS", "").title()
            m.recent_headlines = ["Quarterly results in line with estimates"]
            out.append(m)
            if progress_callback:
                progress_callback(len(out), len(metrics_list))
        return out

    monkeypatch.setattr(screener, "fetch_all_details", fake_fetch_all_details)


def test_collect_universe_never_drops_a_stock_for_failing_thresholds(synthetic_universe):
    """The core v2 fix: even a stock that's expensive, calm, and
    analyst-bearish should still appear in the collected universe --
    just with a low Opportunity Score. Only apply_filters() narrows."""
    snapshot = screener.collect_universe()
    tickers_collected = {m.ticker for m in snapshot.stocks}

    # All 4 should be present -- including EXPENSIVE_CALM and
    # ANALYST_BEARISH, which a v1-style hard gate would have cut entirely.
    assert "CHEAP_OVERSOLD.NS" in tickers_collected
    assert "EXPENSIVE_CALM.NS" in tickers_collected
    assert "ANALYST_BEARISH.NS" in tickers_collected
    # Even the one with a total fundamentals-fetch failure should still
    # show up with its technical data intact, flagged via fetch_error.
    assert "NO_FUNDAMENTALS.NS" in tickers_collected
    no_fund = next(m for m in snapshot.stocks if m.ticker == "NO_FUNDAMENTALS.NS")
    assert no_fund.fetch_error is not None
    assert no_fund.rsi is not None  # technical data still populated

    assert snapshot.funnel["Nifty 500 universe"] == 4


def test_collected_stocks_are_sorted_by_score_descending(synthetic_universe):
    snapshot = screener.collect_universe()
    scores = [m.opportunity_score for m in snapshot.stocks]
    assert scores == sorted(scores, reverse=True)
    # The cheap, oversold, growing, analyst-loved stock should rank first.
    assert snapshot.stocks[0].ticker == "CHEAP_OVERSOLD.NS"


def test_apply_filters_narrows_without_refetching(synthetic_universe):
    snapshot = screener.collect_universe()

    permissive = screener.FilterParams()  # defaults: shouldn't wipe out the list
    permissive_result = screener.apply_filters(snapshot.stocks, permissive)
    permissive_tickers = {m.ticker for m in permissive_result}
    # Permissive defaults should retain everything reasonable -- including
    # the stock with missing fundamentals (no PE data isn't grounds for
    # exclusion) -- but a P/E of 45 is genuinely outside even a generous
    # default cap, so EXPENSIVE_CALM is correctly excluded here.
    assert "CHEAP_OVERSOLD.NS" in permissive_tickers
    assert "NO_FUNDAMENTALS.NS" in permissive_tickers
    assert "ANALYST_BEARISH.NS" in permissive_tickers
    assert len(permissive_result) >= 3

    strict = screener.FilterParams(max_pe=20.0, max_peg=2.0, min_analyst_upside_pct=10.0)
    strict_result = screener.apply_filters(snapshot.stocks, strict)
    strict_tickers = {m.ticker for m in strict_result}

    assert "CHEAP_OVERSOLD.NS" in strict_tickers       # PE 12, PEG 0.8, upside 35% -- passes everything
    assert "EXPENSIVE_CALM.NS" not in strict_tickers     # PE 45 > 20
    assert "ANALYST_BEARISH.NS" not in strict_tickers     # upside -10% < 10%


def test_filters_can_be_loosened_live_without_empty_state(synthetic_universe):
    """Directly exercises the v1 failure mode: tightening filters can
    legitimately shrink the list, but loosening them again should recover
    results instantly from the same already-collected snapshot -- no
    re-fetch needed."""
    snapshot = screener.collect_universe()

    # An ultra-strict P/E cap excludes every stock that HAS a P/E above it,
    # but a stock with no P/E data at all (NO_FUNDAMENTALS.NS) correctly
    # can't be excluded on a dimension it has no data for -- missing data
    # isn't treated as "fails the filter."
    too_strict = screener.FilterParams(max_pe=5.0)
    too_strict_result = screener.apply_filters(snapshot.stocks, too_strict)
    too_strict_tickers = {m.ticker for m in too_strict_result}
    assert "CHEAP_OVERSOLD.NS" not in too_strict_tickers   # PE 12 > 5
    assert "EXPENSIVE_CALM.NS" not in too_strict_tickers    # PE 45 > 5
    assert "ANALYST_BEARISH.NS" not in too_strict_tickers    # PE 18 > 5
    assert len(too_strict_result) <= 1  # only the no-PE-data stock can survive

    loosened = screener.FilterParams(max_pe=50.0, max_peg=10.0)
    loosened_result = screener.apply_filters(snapshot.stocks, loosened)
    assert len(loosened_result) > len(too_strict_result)
    assert len(loosened_result) == 4  # recovers the full universe instantly


def test_attach_sentiment_text_produces_nonempty_summaries(synthetic_universe):
    snapshot = screener.collect_universe()
    paired = screener.attach_sentiment_text(snapshot.stocks)
    assert len(paired) == len(snapshot.stocks)
    for metrics, summary, reasons in paired:
        assert isinstance(summary, str) and summary
        assert isinstance(reasons, list) and len(reasons) >= 1


def test_empty_universe_does_not_crash(monkeypatch):
    monkeypatch.setattr(screener, "fetch_nifty500_symbols", lambda: [])
    snapshot = screener.collect_universe()
    assert snapshot.stocks == []
    assert snapshot.funnel["Nifty 500 universe"] == 0
