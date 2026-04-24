"""
scrapers/news_scraper.py
------------------------
WHY THIS FILE EXISTS:
Numbers tell you what happened. News tells you WHY and WHAT'S COMING.

For investment decisions, recent news is critical because:
  - Earnings calls (what management said this quarter)
  - Product launches or failures
  - Regulatory risks (FDA rejection, antitrust investigation)
  - CEO/CFO departures (red flag we must catch)
  - Partnerships, acquisitions, lost contracts
  - Macro headwinds specific to the company's sector

WHY GOOGLE NEWS RSS?
RSS (Really Simple Syndication) is an old web standard where websites publish
a structured XML feed of their latest content. Google News aggregates news from
thousands of publishers and exposes it via RSS — for free, no API key needed.

We use `feedparser` — a Python library that reads RSS feeds and gives us clean,
structured data (title, link, published date, summary) instead of raw XML.

WHY ALSO SCRAPE THE INVESTOR RELATIONS PAGE?
Most companies have an IR (Investor Relations) page with:
  - Earnings call transcripts
  - Press releases
  - Guidance updates (management's own forecast)
  - Supplemental financial data sheets
These are not always in SEC filings — companies sometimes release key metrics
(like same-store sales, bookings, ARR) only through their own IR site.

WHY BeautifulSoup?
BeautifulSoup is a Python library for parsing HTML. When we load a webpage
with `requests`, we get raw HTML. BeautifulSoup turns that into a navigable
tree we can search. Example: soup.find_all("h2") finds all headlines on a page.
"""

import feedparser
import requests
from bs4 import BeautifulSoup
import json
from datetime import datetime, timedelta
from typing import Optional
import re
import time
import urllib.parse

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}


def scrape_google_news(company_name: str, ticker: str, days_back: int = 60) -> list:
    """
    WHY GOOGLE NEWS RSS:
    Free, comprehensive, no API key. Pulls from thousands of sources.
    We search for BOTH the company name and ticker because:
    - "Apple" might return fruit news; "AAPL" is specific to the stock
    - "Microsoft" is clear but "MSFT" catches financial-specific coverage
    
    We look back 60 days by default because recent news is actionable.
    Older news is already priced into the stock.
    """
    articles = []
    
    # Two queries: one for company name, one for ticker
    queries = [
        f"{company_name} investor earnings revenue",
        f"{ticker} stock earnings financial results",
    ]
    
    for query in queries:
        try:
            # URL-encode the query for the RSS URL
            encoded = urllib.parse.quote(query)
            rss_url = f"https://news.google.com/rss/search?q={encoded}&hl=en-US&gl=US&ceid=US:en"
            
            # feedparser handles the HTTP request and XML parsing
            feed = feedparser.parse(rss_url)
            
            cutoff_date = datetime.now() - timedelta(days=days_back)
            
            for entry in feed.entries[:15]:  # top 15 per query
                try:
                    # Parse the publication date
                    pub_date = None
                    if hasattr(entry, 'published_parsed') and entry.published_parsed:
                        pub_date = datetime(*entry.published_parsed[:6])
                        # Skip old articles
                        if pub_date < cutoff_date:
                            continue
                    
                    # Clean up the title (Google News sometimes prepends source)
                    title = entry.get("title", "").strip()
                    
                    # Extract source from title (format: "Title - Source Name")
                    source = ""
                    if " - " in title:
                        parts = title.rsplit(" - ", 1)
                        title = parts[0].strip()
                        source = parts[1].strip()
                    
                    # Get summary (first 300 chars)
                    summary = ""
                    if hasattr(entry, 'summary'):
                        # Remove HTML tags from summary
                        soup = BeautifulSoup(entry.summary, "html.parser")
                        summary = soup.get_text()[:300]
                    
                    article = {
                        "title": title,
                        "source": source,
                        "url": entry.get("link", ""),
                        "published": pub_date.strftime("%Y-%m-%d") if pub_date else "",
                        "summary": summary,
                        "query_used": query,
                    }
                    
                    # Avoid duplicates (same title from different queries)
                    if not any(a["title"] == title for a in articles):
                        articles.append(article)
                        
                except Exception:
                    continue
                    
            time.sleep(0.5)  # polite delay between requests
            
        except Exception as e:
            print(f"  [News] RSS error for '{query}': {e}")
    
    # Sort by date, most recent first
    articles.sort(key=lambda x: x.get("published", ""), reverse=True)
    
    print(f"  [News] Found {len(articles)} articles for {company_name}/{ticker}")
    return articles[:30]  # Cap at 30 articles


def categorize_news(articles: list) -> dict:
    """
    WHY CATEGORIZE:
    A raw list of 30 headlines is hard to analyze. By bucketing them into
    categories, we give the LLM a structured view of what's happening.
    Categories: earnings, executive_changes, product, legal/regulatory,
    partnerships, macro, analyst upgrades/downgrades.
    """
    categories = {
        "earnings_results": [],
        "executive_changes": [],
        "product_launches": [],
        "legal_regulatory": [],
        "partnerships_acquisitions": [],
        "analyst_ratings": [],
        "layoffs_restructuring": [],
        "macro_sector": [],
        "other": []
    }
    
    keyword_map = {
        "earnings_results": [
            "earnings", "revenue", "quarterly", "q1", "q2", "q3", "q4",
            "profit", "loss", "results", "beat", "miss", "guidance", "eps"
        ],
        "executive_changes": [
            "ceo", "cfo", "cto", "chief", "resign", "appoint", "hire",
            "departure", "steps down", "named", "executive"
        ],
        "product_launches": [
            "launch", "release", "announce", "new product", "unveil",
            "introduce", "update", "version", "feature"
        ],
        "legal_regulatory": [
            "lawsuit", "fine", "penalty", "sec", "doj", "antitrust",
            "investigation", "regulation", "compliance", "ban", "ruling"
        ],
        "partnerships_acquisitions": [
            "acquire", "merger", "deal", "partner", "agreement",
            "investment", "buy", "purchase", "joint venture"
        ],
        "analyst_ratings": [
            "upgrade", "downgrade", "price target", "analyst", "rating",
            "buy", "sell", "hold", "outperform", "overweight"
        ],
        "layoffs_restructuring": [
            "layoff", "cut", "restructur", "job", "workforce", "reduce",
            "elimina"
        ],
    }
    
    for article in articles:
        text = (article.get("title", "") + " " + article.get("summary", "")).lower()
        categorized = False
        
        for category, keywords in keyword_map.items():
            if any(kw in text for kw in keywords):
                categories[category].append(article)
                categorized = True
                break
        
        if not categorized:
            categories["other"].append(article)
    
    # Remove empty categories
    return {k: v for k, v in categories.items() if v}


def scrape_yahoo_finance_news(ticker: str) -> list:
    """
    WHY YAHOO FINANCE NEWS SPECIFICALLY:
    Yahoo Finance's news feed is specifically curated for financial audiences.
    Every article is relevant to investors, unlike Google News which might
    include general interest pieces. Also includes wire services like Reuters,
    AP, Bloomberg that aren't always in Google News.
    """
    try:
        url = f"https://finance.yahoo.com/rss/headline?s={ticker.upper()}"
        feed = feedparser.parse(url)
        
        articles = []
        for entry in feed.entries[:15]:
            try:
                pub_date = None
                if hasattr(entry, 'published_parsed') and entry.published_parsed:
                    pub_date = datetime(*entry.published_parsed[:6])
                
                articles.append({
                    "title": entry.get("title", "").strip(),
                    "source": "Yahoo Finance",
                    "url": entry.get("link", ""),
                    "published": pub_date.strftime("%Y-%m-%d") if pub_date else "",
                    "summary": entry.get("summary", "")[:300],
                })
            except:
                continue
        
        print(f"  [News] Found {len(articles)} Yahoo Finance headlines for {ticker}")
        return articles
    except Exception as e:
        print(f"  [News] Yahoo Finance news error: {e}")
        return []


def scrape_seeking_alpha_headlines(ticker: str) -> list:
    """
    WHY SEEKING ALPHA:
    Seeking Alpha is a crowd-sourced investment research platform where both
    professional and amateur analysts publish detailed analyses. A bearish
    article from a credible SA author can move stocks. We scrape headlines
    only (full articles are paywalled) for sentiment signals.
    """
    try:
        url = f"https://seekingalpha.com/api/sa/combined/{ticker.upper()}.xml"
        resp = requests.get(url, headers=HEADERS, timeout=10)
        
        if resp.status_code != 200:
            return []
        
        feed = feedparser.parse(resp.text)
        articles = []
        
        for entry in feed.entries[:10]:
            pub_date = None
            if hasattr(entry, 'published_parsed') and entry.published_parsed:
                pub_date = datetime(*entry.published_parsed[:6])
            
            articles.append({
                "title": entry.get("title", "").strip(),
                "source": "Seeking Alpha",
                "url": entry.get("link", ""),
                "published": pub_date.strftime("%Y-%m-%d") if pub_date else "",
                "summary": entry.get("summary", "")[:300],
            })
        
        return articles
    except Exception as e:
        print(f"  [News] Seeking Alpha error: {e}")
        return []


def extract_ir_page_content(ir_url: str, ticker: str) -> dict:
    """
    WHY SCRAPE IR PAGES:
    Investor Relations pages contain information that doesn't appear in SEC
    filings. For example:
    - Amazon reports "AWS revenue" in their IR supplemental sheets before it
      shows up cleanly in SEC filings
    - Salesforce publishes "remaining performance obligations" (future revenue
      contracted but not yet recognized) in their IR supplement
    - Many companies share operational metrics (DAUs, subscribers, GMV)
      that are not GAAP-required but critical for valuation

    We look for press releases, earnings documents, and supplemental data.
    """
    try:
        resp = requests.get(ir_url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return {"status": "failed", "url": ir_url}
        
        soup = BeautifulSoup(resp.content, "lxml")
        
        # Remove script/style tags — they're code, not content
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        
        # Extract all text links mentioning earnings, press release, annual report
        investment_keywords = [
            "earnings", "annual report", "press release", "quarterly",
            "presentation", "supplemental", "guidance", "investor day",
            "10-k", "10-q", "proxy"
        ]
        
        relevant_links = []
        for link in soup.find_all("a", href=True):
            link_text = link.get_text().strip().lower()
            if any(kw in link_text for kw in investment_keywords):
                href = link["href"]
                # Make relative URLs absolute
                if href.startswith("/"):
                    base = "/".join(ir_url.split("/")[:3])
                    href = base + href
                relevant_links.append({
                    "text": link.get_text().strip()[:100],
                    "url": href
                })
        
        # Get recent press release headlines
        headlines = []
        for tag in soup.find_all(["h1", "h2", "h3", "h4"]):
            text = tag.get_text().strip()
            if len(text) > 10 and len(text) < 200:
                headlines.append(text)
        
        # Get main page text (abbreviated)
        main_text = soup.get_text(separator=" ", strip=True)
        # Compress whitespace
        main_text = re.sub(r'\s+', ' ', main_text)[:3000]
        
        return {
            "status": "success",
            "url": ir_url,
            "relevant_links": relevant_links[:20],
            "page_headlines": headlines[:15],
            "page_text_excerpt": main_text,
        }
    except Exception as e:
        return {"status": "error", "error": str(e), "url": ir_url}


def guess_ir_url(company_name: str, ticker: str) -> Optional[str]:
    """
    WHY GUESS:
    There's no API to look up IR URLs. But they follow very predictable patterns.
    We try the most common patterns and return the first that works.
    This is called "crawling" — programmatically discovering web structure.
    """
    # Common IR URL patterns
    company_slug = company_name.lower().replace(" ", "").replace(",", "").replace(".", "")[:20]
    ticker_lower = ticker.lower()
    
    candidates = [
        f"https://ir.{company_slug}.com",
        f"https://investors.{company_slug}.com",
        f"https://www.{company_slug}.com/investors",
        f"https://www.{company_slug}.com/investor-relations",
        f"https://investor.{company_slug}.com",
        f"https://www.{ticker_lower}.com/investors",
        f"https://www.{ticker_lower}.com/ir",
    ]
    
    for url in candidates:
        try:
            resp = requests.head(url, headers=HEADERS, timeout=5, allow_redirects=True)
            if resp.status_code == 200:
                print(f"  [News] Found IR page: {url}")
                return url
        except:
            continue
    
    return None


def scrape_news(ticker: str, company_name: str = "") -> dict:
    """
    Main orchestrator. Collects news from all sources and packages it
    into a structured dict ready for LLM analysis.
    """
    print(f"  [News Scraper] Collecting news for {ticker} ({company_name})...")
    
    # If we don't have the company name, use the ticker
    if not company_name:
        company_name = ticker
    
    result = {
        "source": "News Aggregation",
        "ticker": ticker.upper(),
        "company_name": company_name,
        "scraped_at": datetime.utcnow().isoformat(),
        "status": "success",
        "error": None,
        "data": {}
    }
    
    # 1. Google News (broadest coverage)
    google_articles = scrape_google_news(company_name, ticker)
    
    # 2. Yahoo Finance news feed (financial-specific)
    yahoo_articles = scrape_yahoo_finance_news(ticker)
    
    # 3. Seeking Alpha (analyst community sentiment)
    sa_articles = scrape_seeking_alpha_headlines(ticker)
    
    # Combine all articles, deduplicate by title
    all_articles = google_articles + yahoo_articles + sa_articles
    seen_titles = set()
    unique_articles = []
    for article in all_articles:
        title_key = article["title"].lower()[:60]
        if title_key not in seen_titles:
            seen_titles.add(title_key)
            unique_articles.append(article)
    
    unique_articles.sort(key=lambda x: x.get("published", ""), reverse=True)
    
    result["data"]["all_articles"] = unique_articles[:40]
    result["data"]["total_articles"] = len(unique_articles)
    
    # Categorize for structured analysis
    result["data"]["categorized_news"] = categorize_news(unique_articles)
    
    # 4. Try to scrape the IR page
    ir_url = guess_ir_url(company_name, ticker)
    if ir_url:
        ir_content = extract_ir_page_content(ir_url, ticker)
        result["data"]["ir_page"] = ir_content
    else:
        result["data"]["ir_page"] = {"status": "not_found"}
    
    # 5. Generate a quick news sentiment summary (keyword-based, before LLM)
    all_text = " ".join([
        a.get("title", "") + " " + a.get("summary", "")
        for a in unique_articles[:20]
    ]).lower()
    
    negative_signals = ["loss", "decline", "cut", "layoff", "resign", "miss",
                       "downgrade", "investigation", "lawsuit", "bankruptcy",
                       "recall", "fraud", "fine"]
    positive_signals = ["beat", "record", "growth", "profit", "upgrade", "buy",
                       "partner", "launch", "expansion", "raise", "strong"]
    
    neg_count = sum(all_text.count(sig) for sig in negative_signals)
    pos_count = sum(all_text.count(sig) for sig in positive_signals)
    
    result["data"]["keyword_sentiment"] = {
        "positive_keyword_hits": pos_count,
        "negative_keyword_hits": neg_count,
        "ratio": round(pos_count / max(neg_count, 1), 2),
        "preliminary_signal": "positive" if pos_count > neg_count * 1.5 else 
                            ("negative" if neg_count > pos_count * 1.5 else "mixed")
    }
    
    # 6. Flag executive changes (red flag detector)
    exec_change_articles = result["data"]["categorized_news"].get("executive_changes", [])
    if exec_change_articles:
        result["data"]["executive_change_alert"] = {
            "flag": True,
            "count": len(exec_change_articles),
            "headlines": [a["title"] for a in exec_change_articles[:3]]
        }
    else:
        result["data"]["executive_change_alert"] = {"flag": False}
    
    print(f"  [News Scraper] ✓ Done — {len(unique_articles)} articles across {len(result['data']['categorized_news'])} categories")
    return result


if __name__ == "__main__":
    data = scrape_news("NVDA", "NVIDIA")
    print(json.dumps(data, indent=2, default=str))
