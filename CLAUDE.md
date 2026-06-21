# CLAUDE.md

Project context for Claude (or any future contributor) working in this repo.
Read this before making changes. **This is v2** -- see "History" at the
bottom for why it looks different from an earlier version you might find
referenced elsewhere (old commit messages, prior chat history, etc).

## What this is

A research dashboard for NSE-listed Nifty 500 stocks: surfaces candidates
that are cheap on valuation (P/E, PEG), showing technical weakness/
opportunity (RSI, volume trend, pullback from 52-week high), growing on
sales, and where analysts see upside -- ranked by a transparent composite
"Opportunity Score." Includes per-stock analyst sentiment and a best-effort
"why might this have dropped" panel.

**This is a research aid, not investment advice, and Claude is not a
licensed financial advisor.** Nothing in this codebase should imply a
return is "predicted" or "promised" -- analyst upside % is a sourced,
labeled estimate from covering analysts, not a system output. Keep that
framing in any code comments or UI copy you add.

## Why v2 exists (read this before changing the filtering logic)

v1 chained hard AND-gates: RSI<30 AND gradual-volume-spike AND P/E<20 AND
positive QoQ sales growth, applied sequentially, with auto-refresh every 5
minutes. That intersection is narrow and was frequently **empty** -- a
stock genuinely oversold (RSI<30) rarely also shows a clean volume
build-up rather than panic/declining volume, and stacking a P/E cap and a
growth requirement on top shrinks the set further. The user hit this in
practice (the result table was just empty) and asked for a redesign.

v2's fix is structural, not just "loosen the numbers": **separate
collection from filtering.**
- `collect_universe()` computes every metric for every stock in the
  universe and assigns a continuous Opportunity Score. It never drops a
  stock for failing a threshold -- only for having literally no usable
  data (e.g. a delisted ticker yfinance returns nothing for).
- `apply_filters()` is a fast, in-memory, instant operation over the
  already-collected list. The UI's sliders call this on every interaction.
  If a filter combination is too strict, the result is empty *and trivially
  recoverable* by loosening a slider -- no re-fetch, no waiting.

**If you're asked to add a new filter criterion, it should almost always
go into `FilterParams` / `apply_filters()` in `src/screener.py`, NOT as a
gate inside `collect_universe()`.** Adding a hard gate back into collection
would reintroduce the exact bug this rewrite fixed.

## Architecture

```
config.py              All tunable thresholds, soft-score caps, and bucket
                        weights. Defaults are deliberately permissive (see
                        the big comment block at the top of the file).
src/
  models.py              StockMetrics: the one dataclass that accumulates
                          technical, fundamental, and analyst fields per
                          stock. Shared by data_fetcher/scoring/screener to
                          avoid circular imports.
  nifty500_list.py        Loads the Nifty 500 ticker universe (live NSE
                           fetch, falls back to data/nifty500_fallback.csv)
  data_fetcher.py           All yfinance access. fetch_bulk_history() +
                             build_technical_metrics() populate the
                             technical fields (cheap, batched, full
                             universe). fetch_all_details() populates
                             fundamentals/PEG/analyst/news via a BOUNDED
                             THREAD POOL (config.DETAIL_MAX_WORKERS) across
                             the full universe -- this is now a deliberate,
                             manual, once-a-day action, not a 5-minute
                             auto-refresh, so a fuller (slower) pull is an
                             acceptable trade.
  indicators.py              Pure RSI / volume-spike / 52-week-range math.
                             No network calls. Fully unit-tested.
  scoring.py                  The Opportunity Score engine. See "Scoring
                               design" below -- read this before touching
                               weights or aggregation logic.
  screener.py                  collect_universe() (expensive, run once) +
                                apply_filters() (cheap, instant) + FilterParams.
                                This is the orchestrator; read this first.
  sentiment.py                  Analyst-sentiment text + probable-drop-
                                 reason text, built from already-fetched
                                 fields. No network calls of its own.
  rate_limit.py                  with_retry() / polite_sleep() -- every
                                  network call should go through these.
run_screener.py          Standalone CLI: full scan + adjustable filters +
                          optional full-universe CSV dump (handy as a
                          plain-file daily reference, independent of the UI).
app.py                    Streamlit dashboard. Manual "Run Full Scan"
                           button; everything after that (sliders, sector
                           chart, PEG-vs-RSI scatter, ranked table,
                           per-stock sparkline + detail panels) is instant,
                           reading from st.session_state.snapshot. NO
                           auto-refresh -- removed per explicit user request.
tests/
  test_indicators.py             Unit tests, pure math, no network.
  test_scoring.py                 Unit tests for every score function plus
                                   the bucket-aggregation behavior (see
                                   "Scoring design" -- has a dedicated
                                   regression test for a real bug caught
                                   during the v2 build).
  test_pipeline_integration.py     End-to-end test with yfinance fully
                                    mocked: validates collect_universe()
                                    never drops a stock, and apply_filters()
                                    correctly narrows/recovers instantly.
```

## Scoring design (read before touching `src/scoring.py`)

Each stock gets a score per metric (0-1), metrics average into 4 buckets
(valuation, growth, technical, analyst), buckets average into one overall
score. Two different aggregation strategies are used, deliberately:

- **Within a bucket** (e.g. P/E and PEG inside "valuation"), missing
  sub-components are skipped and remaining weights renormalized
  (`_weighted_avg`). This is fine because P/E and PEG measure the same
  *kind* of evidence -- having only one of two related valuation signals
  is a reasonable case to lean on the one you've got.
- **Across the 4 top-level buckets**, a missing bucket is NOT renormalized
  away -- it contributes a neutral 0.5 at its normal weight
  (`_weighted_avg_neutral_fallback`).

**This distinction is the fix for a real bug caught while building v2:**
early on, both levels used renormalization. A stock with zero fundamental
or analyst data (e.g. a fetch failure) but an extreme technical reading
ended up with 100% of its score weight on the technical bucket alone,
ranking it above a stock that was genuinely solid across all four
dimensions. The fix -- neutral fallback at the top level only -- bounds
how much a single dimension can dominate (see
`tests/test_scoring.py::test_technical_only_extreme_stock_does_not_outrank_well_rounded_stock`
for the exact ceiling math). **If you change the top-level aggregation
back to renormalization, that test will catch it -- don't.**

## The "gradual" volume spike, specifically

Unchanged from v1's design, just demoted from a hard gate to an optional
badge/checkbox (`StockMetrics.volume_buildup_gradual`,
`FilterParams.require_gradual_volume_buildup`, default off). "Gradual"
means today clears the spike ratio **and** yesterday was already
meaningfully elevated **and** the trailing days are non-decreasing -- a
naive "non-decreasing" check alone would also accept a flat-then-single-
day-blip pattern, which isn't gradual. See
`src/indicators.py::is_gradual_volume_spike` and the regression test
`tests/test_indicators.py::test_flat_then_single_day_blip_fails`.

## Rate limits & concurrency

yfinance scrapes Yahoo Finance's undocumented backend -- no published rate
limit, but it does throttle/block IPs that hammer it. v2 fetches
fundamentals for the WHOLE universe (not just a small shortlist like v1),
which is a heavier pull -- handled via a **bounded** thread pool
(`config.DETAIL_MAX_WORKERS`, default 6) with per-call jitter and
retry/backoff (`src/rate_limit.py`), not unlimited concurrency. Expect a
full scan to take several minutes. If you see lots of fetch failures,
that's likely throttling -- lower `DETAIL_MAX_WORKERS` or raise the jitter
range in `config.py`, don't just retry harder.

**When modifying the pipeline: never add a per-ticker call inside the
bulk/Stage-A loop.** Bulk OHLCV stays batched; anything that needs a
per-ticker call belongs in `fetch_all_details`/`enrich_with_fundamentals`.

## Known constraints / things not to "fix"

- **The sandbox this was built in cannot reach Yahoo Finance or NSE**
  (only PyPI/GitHub/npm are whitelisted). All logic was validated with
  unit tests on synthetic data, a fully-mocked end-to-end pipeline test,
  and a live `streamlit run` boot test against synthetic data confirming
  it serves on port 8501. Run live against real APIs on a machine with
  normal internet access.
- `data/nifty500_fallback.csv` is a best-effort, possibly dated snapshot,
  used only if the live NSE/niftyindices fetch fails. Don't treat
  staleness here as a code bug.
- Per the user's request, stocks with no quarterly sales data are
  **included by default**, flagged rather than excluded
  (`config.REQUIRE_SALES_DATA_DEFAULT = False`) -- this is a deliberate
  reversal from v1's default, which was part of why v1's results were
  often empty. A "require sales data" checkbox in the UI lets the user
  opt back into strictness.
- Analyst sentiment, probable-drop-reasons, and analyst-implied upside %
  are explicitly best-effort summaries of available signals -- not
  verified causal explanations or predictions. Keep that framing in any
  UI copy; don't let it drift into sounding like a guarantee.

## Running things

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# One-off CLI report (also supports a full-universe CSV dump):
python run_screener.py [--top N] [--max-pe X] [--csv out.csv] [--full-csv all.csv]

# Dashboard (default port 8501), manual "Run Full Scan" button inside:
streamlit run app.py
```

## Testing

```bash
source .venv/bin/activate
python -m pytest tests/ -v
```

31 tests, zero network access (synthetic data / monkeypatched yfinance
calls) -- keep it that way; they should run anywhere, including CI.

## Config changes

Almost every "can we tweak X" request should be answered by editing
`config.py` (thresholds, soft-score caps, bucket/sub-component weights,
concurrency settings), not by changing logic in `src/`.

## History

This file describes v2. v2 replaced an earlier hard-gate, auto-refreshing
(5-min) design after the user reported it was returning empty results in
practice -- see the "Why v2 exists" section above for the full reasoning.
If you're resuming work on this repo from an old chat transcript or
README that describes auto-refresh, RSI<30 hard cutoffs, or "only enrich
the shortlist that survives Stage A," that's the v1 design -- it's gone.
Trust this file over anything that contradicts it.
