"""
scrapers/sec_scraper.py
-----------------------
WHY THIS FILE EXISTS:
The SEC (Securities and Exchange Commission) requires every public U.S. company
to file official financial reports. These are LEGALLY BINDING documents — unlike
press releases, companies can be prosecuted for lies in SEC filings.

THREE TYPES WE CARE ABOUT:
  10-K:  Annual report. Deep financials, risk factors, business overview.
  10-Q:  Quarterly report. Updated numbers every 3 months.
  S-1:   IPO prospectus. Used when a company first goes public. Gold mine for
         startup metrics like burn rate, TAM analysis, and unit economics.
  Form 4: Insider transactions. Required within 2 days of any executive buying
          or selling shares. This tells us if management trusts their own stock.

WHY THE SEC API AND NOT A PAID SERVICE?
SEC's EDGAR (Electronic Data Gathering Analysis and Retrieval) is 100% free and
updated in real-time. It has every filing since the 1990s. We hit two endpoints:

1. company_facts API: Pre-structured JSON with all reported financial values.
   URL: https://data.sec.gov/api/xbrl/companyfacts/{CIK}.json
   This is the cleanest structured data — no HTML scraping needed.

2. Full-text search API: Find filings by ticker and date.
   URL: https://efts.sec.gov/LATEST/search-index?q="TICKER"&...
   We use this to get the actual filing text for the LLM to analyze.

WHY CIK?
The SEC doesn't use ticker symbols — it uses CIK (Central Index Key), a unique
number assigned to each company. Ticker → CIK lookup is also free via EDGAR.
"""

import requests
import json
import time
from datetime import datetime, timedelta
from typing import Optional
import re

# These headers are required by SEC. They want to know who's calling their API
# so they can throttle abusers. Using a fake user agent can get you blocked.
SEC_HEADERS = {
    "User-Agent": "CompanyIntelTool research@companyintel.com",
    "Accept-Encoding": "gzip, deflate",
    "Host": "data.sec.gov"
}

EDGAR_HEADERS = {
    "User-Agent": "CompanyIntelTool research@companyintel.com",
}

BASE_URL = "https://data.sec.gov"
EDGAR_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"


def get_cik_from_ticker(ticker: str) -> Optional[str]:
    """
    WHY: EDGAR uses CIK numbers, not tickers. This function looks up
    the CIK for a given ticker using EDGAR's free company search API.
    Returns a zero-padded 10-digit CIK string (e.g. "0000320193" for Apple).
    """
    try:
        url = "https://www.sec.gov/cgi-bin/browse-edgar"
        params = {
            "company": "",
            "CIK": ticker.upper(),
            "type": "10-K",
            "dateb": "",
            "owner": "include",
            "count": "1",
            "search_text": "",
            "action": "getcompany",
            "output": "atom"
        }
        resp = requests.get(url, params=params, headers=EDGAR_HEADERS, timeout=10)
        
        # Extract CIK from the XML/Atom response
        cik_match = re.search(r'<cik>(\d+)</cik>', resp.text)
        if cik_match:
            cik = cik_match.group(1).zfill(10)
            print(f"  [SEC] Found CIK {cik} for {ticker}")
            return cik
        
        # Alternative: try the JSON lookup endpoint
        tickers_url = "https://www.sec.gov/files/company_tickers.json"
        resp2 = requests.get(tickers_url, headers=EDGAR_HEADERS, timeout=15)
        if resp2.status_code == 200:
            tickers_data = resp2.json()
            for _, company in tickers_data.items():
                if company.get("ticker", "").upper() == ticker.upper():
                    cik = str(company["cik_str"]).zfill(10)
                    print(f"  [SEC] Found CIK {cik} for {ticker}")
                    return cik
    except Exception as e:
        print(f"  [SEC] CIK lookup error: {e}")
    
    return None


def get_company_facts(cik: str) -> dict:
    """
    WHY THIS ENDPOINT:
    The company_facts endpoint returns every single XBRL-tagged value a company
    has ever reported to the SEC, organized by concept (like "Revenues" or
    "NetIncomeLoss"). This is the most structured financial data available —
    it's literally the company's own reported numbers, not estimates.

    The data uses standardized concept names from the US-GAAP accounting standard
    (e.g. "us-gaap/Revenues", "us-gaap/NetIncomeLoss") so we can compare across
    companies apples-to-apples.
    """
    try:
        url = f"{BASE_URL}/api/xbrl/companyfacts/{cik}.json"
        resp = requests.get(url, headers=SEC_HEADERS, timeout=20)
        
        if resp.status_code != 200:
            return {}
        
        facts = resp.json()
        return facts.get("facts", {}).get("us-gaap", {})
    except Exception as e:
        print(f"  [SEC] Company facts error: {e}")
        return {}


def extract_annual_values(facts: dict, concept: str, unit: str = "USD") -> list:
    """
    WHY: Company facts contains multiple filing periods (annual, quarterly).
    We want only annual (10-K) values. The "form" field tells us which filing
    the data came from. We filter for "10-K" and sort by date.
    """
    try:
        concept_data = facts.get(concept, {})
        units_data = concept_data.get("units", {}).get(unit, [])
        
        # Filter for annual 10-K filings only
        annual = [
            entry for entry in units_data
            if entry.get("form") == "10-K" and entry.get("fp") == "FY"
        ]
        
        # Sort by end date, most recent first
        annual.sort(key=lambda x: x.get("end", ""), reverse=True)
        
        # Return last 5 years
        result = []
        for entry in annual[:5]:
            result.append({
                "period_end": entry.get("end"),
                "value": entry.get("val"),
                "accession": entry.get("accn"),
            })
        return result
    except:
        return []


def get_recent_filing_text(ticker: str, form_type: str = "10-K", limit: int = 1) -> list:
    """
    WHY: Beyond structured numbers, we want the actual TEXT of SEC filings.
    The MD&A (Management Discussion & Analysis) section is where executives
    explain their strategy, risks, and outlook in their own words — this is
    pure gold for qualitative analysis.

    We use the EDGAR full-text search to find recent filings and extract
    key sections. The LLM will later process these passages.
    """
    try:
        params = {
            "q": f'"{ticker}"',
            "dateRange": "custom",
            "startdt": (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d"),
            "enddt": datetime.now().strftime("%Y-%m-%d"),
            "forms": form_type,
            "_source": "file_date,period_of_report,entity_name,file_num",
        }
        
        search_url = "https://efts.sec.gov/LATEST/search-index"
        resp = requests.get(search_url, params=params, headers=EDGAR_HEADERS, timeout=15)
        
        if resp.status_code != 200:
            return []
        
        results = resp.json().get("hits", {}).get("hits", [])
        filings = []
        
        for hit in results[:limit]:
            source = hit.get("_source", {})
            filings.append({
                "form": form_type,
                "filed_date": source.get("file_date"),
                "period": source.get("period_of_report"),
                "entity": source.get("entity_name"),
                "accession": source.get("file_num"),
            })
        
        return filings
    except Exception as e:
        print(f"  [SEC] Filing search error: {e}")
        return []


def get_insider_transactions(ticker: str, cik: str) -> list:
    """
    WHY FORM 4 MATTERS:
    Form 4 is filed whenever an insider (CEO, CFO, director, or anyone owning
    >10% of shares) buys or sells company stock. They must file within 2 business
    days. This is public information and it's one of the most powerful signals
    in investing:

    - Insiders BUYING = they believe the stock is undervalued
    - Insiders SELLING = could mean: (a) diversifying, (b) they know bad news is coming
    - Mass C-suite selling = RED FLAG

    The SEC makes all Form 4s searchable for free.
    """
    try:
        params = {
            "action": "getcompany",
            "CIK": cik,
            "type": "4",
            "dateb": "",
            "owner": "include",
            "count": "20",
            "search_text": "",
            "output": "atom"
        }
        
        url = "https://www.sec.gov/cgi-bin/browse-edgar"
        resp = requests.get(url, params=params, headers=EDGAR_HEADERS, timeout=15)
        
        transactions = []
        
        # Parse the atom XML for Form 4 filings
        entries = re.findall(
            r'<entry>(.*?)</entry>',
            resp.text,
            re.DOTALL
        )
        
        for entry in entries[:10]:
            date_match = re.search(r'<updated>(.*?)</updated>', entry)
            title_match = re.search(r'<title>(.*?)</title>', entry)
            
            if date_match and title_match:
                transactions.append({
                    "filed_date": date_match.group(1)[:10],
                    "description": title_match.group(1).strip(),
                })
        
        return transactions
    except Exception as e:
        print(f"  [SEC] Form 4 error: {e}")
        return []


def scrape_sec(ticker: str) -> dict:
    """
    Main entry point. Orchestrates all SEC data collection.
    Combines structured financial data (company_facts) with qualitative
    filing text and insider transaction signals.
    """
    print(f"  [SEC EDGAR] Fetching filings for {ticker}...")
    
    result = {
        "source": "SEC EDGAR",
        "ticker": ticker.upper(),
        "scraped_at": datetime.utcnow().isoformat(),
        "status": "success",
        "error": None,
        "data": {}
    }
    
    # Step 1: Get CIK (required for all EDGAR calls)
    cik = get_cik_from_ticker(ticker)
    if not cik:
        result["status"] = "partial"
        result["error"] = "Could not find CIK for ticker"
        # Still try the search-based approach
    
    result["data"]["cik"] = cik
    
    # Step 2: Get structured financials from company_facts
    if cik:
        time.sleep(0.5)  # SEC rate limit: 10 req/sec max
        facts = get_company_facts(cik)
        
        if facts:
            # Revenue history (multiple possible concept names — GAAP allows variation)
            revenue_concepts = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", 
                               "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"]
            revenue_history = []
            for concept in revenue_concepts:
                revenue_history = extract_annual_values(facts, concept)
                if revenue_history:
                    break
            
            result["data"]["revenue_history_sec"] = revenue_history
            
            # Net income history
            net_income_history = extract_annual_values(facts, "NetIncomeLoss")
            result["data"]["net_income_history_sec"] = net_income_history
            
            # Operating income
            op_income = extract_annual_values(facts, "OperatingIncomeLoss")
            result["data"]["operating_income_history_sec"] = op_income
            
            # R&D spending (important for tech/biotech — shows innovation investment)
            rd_spending = extract_annual_values(facts, "ResearchAndDevelopmentExpense")
            result["data"]["rd_expense_history_sec"] = rd_spending
            
            # Share-based compensation (can dilute shareholders)
            sbc = extract_annual_values(facts, "ShareBasedCompensation")
            result["data"]["stock_based_compensation_sec"] = sbc
            
            # Compute revenue growth rates from history
            if len(revenue_history) >= 2:
                growth_rates = []
                for i in range(len(revenue_history) - 1):
                    curr = revenue_history[i].get("value")
                    prev = revenue_history[i + 1].get("value")
                    if curr and prev and prev > 0:
                        growth = ((curr - prev) / prev) * 100
                        growth_rates.append({
                            "year": revenue_history[i].get("period_end", "")[:4],
                            "revenue": curr,
                            "growth_pct": round(growth, 1)
                        })
                result["data"]["revenue_growth_history"] = growth_rates
            
            print(f"  [SEC] ✓ Got structured financial history")
        else:
            result["data"]["note"] = "Company facts not available (may be a private company or non-US filer)"
    
    # Step 3: Get recent filing metadata
    time.sleep(0.5)
    recent_10k = get_recent_filing_text(ticker, "10-K", 1)
    recent_10q = get_recent_filing_text(ticker, "10-Q", 2)
    
    result["data"]["recent_filings"] = {
        "annual_10k": recent_10k,
        "quarterly_10q": recent_10q,
    }
    
    # Step 4: Get insider transactions
    if cik:
        time.sleep(0.5)
        insider_transactions = get_insider_transactions(ticker, cik)
        result["data"]["insider_transactions"] = insider_transactions
        
        # Analyze insider transaction sentiment
        if insider_transactions:
            buy_signals = sum(1 for t in insider_transactions 
                            if "purchase" in t.get("description", "").lower() or 
                            "acquisition" in t.get("description", "").lower())
            sell_signals = sum(1 for t in insider_transactions 
                             if "sale" in t.get("description", "").lower() or 
                             "disposed" in t.get("description", "").lower())
            
            result["data"]["insider_sentiment"] = {
                "recent_buy_signals": buy_signals,
                "recent_sell_signals": sell_signals,
                "net_sentiment": "bullish" if buy_signals > sell_signals else 
                               ("bearish" if sell_signals > buy_signals else "neutral"),
                "total_transactions_reviewed": len(insider_transactions)
            }
    
    print(f"  [SEC EDGAR] ✓ Completed for {ticker}")
    return result


if __name__ == "__main__":
    data = scrape_sec("AAPL")
    print(json.dumps(data, indent=2, default=str))
