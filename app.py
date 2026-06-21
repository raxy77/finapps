"""
Streamlit dashboard for the Nifty 500 screener (v2).

Run with:   streamlit run app.py
Default port: 8501 (override with --server.port, see README.md)

v2 design: a manual "Run Full Scan" button pulls and scores the entire
Nifty 500 universe once (a few minutes); after that, every filter/sort/
chart interaction works instantly off the cached snapshot in
st.session_state -- no auto-refresh timer, no re-fetching on every
widget tweak. Re-run the scan whenever you want fresher data (e.g. once
a day).
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config
from src.screener import FilterParams, apply_filters, attach_sentiment_text, collect_universe

st.set_page_config(page_title="Nifty 500 Screener", page_icon="\U0001F4C8", layout="wide")

# ---------------------------------------------------------------------------
# Theme: dark slate background, warm gold accent, monospace numerals.
# ---------------------------------------------------------------------------
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=Inter:wght@400;500;600;700&display=swap');

html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
.stApp { background-color: #0F1419; }
[data-testid="stMetricValue"] { font-family: 'IBM Plex Mono', monospace !important; }

.screener-header {
    display: flex; justify-content: space-between; align-items: baseline;
    border-bottom: 1px solid #2A313C; padding-bottom: 0.6rem; margin-bottom: 1rem;
}
.screener-title { font-size: 1.6rem; font-weight: 700; color: #E6EDF3; }
.screener-sub { color: #8B949E; font-size: 0.85rem; font-family: 'IBM Plex Mono', monospace; }

.section-title { font-size: 1.05rem; font-weight: 600; color: #E6EDF3; margin: 1.2rem 0 0.4rem 0; }
.disclaimer {
    color: #8B949E; font-size: 0.8rem; border-top: 1px solid #2A313C;
    padding-top: 0.8rem; margin-top: 1.5rem;
}
.data-tag {
    display: inline-block; background: #1C2128; border: 1px solid #2A313C;
    border-radius: 4px; padding: 0.1rem 0.5rem; font-size: 0.72rem;
    color: #D4A24C; font-family: 'IBM Plex Mono', monospace; margin-right: 0.4rem;
}
</style>
""",
    unsafe_allow_html=True,
)

if "snapshot" not in st.session_state:
    st.session_state.snapshot = None
    st.session_state.scan_timestamp = None


def run_full_scan() -> None:
    progress_bar = st.progress(0.0, text="Starting full scan...")

    def _on_progress(stage: str, done: int, total: int):
        if "history" in stage.lower():
            progress_bar.progress(0.1, text=f"{stage}...")
        else:
            frac = 0.15 + 0.85 * (done / total if total else 1.0)
            progress_bar.progress(min(frac, 1.0), text=f"{stage}: {done}/{total} tickers")

    with st.spinner("Fetching Nifty 500 price/volume history..."):
        snapshot = collect_universe(progress_callback=_on_progress)

    progress_bar.progress(1.0, text="Done.")
    st.session_state.snapshot = snapshot
    st.session_state.scan_timestamp = dt.datetime.now()


def render_header() -> None:
    col1, col2 = st.columns([5, 1.3])
    with col1:
        ts = st.session_state.scan_timestamp
        sub = (
            f"Last full scan: {ts.strftime('%d %b %Y, %H:%M:%S')}"
            if ts else "No scan run yet"
        )
        st.markdown(
            f"""<div class="screener-header">
                <div class="screener-title">Nifty 500 Screener &mdash; Value &amp; Technical Opportunity Scan</div>
                <div class="screener-sub">{sub}</div>
            </div>""",
            unsafe_allow_html=True,
        )
    with col2:
        label = "\U0001F504 Re-run Full Scan" if st.session_state.snapshot else "\u25B6 Run Full Scan"
        if st.button(label, type="primary", width="stretch"):
            run_full_scan()
            st.rerun()


def render_sidebar_filters() -> FilterParams:
    st.sidebar.markdown("### Filters")
    st.sidebar.caption(
        "These apply instantly to the already-scanned data -- adjust freely, "
        "no re-fetch needed."
    )
    max_pe = st.sidebar.slider("Max P/E ratio", 0.0, 150.0, config.PE_DEFAULT_MAX_FILTER, 1.0)
    max_peg = st.sidebar.slider("Max PEG ratio", 0.0, 10.0, config.PEG_DEFAULT_MAX_FILTER, 0.1,
                                  help="PEG = P/E \u00f7 earnings growth rate. <1 is classically "
                                       "'undervalued relative to growth'. Estimated from quarterly "
                                       "growth when yfinance doesn't supply it directly.")
    max_rsi = st.sidebar.slider("Max RSI (14)", 0.0, 100.0, config.RSI_DEFAULT_MAX_FILTER, 1.0,
                                  help="Lower RSI = more oversold. Below 30 is the classic "
                                       "'oversold' threshold; below 50 just means below the midpoint.")
    min_volume_ratio = st.sidebar.slider("Min volume vs 20D avg", 0.5, 5.0,
                                           config.VOLUME_DEFAULT_MIN_FILTER, 0.1,
                                           help="1.0x = exactly average. 2.0x = today's volume is "
                                                "double the 20-day average.")
    min_sales_growth = st.sidebar.slider("Min QoQ sales growth (%)", -50.0, 50.0,
                                           config.SALES_GROWTH_DEFAULT_MIN_FILTER, 1.0)
    min_pullback = st.sidebar.slider("Min % below 52-week high", 0.0, 80.0,
                                       config.PULLBACK_DEFAULT_MIN_FILTER, 1.0,
                                       help="Your 'currently at a lower price' signal -- how far "
                                            "the stock has pulled back from its own 52-week high.")
    min_upside = st.sidebar.slider("Min analyst implied upside (%)", -50.0, 100.0,
                                     config.ANALYST_UPSIDE_DEFAULT_MIN_FILTER, 5.0,
                                     help="(Analyst mean target price \u00f7 current price - 1) \u00d7 100. "
                                          "A sourced analyst estimate, not a guarantee.")

    st.sidebar.markdown("---")
    require_sales = st.sidebar.checkbox("Require sales data to be available", value=config.REQUIRE_SALES_DATA_DEFAULT)
    require_gradual = st.sidebar.checkbox("Require gradual (non-blip) volume build-up", value=False,
                                            help="Stricter than the ratio slider above: also requires "
                                                 "yesterday to already be elevated and a non-decreasing "
                                                 "3-day trend, ruling out single-day spikes.")
    require_analyst = st.sidebar.checkbox("Require analyst coverage", value=False)

    if st.sidebar.button("Reset filters to defaults"):
        st.rerun()

    return FilterParams(
        max_pe=max_pe, max_peg=max_peg, max_rsi=max_rsi,
        min_volume_ratio=min_volume_ratio, min_sales_growth_pct=min_sales_growth,
        min_pct_below_52w_high=min_pullback, min_analyst_upside_pct=min_upside,
        require_sales_data=require_sales, require_gradual_volume_buildup=require_gradual,
        require_analyst_coverage=require_analyst,
    )


def render_summary(all_stocks, filtered_stocks) -> None:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Universe scanned", len(all_stocks))
    c2.metric("Matching current filters", len(filtered_stocks))
    have_fundamentals = sum(1 for m in all_stocks if m.pe_ratio is not None)
    c3.metric("With fundamentals data", have_fundamentals)
    avg_score = (sum(m.opportunity_score for m in filtered_stocks) / len(filtered_stocks)
                 if filtered_stocks else 0)
    c4.metric("Avg opportunity score (filtered)", f"{avg_score:.2f}")


def render_sector_chart(stocks) -> None:
    rows = [{"sector": m.sector or "Unknown", "score": m.opportunity_score} for m in stocks]
    if not rows:
        return
    df = pd.DataFrame(rows)
    agg = df.groupby("sector")["score"].agg(["mean", "count"]).reset_index()
    agg = agg[agg["count"] >= 2].sort_values("mean", ascending=True).tail(15)
    if agg.empty:
        return

    fig = go.Figure(go.Bar(
        x=agg["mean"], y=agg["sector"], orientation="h",
        marker=dict(color=agg["mean"], colorscale=[[0, "#3A4252"], [1, "#D4A24C"]]),
        text=[f"n={int(n)}" for n in agg["count"]], textposition="outside",
        hovertemplate="%{y}: avg score %{x:.2f} (%{text})<extra></extra>",
    ))
    fig.update_layout(
        title="Average Opportunity Score by Sector (filtered results)",
        plot_bgcolor="#0F1419", paper_bgcolor="#0F1419", font=dict(color="#E6EDF3"),
        xaxis=dict(title="Avg Opportunity Score", range=[0, 1], gridcolor="#2A313C"),
        yaxis=dict(title=""), height=420, margin=dict(l=10, r=10, t=40, b=10),
    )
    st.plotly_chart(fig)


def render_scatter_chart(stocks) -> None:
    rows = [
        {
            "ticker": m.ticker.replace(".NS", ""), "peg": m.peg_ratio, "rsi": m.rsi,
            "upside": m.analyst_upside_pct or 0, "score": m.opportunity_score,
            "company": m.company_name or "",
        }
        for m in stocks if m.peg_ratio is not None and m.rsi is not None
    ]
    if not rows:
        st.caption("Not enough stocks with both PEG and RSI data in the current filter to plot.")
        return
    df = pd.DataFrame(rows)

    fig = go.Figure(go.Scatter(
        x=df["peg"], y=df["rsi"], mode="markers",
        marker=dict(
            size=(df["upside"].clip(lower=0) + 5), sizemode="diameter", sizeref=1.2,
            color=df["score"], colorscale=[[0, "#3A4252"], [1, "#D4A24C"]],
            colorbar=dict(title="Score"), line=dict(width=1, color="#0F1419"),
        ),
        text=df["ticker"] + " - " + df["company"],
        customdata=df["upside"],
        hovertemplate="%{text}<br>PEG: %{x:.2f}<br>RSI: %{y:.1f}<br>Analyst upside: %{customdata:.0f}%<extra></extra>",
    ))
    fig.update_layout(
        title="PEG vs RSI (bubble size = analyst implied upside)",
        plot_bgcolor="#0F1419", paper_bgcolor="#0F1419", font=dict(color="#E6EDF3"),
        xaxis=dict(title="PEG Ratio", gridcolor="#2A313C"),
        yaxis=dict(title="RSI (14)", gridcolor="#2A313C"),
        height=460, margin=dict(l=10, r=10, t=40, b=10),
    )
    st.plotly_chart(fig)


def render_table(stocks) -> pd.DataFrame:
    rows = [
        {
            "Ticker": m.ticker.replace(".NS", ""),
            "Company": m.company_name or "-",
            "Price (\u20b9)": round(m.current_price, 2) if m.current_price else None,
            "P/E": round(m.pe_ratio, 1) if m.pe_ratio is not None else None,
            "PEG": (f"{m.peg_ratio:.2f}{'*' if m.peg_is_estimated else ''}"
                    if m.peg_ratio is not None else None),
            "RSI": round(m.rsi, 1) if m.rsi is not None else None,
            "Vol Ratio": round(m.volume_ratio, 2) if m.volume_ratio is not None else None,
            "QoQ Sales %": round(m.sales_growth_qoq_pct, 1) if m.sales_growth_qoq_pct is not None else None,
            "% Below 52W High": round(m.pct_below_52w_high, 1) if m.pct_below_52w_high is not None else None,
            "Analyst Upside %": round(m.analyst_upside_pct, 1) if m.analyst_upside_pct is not None else None,
            "Opportunity Score": round(m.opportunity_score, 2),
        }
        for m in stocks
    ]
    df = pd.DataFrame(rows)
    st.dataframe(
        df, width="stretch", hide_index=True,
        column_config={
            "Opportunity Score": st.column_config.ProgressColumn(
                "Opportunity Score", min_value=0, max_value=1, format="%.2f"),
            "RSI": st.column_config.ProgressColumn("RSI", min_value=0, max_value=100, format="%.1f"),
            "Vol Ratio": st.column_config.NumberColumn("Vol Ratio", format="%.2fx"),
            "QoQ Sales %": st.column_config.NumberColumn("QoQ Sales %", format="%.1f%%"),
            "% Below 52W High": st.column_config.NumberColumn("% Below 52W High", format="%.1f%%"),
            "Analyst Upside %": st.column_config.NumberColumn("Analyst Upside %", format="%.1f%%"),
        },
    )
    st.caption("PEG marked with * is estimated from quarterly earnings growth (yfinance didn't supply a direct figure).")
    return df


def render_stock_sparkline(m) -> None:
    if not m.recent_dates:
        return
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=m.recent_dates, y=m.recent_close, mode="lines", name="Close",
        line=dict(color="#D4A24C", width=1.6), yaxis="y1",
    ))
    fig.add_trace(go.Bar(
        x=m.recent_dates, y=m.recent_volume, name="Volume",
        marker=dict(color="#2A313C"), yaxis="y2", opacity=0.6,
    ))
    fig.update_layout(
        height=220, margin=dict(l=10, r=10, t=10, b=10),
        plot_bgcolor="#0F1419", paper_bgcolor="#0F1419", font=dict(color="#E6EDF3", size=10),
        xaxis=dict(showgrid=False), showlegend=False,
        yaxis=dict(title="Price", side="left", gridcolor="#2A313C"),
        yaxis2=dict(title="Volume", overlaying="y", side="right", showgrid=False),
    )
    st.plotly_chart(fig, config={"displayModeBar": False})


def render_detail_panels(stocks) -> None:
    st.markdown('<div class="section-title">Per-stock detail: technicals, analyst sentiment & probable drop reasons</div>',
                unsafe_allow_html=True)
    for m, summary, reasons in attach_sentiment_text(stocks):
        header = f"{m.ticker.replace('.NS', '')} \u2014 {m.company_name or ''} (score {m.opportunity_score:.2f})"
        with st.expander(header):
            if m.fetch_error:
                st.warning(m.fetch_error)
            tag_bits = []
            if m.has_sales_data:
                tag_bits.append(f'<span class="data-tag">QoQ Sales {m.sales_growth_qoq_pct:+.1f}%</span>')
            if m.pct_below_52w_high is not None:
                tag_bits.append(f'<span class="data-tag">{m.pct_below_52w_high:.0f}% off 52W high</span>')
            if m.volume_buildup_gradual:
                tag_bits.append('<span class="data-tag">Gradual volume build-up</span>')
            if tag_bits:
                st.markdown(" ".join(tag_bits), unsafe_allow_html=True)

            col1, col2 = st.columns([3, 2])
            with col1:
                render_stock_sparkline(m)
            with col2:
                st.markdown("**Analyst sentiment**")
                st.write(summary)
                st.markdown("**Probable reasons for recent weakness**")
                for r in reasons:
                    st.write(f"- {r}")


def render_disclaimer() -> None:
    st.markdown(
        '<p class="disclaimer">This is a research aid, not investment advice and not a '
        "licensed financial advisor's recommendation. The Opportunity Score is a transparent, "
        "configurable weighting of valuation, growth, technical, and analyst-sentiment signals "
        "(see config.py) -- it is not a prediction of future returns. Analyst price targets and "
        "implied upside % are sourced estimates from covering analysts, not guarantees; PEG ratios "
        "marked '*' are approximated from quarterly growth data. Past technical patterns and "
        "current valuations do not guarantee any specific future price move. Always do your own "
        "research before investing.</p>",
        unsafe_allow_html=True,
    )


def main() -> None:
    render_header()

    if st.session_state.snapshot is None:
        st.info(
            "Click **Run Full Scan** above to pull and score the entire Nifty 500 universe. "
            "This typically takes a few minutes (one batched call per ~50 tickers for price "
            "history, then one call per ticker for fundamentals/analyst data, paced to stay "
            "polite to Yahoo Finance's backend). Once it's done, every filter below updates "
            "instantly with no further fetching."
        )
        return

    filters = render_sidebar_filters()
    all_stocks = st.session_state.snapshot.stocks
    filtered = apply_filters(all_stocks, filters)

    render_summary(all_stocks, filtered)

    if not filtered:
        st.warning(
            "No stocks match the current filter combination. Loosen a slider in the sidebar -- "
            "this updates instantly against the already-scanned data, no need to re-run the scan."
        )
        return

    if len(filtered) <= 5:
        top_n = len(filtered)
    else:
        top_n = st.slider("Show top N by Opportunity Score", 5, min(200, len(filtered)),
                           min(config.DEFAULT_TOP_N_DISPLAY, len(filtered)), 5)
    ranked = filtered[:top_n]

    st.markdown('<div class="section-title">Visual overview</div>', unsafe_allow_html=True)
    chart_col1, chart_col2 = st.columns(2)
    with chart_col1:
        render_sector_chart(filtered)
    with chart_col2:
        render_scatter_chart(filtered)

    st.markdown(f'<div class="section-title">Ranked results (top {len(ranked)} of {len(filtered)} matching)</div>',
                unsafe_allow_html=True)
    table_df = render_table(ranked)
    st.download_button(
        "\U0001F4E5 Download filtered results as CSV",
        table_df.to_csv(index=False).encode("utf-8"),
        file_name=f"nifty500_screen_{dt.date.today().isoformat()}.csv",
        mime="text/csv",
    )

    render_detail_panels(ranked)
    render_disclaimer()


if __name__ == "__main__":
    main()
