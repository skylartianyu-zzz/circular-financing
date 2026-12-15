"""Find private companies in the universe that have gone public.

A company counts as listed only when two independent sources agree:
  1. SEC's company ticker list has an issuer whose name matches the company
     (exact match after removing legal suffixes; no fuzzy matching), and
  2. Yahoo Finance reports a market cap for that ticker, so shares trade.
A ticker in the SEC list with no market cap is an IPO on file that has not
priced yet (e.g. a registered S-1): recorded as "filed", status unchanged.

Listings outside the US do not reach SEC's list; for those a Yahoo search
match is only recorded as a candidate for review, never applied.

Results go to data/listings.json, which pipeline.config applies on import.
Entries made by hand (method "manual", e.g. acquisitions) are never changed.
No LLM calls.
"""
from __future__ import annotations

import json
import re
from datetime import date

import requests

from .config import BY_KEY, COMPANIES, LISTINGS_OUT, SEC_USER_AGENT

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUFFIX = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|pbc|llc|lp|"
                     r"holdings?|group|sa|se|ag|nv|class [a-c])\b")


def norm(name: str) -> str:
    """'Anthropic, PBC' -> 'anthropic'; 'Nscale plc' -> 'nscale'."""
    s = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower())
    s = _SUFFIX.sub(" ", s)
    return " ".join(s.split())


def names_for(c) -> set[str]:
    return {n for n in (norm(c.name), norm(c.key), *(norm(a) for a in c.aliases)) if n}


def match_sec(c, sec_rows: list[dict]) -> list[dict]:
    want = names_for(c)
    return [r for r in sec_rows if norm(r["title"]) in want]


def market_cap(ticker: str) -> float | None:
    try:
        import yfinance as yf
        cap = yf.Ticker(ticker).fast_info.get("marketCap")
        return float(cap) if cap and cap > 0 else None
    except Exception:  # noqa: BLE001 - no data means not trading (yet)
        return None


def yahoo_candidates(c) -> list[dict]:
    try:
        import yfinance as yf
        quotes = yf.Search(c.name, max_results=8).quotes
    except Exception:  # noqa: BLE001
        return []
    want = names_for(c)
    return [{"ticker": q["symbol"], "name": q.get("longname") or q.get("shortname"), "exchange": q.get("exchange")}
            for q in quotes if q.get("quoteType") == "EQUITY"
            and norm(q.get("longname") or q.get("shortname") or "") in want]


def scan(today: str | None = None) -> dict:
    today = today or date.today().isoformat()
    data = json.loads(LISTINGS_OUT.read_text()) if LISTINGS_OUT.exists() else {"companies": {}}
    known = data.setdefault("companies", {})
    sec_rows = list(requests.get(SEC_TICKERS_URL, headers={"User-Agent": SEC_USER_AGENT}, timeout=60).json().values())
    changes = []
    for c in COMPANIES:
        prev = known.get(c.key, {})
        if prev.get("method") == "manual" or c.status in ("public", "acquired") and prev.get("status") != "filed":
            continue
        hits = match_sec(c, sec_rows)
        if len(hits) > 1:
            print(f"  {c.name}: {len(hits)} SEC issuers match the name, skipped: {[h['ticker'] for h in hits]}")
            continue
        if hits:
            h = hits[0]
            cap = market_cap(h["ticker"])
            entry = {"ticker": h["ticker"], "sec_ticker": h["ticker"], "cik": h["cik_str"], "sec_title": h["title"],
                     "method": "sec_tickers+yahoo_market_cap", "checked": today}
            for k in ("listed", "exchange", "source_url", "note"):    # facts added by hand
                if prev.get(k):
                    entry[k] = prev[k]
            if cap:
                entry.update(status="public", detected=prev.get("detected") if prev.get("status") == "public" else today,
                             market_cap_at_detection=prev.get("market_cap_at_detection") or cap)
            else:
                entry.update(status="filed", detected=prev.get("detected") or today)
            if prev.get("status") != entry["status"]:
                changes.append(f"{c.name}: {prev.get('status', 'private')} -> {entry['status']} ({h['ticker']})")
            known[c.key] = entry
            continue
        cands = yahoo_candidates(c)
        if cands:
            entry = {"status": "needs_review", "candidates": cands, "method": "yahoo_search", "checked": today}
            if prev.get("status") != "needs_review":
                changes.append(f"{c.name}: possible non-US listing, needs review: {cands}")
            known[c.key] = entry
    data["checked"] = today
    LISTINGS_OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    from . import config
    config._apply_listings()          # later stages in this run see the new status
    for line in changes:
        print("  " + line)
    if not changes:
        print("  no new listings")
    return {"changes": changes,
            "public": sorted(k for k, v in known.items() if v.get("status") == "public"),
            "filed": sorted(k for k, v in known.items() if v.get("status") == "filed"),
            "needs_review": sorted(k for k, v in known.items() if v.get("status") == "needs_review")}


if __name__ == "__main__":
    print(json.dumps(scan(), indent=1))
    print({k: BY_KEY[k].status for k in BY_KEY if BY_KEY[k].status != "public"})
