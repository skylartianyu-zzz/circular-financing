#!/usr/bin/env python3
"""
server.py
---------
Flask server for the AI Circular Financing visualization.

Serves static files AND provides API endpoints:
  GET  /                     → index.html
  GET  /api/status           → last scrape time, last market cap refresh
  GET  /api/market_caps      → live market caps for all tracked companies (USD)
  POST /api/scrape           → trigger scraper in background thread

Usage:
  pip install -r requirements.txt
  python server.py              # starts on http://localhost:8000
  python server.py --port 8080  # custom port
"""

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

# Add scripts/ to path so we can import scraper
sys.path.insert(0, str(Path(__file__).parent / "scripts"))

app = Flask(__name__, static_folder=".", static_url_path="")
CORS(app)

ROOT       = Path(__file__).parent
DATA_DIR   = ROOT / "data"
STATUS_FILE = DATA_DIR / "scrape_status.json"
MCAP_FILE   = DATA_DIR / "market_caps.json"
PRIVATE_VALUATIONS_FILE = DATA_DIR / "private_valuations.json"

# Thread lock for scraper
_scrape_lock = threading.Lock()
_scrape_running = False

# ── Market cap ticker map ──────────────────────────────────────────────────────
# Maps internal company key → Yahoo Finance ticker symbol

TICKER_MAP = {
    "nvidia":               "NVDA",
    "microsoft":            "MSFT",
    "amazon":               "AMZN",
    "google":               "GOOGL",
    "meta":                 "META",
    "amd":                  "AMD",
    "intel":                "INTC",
    "broadcom":             "AVGO",
    "marvell":              "MRVL",
    "oracle":               "ORCL",
    "coreweave":            "CRWV",
    "nebius":               "NBIS",
    "iren":                 "IREN",
    "tsmc":                 "TSM",
    "micron":               "MU",
    "asml":                 "ASML",
    "supermicro":           "SMCI",
    "arista":               "ANET",
    "arm":                  "ARM",
    "lumentum":             "LITE",
    "equinix":              "EQIX",
    "digital realty":       "DLR",
    "vertiv":               "VRT",
    "constellation energy": "CEG",
    "nrg energy":           "NRG",
    "blackstone":           "BX",
    "blue owl":             "OWL",
    "carlyle":              "CG",
    "softbank":             "9984.T",
    "sk hynix":             "000660.KS",
    "samsung":              "005930.KS",
    # Scale references
    "_costco":              "COST",
    "_mattel":              "MAT",
}


def fetch_yahoo_market_caps(tickers: list[str]) -> dict[str, float]:
    """
    Fetch market caps one ticker at a time via yfinance, always in USD.
    Returns { ticker: market_cap_usd }.
    """
    import yfinance as yf
    # Approximate conversion rates to USD for non-USD tickers
    TO_USD = {
        "JPY": 1 / 148.0,
        "KRW": 1 / 1375.0,
        "EUR": 1.08,
        "GBP": 1.27,
        "TWD": 1 / 32.0,
    }
    result = {}
    for ticker in tickers:
        try:
            t    = yf.Ticker(ticker)
            fi   = t.fast_info
            mcap = getattr(fi, "market_cap", None) or 0
            if mcap and mcap > 0:
                # fast_info exposes currency directly
                currency = (getattr(fi, "currency", None) or "USD").upper()
                rate = TO_USD.get(currency, 1.0)
                mcap_usd = mcap * rate
                result[ticker] = float(mcap_usd)
                cur_tag = f" ({currency}→USD)" if currency != "USD" else ""
                print(f"  ✓  {ticker}: ${mcap_usd/1e9:.1f}B{cur_tag}")
        except Exception as e:
            print(f"  ⚠  {ticker}: {e}")
    return result


def load_private_valuations() -> dict[str, float]:
    """Load private company valuations from config file."""
    if not PRIVATE_VALUATIONS_FILE.exists():
        return {}
    try:
        raw = json.loads(PRIVATE_VALUATIONS_FILE.read_text(encoding="utf-8"))
        return {
            k: float(v["valuation_usd"])
            for k, v in raw.items()
            if isinstance(v, dict) and "valuation_usd" in v
        }
    except Exception as e:
        print(f"  ⚠  Could not load private_valuations.json: {e}")
        return {}


def build_market_caps() -> dict[str, float]:
    """
    Fetch all market caps.
    Public companies → Yahoo Finance API.
    Private + non-US → private_valuations.json (fallback).
    Returns { company_key: usd }.
    """
    # Reverse map: ticker → company key
    reverse = {v: k for k, v in TICKER_MAP.items()}

    tickers = list(TICKER_MAP.values())
    raw = fetch_yahoo_market_caps(tickers)

    result: dict[str, float] = {}
    for ticker, mcap in raw.items():
        company = reverse.get(ticker)
        if company and mcap > 0:
            result[company] = mcap

    # Fill in private valuations (and any Yahoo misses)
    private = load_private_valuations()
    for company, val in private.items():
        key = company  # already normalised in the JSON
        if key not in result or result[key] == 0:
            result[key] = val

    # Always include Costco for the scale widget
    if "_costco" not in result:
        result["_costco"] = raw.get("COST", 0)

    result["_refreshed_at"] = datetime.utcnow().isoformat()  # type: ignore[assignment]
    return result


def update_status(key: str, value):
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if STATUS_FILE.exists():
        try:
            existing = json.loads(STATUS_FILE.read_text())
        except Exception:
            pass
    existing[key] = value
    STATUS_FILE.write_text(json.dumps(existing, indent=2))


# ── API Routes ────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(str(ROOT), "index.html")


@app.route("/api/status")
def api_status():
    status = {}
    if STATUS_FILE.exists():
        try:
            status = json.loads(STATUS_FILE.read_text())
        except Exception:
            pass
    status["scrape_running"] = _scrape_running
    return jsonify(status)


@app.route("/api/market_caps")
def api_market_caps():
    """
    Return live market caps.
    Caches result to data/market_caps.json.
    Re-fetches if cached file is older than 15 minutes.
    """
    cache_max_age = 15 * 60  # seconds

    if MCAP_FILE.exists():
        age = time.time() - MCAP_FILE.stat().st_mtime
        if age < cache_max_age:
            try:
                return app.response_class(
                    MCAP_FILE.read_text(), mimetype="application/json"
                )
            except Exception:
                pass

    caps = build_market_caps()
    MCAP_FILE.parent.mkdir(parents=True, exist_ok=True)
    MCAP_FILE.write_text(json.dumps(caps, indent=2))
    update_status("last_market_cap_refresh", caps.get("_refreshed_at", ""))
    return jsonify(caps)


@app.route("/api/scrape", methods=["POST"])
def api_scrape():
    global _scrape_running

    if _scrape_running:
        return jsonify({"status": "already_running",
                        "message": "A scrape is already in progress."}), 409

    body = request.get_json(silent=True) or {}
    company_filter = body.get("company")   # list[str] or None
    type_filter    = body.get("type")      # "sec" | "ir" | "news" | None

    def _run():
        global _scrape_running
        _scrape_lock.acquire()
        _scrape_running = True
        try:
            from scraper import run_scrape
            run_scrape(companies_filter=company_filter, type_filter=type_filter)
        except Exception as e:
            print(f"Scrape error: {e}")
        finally:
            _scrape_running = False
            _scrape_lock.release()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"status": "started",
                    "message": "Scrape started in background. Check /api/status for progress."})


# ── Static file passthrough ───────────────────────────────────────────────────
# Flask will serve everything in the project root as static.
# e.g. /data/graph.json, /icons/nvidia.png, /main.js, etc.

@app.route("/<path:filename>")
def static_files(filename):
    return send_from_directory(str(ROOT), filename)


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="AI Circular Financing server")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    print(f"Starting server on http://{args.host}:{args.port}")
    print("Open that URL in your browser to view the visualization.")
    print("Press Ctrl+C to stop.\n")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
