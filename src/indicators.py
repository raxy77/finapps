"""
Pure, network-free technical indicator math.

Kept dependency-light (pandas/numpy only) and fully unit-testable with
synthetic data -- see tests/test_indicators.py. Nothing in this file ever
makes a network call.
"""
from __future__ import annotations

import pandas as pd


def compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """
    Wilder's RSI. `close` must be a chronologically ordered Series of close
    prices (oldest first). Returns a Series aligned to `close`'s index;
    the first `period` values will be NaN (not enough history yet).
    """
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    # Wilder's smoothing is mathematically an EMA with alpha = 1/period.
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, pd.NA)
    rsi = 100 - (100 / (1 + rs))
    # When avg_loss is 0 (an uninterrupted move up), RSI is defined as 100.
    rsi = rsi.where(avg_loss != 0, 100.0)
    return rsi


def volume_ratio(volume: pd.Series, lookback: int = 20) -> float:
    """
    Today's volume divided by the trailing `lookback`-day average volume
    (the average excludes today itself, so today can't inflate its own
    baseline). >1.0 means above-average volume. NaN if there isn't enough
    history yet.
    """
    if len(volume) < lookback + 1:
        return float("nan")
    today = volume.iloc[-1]
    baseline = volume.iloc[-(lookback + 1) : -1].mean()
    if baseline == 0 or pd.isna(baseline):
        return float("nan")
    return float(today / baseline)


def fifty_two_week_range(close: pd.Series) -> tuple[float, float]:
    """Returns (52w_high, 52w_low) from up to the trailing ~252 sessions
    of close prices. If fewer than a year of data is available, uses
    whatever history exists rather than failing -- a recently-listed
    stock just gets a shorter "52-week" window in practice."""
    window = close.iloc[-252:]
    return float(window.max()), float(window.min())


def pct_below_52w_high(current_price: float, high_52w: float) -> float:
    """How far the current price has pulled back from its 52-week high,
    as a percentage (0 = at the high, 50 = trading at half the high)."""
    if high_52w <= 0:
        return 0.0
    return max(0.0, (high_52w - current_price) / high_52w * 100)


def pct_above_52w_low(current_price: float, low_52w: float) -> float:
    """How far above the 52-week low the current price is sitting --
    useful context alongside pct_below_52w_high (a stock can be both far
    off its high AND already well off its low, i.e. mid-recovery)."""
    if low_52w <= 0:
        return 0.0
    return max(0.0, (current_price - low_52w) / low_52w * 100)

def is_gradual_volume_spike(
    volume: pd.Series,
    lookback: int = 20,
    spike_ratio: float = 1.5,
    trend_days: int = 3,
) -> tuple[bool, float]:
    """
    True if:
      (a) today's volume is at least `spike_ratio`x the trailing
          `lookback`-day average, AND
      (b) the day before today was *already* meaningfully elevated
          (at least 70% of the way to the spike threshold), AND
      (c) volume across the last `trend_days` sessions is non-decreasing.

    Condition (b) is the part that actually distinguishes a gradual
    build-up from a single-day blip. Without it, a stock that was
    completely normal for days and only spiked today would still pass a
    naive "non-decreasing" check on raw volume, since flat-flat-then-jump
    is technically non-decreasing -- it just isn't gradual.

    Returns (passes, ratio_today) so callers can display the ratio even
    when the build-up check (not the threshold itself) is what failed.
    """
    ratio_today = volume_ratio(volume, lookback)
    if pd.isna(ratio_today) or ratio_today < spike_ratio:
        return False, ratio_today

    if len(volume) < lookback + trend_days or trend_days < 2:
        return False, ratio_today

    baseline = volume.iloc[-(lookback + 1) : -1].mean()
    if baseline == 0 or pd.isna(baseline):
        return False, ratio_today

    ratios = (volume.iloc[-trend_days:] / baseline).tolist()

    yesterday_already_elevated = ratios[-2] >= 0.7 * spike_ratio
    non_decreasing = all(
        ratios[i] >= ratios[i - 1] * 0.95 for i in range(1, len(ratios))
    )

    return bool(yesterday_already_elevated and non_decreasing), ratio_today
