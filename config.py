"""
Central configuration for the Nifty 500 screener (v2: scoring engine, not
hard gates -- see CLAUDE.md for why this changed).

Tune thresholds and weights here -- nothing in src/ or app.py should
hardcode a magic number that belongs in this file.
"""
import os

# ===========================================================================
# DESIGN NOTE (v2): every stock in the universe gets every metric computed.
# Nothing is silently dropped by an AND-gate anymore -- v1 chained RSI<30 AND
# volume-spike AND P/E<20 AND sales-growth>0, which is a narrow intersection
# that's frequently empty on any given day. Now those become adjustable
# *display filters* applied instantly, client-side, against already-fetched
# data, plus a transparent composite "Opportunity Score" for ranking. The
# soft caps below (*_SOFT_CAP) define each score component's 0->1 curve, NOT
# a pass/fail gate.
# ===========================================================================

# --- RSI ---
RSI_PERIOD = 14                  # standard Wilder's RSI period
RSI_DEFAULT_MAX_FILTER = 50.0     # default slider position in the UI (adjustable)
RSI_SOFT_CAP = 70.0                # RSI score reaches 0 at this value; reaches
                                    # 1.0 at RSI=0. Below ~30 is "oversold" but
                                    # this is a smooth curve, not a cutoff.

# --- Volume ---
VOLUME_LOOKBACK_DAYS = 20             # the "20-day average" window
VOLUME_DEFAULT_MIN_FILTER = 1.0        # default slider: 1.0x = show everything
VOLUME_SOFT_CAP_RATIO = 3.0             # volume score reaches 1.0 at this ratio
GRADUAL_SPIKE_RATIO = 1.5                # threshold used only for the optional
                                          # "gradual (non-blip) buildup" badge --
                                          # see src/indicators.py
GRADUAL_SPIKE_TREND_DAYS = 3

# --- Valuation: P/E ---
PE_DEFAULT_MAX_FILTER = 40.0      # default slider position (loose, shows most
                                   # of the market; v1's hard PE<20 contributed
                                   # to the empty-results problem)
PE_SOFT_CAP = 35.0                  # P/E score reaches 0 here; negative/zero P/E
                                     # (loss-making) scores 0 too -- "cheap
                                     # because there are no earnings" isn't the
                                     # same as "cheap and good value"

# --- Valuation: PEG ratio (new, per user request) ---
# PEG = P/E divided by an earnings-growth rate. Classic interpretation:
# <1 undervalued relative to growth, 1-2 fair, >2 expensive. yfinance doesn't
# reliably expose a ready-made PEG field anymore, so it's computed as
# trailingPE / (quarterly YoY earnings growth %) when missing -- a real but
# imperfect proxy, since textbook PEG normally uses a multi-year forward
# growth estimate, not one quarter. Flagged as an estimate in the UI.
PEG_DEFAULT_MAX_FILTER = 3.0
PEG_SOFT_CAP = 3.0

# --- Growth: QoQ sales ---
SALES_GROWTH_DEFAULT_MIN_FILTER = -100.0   # default: don't filter on this at all
SALES_GROWTH_SOFT_CAP = 20.0                # score reaches 1.0 at +20% QoQ
REQUIRE_SALES_DATA_DEFAULT = False           # v1 excluded stocks with no sales
                                              # data by default, which is part
                                              # of why results were empty; v2
                                              # defaults to "include, flagged
                                              # N/A" and lets the UI toggle
                                              # strictness back on.

# --- "Currently at a lower price" (distance from 52-week high) ---
HISTORY_PERIOD = "1y"                    # bumped from 3mo (v1) to 1y so the
                                          # same bulk download also yields the
                                          # 52-week range, not just RSI/volume.
PULLBACK_DEFAULT_MIN_FILTER = 0.0          # default: don't filter on this
PULLBACK_SOFT_CAP_PCT = 50.0                # score reaches 1.0 at 50%+ off the
                                             # 52-week high. NOTE: a very deep
                                             # pullback can mean "cheap" or can
                                             # mean "something is broken" --
                                             # this is a data point to
                                             # investigate, not a verdict.

# --- Analyst sentiment / implied upside ---
ANALYST_UPSIDE_DEFAULT_MIN_FILTER = -100.0   # default: don't filter on this
ANALYST_UPSIDE_SOFT_CAP_PCT = 40.0             # score reaches 1.0 at 40%+ implied
                                                # upside (mean analyst target vs
                                                # current price) -- ties to the
                                                # user's "40%+ upside" ask, shown
                                                # as a sourced estimate, not a
                                                # promise. See README disclaimer.

# --- Composite "Opportunity Score" bucket weights (top level; sum to 1.0) ---
# Each bucket itself averages its sub-components below, renormalizing over
# whatever data is actually available for that stock (see src/scoring.py),
# so one missing field doesn't unfairly tank a stock's score.
SCORE_BUCKET_WEIGHTS = {
    "valuation": 0.25,    # P/E + PEG
    "growth": 0.20,       # QoQ sales growth
    "technical": 0.30,    # RSI + volume ratio + pullback from 52w high
    "analyst": 0.25,      # rating + implied target upside
}
VALUATION_SUB_WEIGHTS = {"pe": 0.5, "peg": 0.5}
TECHNICAL_SUB_WEIGHTS = {"rsi": 0.4, "volume": 0.3, "pullback": 0.3}
ANALYST_SUB_WEIGHTS = {"rating": 0.5, "upside": 0.5}

# --- How many stocks to show by default in the ranked table ---
DEFAULT_TOP_N_DISPLAY = 30

# --- Rate-limit / concurrency safety ---
# yfinance is not an official API (it scrapes Yahoo Finance's backend), so
# there's no published rate limit -- but Yahoo does throttle/block IPs that
# hit it too hard. Since v2 does a full per-ticker fundamentals pull across
# the whole ~500-stock universe (not just a small shortlist), it uses a
# bounded thread pool instead of one-at-a-time calls to keep total runtime
# reasonable, while keeping per-call pacing/jitter and retry/backoff so it
# still behaves like a careful, paced client rather than a burst of traffic.
BULK_BATCH_SIZE = 50                    # tickers per yf.download() batch call
BULK_BATCH_PAUSE_SECONDS = 2.0           # pause between bulk OHLCV batches
DETAIL_MAX_WORKERS = 6                    # concurrent threads for per-ticker
                                           # fundamentals/analyst/news calls
DETAIL_CALL_JITTER_SECONDS = (0.15, 0.4)   # randomized pre-call pause range,
                                            # per thread, so requests don't
                                            # land in lockstep
MAX_RETRIES = 3
RETRY_BASE_DELAY_SECONDS = 2.0

# --- Data sources ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
NIFTY500_FALLBACK_CSV = os.path.join(DATA_DIR, "nifty500_fallback.csv")

NIFTY500_SOURCES = [
    "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
]
NSE_HOMEPAGE = "https://www.nseindia.com"

MIN_PLAUSIBLE_SYMBOL_COUNT = 400   # sanity floor; a real Nifty 500 file has ~500
