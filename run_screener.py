#!/usr/bin/env python3
"""
Standalone CLI: run the full Nifty 500 scan once and print/save the
ranked, filtered results. This is the same v2 pipeline the Streamlit
dashboard (app.py) uses under the hood (collect once, filter instantly) --
run this directly if you just want a one-off report without the UI, or
want a full-universe CSV dump for your own analysis.

Usage:
    python run_screener.py
    python run_screener.py --top 15 --max-pe 25 --max-peg 1.5
    python run_screener.py --csv top.csv --full-csv universe.csv --quiet
"""
from __future__ import annotations

import argparse
import logging
import sys

import pandas as pd

import config
from src.screener import FilterParams, apply_filters, attach_sentiment_text, collect_universe


def _print_progress(stage: str, done: int, total: int) -> None:
    if total:
        print(f"\r{stage}: {done}/{total}", end="", flush=True)
    else:
        print(f"\r{stage}...", end="", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Nifty 500 value/technical opportunity screener")
    parser.add_argument("--top", type=int, default=config.DEFAULT_TOP_N_DISPLAY, help="How many results to show")
    parser.add_argument("--max-pe", type=float, default=config.PE_DEFAULT_MAX_FILTER)
    parser.add_argument("--max-peg", type=float, default=config.PEG_DEFAULT_MAX_FILTER)
    parser.add_argument("--max-rsi", type=float, default=config.RSI_DEFAULT_MAX_FILTER)
    parser.add_argument("--min-volume-ratio", type=float, default=config.VOLUME_DEFAULT_MIN_FILTER)
    parser.add_argument("--min-sales-growth", type=float, default=config.SALES_GROWTH_DEFAULT_MIN_FILTER)
    parser.add_argument("--min-pullback", type=float, default=config.PULLBACK_DEFAULT_MIN_FILTER,
                         help="Min %% below 52-week high")
    parser.add_argument("--min-upside", type=float, default=config.ANALYST_UPSIDE_DEFAULT_MIN_FILTER,
                         help="Min analyst implied upside %%")
    parser.add_argument("--require-sales-data", action="store_true")
    parser.add_argument("--csv", type=str, default=None, help="Save the top-N ranked results to CSV")
    parser.add_argument("--full-csv", type=str, default=None,
                         help="Also save the ENTIRE scanned universe (unfiltered) to CSV -- "
                              "useful as a daily reference dump independent of any one filter view")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    print("Scanning the full Nifty 500 universe -- this typically takes a few minutes...")
    snapshot = collect_universe(progress_callback=None if args.quiet else _print_progress)
    print()

    print("\nData coverage:")
    for stage, count in snapshot.funnel.items():
        print(f"  {stage:<45} {count}")

    filters = FilterParams(
        max_pe=args.max_pe, max_peg=args.max_peg, max_rsi=args.max_rsi,
        min_volume_ratio=args.min_volume_ratio, min_sales_growth_pct=args.min_sales_growth,
        min_pct_below_52w_high=args.min_pullback, min_analyst_upside_pct=args.min_upside,
        require_sales_data=args.require_sales_data,
    )
    filtered = apply_filters(snapshot.stocks, filters)
    ranked = filtered[: args.top]

    if not ranked:
        print(
            f"\nNo stocks match the current filters (0 of {len(snapshot.stocks)} scanned). "
            "Try loosening --max-pe, --max-peg, --max-rsi, or the other thresholds -- "
            "run with --help to see all options."
        )
    else:
        rows = [
            {
                "Ticker": m.ticker.replace(".NS", ""), "Company": m.company_name,
                "Price": round(m.current_price, 2) if m.current_price else None,
                "P/E": round(m.pe_ratio, 1) if m.pe_ratio is not None else None,
                "PEG": round(m.peg_ratio, 2) if m.peg_ratio is not None else None,
                "RSI": round(m.rsi, 1) if m.rsi is not None else None,
                "Vol Ratio": round(m.volume_ratio, 2) if m.volume_ratio is not None else None,
                "QoQ Sales %": round(m.sales_growth_qoq_pct, 1) if m.sales_growth_qoq_pct is not None else None,
                "% Below 52W High": round(m.pct_below_52w_high, 1) if m.pct_below_52w_high is not None else None,
                "Analyst Upside %": round(m.analyst_upside_pct, 1) if m.analyst_upside_pct is not None else None,
                "Opportunity Score": round(m.opportunity_score, 2),
            }
            for m in ranked
        ]
        df = pd.DataFrame(rows)
        print(f"\nTop {len(df)} of {len(filtered)} matching ({len(snapshot.stocks)} scanned):\n")
        print(df.to_string(index=False))

        print("\nAnalyst sentiment & probable reasons for recent weakness:")
        for m, summary, reasons in attach_sentiment_text(ranked):
            print(f"\n{m.ticker.replace('.NS', '')}: {summary}")
            for r in reasons:
                print(f"  - {r}")

        if args.csv:
            df.to_csv(args.csv, index=False)
            print(f"\nSaved top results to {args.csv}")

    if args.full_csv:
        full_rows = [
            {
                "Ticker": m.ticker.replace(".NS", ""), "Company": m.company_name, "Sector": m.sector,
                "Price": m.current_price, "P/E": m.pe_ratio, "PEG": m.peg_ratio, "RSI": m.rsi,
                "Vol Ratio": m.volume_ratio, "QoQ Sales %": m.sales_growth_qoq_pct,
                "% Below 52W High": m.pct_below_52w_high, "Analyst Upside %": m.analyst_upside_pct,
                "Opportunity Score": m.opportunity_score, "Fetch Error": m.fetch_error,
            }
            for m in snapshot.stocks
        ]
        pd.DataFrame(full_rows).to_csv(args.full_csv, index=False)
        print(f"Saved full scanned universe ({len(full_rows)} stocks) to {args.full_csv}")

    print(
        "\nNote: this is a research aid, not investment advice. Analyst upside %% is a sourced "
        "estimate from covering analysts, not a guarantee of future returns."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
