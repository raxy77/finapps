"""
Unit tests for src/scoring.py -- the composite Opportunity Score engine.
Pure functions, synthetic inputs, no network.
"""
import pytest

import config
from src.models import StockMetrics
from src.scoring import (
    analyst_rating_score,
    analyst_upside_score,
    compute_opportunity_score,
    growth_score,
    pe_score,
    peg_score,
    pullback_score,
    rsi_score,
    volume_score,
)


# --------------------------------------------------------------------------- #
# Individual score functions: each should be monotonic in the "good" direction
# and bounded to [0, 1], with sensible None-handling.
# --------------------------------------------------------------------------- #

def test_pe_score_cheaper_is_higher():
    assert pe_score(10) > pe_score(25)
    assert 0 <= pe_score(10) <= 1
    assert 0 <= pe_score(25) <= 1


def test_pe_score_none_for_loss_making():
    assert pe_score(None) is None
    assert pe_score(-5) is None  # negative P/E = no earnings, not "cheap"
    assert pe_score(0) is None


def test_peg_score_lower_is_higher():
    assert peg_score(0.8) > peg_score(2.5)
    assert peg_score(None) is None
    assert peg_score(-1) is None


def test_growth_score_higher_growth_is_higher():
    assert growth_score(15) > growth_score(2)
    assert growth_score(None) is None
    # Negative growth should score lower than zero growth, clipped at 0 not negative.
    assert growth_score(-10) == 0.0


def test_rsi_score_lower_rsi_is_higher():
    assert rsi_score(20) > rsi_score(60)
    assert rsi_score(None) is None


def test_volume_score_higher_ratio_is_higher():
    assert volume_score(2.5) > volume_score(1.1)
    assert volume_score(None) is None


def test_pullback_score_deeper_pullback_is_higher():
    assert pullback_score(40) > pullback_score(5)
    assert pullback_score(None) is None


def test_analyst_rating_score_buy_beats_sell():
    assert analyst_rating_score(1.5) > analyst_rating_score(4.0)  # 1=strong buy, 5=strong sell
    assert analyst_rating_score(None) is None


def test_analyst_upside_score_higher_target_is_higher():
    assert analyst_upside_score(40) > analyst_upside_score(5)
    assert analyst_upside_score(None) is None


# --------------------------------------------------------------------------- #
# compute_opportunity_score: the full composite, including renormalization
# when some fields are missing.
# --------------------------------------------------------------------------- #

def _base_metrics(**overrides) -> StockMetrics:
    defaults = dict(
        ticker="TEST.NS", pe_ratio=15.0, peg_ratio=1.0,
        sales_growth_qoq_pct=10.0, rsi=25.0, volume_ratio=2.0,
        pct_below_52w_high=30.0, analyst_mean_rating=2.0, analyst_upside_pct=25.0,
    )
    defaults.update(overrides)
    return StockMetrics(**defaults)


def test_strong_stock_scores_highly():
    m = _base_metrics()  # cheap, growing, oversold, volume building, analysts bullish
    score, buckets = compute_opportunity_score(m)
    assert score > 0.6
    assert all(v is not None for v in buckets.values())


def test_weak_stock_scores_lowly():
    m = _base_metrics(
        pe_ratio=60.0, peg_ratio=5.0, sales_growth_qoq_pct=-15.0,
        rsi=85.0, volume_ratio=0.5, pct_below_52w_high=0.0,
        analyst_mean_rating=4.8, analyst_upside_pct=-20.0,
    )
    score, _ = compute_opportunity_score(m)
    assert score < 0.3


def test_missing_fields_renormalize_instead_of_zeroing():
    """A stock missing PEG and analyst data entirely shouldn't be treated
    as if those buckets scored 0 -- the remaining buckets should be
    renormalized so one missing data source doesn't tank an otherwise
    strong stock."""
    full = _base_metrics()
    full_score, _ = compute_opportunity_score(full)

    missing_peg = _base_metrics(peg_ratio=None)
    missing_score, buckets = compute_opportunity_score(missing_peg)

    assert buckets["valuation"] is not None  # still has P/E
    # Should be close to the full score, not crater just because PEG is missing.
    assert missing_score == pytest.approx(full_score, abs=0.15)


def test_technical_only_extreme_stock_does_not_outrank_well_rounded_stock():
    """Regression test for the bug caught during the v2 rewrite: a stock
    missing fundamentals and analyst data entirely, but with an extreme
    (possibly distorted) technical reading, must not out-score a stock
    that's genuinely excellent across valuation, growth, technicals, AND
    analyst sentiment. Before the fix, missing buckets had their weight
    redistributed onto whatever was present, letting a single extreme
    reading dominate the whole composite. After the fix, a single fully-
    maxed bucket has a hard ceiling (its own weight, plus 0.5x everything
    else) -- so a stock that's strong everywhere, not just maxed in one
    dimension, should clear that ceiling."""
    excellent_well_rounded = _base_metrics(
        pe_ratio=8.0, peg_ratio=0.3, sales_growth_qoq_pct=18.0,
        rsi=8.0, volume_ratio=2.8, pct_below_52w_high=45.0,
        analyst_mean_rating=1.2, analyst_upside_pct=38.0,
    )
    well_rounded_score, _ = compute_opportunity_score(excellent_well_rounded)

    technical_only_extreme = StockMetrics(
        ticker="EXTREME.NS",
        rsi=0.0, volume_ratio=50.0, pct_below_52w_high=99.0,
        # pe_ratio, peg_ratio, sales_growth_qoq_pct, analyst_* all left as None
    )
    extreme_score, _ = compute_opportunity_score(technical_only_extreme)

    # The single-bucket stock's ceiling: its own bucket maxed (weight 0.30)
    # plus neutral 0.5 everywhere else (0.5 * the remaining 0.70 weight).
    single_bucket_ceiling = config.SCORE_BUCKET_WEIGHTS["technical"] * 1.0 + 0.5 * (
        1 - config.SCORE_BUCKET_WEIGHTS["technical"]
    )
    assert extreme_score <= single_bucket_ceiling + 1e-9
    assert well_rounded_score > extreme_score



    """A stock with literally no data shouldn't score 0 (which would read
    as 'confirmed bad') or be excluded -- it should land at a neutral
    midpoint, since 'unknown' isn't the same claim as 'unattractive'."""
    m = StockMetrics(ticker="EMPTY.NS")
    score, buckets = compute_opportunity_score(m)
    assert score == pytest.approx(0.5)
    assert all(v is None for v in buckets.values())


def test_score_always_bounded_0_to_1():
    extreme_good = _base_metrics(
        pe_ratio=1.0, peg_ratio=0.01, sales_growth_qoq_pct=500.0,
        rsi=0.0, volume_ratio=50.0, pct_below_52w_high=99.0,
        analyst_mean_rating=1.0, analyst_upside_pct=500.0,
    )
    score, _ = compute_opportunity_score(extreme_good)
    assert 0.0 <= score <= 1.0
