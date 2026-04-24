"""
scrapers/yfinance_scraper.py
----------------------------
WHY THIS FILE EXISTS:
Yahoo Finance (via the `yfinance` Python library) is the fastest way to get
structured, already-calculated financial ratios for any public company.
Instead of us doing math on raw SEC numbers, Yahoo Finance pre-computes things
like P/E ratio, Debt-to-Equity, and Revenue TTM (trailing twelve months).

WHY AN API / LIBRARY?
yfinance talks to Yahoo Finance's unofficial API behind the scenes.
An "API" (Application Programming Interface) is just a structured way for
two programs to talk. Instead of us loading a webpage and reading HTML
visually, we send a request to Yahoo's servers saying "give me AAPL data"
and they respond with clean numbers. yfinance wraps that into Python functions.

WHAT WE COLLECT HERE:
- Income statement data (revenue, net income, EBITDA)
- Balance sheet data (total debt, equity, cash)
- Key ratios (P/E, P/S, debt-to-equity)
- Revenue growth YoY
- Analyst recommendations
- Institutional ownership (signals smart money interest)
- Major shareholders
"""

import yfinance as yf
import json
from datetime import datetime
from typing import Optional

def safe_float(val) -> Optional[float]:
    """
    WHY THIS FUNCTION?
    Financial data is messy. yfinance sometimes returns None, NaN, or
    pandas NA values. If we try to do math on those, our whole scraper crashes.
    This function safely converts anything to a float or returns None.
    """
    try:
        if val is None:
            return None
        f = float(val)
        # Check for NaN (Not a Number) - yfinance uses these for missing data
        if f != f:  # NaN is the only value that doesn't equal itself
            return None
        return round(f, 4)
    except (TypeError, ValueError):
        return None


def format_large_number(val) -> Optional[str]:
    """
    WHY THIS?
    Raw numbers like 394328000000 are hard to read. Investors talk in
    "$394B" or "$1.2T". This converts raw numbers to human-readable format.
    """
    if val is None:
        return None
    try:
        v = float(val)
        if v >= 1e12:
            return f"${v/1e12:.2f}T"
        elif v >= 1e9:
            return f"${v/1e9:.2f}B"
        elif v >= 1e6:
            return f"${v/1e6:.2f}M"
        else:
            return f"${v:,.0f}"
    except:
        return None


def scrape_yfinance(ticker: str) -> dict:
    """
    Main function. Takes a ticker symbol like "AAPL" or "NVDA" and returns
    a structured dict of financial data. This dict will later be stored in
    our database and passed to the LLM for analysis.
    """
    print(f"  [yfinance] Fetching data for {ticker}...")
    
    result = {
        "source": "Yahoo Finance",
        "ticker": ticker.upper(),
        "scraped_at": datetime.utcnow().isoformat(),
        "status": "success",
        "error": None,
        "data": {}
    }
    
    try:
        stock = yf.Ticker(ticker)
        
        # ---------------------------------------------------------------
        # 1. BASIC INFO
        # The .info dict is the most comprehensive single object yfinance
        # returns. It has 100+ fields about the company.
        # ---------------------------------------------------------------
        info = stock.info or {}
        
        result["data"]["company_profile"] = {
            "name": info.get("longName") or info.get("shortName"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "country": info.get("country"),
            "employees": info.get("fullTimeEmployees"),
            "description": info.get("longBusinessSummary", "")[:800],  # truncate long descriptions
            "website": info.get("website"),
            "exchange": info.get("exchange"),
            "currency": info.get("currency", "USD"),
        }
        
        # ---------------------------------------------------------------
        # 2. MARKET METRICS
        # These tell us what the *market* currently thinks the company is worth.
        # Market cap = share price × total shares outstanding
        # Enterprise Value = market cap + debt - cash (the "real" takeover price)
        # ---------------------------------------------------------------
        market_cap_raw = info.get("marketCap")
        enterprise_val_raw = info.get("enterpriseValue")
        
        result["data"]["market_metrics"] = {
            "market_cap_raw": safe_float(market_cap_raw),
            "market_cap_formatted": format_large_number(market_cap_raw),
            "enterprise_value_formatted": format_large_number(enterprise_val_raw),
            "share_price": safe_float(info.get("currentPrice") or info.get("regularMarketPrice")),
            "52_week_high": safe_float(info.get("fiftyTwoWeekHigh")),
            "52_week_low": safe_float(info.get("fiftyTwoWeekLow")),
            "beta": safe_float(info.get("beta")),  # volatility vs market; >1 = more volatile
            "shares_outstanding": safe_float(info.get("sharesOutstanding")),
        }
        
        # ---------------------------------------------------------------
        # 3. VALUATION RATIOS
        # These are the core numbers investors use to judge if a stock is
        # "cheap" or "expensive" relative to its earnings/sales.
        #
        # P/E (Price-to-Earnings): How many dollars you pay per $1 of earnings.
        #   A P/E of 25 means you're paying $25 for every $1 of annual profit.
        #   High P/E = market expects fast growth. Low P/E = slower growth or risk.
        #
        # P/S (Price-to-Sales): Like P/E but using revenue instead of profit.
        #   Useful for companies not yet profitable (like many startups/SaaS).
        #
        # PEG (P/E-to-Growth): P/E divided by growth rate.
        #   A PEG < 1 is often considered undervalued.
        #
        # EV/EBITDA: Enterprise value vs operating earnings before accounting
        #   adjustments. Preferred by M&A professionals for comparing companies.
        # ---------------------------------------------------------------
        result["data"]["valuation_ratios"] = {
            "pe_ratio_trailing": safe_float(info.get("trailingPE")),
            "pe_ratio_forward": safe_float(info.get("forwardPE")),
            "price_to_sales_ttm": safe_float(info.get("priceToSalesTrailing12Months")),
            "price_to_book": safe_float(info.get("priceToBook")),
            "peg_ratio": safe_float(info.get("pegRatio")),
            "ev_to_ebitda": safe_float(info.get("enterpriseToEbitda")),
            "ev_to_revenue": safe_float(info.get("enterpriseToRevenue")),
        }
        
        # ---------------------------------------------------------------
        # 4. PROFITABILITY & MARGINS
        # Margins show how efficiently a company turns revenue into profit.
        #
        # Gross Margin = (Revenue - Cost of Goods) / Revenue
        #   How much is left after the direct cost of making/delivering product.
        #
        # Operating Margin = Operating Income / Revenue
        #   How much is left after operating costs (salaries, rent, etc.)
        #
        # Net Margin = Net Income / Revenue
        #   The bottom line. What % of revenue becomes actual profit.
        #
        # ROE (Return on Equity): How well management uses shareholder money.
        #   Higher is better; above 15% is generally considered good.
        # ---------------------------------------------------------------
        result["data"]["profitability"] = {
            "gross_margin": safe_float(info.get("grossMargins")),
            "operating_margin": safe_float(info.get("operatingMargins")),
            "net_profit_margin": safe_float(info.get("profitMargins")),
            "return_on_equity": safe_float(info.get("returnOnEquity")),
            "return_on_assets": safe_float(info.get("returnOnAssets")),
            "ebitda_formatted": format_large_number(info.get("ebitda")),
        }
        
        # ---------------------------------------------------------------
        # 5. REVENUE & GROWTH
        # Revenue growth is the most watched number for growth investors.
        # We collect both annual and quarterly figures to spot trend changes.
        # A company with accelerating QoQ growth is very different from one
        # with decelerating growth even if TTM numbers look similar.
        # ---------------------------------------------------------------
        revenue_ttm = info.get("totalRevenue")
        result["data"]["revenue"] = {
            "revenue_ttm_formatted": format_large_number(revenue_ttm),
            "revenue_ttm_raw": safe_float(revenue_ttm),
            "revenue_growth_yoy": safe_float(info.get("revenueGrowth")),    # decimal; 0.15 = 15% growth
            "earnings_growth_yoy": safe_float(info.get("earningsGrowth")),
            "earnings_per_share_ttm": safe_float(info.get("trailingEps")),
            "earnings_per_share_forward": safe_float(info.get("forwardEps")),
            "next_earnings_date": str(info.get("earningsTimestamp", "")) or None,
        }
        
        # Try to get quarterly revenue history for trend analysis
        try:
            quarterly_financials = stock.quarterly_financials
            if quarterly_financials is not None and not quarterly_financials.empty:
                rev_row = None
                for idx in quarterly_financials.index:
                    if "Revenue" in str(idx) or "Total Revenue" in str(idx):
                        rev_row = quarterly_financials.loc[idx]
                        break
                if rev_row is not None:
                    quarterly_rev = {}
                    for col in rev_row.index[:6]:  # last 6 quarters
                        val = safe_float(rev_row[col])
                        if val:
                            quarterly_rev[str(col)[:10]] = val
                    result["data"]["revenue"]["quarterly_revenue_history"] = quarterly_rev
        except Exception as e:
            result["data"]["revenue"]["quarterly_revenue_history"] = {}
        
        # ---------------------------------------------------------------
        # 6. BALANCE SHEET STRENGTH
        # The balance sheet tells you what a company owns vs what it owes.
        #
        # Debt-to-Equity: Total debt / shareholders equity.
        #   0.5–1.0 is generally healthy. Above 2.0 can signal overleveraging.
        #
        # Current Ratio: Current assets / current liabilities.
        #   Above 1.5 means the company can comfortably pay short-term bills.
        #
        # Cash position: Absolute cash is important for startups (runway).
        # ---------------------------------------------------------------
        total_debt = info.get("totalDebt")
        total_cash = info.get("totalCash")
        
        result["data"]["balance_sheet"] = {
            "total_debt_formatted": format_large_number(total_debt),
            "total_cash_formatted": format_large_number(total_cash),
            "total_debt_raw": safe_float(total_debt),
            "total_cash_raw": safe_float(total_cash),
            "debt_to_equity": safe_float(info.get("debtToEquity")),
            "current_ratio": safe_float(info.get("currentRatio")),
            "quick_ratio": safe_float(info.get("quickRatio")),
            "book_value_per_share": safe_float(info.get("bookValue")),
        }
        
        # ---------------------------------------------------------------
        # 7. CASH FLOW (Critical for burn rate analysis)
        # Free Cash Flow (FCF) = Operating Cash Flow - Capital Expenditures
        # This is the actual cash a business generates after reinvesting in itself.
        # Positive FCF means the company funds itself. Negative = needs funding.
        # ---------------------------------------------------------------
        fcf = info.get("freeCashflow")
        op_cf = info.get("operatingCashflow")
        
        result["data"]["cash_flow"] = {
            "free_cash_flow_formatted": format_large_number(fcf),
            "free_cash_flow_raw": safe_float(fcf),
            "operating_cash_flow_formatted": format_large_number(op_cf),
            "operating_cash_flow_raw": safe_float(op_cf),
        }
        
        # Estimate runway if burning cash (for startups/growth companies)
        if fcf and total_cash and fcf < 0:
            monthly_burn = abs(fcf) / 12
            if monthly_burn > 0:
                runway_months = total_cash / monthly_burn
                result["data"]["cash_flow"]["estimated_runway_months"] = round(runway_months, 1)
                result["data"]["cash_flow"]["monthly_burn_rate_formatted"] = format_large_number(monthly_burn)
        
        # ---------------------------------------------------------------
        # 8. ANALYST SENTIMENT
        # Wall Street analysts publish price targets and recommendations.
        # This is the "crowd wisdom" of professional investors.
        # Strong Buy → Buy → Hold → Underperform → Sell
        # ---------------------------------------------------------------
        result["data"]["analyst_sentiment"] = {
            "recommendation": info.get("recommendationKey"),  # e.g. "buy", "hold"
            "recommendation_mean": safe_float(info.get("recommendationMean")),  # 1=Strong Buy, 5=Sell
            "number_of_analysts": info.get("numberOfAnalystOpinions"),
            "target_price_high": safe_float(info.get("targetHighPrice")),
            "target_price_low": safe_float(info.get("targetLowPrice")),
            "target_price_mean": safe_float(info.get("targetMeanPrice")),
            "target_price_median": safe_float(info.get("targetMedianPrice")),
        }
        
        # Add upside/downside to mean target
        current_price = safe_float(info.get("currentPrice") or info.get("regularMarketPrice"))
        target_mean = safe_float(info.get("targetMeanPrice"))
        if current_price and target_mean and current_price > 0:
            upside = ((target_mean - current_price) / current_price) * 100
            result["data"]["analyst_sentiment"]["implied_upside_pct"] = round(upside, 1)
        
        # ---------------------------------------------------------------
        # 9. INSTITUTIONAL & INSIDER OWNERSHIP
        # Institutional ownership: % held by funds, ETFs, pension funds.
        #   High institutional ownership = professional validation.
        #
        # Insider ownership: % held by executives and board members.
        #   High insider ownership = "skin in the game" — management profits
        #   when shareholders profit (aligned incentives).
        # ---------------------------------------------------------------
        result["data"]["ownership"] = {
            "institutional_ownership_pct": safe_float(info.get("institutionOwnership")),  # as decimal
            "insider_ownership_pct": safe_float(info.get("heldPercentInsiders")),
            "shares_short_pct_float": safe_float(info.get("shortPercentOfFloat")),  # high = bearish bets
            "short_ratio_days": safe_float(info.get("shortRatio")),  # days to cover short positions
        }
        
        # Top institutional holders
        try:
            inst_holders = stock.institutional_holders
            if inst_holders is not None and not inst_holders.empty:
                top_holders = []
                for _, row in inst_holders.head(5).iterrows():
                    holder = {
                        "name": str(row.get("Holder", "")),
                        "pct_held": safe_float(row.get("% Out")),
                        "shares": safe_float(row.get("Shares")),
                    }
                    top_holders.append(holder)
                result["data"]["ownership"]["top_institutional_holders"] = top_holders
        except:
            pass
        
        # ---------------------------------------------------------------
        # 10. DIVIDENDS (relevant for income investors)
        # ---------------------------------------------------------------
        div_yield = info.get("dividendYield")
        if div_yield:
            result["data"]["dividends"] = {
                "dividend_yield": safe_float(div_yield),
                "dividend_rate": safe_float(info.get("dividendRate")),
                "payout_ratio": safe_float(info.get("payoutRatio")),
                "five_year_avg_yield": safe_float(info.get("fiveYearAvgDividendYield")),
            }
        else:
            result["data"]["dividends"] = {"pays_dividend": False}
        
        print(f"  [yfinance] ✓ Collected {len(result['data'])} data categories for {ticker}")
        
    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)
        print(f"  [yfinance] ✗ Error: {e}")
    
    return result


# ----- QUICK TEST -----
if __name__ == "__main__":
    data = scrape_yfinance("NVDA")
    print(json.dumps(data, indent=2, default=str))
