"""
Loads the current Nifty 500 constituent list as yfinance-ready tickers
(e.g. 'RELIANCE.NS').

Tries, in order:
  1. niftyindices.com -- NSE's own indices subsidiary; in practice this is
     more scraper-friendly than the main NSE trading site.
  2. archives.nseindia.com -- the main NSE site's archive, which requires a
     homepage hit first to pick up session cookies, and still occasionally
     blocks non-browser requests outright.
  3. A bundled CSV snapshot in data/nifty500_fallback.csv, used only if
     both live sources fail.

IMPORTANT about the bundled fallback: it is a best-effort snapshot, not a
live feed, and may be several years out of date (it was the freshest free
mirror available at build time). Index constituents that have since been
delisted simply won't return data from yfinance and are silently dropped
by the pipeline -- the screener degrades gracefully, but you'll be working
off a smaller and slightly outdated universe until the live fetch starts
working again. Replace data/nifty500_fallback.csv with a fresh export from
NSE whenever convenient; this fallback exists only so the tool keeps
working end-to-end if NSE's anti-bot protection blocks a particular run.
"""
from __future__ import annotations

import io
import logging

import pandas as pd
import requests

import config

logger = logging.getLogger("screener.nifty500_list")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/csv,text/plain,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _parse_symbols(csv_text: str) -> list[str]:
    df = pd.read_csv(io.StringIO(csv_text))
    if "Symbol" not in df.columns:
        raise ValueError(f"Unexpected CSV columns: {list(df.columns)}")
    symbols = df["Symbol"].dropna().astype(str).str.strip().tolist()
    if len(symbols) < config.MIN_PLAUSIBLE_SYMBOL_COUNT:
        raise ValueError(f"Implausibly few symbols parsed ({len(symbols)})")
    return symbols


def _fetch_live_symbols() -> list[str] | None:
    session = requests.Session()
    session.headers.update(_HEADERS)

    for url in config.NIFTY500_SOURCES:
        try:
            if "nseindia.com" in url:
                # NSE's main site wants a homepage hit first so it'll hand
                # out session cookies; skip this for niftyindices.com.
                session.get(config.NSE_HOMEPAGE, timeout=10)
            resp = session.get(url, timeout=15)
            resp.raise_for_status()
            symbols = _parse_symbols(resp.text)
            logger.info("Fetched %d live Nifty 500 symbols from %s", len(symbols), url)
            return symbols
        except Exception as exc:
            logger.warning("Live fetch from %s failed (%s)", url, exc)
            continue
    return None


def _fetch_fallback_symbols() -> list[str]:
    df = pd.read_csv(config.NIFTY500_FALLBACK_CSV)
    symbols = df["Symbol"].dropna().astype(str).str.strip().tolist()
    logger.warning(
        "Using bundled fallback Nifty 500 list (%d symbols) -- this is a "
        "dated snapshot, see module docstring. Live NSE sources were "
        "unreachable this run.",
        len(symbols),
    )
    return symbols


def fetch_nifty500_symbols() -> list[str]:
    """Returns yfinance-ready tickers, e.g. ['RELIANCE.NS', 'TCS.NS', ...]."""
    symbols = _fetch_live_symbols()
    if symbols is None:
        symbols = _fetch_fallback_symbols()
    return [f"{s}.NS" for s in symbols]
