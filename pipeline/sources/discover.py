"""LLM-assisted source discovery for companies that don't file with the SEC.

Claude (with the server-side web search tool) is asked for primary-source
URLs of deals involving one company. We only take URLs from it: each page is
then fetched ourselves and goes through the same extract → verify path as
every other document, so nothing the search model writes reaches the ledger.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import BACKFILL_START, BY_KEY, EXTRACT_MODEL, LEDGER_DIR, PRICING
from ..corpus import Corpus
from ..llm import Budget, BudgetExceeded, run_sync
from .newsroom import fetch_article

DISCOVERY_LOG = LEDGER_DIR / "discovery.jsonl"

# Companies whose deals are mostly announced outside SEC filings.
TARGETS = ["openai", "anthropic", "xai", "mistral", "coreweave", "nebius", "lambda labs", "crusoe",
           "nscale", "fluidstack", "cerebras", "mgx", "softbank", "sk hynix", "samsung", "tsmc",
           "oracle", "meta", "applied digital", "iren", "core scientific", "blue owl"]

SYSTEM = """You are a research assistant collecting primary sources for a financial dataset. Find announcements of investments, financing, compute or cloud contracts, chip or hardware purchase agreements, data-center leases, power deals and acquisitions involving the company named by the user and any of the counterparties listed.

Prefer, in order: the companies' own press releases or blog posts, SEC filings, wire services (Business Wire, PR Newswire, GlobeNewswire), then major news outlets (Reuters, CNBC, AP, Bloomberg, FT, WSJ, The Information, DatacenterDynamics). Skip opinion pieces, aggregators and social media.

When you are done, output one line per source in exactly this form and nothing else:
URL: <url> | <YYYY-MM-DD or unknown> | <one-line description>"""


def _counterparties(key: str) -> str:
    return ", ".join(c.name for k, c in BY_KEY.items() if k != key)


def discover(corpus: Corpus, budget: Budget, targets: list[str] | None = None,
             since: str = BACKFILL_START, max_searches: int = 8, per_target_usd: float = 1.5) -> int:
    targets = targets or TARGETS
    added = 0
    p = PRICING[EXTRACT_MODEL]
    for key in targets:
        c = BY_KEY[key]
        prompt = (f"Company: {c.name}\nPeriod: {since} to today\n"
                  f"Counterparties of interest: {_counterparties(key)}\n\n"
                  "List up to 25 primary sources, newest first, covering distinct deals. "
                  "Include the company's funding rounds that state a valuation.")
        try:
            msg, _ = run_sync("discover", EXTRACT_MODEL, {
                "max_tokens": 8000, "system": SYSTEM,
                "output_config": {"effort": "low"},
                "tools": [{"type": "web_search_20260318", "name": "web_search", "max_uses": max_searches}],
                "messages": [{"role": "user", "content": prompt}],
            }, budget, est_cost=per_target_usd, custom_id=key)
        except BudgetExceeded as e:
            print(f"  [discover] {e}")
            break
        text = "".join(b.text for b in msg.content if b.type == "text")
        found = _parse(text)
        if not found:
            print(f"  [discover] {key}: no URLs parsed (stop_reason={msg.stop_reason}); "
                  f"reply starts: {text[:160]!r}")
        n = 0
        for url, d, desc in found:
            url = url.strip().rstrip(".,)")
            if corpus.has(url):
                continue
            ok = fetch_article(corpus, url, owner="", source="discovered",
                               publisher=re.sub(r"^www\.", "", url.split("/")[2]) if "//" in url else "",
                               fallback_date="" if d == "unknown" else d)
            _log({"target": key, "url": url, "date": d, "desc": desc[:200], "fetched": ok})
            n += ok
        added += n
        print(f"  [discover] {key}: {len(found)} URL(s) suggested, {n} fetched")
    corpus.save_index()
    return added


def _parse(text: str) -> list[tuple[str, str, str]]:
    """(url, date, description) per line. Tolerant of markdown bullets, angle
    brackets, link syntax and partial dates; falls back to any bare URL."""
    out, seen = [], set()
    for line in text.splitlines():
        m = re.search(r"https?://[^\s<>|)\]]+", line)
        if not m:
            continue
        url = m.group(0).rstrip(".,;")
        if url in seen:
            continue
        seen.add(url)
        d = re.search(r"\b(20\d\d-\d\d(?:-\d\d)?)\b", line)
        date = d.group(1) if d and len(d.group(1)) == 10 else "unknown"
        desc = line.split("|")[-1].strip() if "|" in line else ""
        out.append((url, date, desc))
    return out


def _log(row: dict):
    DISCOVERY_LOG.parent.mkdir(parents=True, exist_ok=True)
    with Path(DISCOVERY_LOG).open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
