"""SEC EDGAR sources.

1. Full-text search (efts.sec.gov): finds filings by tracked companies that
   name another tracked company. Hits are individual documents (e.g. the
   EX-99.1 press release attached to an 8-K), so we download only the part
   of a filing that mentions the counterparty.
2. XBRL company facts (data.sec.gov): structured quarterly fundamentals —
   remaining performance obligations (backlog), capex, purchase obligations.
   No LLM involved; these anchor the analytics in reported numbers.
"""
from __future__ import annotations

import json
import os
from datetime import date

from ..config import BACKFILL_START, COMPANIES, FUNDAMENTALS_OUT
from ..corpus import Corpus, Document, http_get, html_to_text

EFTS = "https://efts.sec.gov/LATEST/search-index"
FORMS = "8-K,10-K,10-Q,6-K,20-F,S-1,424B4"
MAX_CHARS = 600_000   # full 10-K text can exceed this; passages are cut later


def _ua() -> str:
    from ..config import SEC_USER_AGENT
    return os.environ.get("SEC_USER_AGENT", SEC_USER_AGENT)


def _archive_ok() -> bool:
    """www.sec.gov rejects requests whose User-Agent carries no contact email."""
    return "@" in _ua()


# ── CIK lookup ────────────────────────────────────────────────────────────────
_CIK_FALLBACK = {   # used when company_tickers.json is unavailable
    "NVDA": 1045810, "MSFT": 789019, "AMZN": 1018724, "GOOGL": 1652044, "META": 1326801,
    "AMD": 2488, "INTC": 50863, "AVGO": 1730168, "MRVL": 1835632, "ORCL": 1341439,
    "CRWV": 1769628, "NBIS": 1513845, "IREN": 1878848, "TSM": 1046179, "MU": 723125,
    "ASML": 937966, "SMCI": 1375365, "ANET": 1596532, "ARM": 1973239, "LITE": 1633978,
    "EQIX": 1101239, "DLR": 1297996, "VRT": 1674101, "CEG": 1868275, "NRG": 1013871,
    "BX": 1393818, "OWL": 1823945, "CG": 1527166, "DELL": 1571996, "HPE": 1645590,
    "CSCO": 858877, "APLD": 1144879, "CORZ": 1839341,
}


def resolve_ciks() -> dict[str, int]:
    """company key -> CIK for every tracked SEC filer."""
    table = {}
    r = http_get("https://www.sec.gov/files/company_tickers.json", ua=_ua()) if _archive_ok() else None
    if r is not None:
        table = {v["ticker"].upper(): int(v["cik_str"]) for v in r.json().values()}
    out = {}
    for c in COMPANIES:
        if c.sec_ticker:
            cik = table.get(c.sec_ticker) or _CIK_FALLBACK.get(c.sec_ticker)
            if cik:
                out[c.key] = cik
    return out


# ── Full-text search ──────────────────────────────────────────────────────────
def search_terms() -> list[tuple[str, str]]:
    """(counterparty key, quoted search phrase). Short ambiguous names use a
    longer phrase so the index doesn't return every 'arm' or 'meta'."""
    special = {
        "arm": '"Arm Holdings"', "meta": '"Meta Platforms"', "lambda labs": '"Lambda, Inc."',
        "google": '"Google"', "amazon": '"Amazon Web Services"', "microsoft": '"Microsoft"',
        "oracle": '"Oracle"', "nvidia": '"NVIDIA"', "amd": '"AMD"', "intel": '"Intel"',
        "constellation energy": '"Constellation Energy"', "nrg energy": '"NRG Energy"',
        "softbank": '"SoftBank"', "sk hynix": '"SK hynix"', "samsung": '"Samsung"',
        "xai": '"xAI"', "crusoe": '"Crusoe"', "mgx": '"MGX"',
    }
    return [(c.key, special.get(c.key, f'"{c.name}"')) for c in COMPANIES]


def efts_hits(query: str, ciks: list[int], start: str, end: str, max_hits: int = 400) -> list[dict]:
    hits, offset = [], 0
    cik_param = ",".join(f"{c:010d}" for c in ciks)
    while offset < max_hits:
        params = {"q": query, "forms": FORMS, "dateRange": "custom", "startdt": start,
                  "enddt": end, "ciks": cik_param, "from": offset}
        r = None
        for attempt in range(4):   # the search index returns sporadic 500s
            r = http_get(EFTS, ua=_ua(), min_interval=0.15 + attempt * 2, params=params)
            if r is not None:
                break
        if r is None:
            break
        page = r.json().get("hits", {}).get("hits", [])
        hits.extend(page)
        if len(page) < 100:
            break
        offset += 100
    return hits


def backfill_filings(corpus: Corpus, start: str = BACKFILL_START, end: str | None = None,
                     only: set[str] | None = None, max_docs: int | None = None) -> int:
    """Download filings (or exhibits) in which a tracked filer names another
    tracked company. Returns number of new documents."""
    if not _archive_ok():
        print("  [SEC] SEC_USER_AGENT has no contact email; www.sec.gov will refuse "
              "downloads. Set SEC_USER_AGENT='Name you@example.com'. Skipping filings.")
        return 0
    end = end or date.today().isoformat()
    ciks = resolve_ciks()
    cik_to_key = {v: k for k, v in ciks.items()}
    added = 0
    seen: set[str] = set()
    for counterparty, phrase in search_terms():
        if only and counterparty not in only:
            continue
        # filers other than the counterparty itself
        filer_ciks = [c for k, c in ciks.items() if k != counterparty]
        hits = efts_hits(phrase, filer_ciks, start, end)
        print(f"  [SEC] {phrase}: {len(hits)} hit(s)")
        for h in hits:
            s = h["_source"]
            adsh, fname = h["_id"].split(":", 1)
            filer_cik = int(s["ciks"][0])
            url = (f"https://www.sec.gov/Archives/edgar/data/{filer_cik}/"
                   f"{adsh.replace('-', '')}/{fname}")
            if url in seen or corpus.has(url):
                continue
            seen.add(url)
            if not fname.lower().endswith((".htm", ".html", ".txt")):
                continue
            r = http_get(url, ua=_ua(), min_interval=0.12)
            if r is None:
                continue
            text = html_to_text(r.content) if fname.lower().endswith(("htm", "html")) else r.text
            filer = cik_to_key.get(filer_cik, "")
            title = f"{s['display_names'][0].split('(')[0].strip()} {s['form']} {s.get('file_type') or ''}".strip()
            doc = Document(url=url, source="sec", title=title, published=s["file_date"],
                           text=text[:MAX_CHARS], company=filer, publisher="SEC EDGAR", form=s["form"])
            if corpus.add(doc):
                added += 1
            if max_docs and added >= max_docs:
                return added
    return added


# ── XBRL fundamentals ─────────────────────────────────────────────────────────
XBRL_CONCEPTS = {
    "rpo": ["RevenueRemainingPerformanceObligation"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment",
              "PaymentsToAcquireProductiveAssets"],
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"],
    "purchase_obligations": ["UnrecordedUnconditionalPurchaseObligationBalanceSheetAmount",
                             "PurchaseObligation"],
    # on-balance-sheet borrowing, to set off-balance-sheet commitments against
    "debt": ["LongTermDebt", "LongTermDebtNoncurrent",
             "LongTermDebtAndCapitalLeaseObligations"],
    "operating_lease_liabilities": ["OperatingLeaseLiability"],
    "finance_lease_liabilities": ["FinanceLeaseLiability"],
}
# Stock concepts where filers switch tags over time: use the tag with the most
# recent period instead of the first one found.
LATEST_TAG = {"debt"}


def _quarterly(units: list[dict]) -> list[dict]:
    """Keep one value per period end, preferring 10-Q/10-K originals, and
    derive discrete quarters for flow concepts reported year-to-date."""
    by_end: dict[str, dict] = {}
    for u in units:
        if u.get("form") not in ("10-Q", "10-K", "20-F", "6-K"):
            continue
        prev = by_end.get(u["end"])
        if prev is None or u.get("filed", "") > prev.get("filed", ""):
            by_end[u["end"]] = u
    return [{"end": e, "val": v["val"], "start": v.get("start"), "fy": v.get("fy"),
             "fp": v.get("fp"), "form": v.get("form"), "filed": v.get("filed")}
            for e, v in sorted(by_end.items())]


def fetch_fundamentals() -> dict:
    """Pull selected XBRL concepts for every tracked US filer."""
    out: dict[str, dict] = {}
    for key, cik in resolve_ciks().items():
        r = http_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                     ua=_ua(), min_interval=0.12)
        if r is None:
            continue
        facts = r.json().get("facts", {})
        gaap = {**facts.get("us-gaap", {}), **facts.get("ifrs-full", {})}
        series = {}
        for name, candidates in XBRL_CONCEPTS.items():
            if name in LATEST_TAG:
                # latest period wins; on a tie, the earlier (more complete) tag
                have = [(max(u["end"] for u in gaap[c]["units"]["USD"]), -i, c)
                        for i, c in enumerate(candidates) if gaap.get(c, {}).get("units", {}).get("USD")]
                candidates = [max(have)[2]] if have else []
            for concept in candidates:
                units = gaap.get(concept, {}).get("units", {}).get("USD")
                if units:
                    rows = [u for u in units if u["end"] >= "2021-01-01"]
                    if name in ("capex", "revenue"):
                        # flows: keep only ~quarter-length or ~year-length periods
                        rows = [u for u in rows if u.get("start")]
                        q = [u for u in rows if _days(u["start"], u["end"]) <= 100]
                        series[name] = _quarterly(q)
                        series[name + "_annual"] = _quarterly(
                            [u for u in rows if 350 <= _days(u["start"], u["end"]) <= 380])
                    else:
                        series[name] = _quarterly(rows)
                    series[name + "_concept"] = concept
                    break
        if series:
            out[key] = series
            print(f"  [XBRL] {key}: {', '.join(k for k in series if not k.endswith('_concept'))}")
    FUNDAMENTALS_OUT.write_text(json.dumps(
        {"_generated": date.today().isoformat(), "_source": "SEC XBRL companyfacts API",
         "companies": out}, indent=1))
    return out


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days
