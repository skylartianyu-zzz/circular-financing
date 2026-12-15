"""Shared configuration: tracked companies, paths, models, budget.

Every other module imports from here, so the company universe and the
pricing table each have exactly one source of truth.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines); real env vars take precedence."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
CORPUS_DIR = DATA / "corpus"              # raw documents (gitignored; cached in CI)
CORPUS_INDEX = DATA / "corpus_index.jsonl"  # one line per document (committed)
LEDGER_DIR = DATA / "ledger"              # LLM outputs (committed)
SCREEN_OUT = LEDGER_DIR / "screen.jsonl"
EXTRACT_OUT = LEDGER_DIR / "relationships.jsonl"
DEALS_OUT = DATA / "deals.json"
GRAPH_OUT = DATA / "graph.json"
ANALYTICS_OUT = DATA / "analytics.json"
FUNDAMENTALS_OUT = DATA / "fundamentals.json"
VALUATIONS_OUT = DATA / "private_valuations.json"
LISTINGS_OUT = DATA / "listings.json"     # IPOs and acquisitions found after the list below was written
STATUS_OUT = DATA / "pipeline_status.json"
COST_LOG = LEDGER_DIR / "cost_log.jsonl"
REVIEW_QUEUE = LEDGER_DIR / "review_queue.json"

# ── Models ─────────────────────────────────────────────────────────────────────
SCREEN_MODEL = os.environ.get("SCREEN_MODEL", "claude-haiku-5-5")
EXTRACT_MODEL = os.environ.get("EXTRACT_MODEL", "claude-opus-5-5")
RESOLVE_MODEL = os.environ.get("RESOLVE_MODEL", "claude-opus-5-5")

# USD per 1M tokens (standard rate; the Batches API bills 50% of this).
PRICING = {
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10},
    "claude-opus-5-5": {"in": 4.00, "out": 20.00, "cache_read": 0.20},
}
BATCH_DISCOUNT = 0.5

# Contact string for SEC EDGAR's fair-access policy. Override in CI with a real
# mailbox via the SEC_USER_AGENT secret/variable.
SEC_USER_AGENT = os.environ.get(
    "SEC_USER_AGENT", "CircularFinancingResearch/2.0 (open-source research project)"
)
WEB_USER_AGENT = "Mozilla/5.0 (compatible; CircularFinancingResearch/2.0)"

BACKFILL_START = "2023-01-01"   # history window for the initial build


# ── Company universe ───────────────────────────────────────────────────────────
@dataclass
class Company:
    key: str                     # canonical id used everywhere (graph node id)
    name: str                    # display name
    ticker: str | None = None    # Yahoo Finance symbol
    sec_ticker: str | None = None  # ticker as SEC knows it (for CIK lookup)
    status: str = "public"       # public | private | acquired
    acquired_by: str | None = None  # acquirer name, when status is "acquired"
    acquirer_ticker: str | None = None
    sector: str = ""
    aliases: list[str] = field(default_factory=list)
    ir_rss: list[str] = field(default_factory=list)
    ir_html: list[str] = field(default_factory=list)


C = Company
COMPANIES: list[Company] = [
    # AI labs
    C("openai", "OpenAI", status="private", sector="AI lab", aliases=["openai group", "openai inc"],
      ir_html=["https://openai.com/news/company-announcements/"]),
    C("anthropic", "Anthropic", status="private", sector="AI lab", aliases=["anthropic pbc"],
      ir_html=["https://www.anthropic.com/news"]),
    C("xai", "xAI", status="private", sector="AI lab", aliases=["x.ai", "xai holdings", "xai corp"]),
    C("mistral", "Mistral AI", status="private", sector="AI lab", aliases=["mistral ai"],
      ir_html=["https://mistral.ai/news"]),
    C("meta", "Meta", "META", "META", sector="Hyperscaler", aliases=["meta platforms", "facebook"]),
    # Hyperscalers / cloud
    C("microsoft", "Microsoft", "MSFT", "MSFT", sector="Hyperscaler", aliases=["azure", "microsoft azure"],
      ir_rss=["https://news.microsoft.com/feed/"]),
    C("amazon", "Amazon", "AMZN", "AMZN", sector="Hyperscaler",
      aliases=["aws", "amazon web services", "amazon.com"]),
    C("google", "Alphabet / Google", "GOOGL", "GOOGL", sector="Hyperscaler",
      aliases=["alphabet", "google cloud", "google deepmind", "deepmind"]),
    C("oracle", "Oracle", "ORCL", "ORCL", sector="Cloud", aliases=["oci", "oracle cloud infrastructure"]),
    # Neoclouds
    C("coreweave", "CoreWeave", "CRWV", "CRWV", sector="Neocloud"),
    C("nebius", "Nebius", "NBIS", "NBIS", sector="Neocloud", aliases=["nebius group"]),
    C("lambda labs", "Lambda", status="private", sector="Neocloud", aliases=["lambda", "lambda inc"]),
    C("crusoe", "Crusoe", status="private", sector="Neocloud", aliases=["crusoe energy"]),
    C("nscale", "Nscale", status="private", sector="Neocloud"),
    C("fluidstack", "Fluidstack", status="private", sector="Neocloud"),
    C("iren", "IREN", "IREN", "IREN", sector="Neocloud", aliases=["iris energy"]),
    C("applied digital", "Applied Digital", "APLD", "APLD", sector="Neocloud"),
    C("core scientific", "Core Scientific", "CORZ", "CORZ", sector="Neocloud"),
    # Chips & hardware
    C("nvidia", "Nvidia", "NVDA", "NVDA", sector="Semiconductors",
      ir_rss=["https://nvidianews.nvidia.com/rss/all.rss"]),
    C("amd", "AMD", "AMD", "AMD", sector="Semiconductors", aliases=["advanced micro devices"],
      ir_rss=["https://ir.amd.com/news-events/press-releases/rss"]),
    C("broadcom", "Broadcom", "AVGO", "AVGO", sector="Semiconductors"),
    C("intel", "Intel", "INTC", "INTC", sector="Semiconductors"),
    C("marvell", "Marvell", "MRVL", "MRVL", sector="Semiconductors", aliases=["marvell technology"]),
    C("arm", "Arm", "ARM", "ARM", sector="Semiconductors", aliases=["arm holdings"]),
    C("tsmc", "TSMC", "TSM", "TSM", sector="Semiconductors", aliases=["taiwan semiconductor"]),
    C("sk hynix", "SK hynix", "000660.KS", status="public", sector="Memory", aliases=["hynix"]),
    C("samsung", "Samsung", "005930.KS", status="public", sector="Memory", aliases=["samsung electronics"]),
    C("micron", "Micron", "MU", "MU", sector="Memory", aliases=["micron technology"]),
    C("asml", "ASML", "ASML", "ASML", sector="Semi equipment"),
    C("cerebras", "Cerebras", "CBRS", "CBRS", sector="Semiconductors", aliases=["cerebras systems"]),
    C("supermicro", "Supermicro", "SMCI", "SMCI", sector="Servers", aliases=["super micro computer"]),
    C("dell", "Dell", "DELL", "DELL", sector="Servers", aliases=["dell technologies"]),
    C("hpe", "HPE", "HPE", "HPE", sector="Servers", aliases=["hewlett packard enterprise"]),
    C("cisco", "Cisco", "CSCO", "CSCO", sector="Networking"),
    C("arista", "Arista", "ANET", "ANET", sector="Networking", aliases=["arista networks"]),
    C("lumentum", "Lumentum", "LITE", "LITE", sector="Networking"),
    # Data centers & power
    C("equinix", "Equinix", "EQIX", "EQIX", sector="Data centers"),
    C("digital realty", "Digital Realty", "DLR", "DLR", sector="Data centers"),
    C("vertiv", "Vertiv", "VRT", "VRT", sector="Power & cooling"),
    C("constellation energy", "Constellation", "CEG", "CEG", sector="Power", aliases=["constellation"]),
    C("nrg energy", "NRG", "NRG", "NRG", sector="Power", aliases=["nrg"]),
    # Capital providers
    C("softbank", "SoftBank", "9984.T", sector="Investor", aliases=["softbank group", "softbank vision fund"]),
    C("mgx", "MGX", status="private", sector="Investor", aliases=["mgx fund"]),
    C("blackstone", "Blackstone", "BX", "BX", sector="Investor"),
    C("blue owl", "Blue Owl", "OWL", "OWL", sector="Investor", aliases=["blue owl capital"]),
    C("carlyle", "Carlyle", "CG", "CG", sector="Investor", aliases=["carlyle group"]),
]
BY_KEY = {c.key: c for c in COMPANIES}


def _apply_listings() -> None:
    """Companies listed above as private can go public or be acquired; the
    listings stage records that in data/listings.json and it applies here, so
    tickers, labels and market caps follow without editing this file."""
    import json
    if not LISTINGS_OUT.exists():
        return
    for key, v in json.loads(LISTINGS_OUT.read_text()).get("companies", {}).items():
        c = BY_KEY.get(key)
        if not c:
            continue
        if v.get("status") == "public" and v.get("ticker"):
            c.status, c.ticker, c.sec_ticker = "public", v["ticker"], v.get("sec_ticker") or v["ticker"]
        elif v.get("status") == "acquired":
            c.status, c.acquired_by, c.acquirer_ticker = "acquired", v.get("acquired_by"), v.get("acquirer_ticker")


_apply_listings()

# Scale references shown in the UI (not part of the graph).
SCALE_REFS = {"_costco": "COST", "_mattel": "MAT"}


def _alias_table() -> list[tuple[str, str]]:
    pairs = []
    for c in COMPANIES:
        for name in {c.key, c.name.lower(), *c.aliases}:
            pairs.append((name.lower(), c.key))
    # longest first so "microsoft azure" wins over "microsoft"
    return sorted(pairs, key=lambda p: -len(p[0]))


ALIASES = _alias_table()
_AMBIGUOUS = {"arm", "lambda", "meta", "constellation", "nrg", "oracle", "crusoe", "dell", "intel"}


def normalise_company(name: str | None) -> str | None:
    """Map an LLM-emitted or scraped company name to a canonical key, or None."""
    if not name:
        return None
    n = re.sub(r"[^a-z0-9.& ]+", " ", name.lower()).strip()
    n = re.sub(r"\s+(inc|corp|corporation|ltd|llc|plc|co|group|holdings|technologies)\.?$", "", n).strip()
    for alias, key in ALIASES:
        if n == alias:
            return key
    for alias, key in ALIASES:
        if len(alias) >= 4 and re.search(rf"\b{re.escape(alias)}\b", n):
            return key
    return None


_ALIAS_KEY = {alias: key for alias, key in ALIASES}
# One alternation per case rule (aliases are longest-first, so longer names win).
_MENTION_CI = re.compile(
    r"\b(" + "|".join(re.escape(a) for a, _ in ALIASES if a not in _AMBIGUOUS) + r")\b", re.I)
# Ambiguous short names ("Arm", "Meta", "Lambda") only count when capitalised.
_MENTION_CS = re.compile(
    r"\b(" + "|".join(re.escape(a.title()) for a, _ in ALIASES if a in _AMBIGUOUS) + r")\b")


def companies_mentioned(text: str) -> set[str]:
    """Canonical keys of tracked companies named in text (cheap regex pass)."""
    found = {_ALIAS_KEY[m.group(1).lower()] for m in _MENTION_CI.finditer(text)}
    found |= {_ALIAS_KEY[m.group(1).lower()] for m in _MENTION_CS.finditer(text)}
    return found
