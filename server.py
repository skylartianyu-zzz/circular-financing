#!/usr/bin/env python3
"""
Flask server for the AI Circular Financing site.

  GET /                  index.html (and every static file)
  GET /api/market_caps   live market caps (USD), cached 15 minutes
  GET /api/status        data freshness (from data/pipeline_status.json)

Data refreshes happen in the scheduled GitHub Actions pipeline
(.github/workflows/refresh.yml), never from a public endpoint.

  python server.py              # http://localhost:8000
  python server.py --port 8080
"""
import argparse
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, send_from_directory

from pipeline.config import COMPANIES, SCALE_REFS

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
MCAP_FILE = DATA_DIR / "market_caps.json"
STATUS_FILE = DATA_DIR / "pipeline_status.json"
PRIVATE_VALUATIONS_FILE = DATA_DIR / "private_valuations.json"
CACHE_SECONDS = 15 * 60

app = Flask(__name__, static_folder=None)
_lock = threading.Lock()

# company key -> Yahoo Finance symbol (public companies + scale references)
TICKER_MAP = {c.key: c.ticker for c in COMPANIES if c.ticker}
TICKER_MAP.update(SCALE_REFS)


def _fx_to_usd(currencies: set[str]) -> dict[str, float]:
    """Live FX via Yahoo ('JPY=X' is JPY per USD)."""
    import yfinance as yf

    rates = {"USD": 1.0}
    for cur in currencies - {"USD"}:
        try:
            per_usd = yf.Ticker(f"{cur}=X").fast_info.last_price
            if per_usd:
                rates[cur] = 1.0 / per_usd
        except Exception as e:  # noqa: BLE001
            print(f"  ! FX {cur}: {e}")
    return rates


def us_market_open(now: datetime | None = None) -> bool:
    """NYSE regular session (holidays not modelled). Outside it, Yahoo's
    market cap is the last close, so the page labels it that way."""
    et = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    mins = et.hour * 60 + et.minute
    return et.weekday() < 5 and 9 * 60 + 30 <= mins < 16 * 60


def _one_cap(item):
    import yfinance as yf

    key, sym = item
    try:
        fi = yf.Ticker(sym).fast_info
        cap = getattr(fi, "market_cap", None) or 0
        if cap > 0:
            return key, (float(cap), (getattr(fi, "currency", None) or "USD").upper())
    except Exception as e:  # noqa: BLE001
        print(f"  ! {sym}: {e}")
    return key, None


def fetch_market_caps() -> dict:
    # ~45 symbols: in parallel (one at a time took ~8 s)
    with ThreadPoolExecutor(max_workers=12) as pool:
        raw = {k: v for k, v in pool.map(_one_cap, TICKER_MAP.items()) if v}
    fx = _fx_to_usd({cur for _, cur in raw.values()})
    caps = {k: v * fx.get(cur, 0) for k, (v, cur) in raw.items() if fx.get(cur)}

    # private companies: latest stated valuation (extracted or hand-entered)
    if PRIVATE_VALUATIONS_FILE.exists():
        for k, v in json.loads(PRIVATE_VALUATIONS_FILE.read_text()).items():
            if isinstance(v, dict) and v.get("valuation_usd") and k not in caps:
                caps[k] = float(v["valuation_usd"])
    caps["_refreshed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    caps["_basis"] = "live" if us_market_open() else "last_close"
    return caps


def _refresh() -> None:
    if not _lock.acquire(blocking=False):
        return  # a refresh is already running
    try:
        caps = fetch_market_caps()
        if len(caps) > 10:  # don't overwrite a good file with a mostly-failed fetch
            MCAP_FILE.write_text(json.dumps(caps, indent=1))
    except Exception as e:  # noqa: BLE001
        print(f"market cap refresh failed: {e}")
    finally:
        _lock.release()


@app.route("/api/market_caps")
def api_market_caps():
    """Serve the newest file at once; if it is stale, refresh in the background
    (only the very first request on an empty disk waits for a fetch)."""
    fresh = MCAP_FILE.exists() and time.time() - MCAP_FILE.stat().st_mtime < CACHE_SECONDS
    if not MCAP_FILE.exists():
        _refresh()
    elif not fresh:
        threading.Thread(target=_refresh, daemon=True).start()
    if not MCAP_FILE.exists():
        return jsonify({}), 503
    return app.response_class(MCAP_FILE.read_text(), mimetype="application/json")


@app.route("/api/status")
def api_status():
    status = json.loads(STATUS_FILE.read_text()) if STATUS_FILE.exists() else {}
    keep = ("last_data_refresh", "last_run", "last_mode", "corpus_documents")
    out = {k: status.get(k) for k in keep}
    # Buttondown username for the weekly-digest signup form; the form stays hidden when unset
    out["newsletter"] = os.environ.get("NEWSLETTER_BUTTONDOWN_USER") or None
    return jsonify(out)


@app.route("/")
def index():
    return send_from_directory(ROOT, "index.html")


@app.route("/<path:filename>")
def static_files(filename):
    # never serve secrets, source internals or the raw corpus
    blocked = (".env", ".git/", "data/corpus/", "data/ledger/passages/")
    if filename.startswith(blocked) or "/." in filename:
        return ("Not found", 404)
    return send_from_directory(ROOT, filename)


def main():
    ap = argparse.ArgumentParser(description="AI Circular Financing server")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    print(f"Serving on http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
