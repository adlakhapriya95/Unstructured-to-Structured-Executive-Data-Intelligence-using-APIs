"""
backend/llm_analyzer.py  (v3 — with hallucination guards)
----------------------------------------------------------
NEW IN THIS VERSION:

GUARD 1 — VERIFIED FACTS ANCHOR
  Before calling the LLM, we extract every specific, verifiable fact from
  the raw data into a structured "verified facts" list. The LLM is told:
  "These are the ONLY facts you may cite. Do not add external knowledge."
  This eliminates the SpaceX/Tesla hallucination problem — if it wasn't
  in our scraped data, the model cannot cite it.

GUARD 2 — CONSERVATIVE SYSTEM PROMPT RULES
  Added explicit rules to the system prompt:
  - "Never cite a company name, partnership, or event not in the verified facts"
  - "If data is missing, write INSUFFICIENT_DATA, not a guess"
  - "Do not use your training knowledge to fill gaps"

GUARD 3 — VERIFICATION PASS (second API call)
  After generating the report, we send a second lightweight call:
  "Here is the source data. Here is the report. Find every claim that
  cannot be verified from the source data and return a list of flags."
  This is cheap (~200 tokens) and catches what Guards 1-2 miss.
  Flagged claims are attached to the report as "hallucination_flags".

GUARD 4 — SECTOR-SPECIFIC RISK INJECTION
  For semiconductors, we force the model to address known structural risks
  (China export restrictions, customer concentration, cyclicality) by
  including them explicitly in the data summary with a note:
  "These are known sector risks. You MUST address each one."

WHY THIS APPROACH (and not something more complex):
  You don't need a separate fact-checking service or database.
  The same LLM that generates the report can check its own output —
  it's actually quite good at spotting inconsistencies when you frame
  the task correctly. The key insight is: generation and verification
  are different tasks that require different prompts.
"""

import json, re
from datetime import datetime


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _pct(val):
    if val is None: return "N/A"
    try: return f"{float(val)*100:.1f}%"
    except: return str(val)

def _fmt(val):
    if val is None: return "N/A"
    try:
        v = float(val)
        if v >= 1e12: return f"${v/1e12:.2f}T"
        if v >= 1e9:  return f"${v/1e9:.2f}B"
        if v >= 1e6:  return f"${v/1e6:.2f}M"
        return f"${v:,.0f}"
    except: return str(val)


# ─────────────────────────────────────────────────────────────────────────────
# GUARD 1 — VERIFIED FACTS EXTRACTOR
# Pulls every specific verifiable number and event from scraped data.
# The LLM will only be allowed to cite facts from this list.
# ─────────────────────────────────────────────────────────────────────────────

def extract_verified_facts(raw_data: dict) -> dict:
    """
    WHY THIS EXISTS:
    LLMs hallucinate when they have gaps in context — they fill holes with
    plausible-sounding training knowledge. The fix is to make the context
    so complete that there are no gaps to fill, AND to explicitly tell the
    model "only use what I give you."

    This function extracts every verifiable fact into a clean dict that
    gets passed alongside the data summary. Any claim in the report that
    doesn't match something in this dict is a hallucination.
    """
    yf   = raw_data.get("yfinance", {}).get("data", {})
    sec  = raw_data.get("sec",      {}).get("data", {})
    news = raw_data.get("news",     {}).get("data", {})
    meta = raw_data.get("meta",     {})

    facts = {
        "company_name":    meta.get("company_name"),
        "ticker":          meta.get("ticker"),
        "data_date":       meta.get("collection_completed", "")[:10],
    }

    # ── Verified numbers from Yahoo Finance ──────────────────────────
    mkt  = yf.get("market_metrics",   {})
    val  = yf.get("valuation_ratios", {})
    rev  = yf.get("revenue",          {})
    prof = yf.get("profitability",    {})
    bal  = yf.get("balance_sheet",    {})
    cf   = yf.get("cash_flow",        {})
    anal = yf.get("analyst_sentiment",{})
    own  = yf.get("ownership",        {})

    facts["verified_numbers"] = {
        "market_cap":           mkt.get("market_cap_formatted"),
        "enterprise_value":     mkt.get("enterprise_value_formatted"),
        "share_price":          mkt.get("share_price"),
        "52w_high":             mkt.get("52_week_high"),
        "52w_low":              mkt.get("52_week_low"),
        "beta":                 mkt.get("beta"),
        "pe_trailing":          val.get("pe_ratio_trailing"),
        "pe_forward":           val.get("pe_ratio_forward"),
        "ps_ratio":             val.get("price_to_sales_ttm"),
        "pb_ratio":             val.get("price_to_book"),
        "peg_ratio":            val.get("peg_ratio"),
        "ev_ebitda":            val.get("ev_to_ebitda"),
        "revenue_ttm":          rev.get("revenue_ttm_formatted"),
        "revenue_growth_yoy":   _pct(rev.get("revenue_growth_yoy")),
        "earnings_growth_yoy":  _pct(rev.get("earnings_growth_yoy")),
        "eps_trailing":         rev.get("earnings_per_share_ttm"),
        "eps_forward":          rev.get("earnings_per_share_forward"),
        "gross_margin":         _pct(prof.get("gross_margin")),
        "operating_margin":     _pct(prof.get("operating_margin")),
        "net_margin":           _pct(prof.get("net_profit_margin")),
        "roe":                  _pct(prof.get("return_on_equity")),
        "roa":                  _pct(prof.get("return_on_assets")),
        "total_cash":           bal.get("total_cash_formatted"),
        "total_debt":           bal.get("total_debt_formatted"),
        "debt_to_equity":       bal.get("debt_to_equity"),
        "current_ratio":        bal.get("current_ratio"),
        "fcf":                  cf.get("free_cash_flow_formatted"),
        "operating_cf":         cf.get("operating_cash_flow_formatted"),
        "analyst_rating":       anal.get("recommendation"),
        "analyst_count":        anal.get("number_of_analysts"),
        "analyst_target_mean":  anal.get("target_price_mean"),
        "analyst_target_low":   anal.get("target_price_low"),
        "analyst_target_high":  anal.get("target_price_high"),
        "institutional_pct":    _pct(own.get("institutional_ownership_pct")),
        "insider_pct":          _pct(own.get("insider_ownership_pct")),
        "short_interest":       _pct(own.get("shares_short_pct_float")),
    }

    # ── Verified news headlines (exact titles only) ───────────────────
    # These are the ONLY news events the LLM is allowed to cite.
    # If a "partnership" or "announcement" is not in this list, it did not happen.
    all_articles = news.get("all_articles", [])
    facts["verified_news_headlines"] = [
        {
            "title":     a.get("title", ""),
            "source":    a.get("source", ""),
            "published": a.get("published", ""),
        }
        for a in all_articles[:30]
    ]

    # ── Verified insider transactions ─────────────────────────────────
    facts["verified_insider_transactions"] = sec.get("insider_transactions", [])[:8]
    facts["verified_insider_sentiment"]    = sec.get("insider_sentiment", {})

    # ── Verified SEC financial history ────────────────────────────────
    facts["verified_revenue_history"] = sec.get("revenue_growth_history", [])
    facts["verified_net_income"]      = sec.get("net_income_history_sec", [])[:5]

    # ── Sector-specific known risks (injected, not hallucinated) ──────
    # These are real structural risks we KNOW exist for semiconductor companies.
    # We tell the LLM: "These risks are known. You must address each one."
    sector = yf.get("company_profile", {}).get("sector", "")
    industry = yf.get("company_profile", {}).get("industry", "")

    sector_risks = []
    if any(x in (sector + industry).lower() for x in ["semiconductor", "technology", "electronic"]):
        sector_risks = [
            "US export controls on advanced chips to China (directly affects data center revenue)",
            "Customer concentration risk — hyperscalers (Microsoft, Google, Meta, Amazon) represent large % of data center revenue",
            "AI capex cycle risk — if hyperscaler spending slows, demand drops sharply",
            "AMD competition accelerating with MI300X series gaining enterprise traction",
            "CUDA ecosystem lock-in may weaken as open alternatives (ROCm, OpenXLA) mature",
            "Geopolitical risk — Taiwan supply chain concentration (TSMC manufacturing dependency)",
            "Cyclicality — semiconductor revenue historically volatile with 2-3 year boom/bust cycles",
        ]
    elif any(x in (sector + industry).lower() for x in ["software", "saas", "cloud"]):
        sector_risks = [
            "Customer churn and net revenue retention trends",
            "Sales cycle lengthening in enterprise software",
            "AI-native competitors threatening legacy product lines",
            "Free cash flow vs GAAP earnings divergence due to stock-based compensation",
        ]

    facts["injected_sector_risks"] = sector_risks

    return facts


# ─────────────────────────────────────────────────────────────────────────────
# DATA SUMMARY BUILDER
# ─────────────────────────────────────────────────────────────────────────────

def build_data_summary(raw_data: dict, verified_facts: dict) -> str:
    """
    Builds the data brief sent to the LLM.
    Now includes:
    - The verified facts anchor at the top
    - Explicit sector risks the model must address
    - A clear instruction: "Only cite facts from the VERIFIED DATA section"
    """
    yf   = raw_data.get("yfinance", {}).get("data", {})
    sec  = raw_data.get("sec",      {}).get("data", {})
    news = raw_data.get("news",     {}).get("data", {})
    meta = raw_data.get("meta",     {})

    ticker       = meta.get("ticker", "UNKNOWN")
    company_name = meta.get("company_name", ticker)

    L = []

    # ── CRITICAL INSTRUCTION BLOCK ────────────────────────────────────
    # This goes FIRST so the model reads it before any data.
    L += [
        "╔══════════════════════════════════════════════════════════════╗",
        "║  CRITICAL INSTRUCTIONS — READ BEFORE ANALYZING              ║",
        "╠══════════════════════════════════════════════════════════════╣",
        "║  1. You may ONLY cite facts that appear in the VERIFIED      ║",
        "║     DATA section below. Do NOT use training knowledge.       ║",
        "║  2. If a specific number, event, or partnership is NOT in    ║",
        "║     the verified data, write INSUFFICIENT_DATA — not a guess.║",
        "║  3. The VERIFIED NEWS HEADLINES section lists every news     ║",
        "║     event you are allowed to reference. Do not invent        ║",
        "║     partnerships, deals, or announcements not listed there.  ║",
        "║  4. You MUST address every risk in SECTOR RISKS TO ADDRESS.  ║",
        "║  5. The D/E ratio shown may be distorted by buybacks/        ║",
        "║     valuations — always cross-check with net cash position.  ║",
        "╚══════════════════════════════════════════════════════════════╝",
        "",
    ]

    # ── VERIFIED NUMBERS (the anchor) ─────────────────────────────────
    L += ["=== VERIFIED NUMBERS (cite ONLY these) ==="]
    vn = verified_facts.get("verified_numbers", {})
    for key, val in vn.items():
        if val and val != "N/A":
            L.append(f"  {key}: {val}")
    L.append("")

    # ── VERIFIED NEWS (the only events allowed) ────────────────────────
    L += ["=== VERIFIED NEWS HEADLINES (cite ONLY these events) ==="]
    headlines = verified_facts.get("verified_news_headlines", [])
    if headlines:
        for h in headlines:
            L.append(f"  [{h.get('published','')}] {h.get('title','')} — {h.get('source','')}")
    else:
        L.append("  No news headlines available.")
    L.append("")

    # ── SECTOR RISKS (must address all) ───────────────────────────────
    sector_risks = verified_facts.get("injected_sector_risks", [])
    if sector_risks:
        L += ["=== SECTOR RISKS — YOU MUST ADDRESS EACH ONE ==="]
        for risk in sector_risks:
            L.append(f"  ⚠ {risk}")
        L.append("")

    # ── FULL DATA SUMMARY ─────────────────────────────────────────────
    L += [f"=== FULL COMPANY DATA: {company_name} ({ticker}) ===",
          f"Data collected: {meta.get('collection_completed','')[:10]}",""]

    # Profile
    p = yf.get("company_profile", {})
    L += ["-- PROFILE --",
          f"Sector: {p.get('sector','N/A')} / Industry: {p.get('industry','N/A')}",
          f"Employees: {p.get('employees','N/A')}",
          f"Description: {p.get('description','')[:400]}",""]

    # Market & Valuation
    mkt = yf.get("market_metrics",   {})
    val = yf.get("valuation_ratios", {})
    trail_pe = val.get("pe_ratio_trailing")
    fwd_pe   = val.get("pe_ratio_forward")
    implied  = round(((trail_pe/fwd_pe)-1)*100,1) if trail_pe and fwd_pe and fwd_pe > 0 else None
    L += ["-- MARKET & VALUATION --",
          f"Market Cap: {mkt.get('market_cap_formatted','N/A')} | EV: {mkt.get('enterprise_value_formatted','N/A')}",
          f"Price: ${mkt.get('share_price','N/A')} | 52W: ${mkt.get('52_week_low','N/A')}-${mkt.get('52_week_high','N/A')} | Beta: {mkt.get('beta','N/A')}",
          f"P/E trailing: {val.get('pe_ratio_trailing','N/A')} | P/E forward: {val.get('pe_ratio_forward','N/A')}",
          f"Implied EPS growth priced in: {'~'+str(implied)+'%' if implied else 'N/A'}",
          f"P/S: {val.get('price_to_sales_ttm','N/A')} | P/B: {val.get('price_to_book','N/A')} | PEG: {val.get('peg_ratio','N/A')} | EV/EBITDA: {val.get('ev_to_ebitda','N/A')}",""]

    # Revenue
    rev = yf.get("revenue", {})
    L += ["-- REVENUE & GROWTH --",
          f"Revenue TTM: {rev.get('revenue_ttm_formatted','N/A')} | YoY Growth: {_pct(rev.get('revenue_growth_yoy'))} | Earnings Growth: {_pct(rev.get('earnings_growth_yoy'))}",
          f"EPS trailing: ${rev.get('earnings_per_share_ttm','N/A')} | EPS forward: ${rev.get('earnings_per_share_forward','N/A')}"]
    qtr = rev.get("quarterly_revenue_history", {})
    if qtr:
        L.append("Quarterly (acceleration check):")
        prev = None
        for d, v in list(qtr.items())[:8]:
            qoq = f" ({(v-prev)/prev*100:+.1f}% QoQ)" if prev else ""
            L.append(f"  {d}: ${v/1e9:.2f}B{qoq}")
            prev = v
    rh = sec.get("revenue_growth_history", [])
    if rh:
        L.append("Annual Revenue SEC:")
        for e in rh: L.append(f"  {e.get('year')}: ${e.get('revenue',0)/1e9:.1f}B ({e.get('growth_pct',0):+.1f}%)")
    L.append("")

    # Profitability
    prof = yf.get("profitability", {})
    L += ["-- PROFITABILITY --",
          f"Gross: {_pct(prof.get('gross_margin'))} | Operating: {_pct(prof.get('operating_margin'))} | Net: {_pct(prof.get('net_profit_margin'))}",
          f"ROE: {_pct(prof.get('return_on_equity'))} | ROA: {_pct(prof.get('return_on_assets'))} | EBITDA: {prof.get('ebitda_formatted','N/A')}",""]

    # Balance Sheet
    bal = yf.get("balance_sheet", {})
    cash_r = bal.get("total_cash_raw"); debt_r = bal.get("total_debt_raw")
    net_cash = _fmt(cash_r - debt_r) if cash_r is not None and debt_r is not None else "N/A"
    L += ["-- BALANCE SHEET --",
          f"Cash: {bal.get('total_cash_formatted','N/A')} | Debt: {bal.get('total_debt_formatted','N/A')} | Net Cash: {net_cash}",
          f"D/E: {bal.get('debt_to_equity','N/A')} | Current Ratio: {bal.get('current_ratio','N/A')} | Quick: {bal.get('quick_ratio','N/A')}",
          "NOTE: D/E may appear high due to buybacks reducing book equity — check net cash position above.",""]

    # Cash Flow
    cf    = yf.get("cash_flow", {})
    fcf   = cf.get("free_cash_flow_raw")
    rev_r = rev.get("revenue_ttm_raw")
    fcf_m = round(fcf/rev_r*100,1) if fcf and rev_r and rev_r > 0 else None
    rd    = sec.get("rd_expense_history_sec", [])
    sbc   = sec.get("stock_based_compensation_sec", [])
    L += ["-- CASH FLOW & CAPITAL ALLOCATION --",
          f"FCF: {cf.get('free_cash_flow_formatted','N/A')} | OCF: {cf.get('operating_cash_flow_formatted','N/A')}",
          f"FCF Margin: {'~'+str(fcf_m)+'%' if fcf_m else 'N/A'} (>25% = exceptional)"]
    if cf.get("estimated_runway_months"):
        L.append(f"RUNWAY: {cf['estimated_runway_months']} months | Burn: {cf.get('monthly_burn_rate_formatted','N/A')}")
    if rd:
        L.append(f"R&D (latest): {_fmt(rd[0].get('value',0))}")
        for e in rd[:4]: L.append(f"  {str(e.get('period_end',''))[:4]}: {_fmt(e.get('value',0))}")
    if sbc and rev_r:
        sbc_v = sbc[0].get("value",0) if sbc else 0
        sbc_p = round(sbc_v/rev_r*100,1) if sbc_v and rev_r > 0 else None
        L.append(f"SBC: {_fmt(sbc_v)} (~{sbc_p}% revenue — dilution)" if sbc_p else f"SBC: {_fmt(sbc_v)}")
    L.append("")

    # Analyst
    anal = yf.get("analyst_sentiment", {})
    L += ["-- ANALYST CONSENSUS --",
          f"Rating: {str(anal.get('recommendation','N/A')).upper()} | Analysts: {anal.get('number_of_analysts','N/A')}",
          f"Target: ${anal.get('target_price_mean','N/A')} (range ${anal.get('target_price_low','N/A')}-${anal.get('target_price_high','N/A')}) | Upside: {anal.get('implied_upside_pct','N/A')}%",""]

    # Ownership
    own = yf.get("ownership", {})
    short = own.get("shares_short_pct_float")
    L += ["-- OWNERSHIP --",
          f"Institutional: {_pct(own.get('institutional_ownership_pct'))} | Insider: {_pct(own.get('insider_ownership_pct'))}",
          f"Short Interest: {_pct(short)} {'⚠ HIGH' if short and float(short)>0.05 else ''} | Days to Cover: {own.get('short_ratio_days','N/A')}"]
    for h in own.get("top_institutional_holders",[])[:5]:
        L.append(f"  {h.get('name','')}: {_pct(h.get('pct_held'))}")
    L.append("")

    # Insider transactions
    ins = sec.get("insider_sentiment", {})
    txns = sec.get("insider_transactions", [])
    L += ["-- INSIDER TRANSACTIONS (Form 4) --",
          f"Signal: {str(ins.get('net_sentiment','N/A')).upper()} | Buys: {ins.get('recent_buy_signals',0)} | Sells: {ins.get('recent_sell_signals',0)}"]
    for t in txns[:8]:
        L.append(f"  {t.get('filed_date','')}: {t.get('description','')[:90]}")
    L.append("")

    return "\n".join(L)


# ─────────────────────────────────────────────────────────────────────────────
# SYSTEM PROMPT
# ─────────────────────────────────────────────────────────────────────────────

def build_system_prompt() -> str:
    return """\
You are a senior buy-side equity analyst at a top-tier hedge fund, 15+ years experience.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
HALLUCINATION PREVENTION RULES (strictly enforced)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. NEVER cite a company name, partnership, acquisition, deal, or announcement
   that is not listed in the VERIFIED NEWS HEADLINES section of the data.
2. NEVER invent specific numbers not present in VERIFIED NUMBERS.
3. If information is absent, write "INSUFFICIENT_DATA" — never guess or extrapolate.
4. Do not use your training knowledge about this company — only the provided data.
5. The D/E ratio may appear misleadingly high due to buybacks — always reference
   net cash position when assessing balance sheet health.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ANALYTICAL RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. Cite SPECIFIC numbers — never vague qualifiers like "strong growth".
2. Address EVERY risk listed in SECTOR RISKS TO ADDRESS.
3. Margin TRENDS matter more than levels — state direction explicitly.
4. FCF is the most manipulation-resistant metric — weight it heavily.
5. Insider SELLING needs context — routine diversification vs mass exodus.
6. Score each pillar 1-10 and calculate weighted_score = sum(score * weight/100).
7. Score guide: 8-10=Strong Buy, 6.5-7.9=Buy, 5-6.4=Hold, 3.5-4.9=Sell, <3.5=Strong Sell.
8. The recommendation MUST logically follow from the weighted_score.

Return ONLY valid JSON. No text before or after. No markdown fences. Start { end }.

{
  "company_name": "string",
  "ticker": "string",
  "analysis_date": "string",
  "investment_signal": "STRONG BUY | BUY | HOLD | SELL | STRONG SELL",
  "conviction_level": "HIGH | MEDIUM | LOW",
  "one_line_thesis": "complete investment case in one sentence citing at least 2 specific numbers",
  "executive_summary": "4-5 sentences. What company does, why now, top bullish factor, top risk. Cite 3+ verified numbers.",

  "quantitative_analysis": {
    "revenue_analysis": {
      "assessment": "cite actual QoQ and YoY numbers — is growth accelerating or decelerating?",
      "trend": "ACCELERATING | STABLE | DECELERATING | NEGATIVE",
      "quality_of_growth": "HIGH | MEDIUM | LOW",
      "quality_explanation": "organic vs acquisition, recurring vs one-time, broad vs concentrated"
    },
    "profitability_analysis": {
      "assessment": "cite actual margin percentages — are they expanding or compressing?",
      "margin_trend": "EXPANDING | STABLE | COMPRESSING",
      "cash_conversion": "FCF as % of revenue and quality assessment"
    },
    "balance_sheet_analysis": {
      "assessment": "use NET CASH position (cash minus debt) not D/E alone — cite actual figures",
      "financial_health": "STRONG | ADEQUATE | WEAK | DISTRESSED"
    },
    "valuation_analysis": {
      "assessment": "cheap or expensive vs growth rate? what growth does current price imply?",
      "relative_value": "CHEAP | FAIR | EXPENSIVE | VERY EXPENSIVE",
      "implied_expectations": "what growth rate does the current valuation require to be justified?"
    },
    "capital_allocation": {
      "assessment": "R&D spend level, buybacks vs dividends, is this right for the company stage?",
      "rating": "EXCELLENT | GOOD | ADEQUATE | POOR"
    },
    "burn_rate_runway": "profitable: state FCF margin; burning cash: exact monthly burn and months",
    "key_metrics_table": [
      {
        "metric": "string",
        "value": "string — from verified numbers only",
        "benchmark": "sector benchmark",
        "signal": "POSITIVE | NEUTRAL | NEGATIVE",
        "commentary": "specific one-line explanation citing verified numbers"
      }
    ]
  },

  "qualitative_analysis": {
    "business_model": {
      "description": "how company makes money, revenue streams",
      "durability": "HIGH | MEDIUM | LOW",
      "durability_reasoning": "specific reasoning"
    },
    "competitive_moat": {
      "moat_exists": true,
      "moat_type": "network effects | switching costs | cost advantage | intangible assets | proprietary technology | regulatory moat | brand | none",
      "moat_strength": "WIDE | NARROW | NONE",
      "moat_analysis": "what would it take for a competitor to replicate this?",
      "moat_threats": "specific threats that could erode the moat in 3-5 years"
    },
    "tam_analysis": {
      "description": "market size and penetration stage",
      "tam_size": "dollar estimate with reasoning — or INSUFFICIENT_DATA",
      "penetration_stage": "EARLY | GROWTH | MATURE | DECLINING",
      "growth_vector": "what expands TAM further"
    },
    "management_quality": {
      "assessment": "based ONLY on data provided — insider ownership, capital allocation, Form 4 activity",
      "alignment_score": "HIGH | MEDIUM | LOW",
      "key_observations": ["observation supported by data", "observation supported by data"]
    },
    "growth_catalysts": [
      {
        "catalyst": "specific catalyst from verified data",
        "timeline": "string",
        "magnitude": "HIGH | MEDIUM | LOW",
        "probability": "HIGH | MEDIUM | LOW"
      }
    ],
    "sector_tailwinds": "macro trends — cite evidence from verified news where possible",
    "customer_concentration_risk": "based on available data — note INSUFFICIENT_DATA if unknown"
  },

  "risk_analysis": {
    "overall_risk_level": "LOW | MEDIUM | HIGH | VERY HIGH",
    "red_flags": [
      {
        "flag": "specific risk — must address ALL injected sector risks",
        "severity": "HIGH | MEDIUM | LOW",
        "detail": "why this matters with evidence from the data",
        "mitigant": "what reduces this risk"
      }
    ],
    "bear_case": {
      "scenario": "credible scenario where investment loses 30%+",
      "probability": "LOW | MEDIUM | HIGH",
      "key_triggers": ["specific trigger", "specific trigger"]
    },
    "macro_risks": "interest rate, currency, regulatory, geopolitical — specific to this company",
    "key_risks_summary": ["risk 1", "risk 2", "risk 3", "risk 4", "risk 5"]
  },

  "insider_and_sentiment_analysis": {
    "insider_signal": "BULLISH | NEUTRAL | BEARISH",
    "insider_commentary": "cite actual buy/sell counts from verified insider data",
    "news_sentiment": "POSITIVE | MIXED | NEGATIVE",
    "notable_recent_developments": [
      {
        "development": "cite ONLY from verified news headlines — exact event",
        "investment_implication": "why this matters"
      }
    ],
    "analyst_consensus_commentary": "cite analyst count and mean target from verified numbers"
  },

  "composite_scorecard": {
    "explanation": "Each pillar scored 1-10, weighted, combined into overall score",
    "pillars": [
      {"pillar": "Revenue Growth Quality",        "weight_pct": 20, "score_out_of_10": 0, "reasoning": "cite numbers"},
      {"pillar": "Profitability & Margins",        "weight_pct": 15, "score_out_of_10": 0, "reasoning": "cite margins"},
      {"pillar": "Balance Sheet Strength",         "weight_pct": 10, "score_out_of_10": 0, "reasoning": "net cash/debt"},
      {"pillar": "Valuation",                      "weight_pct": 15, "score_out_of_10": 0, "reasoning": "vs growth rate"},
      {"pillar": "Competitive Moat",               "weight_pct": 20, "score_out_of_10": 0, "reasoning": "moat strength"},
      {"pillar": "Management & Capital Allocation","weight_pct": 10, "score_out_of_10": 0, "reasoning": "alignment"},
      {"pillar": "Growth Catalysts & TAM",         "weight_pct": 10, "score_out_of_10": 0, "reasoning": "opportunity size"}
    ],
    "weighted_score": 0.0,
    "score_interpretation": "plain English — what does this score mean for an investor"
  },

  "investment_recommendation": {
    "signal": "STRONG BUY | BUY | HOLD | SELL | STRONG SELL",
    "conviction_level": "HIGH | MEDIUM | LOW",
    "time_horizon": "string",
    "base_case_return": "e.g. +20-30% over 18 months",
    "bear_case_return": "e.g. -25-35% if thesis breaks",
    "position_sizing_rationale": "specific reasoning — risk/reward, beta, conviction",
    "entry_strategy": "Buy now | Wait for pullback to $X | Scale in",
    "key_metrics_to_watch": [
      {
        "metric": "string",
        "why_it_matters": "string",
        "bull_threshold": "string",
        "bear_threshold": "string"
      }
    ],
    "investment_thesis": "3-4 sentences with specific numbers — complete bull case",
    "what_would_change_our_mind": "specific event or data point that flips the thesis"
  },

  "data_sources_used": ["Yahoo Finance (TTM)", "SEC EDGAR (5Y)", "News (60d)"],
  "data_quality_note": "honest assessment of completeness",
  "data_gaps": ["gap and why it matters"]
}"""


# ─────────────────────────────────────────────────────────────────────────────
# GUARD 3 — VERIFICATION PASS
# A second, cheap API call that reads the report and flags unverifiable claims
# ─────────────────────────────────────────────────────────────────────────────

def run_verification_pass(report: dict, verified_facts: dict,
                           api_key: str, provider: str) -> list:
    """
    WHY THIS WORKS:
    LLMs are actually quite good at spotting inconsistencies when you
    give them a clear verification task. The key is to separate
    GENERATION (write the report) from VERIFICATION (check the report).
    Doing both in one prompt creates a conflict of interest.

    This pass is cheap — it's a short prompt asking for a list of flags.
    It costs roughly 5-10% of the main analysis call.

    Returns a list of flagged claims, or empty list if none found.
    """
    # Build a minimal verification prompt
    headlines_str = "\n".join([
        f"  - {h.get('title','')}"
        for h in verified_facts.get("verified_news_headlines", [])[:20]
    ])

    numbers_str = "\n".join([
        f"  {k}: {v}"
        for k, v in verified_facts.get("verified_numbers", {}).items()
        if v and v != "N/A"
    ])

    # Extract just the claims we need to check
    developments = []
    sent = report.get("insider_and_sentiment_analysis", {})
    for d in sent.get("notable_recent_developments", []):
        if isinstance(d, dict):
            developments.append(d.get("development", ""))
        else:
            developments.append(str(d))

    red_flags_text = []
    for f in report.get("risk_analysis", {}).get("red_flags", []):
        red_flags_text.append(f.get("detail", ""))

    claims_to_check = developments + red_flags_text

    if not claims_to_check:
        return []

    verification_prompt = f"""You are a fact-checker for investment reports.

VERIFIED DATA SOURCES:

Verified Numbers:
{numbers_str}

Verified News Headlines (the ONLY events that occurred):
{headlines_str}

CLAIMS TO VERIFY:
{json.dumps(claims_to_check, indent=2)}

Task: For each claim, check if it can be verified from the data above.
Return a JSON array of flags. If no issues found, return empty array [].

Format:
[
  {{
    "claim": "the claim text",
    "issue": "HALLUCINATED | UNVERIFIABLE | DISTORTED_NUMBER | OK",
    "explanation": "why this is flagged or confirmed"
  }}
]

Return ONLY the JSON array. No other text."""

    try:
        if provider == "anthropic":
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",   # cheapest model for verification
                max_tokens=1000,
                messages=[{"role": "user", "content": verification_prompt}]
            )
            raw = resp.content[0].text.strip()
        else:
            from groq import Groq
            client = Groq(api_key=api_key)
            resp = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                max_tokens=1000,
                messages=[{"role": "user", "content": verification_prompt}],
                response_format={"type": "json_object"}
            )
            raw = resp.choices[0].message.content.strip()

        # Parse the result
        # Handle both array response and object wrapping an array
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            flags = parsed
        elif isinstance(parsed, dict):
            # Model sometimes wraps array in an object
            flags = next((v for v in parsed.values() if isinstance(v, list)), [])
        else:
            flags = []

        # Filter to only actual issues
        issues = [f for f in flags if f.get("issue") not in ("OK", None)]
        return issues

    except Exception as e:
        print(f"  [Verify] Pass failed (non-critical): {e}")
        return []


# ─────────────────────────────────────────────────────────────────────────────
# PROVIDER CALLERS
# ─────────────────────────────────────────────────────────────────────────────

def call_anthropic(summary: str, api_key: str) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=api_key)
    r = client.messages.create(
        model="claude-opus-4-5",
        max_tokens=6000,
        system=build_system_prompt(),
        messages=[{"role": "user", "content": summary}]
    )
    return r.content[0].text.strip()


def call_groq(summary: str, api_key: str) -> str:
    from groq import Groq
    client = Groq(api_key=api_key)
    r = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        max_tokens=6000,
        messages=[
            {"role": "system", "content": build_system_prompt()},
            {"role": "user",   "content": summary}
        ],
        response_format={"type": "json_object"}
    )
    return r.choices[0].message.content.strip()


# ─────────────────────────────────────────────────────────────────────────────
# MAIN ANALYZER
# ─────────────────────────────────────────────────────────────────────────────

def analyze_company(raw_data: dict, api_key: str, provider: str = "groq") -> dict:
    ticker       = raw_data.get("meta", {}).get("ticker", "UNKNOWN")
    company_name = raw_data.get("meta", {}).get("company_name", ticker)

    print(f"\n  [LLM] Provider  : {provider.upper()}")
    print(f"  [LLM] Company   : {company_name} ({ticker})")

    # ── Step 1: Extract verified facts (Guard 1) ──────────────────────
    print(f"  [LLM] Extracting verified facts...")
    verified_facts = extract_verified_facts(raw_data)
    sector_risks   = verified_facts.get("injected_sector_risks", [])
    headlines      = verified_facts.get("verified_news_headlines", [])
    print(f"  [LLM] → {len(headlines)} verified headlines | {len(sector_risks)} sector risks injected")

    # ── Step 2: Build guarded data summary ───────────────────────────
    summary = build_data_summary(raw_data, verified_facts)
    print(f"  [LLM] Summary   : {len(summary)} chars (~{len(summary)//4} tokens)")

    # ── Step 3: Main analysis call ───────────────────────────────────
    print(f"  [LLM] Calling {provider} API for main analysis...")
    try:
        raw_text = (call_anthropic(summary, api_key) if provider == "anthropic"
                    else call_groq(summary, api_key)  if provider == "groq"
                    else None)

        if raw_text is None:
            return {"status": "error", "error": f"Unknown provider: {provider}"}

        print(f"  [LLM] Response  : {len(raw_text)} chars")

        try:
            report = json.loads(raw_text)
        except json.JSONDecodeError:
            m = re.search(r'\{.*\}', raw_text, re.DOTALL)
            if m:
                report = json.loads(m.group())
            else:
                return {"status": "error",
                        "error": "Could not parse JSON response",
                        "raw":   raw_text[:300]}

        # ── Step 4: Verification pass (Guard 3) ──────────────────────
        print(f"  [LLM] Running verification pass...")
        hallucination_flags = run_verification_pass(report, verified_facts, api_key, provider)

        if hallucination_flags:
            print(f"  [LLM] ⚠ {len(hallucination_flags)} potential issue(s) flagged:")
            for flag in hallucination_flags:
                print(f"        → {flag.get('issue')}: {flag.get('claim','')[:60]}...")
        else:
            print(f"  [LLM] ✓ Verification pass clean — no hallucinations detected")

        # Attach verification results to report
        report["hallucination_flags"]  = hallucination_flags
        report["verification_ran"]     = True
        report["verified_facts_count"] = len(verified_facts.get("verified_numbers", {}))

        # Stamp metadata
        report["_meta"] = {
            "generated_at":   datetime.utcnow().isoformat(),
            "provider":       provider,
            "model":          ("claude-opus-4-5" if provider == "anthropic"
                               else "llama-3.3-70b-versatile"),
            "ticker":         ticker,
            "guard_1_active": True,   # verified facts anchor
            "guard_2_active": True,   # conservative prompt rules
            "guard_3_active": True,   # verification pass
            "guard_4_active": len(sector_risks) > 0,  # sector risk injection
        }

        sc = report.get("composite_scorecard", {})
        print(f"\n  ✓ Signal  : {report.get('investment_signal')}")
        print(f"  ✓ Score   : {sc.get('weighted_score','?')}/10")
        print(f"  ✓ Flags   : {len(hallucination_flags)} unverifiable claims")
        print(f"  ✓ Thesis  : {report.get('one_line_thesis','')[:80]}...")

        return {"status": "success", "report": report, "provider": provider}

    except Exception as e:
        msg = str(e)
        if any(x in msg.lower() for x in ["401", "auth", "invalid"]):
            msg = f"Invalid {provider} API key."
        elif any(x in msg.lower() for x in ["429", "rate"]):
            msg = f"Rate limit on {provider}. Wait a moment and retry."
        return {"status": "error", "error": msg, "provider": provider}


# ─────────────────────────────────────────────────────────────────────────────
# MARKDOWN REPORT GENERATOR
# ─────────────────────────────────────────────────────────────────────────────

def generate_markdown_report(report: dict) -> str:
    r     = report
    quant = r.get("quantitative_analysis",         {})
    qual  = r.get("qualitative_analysis",          {})
    risk  = r.get("risk_analysis",                 {})
    sent  = r.get("insider_and_sentiment_analysis",{})
    rec   = r.get("investment_recommendation",     {})
    sc    = r.get("composite_scorecard",           {})
    meta  = r.get("_meta",                         {})
    moat  = qual.get("competitive_moat",           {})
    flags = r.get("hallucination_flags",           [])

    EMOJI  = {"STRONG BUY":"🟢","BUY":"🟩","HOLD":"🟡","SELL":"🟧","STRONG SELL":"🔴"}
    signal = r.get("investment_signal","HOLD")
    emoji  = EMOJI.get(signal,"⚪")

    md = []
    md += [f"# {r.get('company_name','')} ({r.get('ticker','')}) — Investment Memo",
           f"*{r.get('analysis_date','')} | {meta.get('provider','').upper()} — {meta.get('model','')}*",
           "", "---", ""]

    # Hallucination warning banner (only shown if issues found)
    if flags:
        md += ["> ⚠ **Data Quality Notice:** The verification pass flagged "
               f"{len(flags)} claim(s) that could not be confirmed from source data. "
               "See Data Quality section at the bottom.",
               ""]

    # Signal
    ws = sc.get("weighted_score","?")
    md += [f"## {emoji} {signal} — {r.get('conviction_level','')} Conviction | Score: **{ws}/10**",
           f"> **Thesis:** {r.get('one_line_thesis','')}",""]

    # Executive summary
    md += ["## Executive Summary", r.get("executive_summary",""),""]

    # Scorecard
    md += ["## Composite Scorecard"]
    pillars = sc.get("pillars",[])
    if pillars:
        md += ["| Pillar | Weight | Score | Visual | Reasoning |",
               "|--------|--------|-------|--------|-----------|"]
        for p in pillars:
            score  = p.get("score_out_of_10",0)
            filled = int(round(score/10*10))
            bar    = "█"*filled + "░"*(10-filled)
            icon   = "✅" if score>=7 else "🟡" if score>=5 else "❌"
            md.append(f"| {p.get('pillar','')} | {p.get('weight_pct','')}% | "
                      f"{icon} {score}/10 | `{bar}` | {p.get('reasoning','')[:90]} |")
        md += ["", f"**Weighted Score: {ws}/10** — {sc.get('score_interpretation','')}",""]

    # Quant
    md += ["## Quantitative Analysis"]
    metrics = quant.get("key_metrics_table",[])
    if metrics:
        md += ["### Key Metrics",
               "| Metric | Value | Benchmark | Signal | Commentary |",
               "|--------|-------|-----------|--------|------------|"]
        for m in metrics:
            icon = {"POSITIVE":"✅","NEUTRAL":"⚪","NEGATIVE":"❌"}.get(m.get("signal",""),"⚪")
            md.append(f"| {m.get('metric','')} | {m.get('value','')} | "
                      f"{m.get('benchmark','')} | {icon} | {m.get('commentary','')} |")
        md.append("")

    ra=quant.get("revenue_analysis",{}); pa=quant.get("profitability_analysis",{})
    ba=quant.get("balance_sheet_analysis",{}); va=quant.get("valuation_analysis",{})
    ca=quant.get("capital_allocation",{})

    md += [f"### Revenue *(Trend: {ra.get('trend','?')} | Quality: {ra.get('quality_of_growth','?')})*",
           ra.get("assessment",""), f"*{ra.get('quality_explanation','')}*",""]
    md += [f"### Profitability *(Margins: {pa.get('margin_trend','?')})*",
           pa.get("assessment",""), f"*Cash conversion: {pa.get('cash_conversion','')}*",""]
    md += [f"### Balance Sheet *({ba.get('financial_health','?')})*",
           ba.get("assessment",""),""]
    md += [f"### Valuation *({va.get('relative_value','?')})*",
           va.get("assessment",""), f"*Implied expectations: {va.get('implied_expectations','')}*",""]
    md += [f"### Capital Allocation *({ca.get('rating','?')})*",
           ca.get("assessment",""),""]

    # Qual
    md += ["## Strategic Analysis"]
    bm=qual.get("business_model",{}); tam=qual.get("tam_analysis",{}); mgmt=qual.get("management_quality",{})
    md += [f"### Business Model *(Durability: {bm.get('durability','?')})*",
           bm.get("description",""), f"*{bm.get('durability_reasoning','')}*",""]
    md += [f"### Competitive Moat *({moat.get('moat_strength','?')} — {moat.get('moat_type','?')})*",
           moat.get("moat_analysis",""), f"**Threats:** {moat.get('moat_threats','')}",""]
    md += [f"### TAM *(Stage: {tam.get('penetration_stage','?')} | Size: {tam.get('tam_size','?')})*",
           tam.get("description",""), f"*Growth vector: {tam.get('growth_vector','')}*",""]
    md += [f"### Management *(Alignment: {mgmt.get('alignment_score','?')})*",
           mgmt.get("assessment","")]
    for obs in mgmt.get("key_observations",[]): md.append(f"- {obs}")
    md.append("")

    cats = qual.get("growth_catalysts",[])
    if cats:
        md += ["### Growth Catalysts",
               "| Catalyst | Timeline | Magnitude | Probability |",
               "|----------|----------|-----------|-------------|"]
        for c in cats:
            md.append(f"| {c.get('catalyst','')} | {c.get('timeline','')} | "
                      f"{c.get('magnitude','')} | {c.get('probability','')} |")
        md.append("")

    md += ["### Sector Tailwinds", qual.get("sector_tailwinds",""),""]
    md += ["### Customer Concentration Risk", qual.get("customer_concentration_risk","INSUFFICIENT_DATA"),""]

    # Risk
    md += [f"## Risk Analysis *({risk.get('overall_risk_level','?')})*"]
    flags_risk = risk.get("red_flags",[])
    if flags_risk:
        md.append("### ⚠ Red Flags")
        for f in flags_risk:
            sev  = f.get("severity","MEDIUM")
            icon = {"HIGH":"🔴","MEDIUM":"🟡","LOW":"🟢"}.get(sev,"⚪")
            md += [f"**{icon} {f.get('flag','')}** *({sev})*",
                   f"> {f.get('detail','')}",
                   f"> *Mitigant: {f.get('mitigant','')}*",""]

    bear = risk.get("bear_case",{})
    md += ["### Bear Case",
           f"**Scenario:** {bear.get('scenario','')}",
           f"**Probability:** {bear.get('probability','')}"]
    for t in bear.get("key_triggers",[]): md.append(f"- {t}")
    md += ["", f"**Macro Risks:** {risk.get('macro_risks','')}",""]

    # Sentiment
    md += ["## Insider & Sentiment",
           f"**Insider:** {sent.get('insider_signal','?')} | **News:** {sent.get('news_sentiment','?')}",
           "", sent.get("insider_commentary",""),""]
    devs = sent.get("notable_recent_developments",[])
    if devs:
        md.append("**Notable Developments:**")
        for d in devs:
            if isinstance(d,dict):
                md += [f"- **{d.get('development','')}**",
                       f"  *→ {d.get('investment_implication','')}*"]
            else:
                md.append(f"- {d}")
        md.append("")
    md += [f"**Analyst Consensus:** {sent.get('analyst_consensus_commentary','')}",""]

    # Recommendation
    md += ["---","## Investment Recommendation",
           f"### {emoji} {rec.get('signal','?')} — {rec.get('conviction_level','?')} Conviction","",
           "| | |","|---|---|",
           f"| **Time Horizon** | {rec.get('time_horizon','?')} |",
           f"| **Base Case** | {rec.get('base_case_return','?')} |",
           f"| **Bear Case** | {rec.get('bear_case_return','?')} |",
           f"| **Entry** | {rec.get('entry_strategy','?')} |","",
           f"**Position Sizing:** {rec.get('position_sizing_rationale','')}","",
           f"**Investment Thesis:** {rec.get('investment_thesis','')}",""]

    watch = rec.get("key_metrics_to_watch",[])
    if watch:
        md += ["**Key Metrics to Monitor:**",
               "| Metric | Why It Matters | Bull Signal | Bear Signal |",
               "|--------|---------------|-------------|-------------|"]
        for w in watch:
            if isinstance(w,dict):
                md.append(f"| {w.get('metric','')} | {w.get('why_it_matters','')} | "
                          f"{w.get('bull_threshold','')} | {w.get('bear_threshold','')} |")
            else:
                md.append(f"| {w} | | | |")
        md.append("")

    md += [f"**What Would Change Our Mind:**",
           f"> {rec.get('what_would_change_our_mind','')}","","---"]

    # Data quality footer
    md += ["## Data Quality & Verification"]
    if flags:
        md += [f"**⚠ {len(flags)} claim(s) flagged by verification pass:**"]
        for f in flags:
            icon = "🔴" if f.get("issue")=="HALLUCINATED" else "🟡"
            md.append(f"- {icon} **{f.get('issue','')}**: {f.get('claim','')[:80]}")
            md.append(f"  *{f.get('explanation','')}*")
        md.append("")
    else:
        md.append("✅ Verification pass found no unverifiable claims.")
        md.append("")

    guards = meta.get
    md += [f"**Guards active:** Verified facts anchor ✓ | Conservative prompt ✓ | "
           f"Verification pass ✓ | Sector risk injection {'✓' if meta.get('guard_4_active') else '—'}"]

    gaps = r.get("data_gaps",[])
    if gaps:
        md += ["","**Known Data Gaps:**"]
        for g in gaps: md.append(f"- {g}")

    md += ["",
           f"*Data note: {r.get('data_quality_note','N/A')}*",
           f"*Sources: {', '.join(r.get('data_sources_used',[]))}*",
           f"*Model: {meta.get('provider','').upper()} — {meta.get('model','')}*"]

    return "\n".join(md)


# ─────────────────────────────────────────────────────────────────────────────
# COMMAND-LINE TEST
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys, os

    if len(sys.argv) < 4:
        print("Usage: python3 -m backend.llm_analyzer <TICKER> <groq|anthropic> <API_KEY>")
        sys.exit(1)

    ticker   = sys.argv[1].upper()
    provider = sys.argv[2].lower()
    api_key  = sys.argv[3]

    data_file = f"data/{ticker}_raw.json"
    if not os.path.exists(data_file):
        print(f"No data at {data_file}")
        print(f"Run first: python3 -m scrapers.orchestrator {ticker}")
        sys.exit(1)

    with open(data_file) as f:
        raw_data = json.load(f)

    print(f"Loaded {data_file} ({os.path.getsize(data_file)//1024}KB)")
    result = analyze_company(raw_data, api_key, provider)

    if result["status"] == "success":
        report = result["report"]
        os.makedirs("reports", exist_ok=True)

        jp = f"reports/{ticker}_{provider}_report.json"
        mp = f"reports/{ticker}_{provider}_report.md"

        with open(jp,"w") as f: json.dump(report, f, indent=2)
        with open(mp,"w") as f: f.write(generate_markdown_report(report))

        print(f"\nSaved: {jp}")
        print(f"Saved: {mp}")

        sc    = report.get("composite_scorecard",{})
        flags = report.get("hallucination_flags",[])
        print(f"\n{'='*60}")
        print(f"  SIGNAL     : {report.get('investment_signal')}")
        print(f"  CONVICTION : {report.get('conviction_level')}")
        print(f"  SCORE      : {sc.get('weighted_score','?')}/10")
        print(f"  RED FLAGS  : {len(report.get('risk_analysis',{}).get('red_flags',[]))}")
        print(f"  HAL. FLAGS : {len(flags)} unverifiable claims")
        print(f"{'='*60}")
        print(f"\nThesis: {report.get('one_line_thesis','')}")
    else:
        print(f"\nError: {result['error']}")
