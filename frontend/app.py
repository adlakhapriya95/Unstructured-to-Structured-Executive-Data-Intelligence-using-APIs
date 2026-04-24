"""
frontend/app.py
---------------
The complete Streamlit frontend for the Equity Intelligence Platform.

WHY STREAMLIT:
Streamlit turns Python scripts into web apps. Instead of building HTML/CSS/JS,
you write Python and Streamlit handles the UI rendering. Key benefits:
  - Deploys free to Streamlit Community Cloud
  - Python-native (no JavaScript needed)
  - Handles state, forms, file downloads natively
  - Auto-refreshes UI when data changes

HOW STREAMLIT WORKS:
Every time the user interacts with anything (clicks a button, types in a box),
the entire script re-runs from top to bottom. Streamlit is smart about what
to re-render vs skip. State (like a generated report) is stored in
st.session_state — a dict that persists across re-runs.

HOW THIS CONNECTS TO THE BACKEND:
This app imports directly from the backend and scrapers modules.
  scraper:  run_all_scrapers(ticker) → raw_data dict
  analyzer: analyze_company(raw_data, api_key, provider) → report dict
  renderer: generate_markdown_report(report) → markdown string

There is no HTTP request — it's all in-process Python.
When we add FastAPI later, this same frontend will call the API endpoint
instead of importing directly. That's the only change needed for scaling.
"""

import streamlit as st
import json
import os
import sys
import time
from datetime import datetime

# Add parent directory to path so we can import scrapers and backend
# This is needed because Streamlit runs from the frontend/ directory
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scrapers.orchestrator import run_all_scrapers, get_data_quality_score
from backend.llm_analyzer import analyze_company, generate_markdown_report


# ─────────────────────────────────────────────────────────────────────────────
# PAGE CONFIG  (must be the first Streamlit call)
# ─────────────────────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Equity Intelligence Platform",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ─────────────────────────────────────────────────────────────────────────────
# STYLING
# WHY CUSTOM CSS: Streamlit's default theme is functional but generic.
# We inject CSS to match a clean, professional financial tool aesthetic —
# dark sidebar, monospace numbers, color-coded signals.
# ─────────────────────────────────────────────────────────────────────────────

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Serif+Display:ital@0;1&family=DM+Mono:wght@300;400;500&family=DM+Sans:wght@300;400;500;600&display=swap');

/* Global font */
html, body, [class*="css"] {
    font-family: 'DM Sans', sans-serif;
}

/* Main header */
.main-title {
    font-family: 'DM Serif Display', serif;
    font-size: 2.6rem;
    color: #0a0a0a;
    letter-spacing: -0.02em;
    line-height: 1.1;
    margin-bottom: 0.2rem;
}
.main-subtitle {
    font-family: 'DM Sans', sans-serif;
    font-size: 1rem;
    color: #666;
    font-weight: 300;
    letter-spacing: 0.05em;
    text-transform: uppercase;
}

/* Signal badges */
.signal-strong-buy  { background:#00875a; color:white; padding:6px 16px; border-radius:4px; font-weight:600; font-size:0.9rem; letter-spacing:0.05em; }
.signal-buy         { background:#1e7e34; color:white; padding:6px 16px; border-radius:4px; font-weight:600; font-size:0.9rem; }
.signal-hold        { background:#b8860b; color:white; padding:6px 16px; border-radius:4px; font-weight:600; font-size:0.9rem; }
.signal-sell        { background:#c0392b; color:white; padding:6px 16px; border-radius:4px; font-weight:600; font-size:0.9rem; }
.signal-strong-sell { background:#7b0000; color:white; padding:6px 16px; border-radius:4px; font-weight:600; font-size:0.9rem; }

/* Score display */
.score-display {
    font-family: 'DM Mono', monospace;
    font-size: 3rem;
    font-weight: 500;
    color: #0a0a0a;
    line-height: 1;
}
.score-label {
    font-size: 0.75rem;
    color: #999;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    margin-top: 4px;
}

/* Metric cards */
.metric-card {
    background: #f8f8f8;
    border: 1px solid #e8e8e8;
    border-radius: 8px;
    padding: 16px 20px;
    margin-bottom: 12px;
}
.metric-name  { font-size: 0.75rem; color: #888; text-transform: uppercase; letter-spacing: 0.08em; }
.metric-value { font-family: 'DM Mono', monospace; font-size: 1.4rem; color: #0a0a0a; font-weight: 500; margin: 2px 0; }
.metric-note  { font-size: 0.8rem; color: #666; }

/* Pillar score bar */
.pillar-row { display:flex; align-items:center; gap:12px; margin-bottom:10px; padding:10px 14px; background:#f8f8f8; border-radius:6px; }
.pillar-name { font-size:0.85rem; color:#333; width:220px; flex-shrink:0; }
.pillar-bar-bg { flex:1; height:6px; background:#e0e0e0; border-radius:3px; }
.pillar-bar-fill { height:6px; border-radius:3px; }
.pillar-score { font-family:'DM Mono',monospace; font-size:0.85rem; color:#333; width:40px; text-align:right; flex-shrink:0; }

/* Red flag cards */
.flag-high   { border-left:4px solid #c0392b; background:#fff5f5; padding:12px 16px; border-radius:0 6px 6px 0; margin-bottom:10px; }
.flag-medium { border-left:4px solid #e67e22; background:#fffaf0; padding:12px 16px; border-radius:0 6px 6px 0; margin-bottom:10px; }
.flag-low    { border-left:4px solid #27ae60; background:#f0fff4; padding:12px 16px; border-radius:0 6px 6px 0; margin-bottom:10px; }
.flag-title  { font-weight:600; font-size:0.9rem; margin-bottom:4px; }
.flag-detail { font-size:0.85rem; color:#555; }
.flag-mitigant { font-size:0.8rem; color:#888; margin-top:4px; font-style:italic; }

/* Hallucination warning */
.hal-warning { background:#fff3cd; border:1px solid #ffc107; border-radius:6px; padding:12px 16px; margin-bottom:16px; }
.hal-warning-title { font-weight:600; color:#856404; font-size:0.9rem; }
.hal-item { font-size:0.82rem; color:#666; margin-top:4px; }

/* Section headers */
.section-header {
    font-family: 'DM Serif Display', serif;
    font-size: 1.3rem;
    color: #0a0a0a;
    border-bottom: 2px solid #0a0a0a;
    padding-bottom: 6px;
    margin: 28px 0 16px 0;
}

/* Thesis block */
.thesis-block {
    background: #0a0a0a;
    color: #f0f0f0;
    padding: 20px 24px;
    border-radius: 8px;
    font-family: 'DM Serif Display', serif;
    font-size: 1.1rem;
    font-style: italic;
    line-height: 1.6;
    margin: 16px 0;
}

/* Footer */
.app-footer {
    text-align:center;
    color:#aaa;
    font-size:0.75rem;
    margin-top:40px;
    padding-top:20px;
    border-top:1px solid #eee;
}
</style>
""", unsafe_allow_html=True)


# ─────────────────────────────────────────────────────────────────────────────
# SIDEBAR  — inputs and configuration
# ─────────────────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("## ⚙️ Configuration")
    st.markdown("---")

    # Ticker input
    st.markdown("**Company Ticker**")
    ticker_input = st.text_input(
        label="ticker",
        value="",
        placeholder="e.g. NVDA, AAPL, MSFT",
        label_visibility="collapsed",
        max_chars=10,
    ).upper().strip()

    st.markdown("<br>", unsafe_allow_html=True)

    # Provider selection
    st.markdown("**Analysis Model**")
    provider = st.radio(
        label="provider",
        options=["groq", "anthropic"],
        format_func=lambda x: "🆓 Groq — Llama 3.3 (Free)" if x == "groq"
                              else "💎 Anthropic — Claude (Paid ~$0.05)",
        label_visibility="collapsed",
    )

    st.markdown("<br>", unsafe_allow_html=True)

    # API Key input
    # WHY PASSWORD FIELD: Masks the key visually. The key is stored only in
    # st.session_state (browser memory for this session) and passed directly
    # to the API call. It is never written to disk or sent to any server other
    # than the LLM provider.
    if provider == "groq":
        st.markdown("**Groq API Key** ([Get free key](https://console.groq.com))")
        api_key = st.text_input(
            label="groq_key",
            type="password",
            placeholder="gsk_...",
            label_visibility="collapsed",
        )
    else:
        st.markdown("**Anthropic API Key** ([Get key](https://console.anthropic.com))")
        api_key = st.text_input(
            label="anthropic_key",
            type="password",
            placeholder="sk-ant-...",
            label_visibility="collapsed",
        )

    st.markdown("<br>", unsafe_allow_html=True)

    # Analyze button
    analyze_btn = st.button(
        "🔍 Analyze Company",
        use_container_width=True,
        type="primary",
        disabled=not (ticker_input and api_key),
    )

    st.markdown("---")

    # How it works
    with st.expander("ℹ️ How it works"):
        st.markdown("""
**Step 1 — Scraping (~15s)**
Pulls data from Yahoo Finance, SEC EDGAR, Google News, and Insider filings.

**Step 2 — Analysis (~20s)**
Sends structured data to the selected LLM with a verified-facts anchor to prevent hallucinations.

**Step 3 — Verification (~5s)**
A second AI pass checks every claim against the source data and flags anything unverifiable.

**Your key is never stored.**
It's used for the API call and discarded when the session ends.
        """)

    with st.expander("💰 Cost estimate"):
        st.markdown("""
| Provider | Cost per analysis |
|----------|-----------------|
| Groq (Llama 3.3) | **Free** |
| Anthropic (Claude) | ~$0.05–0.08 |

Groq has a generous free tier — hundreds of analyses per day.
        """)

    # Previous analyses in this session
    if "report_history" in st.session_state and st.session_state.report_history:
        st.markdown("---")
        st.markdown("**This Session**")
        for item in reversed(st.session_state.report_history[-5:]):
            signal_icon = {"STRONG BUY":"🟢","BUY":"🟩","HOLD":"🟡",
                           "SELL":"🟧","STRONG SELL":"🔴"}.get(item["signal"],"⚪")
            st.markdown(f"{signal_icon} **{item['ticker']}** — {item['signal']} ({item['score']}/10)")


# ─────────────────────────────────────────────────────────────────────────────
# MAIN AREA
# ─────────────────────────────────────────────────────────────────────────────

# Header
st.markdown('<p class="main-title">Equity Intelligence</p>', unsafe_allow_html=True)
st.markdown('<p class="main-subtitle">Institutional-grade investment analysis · Powered by AI</p>', unsafe_allow_html=True)
st.markdown("<br>", unsafe_allow_html=True)


# ─── WELCOME STATE (no analysis yet) ─────────────────────────────────────────
if "current_report" not in st.session_state:
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown("""
        **📡 What we scrape**
        - Yahoo Finance (20+ financial ratios)
        - SEC EDGAR (5-year filing history)
        - Google News + Yahoo Finance RSS
        - Form 4 insider transactions
        """)
    with col2:
        st.markdown("""
        **🧠 What AI analyzes**
        - Revenue trend & growth quality
        - Margin expansion/compression
        - Competitive moat strength
        - 7-pillar composite scorecard
        """)
    with col3:
        st.markdown("""
        **🛡️ Hallucination guards**
        - Verified facts anchor
        - Conservative prompt rules
        - Second-pass verification
        - Sector risk injection
        """)

    st.markdown("---")
    st.markdown("*Enter a ticker and your API key in the sidebar to begin.*")


# ─── ANALYSIS TRIGGER ────────────────────────────────────────────────────────
if analyze_btn and ticker_input and api_key:

    # Clear previous report
    if "current_report" in st.session_state:
        del st.session_state["current_report"]
    if "raw_data" in st.session_state:
        del st.session_state["raw_data"]

    # Progress display
    progress_container = st.container()

    with progress_container:
        st.markdown(f"### Analyzing **{ticker_input}**")
        progress_bar = st.progress(0)
        status_text  = st.empty()
        detail_text  = st.empty()

        try:
            # ── STEP 1: SCRAPING ─────────────────────────────────────
            status_text.markdown("**Step 1/3** — Collecting market data...")
            detail_text.markdown("*Connecting to Yahoo Finance, SEC EDGAR, and news feeds...*")
            progress_bar.progress(5)

            # Check if we already have data for this ticker (avoid re-scraping)
            cache_file = f"data/{ticker_input}_raw.json"
            if os.path.exists(cache_file):
                file_age_hours = (time.time() - os.path.getmtime(cache_file)) / 3600
                if file_age_hours < 4:  # Use cache if less than 4 hours old
                    detail_text.markdown(f"*Using cached data from {file_age_hours:.1f}h ago...*")
                    with open(cache_file) as f:
                        raw_data = json.load(f)
                    progress_bar.progress(40)
                else:
                    raw_data = run_all_scrapers(ticker_input)
                    os.makedirs("data", exist_ok=True)
                    with open(cache_file, "w") as f:
                        json.dump(raw_data, f, indent=2, default=str)
                    progress_bar.progress(40)
            else:
                raw_data = run_all_scrapers(ticker_input)
                os.makedirs("data", exist_ok=True)
                with open(cache_file, "w") as f:
                    json.dump(raw_data, f, indent=2, default=str)
                progress_bar.progress(40)

            # Data quality check
            quality = get_data_quality_score(raw_data)
            company_name = raw_data.get("meta", {}).get("company_name", ticker_input)

            detail_text.markdown(
                f"*Data collected for **{company_name}** — "
                f"Quality score: **{quality['score']}/{quality['max_score']}** ({quality['grade']})*"
            )

            succeeded = raw_data.get("collection_summary", {}).get("sources_succeeded", [])
            failed    = raw_data.get("collection_summary", {}).get("sources_failed", [])

            if failed:
                st.warning(f"⚠️ Some sources failed: {', '.join(failed)}. Analysis will proceed with available data.")

            # ── STEP 2: LLM ANALYSIS ─────────────────────────────────
            status_text.markdown("**Step 2/3** — Running AI analysis...")
            detail_text.markdown(
                f"*Sending {quality['score']*10}+ data points to "
                f"{'Llama 3.3 via Groq' if provider=='groq' else 'Claude via Anthropic'}...*"
            )
            progress_bar.progress(50)

            result = analyze_company(raw_data, api_key, provider)

            if result["status"] == "error":
                st.error(f"❌ Analysis failed: {result['error']}")
                st.stop()

            progress_bar.progress(80)

            # ── STEP 3: VERIFICATION ─────────────────────────────────
            status_text.markdown("**Step 3/3** — Running verification pass...")
            detail_text.markdown("*Checking all claims against source data...*")
            progress_bar.progress(90)

            report       = result["report"]
            hal_flags    = report.get("hallucination_flags", [])
            flag_count   = len(hal_flags)

            progress_bar.progress(100)
            status_text.markdown(f"✅ **Complete!** Analyzed in ~{raw_data.get('collection_summary',{}).get('total_time_sec',0)+25:.0f}s")
            detail_text.markdown(
                f"*Verification: {'⚠️ ' + str(flag_count) + ' claim(s) flagged' if flag_count else '✅ No issues found'}*"
            )

            # Save to session state
            st.session_state["current_report"] = report
            st.session_state["raw_data"]       = raw_data
            st.session_state["company_name"]   = company_name

            # Add to history
            if "report_history" not in st.session_state:
                st.session_state["report_history"] = []

            sc = report.get("composite_scorecard", {})
            st.session_state["report_history"].append({
                "ticker":  ticker_input,
                "signal":  report.get("investment_signal", "HOLD"),
                "score":   sc.get("weighted_score", "?"),
                "time":    datetime.now().strftime("%H:%M"),
            })

            time.sleep(1)
            st.rerun()

        except Exception as e:
            st.error(f"❌ Unexpected error: {str(e)}")
            st.markdown("**Troubleshooting:**")
            st.markdown("- Check your API key is correct")
            st.markdown("- Make sure you have internet connection")
            st.markdown(f"- Error details: `{str(e)}`")


# ─── REPORT DISPLAY ──────────────────────────────────────────────────────────
if "current_report" in st.session_state:
    report       = st.session_state["current_report"]
    company_name = st.session_state.get("company_name", "")
    hal_flags    = report.get("hallucination_flags", [])
    meta         = report.get("_meta", {})
    sc           = report.get("composite_scorecard", {})
    quant        = report.get("quantitative_analysis", {})
    qual         = report.get("qualitative_analysis", {})
    risk         = report.get("risk_analysis", {})
    sent         = report.get("insider_and_sentiment_analysis", {})
    rec          = report.get("investment_recommendation", {})

    signal  = report.get("investment_signal", "HOLD")
    conv    = report.get("conviction_level", "")
    ws      = sc.get("weighted_score", 0)
    ticker  = report.get("ticker", "")

    # ── HALLUCINATION WARNING ─────────────────────────────────────────
    if hal_flags:
        issues_html = "".join([
            f'<div class="hal-item">⚠ <b>{f.get("issue","")}</b>: {f.get("claim","")[:80]} — {f.get("explanation","")}</div>'
            for f in hal_flags
        ])
        st.markdown(f"""
        <div class="hal-warning">
            <div class="hal-warning-title">⚠ Verification Notice: {len(hal_flags)} claim(s) could not be fully verified from source data</div>
            {issues_html}
        </div>
        """, unsafe_allow_html=True)

    # ── TOP SUMMARY ROW ───────────────────────────────────────────────
    signal_class = {
        "STRONG BUY": "signal-strong-buy", "BUY": "signal-buy",
        "HOLD": "signal-hold", "SELL": "signal-sell", "STRONG SELL": "signal-strong-sell"
    }.get(signal, "signal-hold")

    col_name, col_signal, col_score, col_model = st.columns([3, 2, 1.5, 2])

    with col_name:
        st.markdown(f"### {company_name} ({ticker})")
        st.markdown(f"*{report.get('analysis_date','')} · {conv} Conviction*")

    with col_signal:
        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown(f'<span class="{signal_class}">{signal}</span>', unsafe_allow_html=True)

    with col_score:
        score_color = "#00875a" if ws >= 7 else "#b8860b" if ws >= 5 else "#c0392b"
        st.markdown(f"""
        <div class="score-display" style="color:{score_color}">{ws}</div>
        <div class="score-label">Score / 10</div>
        """, unsafe_allow_html=True)

    with col_model:
        st.markdown("<br>", unsafe_allow_html=True)
        model_label = "Llama 3.3 (Groq)" if meta.get("provider") == "groq" else "Claude (Anthropic)"
        st.markdown(f"*Model: {model_label}*")

    # ── THESIS ────────────────────────────────────────────────────────
    st.markdown(f"""
    <div class="thesis-block">
        "{report.get('one_line_thesis','')}"
    </div>
    """, unsafe_allow_html=True)

    # ── DOWNLOAD BUTTONS ─────────────────────────────────────────────
    col_dl1, col_dl2, col_dl3 = st.columns([1, 1, 4])

    md_content = generate_markdown_report(report)

    with col_dl1:
        st.download_button(
            label="⬇ Download Report (.md)",
            data=md_content,
            file_name=f"{ticker}_{meta.get('provider','')}_report.md",
            mime="text/markdown",
            use_container_width=True,
        )

    with col_dl2:
        st.download_button(
            label="⬇ Download Data (.json)",
            data=json.dumps(report, indent=2),
            file_name=f"{ticker}_{meta.get('provider','')}_report.json",
            mime="application/json",
            use_container_width=True,
        )

    st.markdown("<br>", unsafe_allow_html=True)

    # ── TABS ──────────────────────────────────────────────────────────
    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "📊 Overview",
        "📈 Quantitative",
        "🏰 Strategy",
        "⚠️ Risks",
        "📰 Sentiment",
        "✅ Recommendation",
    ])

    # ══ TAB 1: OVERVIEW ══════════════════════════════════════════════
    with tab1:
        # Executive summary
        st.markdown('<div class="section-header">Executive Summary</div>', unsafe_allow_html=True)
        st.markdown(report.get("executive_summary", ""))

        st.markdown('<div class="section-header">Composite Scorecard</div>', unsafe_allow_html=True)

        pillars = sc.get("pillars", [])
        if pillars:
            for p in pillars:
                score   = p.get("score_out_of_10", 0)
                weight  = p.get("weight_pct", 0)
                name    = p.get("pillar", "")
                reason  = p.get("reasoning", "")
                pct     = score / 10 * 100

                # Color based on score
                bar_color = "#00875a" if score >= 7 else "#e67e22" if score >= 5 else "#c0392b"

                st.markdown(f"""
                <div class="pillar-row">
                    <div class="pillar-name">{name} <span style="color:#aaa;font-size:0.75rem;">({weight}%)</span></div>
                    <div class="pillar-bar-bg">
                        <div class="pillar-bar-fill" style="width:{pct}%;background:{bar_color};"></div>
                    </div>
                    <div class="pillar-score">{score}/10</div>
                </div>
                """, unsafe_allow_html=True)
                st.markdown(f"<div style='font-size:0.78rem;color:#888;margin:-4px 0 8px 14px;'>{reason}</div>",
                            unsafe_allow_html=True)

            st.markdown(f"""
            <div style='margin-top:16px;padding:16px;background:#f0f0f0;border-radius:8px;'>
                <span style='font-family:DM Mono,monospace;font-size:1.8rem;font-weight:500;'>{ws}/10</span>
                <span style='color:#666;margin-left:12px;font-size:0.9rem;'>{sc.get("score_interpretation","")}</span>
            </div>
            """, unsafe_allow_html=True)

    # ══ TAB 2: QUANTITATIVE ══════════════════════════════════════════
    with tab2:
        # Key metrics table
        metrics = quant.get("key_metrics_table", [])
        if metrics:
            st.markdown('<div class="section-header">Key Metrics</div>', unsafe_allow_html=True)

            cols = st.columns(min(len(metrics), 4))
            for i, m in enumerate(metrics[:8]):
                with cols[i % 4]:
                    sig   = m.get("signal", "NEUTRAL")
                    color = "#00875a" if sig == "POSITIVE" else "#c0392b" if sig == "NEGATIVE" else "#888"
                    icon  = "▲" if sig == "POSITIVE" else "▼" if sig == "NEGATIVE" else "—"
                    st.markdown(f"""
                    <div class="metric-card">
                        <div class="metric-name">{m.get('metric','')}</div>
                        <div class="metric-value" style="color:{color}">{icon} {m.get('value','')}</div>
                        <div class="metric-note">{m.get('benchmark','')} · {m.get('commentary','')[:60]}</div>
                    </div>
                    """, unsafe_allow_html=True)

        # Revenue analysis
        ra = quant.get("revenue_analysis", {})
        st.markdown('<div class="section-header">Revenue Analysis</div>', unsafe_allow_html=True)
        trend_color = {"ACCELERATING":"#00875a","STABLE":"#888","DECELERATING":"#e67e22","NEGATIVE":"#c0392b"}.get(ra.get("trend",""),"#888")
        st.markdown(f"**Trend:** <span style='color:{trend_color};font-weight:600'>{ra.get('trend','?')}</span> | **Quality:** {ra.get('quality_of_growth','?')}", unsafe_allow_html=True)
        st.markdown(ra.get("assessment",""))
        st.caption(ra.get("quality_explanation",""))

        # Profitability
        pa = quant.get("profitability_analysis", {})
        st.markdown('<div class="section-header">Profitability & Margins</div>', unsafe_allow_html=True)
        mt_color = {"EXPANDING":"#00875a","STABLE":"#888","COMPRESSING":"#c0392b"}.get(pa.get("margin_trend",""),"#888")
        st.markdown(f"**Margin Trend:** <span style='color:{mt_color};font-weight:600'>{pa.get('margin_trend','?')}</span>", unsafe_allow_html=True)
        st.markdown(pa.get("assessment",""))
        st.caption(f"Cash conversion: {pa.get('cash_conversion','')}")

        # Balance sheet & valuation side by side
        c1, c2 = st.columns(2)
        with c1:
            ba = quant.get("balance_sheet_analysis", {})
            st.markdown('<div class="section-header">Balance Sheet</div>', unsafe_allow_html=True)
            health = ba.get("financial_health","?")
            h_color = {"STRONG":"#00875a","ADEQUATE":"#888","WEAK":"#e67e22","DISTRESSED":"#c0392b"}.get(health,"#888")
            st.markdown(f"**Health:** <span style='color:{h_color};font-weight:600'>{health}</span>", unsafe_allow_html=True)
            st.markdown(ba.get("assessment",""))

        with c2:
            va = quant.get("valuation_analysis", {})
            st.markdown('<div class="section-header">Valuation</div>', unsafe_allow_html=True)
            rv = va.get("relative_value","?")
            rv_color = {"CHEAP":"#00875a","FAIR":"#888","EXPENSIVE":"#e67e22","VERY EXPENSIVE":"#c0392b"}.get(rv,"#888")
            st.markdown(f"**Relative Value:** <span style='color:{rv_color};font-weight:600'>{rv}</span>", unsafe_allow_html=True)
            st.markdown(va.get("assessment",""))
            st.caption(va.get("implied_expectations",""))

        # Capital allocation
        ca = quant.get("capital_allocation", {})
        st.markdown('<div class="section-header">Capital Allocation</div>', unsafe_allow_html=True)
        st.markdown(f"**Rating:** {ca.get('rating','?')}")
        st.markdown(ca.get("assessment",""))

    # ══ TAB 3: STRATEGY ══════════════════════════════════════════════
    with tab3:
        # Business model
        bm = qual.get("business_model", {})
        st.markdown('<div class="section-header">Business Model</div>', unsafe_allow_html=True)
        st.markdown(f"**Durability:** {bm.get('durability','?')}")
        st.markdown(bm.get("description",""))
        st.caption(bm.get("durability_reasoning",""))

        # Competitive moat
        moat = qual.get("competitive_moat", {})
        st.markdown('<div class="section-header">Competitive Moat</div>', unsafe_allow_html=True)
        moat_color = {"WIDE":"#00875a","NARROW":"#e67e22","NONE":"#c0392b"}.get(moat.get("moat_strength",""),"#888")
        st.markdown(f"**Strength:** <span style='color:{moat_color};font-weight:600'>{moat.get('moat_strength','?')}</span> | **Type:** {moat.get('moat_type','?')}", unsafe_allow_html=True)
        st.markdown(moat.get("moat_analysis",""))
        if moat.get("moat_threats"):
            st.warning(f"⚠ **Moat Threats:** {moat.get('moat_threats','')}")

        # TAM & Catalysts side by side
        c1, c2 = st.columns(2)
        with c1:
            tam = qual.get("tam_analysis", {})
            st.markdown('<div class="section-header">TAM Analysis</div>', unsafe_allow_html=True)
            st.markdown(f"**Stage:** {tam.get('penetration_stage','?')} | **Est. Size:** {tam.get('tam_size','?')}")
            st.markdown(tam.get("description",""))
            st.caption(f"Growth vector: {tam.get('growth_vector','')}")

        with c2:
            catalysts = qual.get("growth_catalysts", [])
            st.markdown('<div class="section-header">Growth Catalysts</div>', unsafe_allow_html=True)
            for c in catalysts:
                mag_color = {"HIGH":"#00875a","MEDIUM":"#888","LOW":"#aaa"}.get(c.get("magnitude",""),"#888")
                st.markdown(f"**{c.get('catalyst','')}**")
                st.markdown(f"<span style='font-size:0.8rem;color:#888'>{c.get('timeline','')} · "
                            f"<span style='color:{mag_color}'>{c.get('magnitude','')} magnitude</span> · "
                            f"{c.get('probability','')} probability</span>",
                            unsafe_allow_html=True)
                st.markdown("")

        # Management & sector
        mgmt = qual.get("management_quality", {})
        st.markdown('<div class="section-header">Management Quality</div>', unsafe_allow_html=True)
        align = mgmt.get("alignment_score","?")
        a_color = {"HIGH":"#00875a","MEDIUM":"#888","LOW":"#c0392b"}.get(align,"#888")
        st.markdown(f"**Alignment:** <span style='color:{a_color};font-weight:600'>{align}</span>", unsafe_allow_html=True)
        st.markdown(mgmt.get("assessment",""))
        for obs in mgmt.get("key_observations",[]):
            st.markdown(f"- {obs}")

        st.markdown('<div class="section-header">Sector Tailwinds</div>', unsafe_allow_html=True)
        st.markdown(qual.get("sector_tailwinds",""))

        st.markdown('<div class="section-header">Customer Concentration Risk</div>', unsafe_allow_html=True)
        conc = qual.get("customer_concentration_risk","INSUFFICIENT_DATA")
        if "INSUFFICIENT" in str(conc).upper():
            st.info("ℹ️ " + str(conc))
        else:
            st.markdown(str(conc))

    # ══ TAB 4: RISKS ═════════════════════════════════════════════════
    with tab4:
        overall_risk = risk.get("overall_risk_level","?")
        risk_color   = {"LOW":"#00875a","MEDIUM":"#e67e22","HIGH":"#c0392b","VERY HIGH":"#7b0000"}.get(overall_risk,"#888")
        st.markdown(f"**Overall Risk Level:** <span style='color:{risk_color};font-size:1.2rem;font-weight:700'>{overall_risk}</span>",
                    unsafe_allow_html=True)
        st.markdown("")

        # Red flags
        flags_list = risk.get("red_flags", [])
        if flags_list:
            st.markdown('<div class="section-header">Red Flags</div>', unsafe_allow_html=True)
            for f in flags_list:
                sev       = f.get("severity","MEDIUM")
                css_class = {"HIGH":"flag-high","MEDIUM":"flag-medium","LOW":"flag-low"}.get(sev,"flag-medium")
                sev_label = {"HIGH":"🔴 HIGH","MEDIUM":"🟡 MEDIUM","LOW":"🟢 LOW"}.get(sev,"⚪")
                st.markdown(f"""
                <div class="{css_class}">
                    <div class="flag-title">{sev_label} — {f.get('flag','')}</div>
                    <div class="flag-detail">{f.get('detail','')}</div>
                    <div class="flag-mitigant">Mitigant: {f.get('mitigant','')}</div>
                </div>
                """, unsafe_allow_html=True)

        # Bear case
        bear = risk.get("bear_case",{})
        st.markdown('<div class="section-header">Bear Case Scenario</div>', unsafe_allow_html=True)
        prob        = bear.get("probability","?")
        prob_color  = {"HIGH":"#c0392b","MEDIUM":"#e67e22","LOW":"#00875a"}.get(prob,"#888")
        st.markdown(f"**Probability:** <span style='color:{prob_color};font-weight:600'>{prob}</span>", unsafe_allow_html=True)
        st.markdown(bear.get("scenario",""))
        for t in bear.get("key_triggers",[]):
            st.markdown(f"- {t}")

        st.markdown('<div class="section-header">Macro Risks</div>', unsafe_allow_html=True)
        st.markdown(risk.get("macro_risks",""))

        # Key risks summary
        key_risks = risk.get("key_risks_summary",[])
        if key_risks:
            st.markdown('<div class="section-header">Risk Summary</div>', unsafe_allow_html=True)
            for i, r_item in enumerate(key_risks, 1):
                st.markdown(f"**{i}.** {r_item}")

    # ══ TAB 5: SENTIMENT ═════════════════════════════════════════════
    with tab5:
        c1, c2 = st.columns(2)

        with c1:
            insider_sig = sent.get("insider_signal","?")
            ins_color   = {"BULLISH":"#00875a","NEUTRAL":"#888","BEARISH":"#c0392b"}.get(insider_sig,"#888")
            st.markdown(f"**Insider Signal:** <span style='color:{ins_color};font-size:1.1rem;font-weight:600'>{insider_sig}</span>",
                        unsafe_allow_html=True)
            st.markdown(sent.get("insider_commentary",""))

        with c2:
            news_sig  = sent.get("news_sentiment","?")
            news_color = {"POSITIVE":"#00875a","MIXED":"#888","NEGATIVE":"#c0392b"}.get(news_sig,"#888")
            st.markdown(f"**News Sentiment:** <span style='color:{news_color};font-size:1.1rem;font-weight:600'>{news_sig}</span>",
                        unsafe_allow_html=True)

        # Notable developments
        devs = sent.get("notable_recent_developments",[])
        if devs:
            st.markdown('<div class="section-header">Notable Developments</div>', unsafe_allow_html=True)
            for d in devs:
                if isinstance(d, dict):
                    st.markdown(f"**{d.get('development','')}**")
                    st.caption(f"→ {d.get('investment_implication','')}")
                else:
                    st.markdown(f"- {d}")

        st.markdown('<div class="section-header">Analyst Consensus</div>', unsafe_allow_html=True)
        st.markdown(sent.get("analyst_consensus_commentary",""))

        # Hallucination flags in detail
        if hal_flags:
            st.markdown('<div class="section-header">⚠ Verification Flags</div>', unsafe_allow_html=True)
            st.markdown("The following claims were flagged as potentially unverifiable:")
            for f in hal_flags:
                issue = f.get("issue","")
                icon  = "🔴" if issue == "HALLUCINATED" else "🟡"
                st.markdown(f"{icon} **{issue}:** {f.get('claim','')}")
                st.caption(f.get("explanation",""))

    # ══ TAB 6: RECOMMENDATION ════════════════════════════════════════
    with tab6:
        # Big signal display
        signal_colors = {
            "STRONG BUY": "#00875a", "BUY": "#1e7e34",
            "HOLD": "#b8860b",
            "SELL": "#c0392b", "STRONG SELL": "#7b0000"
        }
        sig_color = signal_colors.get(signal, "#888")

        st.markdown(f"""
        <div style='text-align:center;padding:32px;background:#f8f8f8;border-radius:12px;margin-bottom:24px;'>
            <div style='font-family:DM Serif Display,serif;font-size:2.5rem;color:{sig_color};font-weight:400;'>{signal}</div>
            <div style='font-size:1rem;color:#888;margin-top:4px;'>{conv} Conviction · Score {ws}/10</div>
        </div>
        """, unsafe_allow_html=True)

        # Return estimates
        c1, c2, c3 = st.columns(3)
        with c1:
            st.metric("Base Case Return",  rec.get("base_case_return","?"))
        with c2:
            st.metric("Bear Case Return",  rec.get("bear_case_return","?"))
        with c3:
            st.metric("Time Horizon",      rec.get("time_horizon","?"))

        # Entry strategy
        st.markdown('<div class="section-header">Entry Strategy</div>', unsafe_allow_html=True)
        st.info(f"📌 {rec.get('entry_strategy','')}")

        # Position sizing
        st.markdown('<div class="section-header">Position Sizing</div>', unsafe_allow_html=True)
        st.markdown(rec.get("position_sizing_rationale",""))

        # Investment thesis
        st.markdown('<div class="section-header">Investment Thesis</div>', unsafe_allow_html=True)
        st.markdown(f"""
        <div class="thesis-block">{rec.get('investment_thesis','')}</div>
        """, unsafe_allow_html=True)

        # Metrics to watch
        watch = rec.get("key_metrics_to_watch",[])
        if watch:
            st.markdown('<div class="section-header">Key Metrics to Monitor</div>', unsafe_allow_html=True)
            for w in watch:
                if isinstance(w, dict):
                    with st.expander(f"📊 {w.get('metric','')}"):
                        st.markdown(f"**Why it matters:** {w.get('why_it_matters','')}")
                        c1, c2 = st.columns(2)
                        with c1:
                            st.success(f"🟢 Bull: {w.get('bull_threshold','')}")
                        with c2:
                            st.error(f"🔴 Bear: {w.get('bear_threshold','')}")

        # What would change our mind
        st.markdown('<div class="section-header">What Would Change Our Mind</div>', unsafe_allow_html=True)
        st.warning(f"⚡ {rec.get('what_would_change_our_mind','')}")

        # Data gaps
        gaps = report.get("data_gaps",[])
        if gaps:
            st.markdown('<div class="section-header">Data Gaps & Limitations</div>', unsafe_allow_html=True)
            for g in gaps:
                st.markdown(f"- {g}")

    # ── FOOTER ───────────────────────────────────────────────────────
    st.markdown(f"""
    <div class="app-footer">
        Equity Intelligence Platform · Built by Priya Adlakha ·
        Data: Yahoo Finance, SEC EDGAR, News feeds ·
        AI: {meta.get('provider','').title()} ({meta.get('model','')}) ·
        <b>Not financial advice.</b> For research purposes only.
    </div>
    """, unsafe_allow_html=True)
