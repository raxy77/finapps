"""
Unit tests for src/indicators.py. All synthetic data, no network calls --
these should run in well under a second.
"""
import numpy as np
import pandas as pd
import pytest

from src.indicators import compute_rsi, is_gradual_volume_spike, volume_ratio


def _series(values):
    return pd.Series(values, dtype=float)


# --------------------------------------------------------------------------- #
# compute_rsi
# --------------------------------------------------------------------------- #

def test_rsi_uptrend_is_near_100():
    prices = _series([100 + i for i in range(40)])  # straight line up
    rsi = compute_rsi(prices, period=14)
    assert rsi.iloc[-1] == pytest.approx(100.0, abs=0.01)


def test_rsi_downtrend_is_near_0():
    prices = _series([200 - i for i in range(40)])  # straight line down
    rsi = compute_rsi(prices, period=14)
    assert rsi.iloc[-1] == pytest.approx(0.0, abs=0.01)


def test_rsi_choppy_market_is_mid_range():
    rng = np.random.default_rng(42)
    prices = _series(100 + np.cumsum(rng.normal(0, 0.1, 60)))
    rsi = compute_rsi(prices, period=14)
    # No strong trend either way -> should land somewhere in the middle,
    # not pinned to an extreme.
    assert 20 < rsi.iloc[-1] < 80


def test_rsi_insufficient_history_is_nan():
    prices = _series([100, 101, 102])  # far fewer than period+1 points
    rsi = compute_rsi(prices, period=14)
    assert pd.isna(rsi.iloc[-1])


# --------------------------------------------------------------------------- #
# volume_ratio
# --------------------------------------------------------------------------- #

def test_volume_ratio_basic():
    # 20 baseline days at 100, then today at 250 -> ratio should be 2.5
    volumes = _series([100] * 20 + [250])
    ratio = volume_ratio(volumes, lookback=20)
    assert ratio == pytest.approx(2.5, rel=0.01)


def test_volume_ratio_insufficient_history_is_nan():
    volumes = _series([100] * 10)  # fewer than lookback+1
    ratio = volume_ratio(volumes, lookback=20)
    assert pd.isna(ratio)


# --------------------------------------------------------------------------- #
# is_gradual_volume_spike
# --------------------------------------------------------------------------- #

def test_genuine_buildup_passes():
    # 20 quiet days at 100, then a 3-day ramp: 130 -> 160 -> 200.
    # (Note: the 20-day baseline window overlaps the first two ramp days,
    # so the exact ratio isn't a clean 2.0 -- only the boolean outcome and
    # a sanity bound on the ratio are asserted here.)
    volumes = _series([100] * 20 + [130, 160, 200])
    passes, ratio = is_gradual_volume_spike(volumes, lookback=20, spike_ratio=1.5, trend_days=3)
    assert passes is True
    assert ratio >= 1.5


def test_flat_then_single_day_blip_fails():
    # This is the key regression case: 20 quiet days, then two MORE quiet
    # days, then a single huge spike only on the last day. Raw volume is
    # technically "non-decreasing" across the last 3 days, but this is
    # exactly the single-day-blip pattern that should NOT count as gradual.
    volumes = _series([100] * 22 + [100, 100, 200])
    passes, ratio = is_gradual_volume_spike(volumes, lookback=20, spike_ratio=1.5, trend_days=3)
    assert passes is False
    assert ratio == pytest.approx(2.0, rel=0.01)  # threshold itself is still met


def test_sustained_plateau_passes():
    # Volume jumped a few days ago and has stayed elevated since --
    # not a single isolated day, even though it isn't a smooth ramp.
    volumes = _series([100] * 20 + [180, 185, 190])
    passes, ratio = is_gradual_volume_spike(volumes, lookback=20, spike_ratio=1.5, trend_days=3)
    assert passes is True


def test_below_threshold_fails_regardless_of_trend():
    # Rising trend, but never actually clears the spike_ratio threshold.
    volumes = _series([100] * 20 + [105, 110, 115])
    passes, ratio = is_gradual_volume_spike(volumes, lookback=20, spike_ratio=1.5, trend_days=3)
    assert passes is False
    assert ratio == pytest.approx(1.15, rel=0.01)


def test_declining_trend_fails():
    # Today still clears the threshold, but volume was falling into it
    # (an even bigger spike happened a couple of days ago and is now
    # fading) -- that's not a build-up, so it should still fail.
    volumes = _series([100] * 20 + [400, 300, 200])
    passes, ratio = is_gradual_volume_spike(volumes, lookback=20, spike_ratio=1.5, trend_days=3)
    assert ratio >= 1.5  # confirms this case isn't failing on the threshold itself
    assert passes is False
