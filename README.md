# Company Intelligence Tool 🏦

An investment-grade company analysis tool that scrapes data from SEC EDGAR,
Yahoo Finance, and news sources, then uses Claude AI to generate a structured
investment report.

## Project Structure

```
company_intel/
│
├── scrapers/                   ← DATA COLLECTION LAYER
│   ├── __init__.py
│   ├── yfinance_scraper.py     ← Yahoo Finance: ratios, margins, valuations
│   ├── sec_scraper.py          ← SEC EDGAR: official filings, insider trades
│   ├── news_scraper.py         ← Google News + Yahoo RSS + Seeking Alpha + IR
│   └── orchestrator.py         ← Runs all scrapers, returns unified dict
│
├── backend/                    ← API LAYER (built in Part 2)
│   ├── main.py                 ← FastAPI app with /analyze endpoint
│   ├── database.py             ← SQLite/Supabase storage
│   └── llm_analyzer.py         ← Claude API calls, report generation
│
├── frontend/                   ← UI LAYER (built in Part 3)
│   └── app.py                  ← Streamlit UI
│
├── reports/                    ← Generated PDF/Markdown reports
├── data/                       ← Cached raw JSON (auto-created)
├── requirements.txt
└── README.md
```

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Test scrapers directly
cd company_intel
python -m scrapers.orchestrator NVDA     # Test NVIDIA
python -m scrapers.orchestrator AAPL     # Test Apple
python -m scrapers.yfinance_scraper      # Test just Yahoo Finance

# 3. Run the full app (after completing Parts 2 and 3)
uvicorn backend.main:app --reload &      # Start backend on :8000
streamlit run frontend/app.py            # Start frontend on :8501
```

## How the Data Sources Connect

```
User enters ticker "NVDA"
         │
         ├─→ Yahoo Finance API (yfinance library)
         │     Returns: P/E, D/E, margins, cash flow, analyst ratings
         │     Time: ~2-3 seconds
         │
         ├─→ SEC EDGAR API (free government API)
         │     Returns: 5-year revenue history, net income, insider trades
         │     Time: ~4-6 seconds (rate limited to 10 req/sec)
         │
         └─→ News Scrapers (RSS feeds + BeautifulSoup)
               Returns: 30-40 articles, categorized, sentiment scored
               Time: ~3-5 seconds

All three results → Orchestrator bundles into one dict
                  → Stored in SQLite (cached for future requests)
                  → Passed to Claude API for analysis
                  → Claude returns structured JSON report
                  → Rendered as downloadable PDF/Markdown
```

## Why Each Technology

| Technology | Why We Use It |
|---|---|
| `yfinance` | Free, no API key, gives pre-calculated ratios |
| SEC EDGAR API | Legally binding data, 100% free, authoritative |
| `feedparser` | Parses RSS feeds (no scraping HTML needed for news) |
| `BeautifulSoup` | Parses HTML for IR pages where no structured API exists |
| `FastAPI` | Modern Python web framework, auto-generates API docs |
| `SQLAlchemy` | ORM = write Python instead of SQL, easy DB swap |
| `Streamlit` | Python-native UI, deploys to cloud in one command |
| Claude API | Best-in-class qualitative analysis of financial text |

## API Key Security

The user's Anthropic API key is:
- Entered in the Streamlit UI as a password field
- Passed directly to the FastAPI backend in the request header
- Used immediately for the API call, then discarded
- **NEVER stored in the database**

This is how B2B SaaS tools like Cursor handle API keys — BYOK (Bring Your Own Key).
