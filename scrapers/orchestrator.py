"""
scrapers/orchestrator.py
------------------------
WHY THIS FILE EXISTS:
This is the "conductor" of our data collection. Instead of calling three
different scrapers manually, this single function:
  1. Runs all scrapers in the right order
  2. Handles failures gracefully (if SEC is down, we still get Yahoo + news)
  3. Enriches the data (fills in company name from Yahoo before running news)
  4. Packages everything into one unified dict that gets stored in the DB
     and passed to the LLM

WHY NOT RUN SCRAPERS IN PARALLEL?
We could use `asyncio` or `ThreadPoolExecutor` for speed, but:
  - SEC has rate limits (10 req/sec). Parallel = likely ban.
  - News scrapers are already fast (RSS is tiny payloads)
  - The total scrape takes ~8-15 seconds sequential, which is acceptable
  - We cache results in the DB so we only scrape once per ticker per session

WHAT GETS RETURNED:
A single dict with keys: yfinance, sec, news, meta
This is exactly what gets stored in the database and sent to the LLM.
"""

import json
import time
from datetime import datetime
from typing import Optional

# Import our three scrapers
from scrapers.yfinance_scraper import scrape_yfinance
from scrapers.sec_scraper import scrape_sec
from scrapers.news_scraper import scrape_news


def run_all_scrapers(ticker: str) -> dict:
    """
    Master data collection function.
    
    Returns a dict structured as:
    {
        "meta": { ticker, company_name, collection_started, collection_completed },
        "yfinance": { ... all Yahoo Finance data ... },
        "sec": { ... all SEC EDGAR data ... },
        "news": { ... all news and IR data ... },
        "collection_summary": { sources_succeeded, sources_failed, total_time_sec }
    }
    """
    ticker = ticker.upper().strip()
    started_at = datetime.utcnow()
    
    print(f"\n{'='*50}")
    print(f"  Starting full data collection for: {ticker}")
    print(f"  Time: {started_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print(f"{'='*50}\n")
    
    master_result = {
        "meta": {
            "ticker": ticker,
            "company_name": None,  # Will be filled from yfinance
            "collection_started": started_at.isoformat(),
            "collection_completed": None,
        },
        "yfinance": None,
        "sec": None,
        "news": None,
        "collection_summary": {
            "sources_succeeded": [],
            "sources_failed": [],
            "total_time_sec": None,
        }
    }
    
    # ---------------------------------------------------------------
    # STEP 1: Yahoo Finance (fastest, run first to get company name)
    # We need the company name for the news scraper query
    # ---------------------------------------------------------------
    print("STEP 1/3: Yahoo Finance...")
    try:
        yf_data = scrape_yfinance(ticker)
        master_result["yfinance"] = yf_data
        
        # Extract company name for later steps
        company_name = (
            yf_data.get("data", {})
            .get("company_profile", {})
            .get("name") or ticker
        )
        master_result["meta"]["company_name"] = company_name
        master_result["collection_summary"]["sources_succeeded"].append("yfinance")
        print(f"  → Company name identified: {company_name}\n")
        
    except Exception as e:
        print(f"  ✗ Yahoo Finance failed: {e}\n")
        master_result["yfinance"] = {"status": "error", "error": str(e)}
        master_result["collection_summary"]["sources_failed"].append("yfinance")
        company_name = ticker  # Fallback
    
    time.sleep(1)
    
    # ---------------------------------------------------------------
    # STEP 2: SEC EDGAR (most authoritative but slowest)
    # ---------------------------------------------------------------
    print("STEP 2/3: SEC EDGAR...")
    try:
        sec_data = scrape_sec(ticker)
        master_result["sec"] = sec_data
        master_result["collection_summary"]["sources_succeeded"].append("sec")
        print(f"  → SEC scrape complete\n")
        
    except Exception as e:
        print(f"  ✗ SEC scrape failed: {e}\n")
        master_result["sec"] = {"status": "error", "error": str(e)}
        master_result["collection_summary"]["sources_failed"].append("sec")
    
    time.sleep(1)
    
    # ---------------------------------------------------------------
    # STEP 3: News + IR Pages
    # ---------------------------------------------------------------
    print("STEP 3/3: News & IR pages...")
    try:
        news_data = scrape_news(ticker, company_name)
        master_result["news"] = news_data
        master_result["collection_summary"]["sources_succeeded"].append("news")
        print(f"  → News scrape complete\n")
        
    except Exception as e:
        print(f"  ✗ News scrape failed: {e}\n")
        master_result["news"] = {"status": "error", "error": str(e)}
        master_result["collection_summary"]["sources_failed"].append("news")
    
    # ---------------------------------------------------------------
    # FINALIZE
    # ---------------------------------------------------------------
    completed_at = datetime.utcnow()
    elapsed = (completed_at - started_at).total_seconds()
    
    master_result["meta"]["collection_completed"] = completed_at.isoformat()
    master_result["collection_summary"]["total_time_sec"] = round(elapsed, 1)
    
    succeeded = master_result["collection_summary"]["sources_succeeded"]
    failed = master_result["collection_summary"]["sources_failed"]
    
    print(f"\n{'='*50}")
    print(f"  Collection complete in {elapsed:.1f}s")
    print(f"  Succeeded: {', '.join(succeeded) if succeeded else 'none'}")
    print(f"  Failed:    {', '.join(failed) if failed else 'none'}")
    print(f"{'='*50}\n")
    
    return master_result


def get_data_quality_score(raw_data: dict) -> dict:
    """
    WHY A QUALITY SCORE:
    Before sending data to the LLM, we want to know how complete it is.
    A score of 3/3 means we have full confidence in the analysis.
    A score of 1/3 means we only have news — analysis will be limited.
    
    This also helps the LLM calibrate its confidence in the report.
    """
    score = 0
    max_score = 10
    details = []
    
    yf = raw_data.get("yfinance", {})
    sec = raw_data.get("sec", {})
    news = raw_data.get("news", {})
    
    # Yahoo Finance checks (worth 5 points)
    if yf.get("status") == "success":
        score += 1
        details.append("✓ Yahoo Finance connected")
        
        yf_data = yf.get("data", {})
        if yf_data.get("revenue", {}).get("revenue_ttm_raw"):
            score += 1
            details.append("✓ Revenue data available")
        if yf_data.get("valuation_ratios", {}).get("pe_ratio_trailing"):
            score += 1
            details.append("✓ Valuation ratios available")
        if yf_data.get("balance_sheet", {}).get("debt_to_equity") is not None:
            score += 1
            details.append("✓ Balance sheet data available")
        if yf_data.get("analyst_sentiment", {}).get("recommendation"):
            score += 1
            details.append("✓ Analyst consensus available")
    
    # SEC checks (worth 3 points)
    if sec.get("status") in ("success", "partial"):
        score += 1
        details.append("✓ SEC EDGAR connected")
        if sec.get("data", {}).get("revenue_history_sec"):
            score += 1
            details.append("✓ Historical revenue from SEC filings")
        if sec.get("data", {}).get("insider_transactions"):
            score += 1
            details.append("✓ Insider transactions found")
    
    # News checks (worth 2 points)
    news_count = news.get("data", {}).get("total_articles", 0)
    if news_count > 0:
        score += 1
        details.append(f"✓ {news_count} news articles collected")
    if news_count > 10:
        score += 1
        details.append("✓ Sufficient news coverage for analysis")
    
    return {
        "score": score,
        "max_score": max_score,
        "percentage": round((score / max_score) * 100),
        "grade": "A" if score >= 8 else "B" if score >= 6 else "C" if score >= 4 else "D",
        "details": details,
        "analysis_confidence": "High" if score >= 8 else "Medium" if score >= 5 else "Low"
    }


# ---- TEST THE FULL PIPELINE ----
if __name__ == "__main__":
    import sys
    ticker = sys.argv[1] if len(sys.argv) > 1 else "MSFT"
    
    data = run_all_scrapers(ticker)
    quality = get_data_quality_score(data)
    
    print("\nDATA QUALITY REPORT:")
    print(f"Score: {quality['score']}/{quality['max_score']} ({quality['grade']})")
    print(f"Confidence: {quality['analysis_confidence']}")
    for detail in quality['details']:
        print(f"  {detail}")
    
    # Save to file for inspection
    with open(f"/Users/priyaadlakha/Desktop/company_intel/data/{ticker}_raw.json", "w") as f:
        json.dump(data, f, indent=2, default=str)
    print(f"\nSaved raw data to data/{ticker}_raw.json")
