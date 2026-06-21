# Nifty 500 Value & Technical Opportunity Screener

A research dashboard for NSE-listed Nifty 500 stocks. Ranks stocks by a
composite **Opportunity Score** combining:

- **Valuation** — P/E ratio and PEG ratio (P/E ÷ earnings growth)
- **Growth** — quarter-on-quarter sales growth
- **Technical** — RSI(14), volume vs. 20-day average, and how far the
  price has pulled back from its 52-week high
- **Analyst sentiment** — analyst rating consensus and implied upside
  (mean target price vs. current price)

Plus a per-stock panel with analyst sentiment in plain English and a
best-effort "probable reasons for recent weakness" summary.

**This is a research tool, not investment advice.** I'm not a licensed
financial advisor, and no screener — this one included — can promise a
specific return. The "analyst implied upside %" column is a real, sourced
number (analysts' own mean price target vs. the current price), shown so
you can factor it into your own decision — not a system prediction.
Always do your own research before investing.

## What changed from the first version (read if you used it before)

The original version chained hard filters (RSI<30 **and** P/E<20 **and**
a volume spike **and** positive sales growth, all true *simultaneously*,
re-checked every 5 minutes). That combination is narrow and was often
empty — a genuinely oversold stock rarely also has a clean volume
build-up rather than declining/panic volume, and stacking more conditions
on top shrinks the set further.

This version fixes that structurally:
- **Nothing gets silently dropped during data collection.** Every stock
  in the universe gets every metric computed and a continuous score.
- **Filters are now instant, adjustable sliders**, applied to the
  already-collected data. If a combination is too strict, loosen a slider
  and see results immediately — no re-fetching, no waiting.
- **Manual scan, not auto-refresh.** You click "Run Full Scan" once
  (takes a few minutes since it pulls fundamentals for the whole
  universe, not just a shortlist); after that, all filtering/sorting/
  charts work instantly off that snapshot. Re-run whenever you want
  fresher data — once a day is a reasonable cadence for this kind of tool.
- **Added PEG ratio** and **% below 52-week high** (your "currently at a
  lower price" signal), plus visual charts (sector breakdown, PEG-vs-RSI
  scatter) and a per-stock price/volume sparkline.

## Important: run this on a machine with normal internet access

This was built and tested in a sandbox that can only reach
PyPI/GitHub/npm — it can't reach Yahoo Finance or NSE directly. Everything
was validated with:
- 31 unit/integration tests (pure math + a fully-mocked end-to-end
  pipeline), including a regression test for a real bug caught during
  development (see `CLAUDE.md`'s "Scoring design" section if curious)
- A live `streamlit run` boot test against synthetic data, confirming the
  app serves on port 8501 and renders correctly with no exceptions

What wasn't tested here: the live NSE ticker list fetch and live yfinance
calls, since this sandbox can't reach either. Run it on your own machine.

## Setup

```bash
cd nifty500-screener
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Running the dashboard

```bash
streamlit run app.py
```

Opens at **http://localhost:8501** by default. Different port:

```bash
streamlit run app.py --server.port 8080
```

1. Click **"▶ Run Full Scan"**. This pulls price/volume history for the
   whole Nifty 500 (batched, fast) then fundamentals + analyst data for
   every stock (one call per ticker, paced and run through a small bounded
   thread pool to stay polite to Yahoo's backend) — **expect several
   minutes** for the first run.
2. Once done, use the **sidebar sliders** to filter by P/E, PEG, RSI,
   volume ratio, sales growth, pullback from 52-week high, and analyst
   implied upside — every change applies instantly.
3. Browse the **sector chart**, the **PEG-vs-RSI scatter** (bubble size =
   analyst upside), the **ranked table**, and **per-stock detail panels**
   (sparkline chart + analyst sentiment + probable drop reasons).
4. **Download the filtered table as CSV** any time.
5. Click **"🔄 Re-run Full Scan"** whenever you want fresher data.

## Running as a plain script (no UI)

```bash
python run_screener.py                                  # defaults
python run_screener.py --top 15 --max-pe 25 --max-peg 1.5
python run_screener.py --csv top.csv --full-csv universe.csv   # save both
```

`--full-csv` dumps the *entire* scanned universe (not just the filtered
top-N) — handy as a flat-file daily reference independent of the
dashboard. Run `python run_screener.py --help` for every adjustable
threshold.

## Respecting rate limits

yfinance isn't an official API — it scrapes Yahoo Finance's backend. No
published rate limit, but aggressive hammering can get an IP throttled.
Since this version pulls fundamentals for the *entire* universe (not just
a shortlist), it's handled via:

1. **A bounded thread pool** (`config.DETAIL_MAX_WORKERS`, default 6) —
   concurrent, but capped, not all 500 calls firing at once.
2. **Randomized per-call pacing** before each fundamentals call.
3. **Retry with exponential backoff + jitter** on failures, giving up
   gracefully on a single bad ticker rather than crashing the whole run.

If you see a lot of fetch failures in the "Data coverage" section, you're
likely being throttled — lower `DETAIL_MAX_WORKERS` in `config.py` and
try again later.

## Tuning

Everything adjustable lives in `config.py` with inline comments: soft-
score caps for each metric, the 4 bucket weights (valuation/growth/
technical/analyst — must sum to 1.0), default slider positions, and
concurrency/pacing settings.

## Tests

```bash
source .venv/bin/activate
python -m pytest tests/ -v
```

31 tests, all network-free — runs in under a second.

## A few things worth knowing

- **The Nifty 500 list** is fetched live from NSE's indices site on every
  scan; falls back to a bundled snapshot (`data/nifty500_fallback.csv`) if
  that's blocked. The fallback may be somewhat dated.
- **PEG ratios marked with `*`** in the table are estimated (P/E ÷
  quarterly earnings growth) because yfinance didn't supply a ready-made
  PEG figure for that stock — a reasonable but imperfect proxy, since
  textbook PEG normally uses a multi-year forward growth estimate.
- **Analyst sentiment, probable drop reasons, and implied upside %** are
  best-effort summaries of available signals — context to investigate
  further, not a verified explanation or a promised return.
- A stock with **missing fundamental or analyst data** still appears in
  results (flagged), scored using only what's available — it won't
  silently disappear from the universe.

See `CLAUDE.md` for architecture details and the reasoning behind the
scoring design if you (or an AI assistant) come back to extend this later.
