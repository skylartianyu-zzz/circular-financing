"""Stage 3–4: verify → resolve into deals → write deals.json / graph.json.

Resolution: one real-world deal is usually reported by several documents
(press release, 8-K exhibit, later 10-Q references). Rows are merged into a
deal in two passes:
  1. deterministic: same direction + type and either matching amounts or the
     same normalised deal name, or announcements within 21 days;
  2. LLM (optional, cached per company pair): when a pair still has several
     candidate clusters, the model groups them, so tranches of a deal stay
     separate but restatements merge.
"""
from __future__ import annotations

import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from .config import (BY_KEY, DEALS_OUT, EXTRACT_OUT, GRAPH_OUT, LEDGER_DIR, PRICING,
                     LISTINGS_OUT, RESOLVE_MODEL, REVIEW_QUEUE, VALUATIONS_OUT)
from .corpus import Corpus
from .extract import load_jsonl
from .llm import Budget, BudgetExceeded, estimate_tokens, run_sync, text_of
from .schema import RESOLVE_SCHEMA, TYPES
from .verify import verify

VERIFIED_OUT = LEDGER_DIR / "verified.jsonl"
RESOLVE_CACHE = LEDGER_DIR / "resolve_cache.json"
OVERRIDES = LEDGER_DIR / "overrides.json"
MIN_CONFIDENCE = 0.5
REVIEW_THRESHOLD_USD = 10e9


# ── verification ──────────────────────────────────────────────────────────────
def verify_all(corpus: Corpus) -> list[dict]:
    """Verify every extracted row. Reuses the previous verdict when the source
    text is no longer on disk (e.g. CI cache miss)."""
    previous = {r["rel_id"]: r for r in load_jsonl(VERIFIED_OUT)}
    rows = [r for r in load_jsonl(EXTRACT_OUT) if r.get("rel_id")]
    out, texts = [], {}
    for r in rows:
        did = r["doc_id"]
        if did not in texts:
            texts[did] = corpus.text(did)
        if texts[did] is None:
            if r["rel_id"] in previous:
                out.append(previous[r["rel_id"]])
            continue
        meta = corpus.index.get(did, {})
        v = verify(r, texts[did], owner=meta.get("company") or None)
        v["doc"] = {k: meta.get(k) for k in ("url", "title", "publisher", "published", "source", "form")}
        out.append(v)
    VERIFIED_OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")
    return out


# ── resolution ────────────────────────────────────────────────────────────────
def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _date(r: dict) -> str:
    return r.get("announced_date") or (r.get("doc") or {}).get("published") or ""


def _days_apart(a: str, b: str) -> int:
    try:
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except ValueError:
        return 10_000


def _same_deal(a: dict, b: dict) -> bool:
    if (a["from_company"], a["to_company"], a["type"]) != (b["from_company"], b["to_company"], b["type"]):
        return False
    aa, ba = a.get("amount_usd"), b.get("amount_usd")
    if aa and ba:
        return abs(aa - ba) <= 0.02 * max(aa, ba)
    if _norm_name(a.get("deal_name")) == _norm_name(b.get("deal_name")):
        return True
    return _days_apart(_date(a), _date(b)) <= 21


def deterministic_clusters(rows: list[dict]) -> list[list[dict]]:
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if _same_deal(rows[i], rows[j]):
                parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i, r in enumerate(rows):
        groups[find(i)].append(r)
    return list(groups.values())


RESOLVE_SYSTEM = """You deduplicate a ledger of business relationships between two companies. Each row was extracted from a different document. Group rows that describe the SAME real-world deal or relationship.

Rules:
- Restatements of one deal (the press release, a later filing that mentions it, a news article about it) belong together.
- Separate tranches or expansions announced at different times are DIFFERENT deals (e.g. an initial $11.9B contract and a later $4B expansion), even if a later row reports their cumulative total. Put a row that only reports a cumulative total with the most recent tranche it sums up.
- Rows of different types or opposite directions are different deals, except that a non-financing row (customer, partnership) may join a financing deal that clearly describes the same agreement.
- Every row id appears in exactly one group. Pick as canonical_id the row that states the deal most completely (amount, date), preferring the original announcement.
- name: a short neutral label. summary: one sentence with who, what, how much, when. Use only facts present in the rows."""


def _pair_key(a: str, b: str) -> str:
    return "|".join(sorted((a, b)))


def llm_resolve(pair: str, rows: list[dict], budget: Budget | None, cache: dict) -> list[list[dict]] | None:
    ids = sorted(r["rel_id"] for r in rows)
    h = hashlib.sha1(json.dumps(ids).encode()).hexdigest()[:12]
    if pair in cache and cache[pair]["hash"] == h:
        groups = cache[pair]["deals"]
    else:
        if budget is None:
            return None
        lines = [{"id": r["rel_id"], "from": r["from_company"], "to": r["to_company"], "type": r["type"],
                  "amount_usd": r.get("amount_usd"), "qualifier": r.get("amount_qualifier"),
                  "gw": r.get("capacity_gw"), "date": _date(r), "status": r.get("status"),
                  "deal_name": r.get("deal_name"), "quote": r.get("quote"),
                  "source": (r.get("doc") or {}).get("publisher")} for r in rows]
        content = f"Company pair: {pair}\nRows:\n" + "\n".join(json.dumps(x, ensure_ascii=False) for x in lines)
        p = PRICING[RESOLVE_MODEL]
        est = (estimate_tokens(RESOLVE_SYSTEM + content) * p["in"] + 4000 * p["out"]) / 1e6
        try:
            msg, _ = run_sync("resolve", RESOLVE_MODEL, {
                "max_tokens": 16000, "system": RESOLVE_SYSTEM,
                "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": RESOLVE_SCHEMA}},
                "messages": [{"role": "user", "content": content}]}, budget, est, custom_id=pair)
        except BudgetExceeded as e:
            print(f"  [resolve] {e}")
            return None
        groups = json.loads(text_of(msg))["deals"]
        cache[pair] = {"hash": h, "deals": groups}
    by_id = {r["rel_id"]: r for r in rows}
    out, used = [], set()
    for g in groups:
        members = [by_id[i] for i in g["member_ids"] if i in by_id and i not in used]
        used.update(m["rel_id"] for m in members)
        if members:
            canon = by_id.get(g["canonical_id"]) or members[0]
            members.sort(key=lambda m: m is not canon)   # canonical first
            members[0]["_deal_name"], members[0]["_summary"] = g["name"], g["summary"]
            out.append(members)
    out.extend([[by_id[i]] for i in ids if i not in used])   # anything the model dropped
    return out


def resolve(verified: list[dict], budget: Budget | None, workers: int = 8) -> list[list[dict]]:
    ok = [r for r in verified if r["verified"] and (r.get("confidence") or 0) >= MIN_CONFIDENCE]
    by_pair = defaultdict(list)
    for r in ok:
        by_pair[_pair_key(r["from_company"], r["to_company"])].append(r)
    cache = json.loads(RESOLVE_CACHE.read_text()) if RESOLVE_CACHE.exists() else {}
    lock = threading.Lock()

    def save():
        with lock:
            snapshot = dict(cache)   # copy first: other threads may be adding entries
            RESOLVE_CACHE.write_text(json.dumps(snapshot, indent=1, sort_keys=True))

    det_by_pair = {pair: deterministic_clusters(rows) for pair, rows in by_pair.items()}
    need = [pair for pair, det in det_by_pair.items() if len(det) > 1]
    print(f"  [resolve] {len(by_pair)} company pair(s); {len(need)} need LLM grouping "
          f"({sum(1 for p in need if p in cache)} cached)")
    results: dict[str, list[list[dict]] | None] = {}

    def work(pair):
        res = llm_resolve(pair, by_pair[pair], budget, cache)
        save()   # persist after every call so an interruption loses nothing
        return pair, res

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for pair, res in ex.map(work, sorted(need)):
            results[pair] = res
    clusters = []
    for pair in sorted(by_pair):
        res = results.get(pair)
        clusters.extend(res if res is not None else det_by_pair[pair])
    save()
    return clusters


# ── deal assembly ─────────────────────────────────────────────────────────────
_QUAL_RANK = {"exact": 0, "approximately": 1, "up_to": 2, "per_year": 3, "cumulative": 4, "not_disclosed": 5}
_STATUS_RANK = {"announced": 0, "expanded": 1, "completed": 2, "referenced": 3, "terminated": 4}


def _deal_id(members: list[dict]) -> str:
    first = min(members, key=lambda m: (_date(m) or "9999", m["rel_id"]))
    return "d_" + hashlib.sha1(first["rel_id"].encode()).hexdigest()[:10]


def assemble(cluster: list[dict], today: str) -> dict:
    vote = Counter((m["from_company"], m["to_company"], m["type"]) for m in cluster)
    (src, tgt, typ), _ = vote.most_common(1)[0]
    # a financing row outranks a non-financing row for the same agreement
    fin = [m for m in cluster if TYPES[m["type"]][0] == "financing"]
    if fin and TYPES[typ][0] != "financing":
        src, tgt, typ = fin[0]["from_company"], fin[0]["to_company"], fin[0]["type"]
    with_amt = sorted([m for m in cluster if m.get("amount_usd")],
                      key=lambda m: (_QUAL_RANK.get(m.get("amount_qualifier"), 9),
                                     _STATUS_RANK.get(m.get("status"), 9), -(m.get("confidence") or 0)))
    best_amt = with_amt[0] if with_amt else None
    with_gw = [m for m in cluster if m.get("capacity_gw")]
    dates = sorted(d for d in (m.get("announced_date") for m in cluster) if d)
    pub_dates = sorted(d for d in ((m.get("doc") or {}).get("published") for m in cluster) if d)
    canon = cluster[0]
    sources, seen = [], set()
    for m in sorted(cluster, key=lambda m: ((m.get("doc") or {}).get("published") or "9999")):
        url = (m.get("doc") or {}).get("url")
        if url in seen:
            continue
        seen.add(url)
        sources.append({"url": url, "title": (m["doc"] or {}).get("title"),
                        "publisher": (m["doc"] or {}).get("publisher"),
                        "published": (m["doc"] or {}).get("published"),
                        "quote": m["quote"], "quote_match": m["checks"]["quote"],
                        "rel_id": m["rel_id"]})
    amount_source = best_amt or canon
    deal = {
        "deal_id": _deal_id(cluster),
        "from": src, "to": tgt, "type": typ, "category": TYPES[typ][0],
        "name": canon.get("_deal_name") or canon.get("deal_name") or f"{src} → {tgt}",
        "summary": canon.get("_summary") or "",
        "amount_usd": best_amt["amount_usd"] if best_amt else None,
        "amount_qualifier": best_amt["amount_qualifier"] if best_amt else "not_disclosed",
        "capacity_gw": with_gw[0]["capacity_gw"] if with_gw else None,
        "valuation_usd": next((m["recipient_valuation_usd"] for m in cluster if m.get("recipient_valuation_usd")), None),
        "date": dates[0] if dates else (pub_dates[0] if pub_dates else None),
        "date_basis": "announced" if dates else "first_source",
        "status": min((m.get("status") or "referenced" for m in cluster), key=lambda s: _STATUS_RANK.get(s, 9)),
        "confidence": round(max(m.get("confidence") or 0 for m in cluster), 2),
        "quote": amount_source["quote"],
        "source_url": (amount_source.get("doc") or {}).get("url"),
        "sources": sources,
        "n_sources": len(sources),
        "last_verified": today,
        "review": "auto",
    }
    return deal


def apply_overrides(deals: list[dict]) -> list[dict]:
    """Manual corrections. Deal ids can change when new sources join a cluster,
    so corrections are keyed by extraction row (rel_id), which never changes:
    a correction applies to whichever deal contains that row. Legacy keys by
    deal_id are still honoured."""
    if not OVERRIDES.exists():
        return deals
    ov = json.loads(OVERRIDES.read_text())

    def keys(d):
        return {d["deal_id"]} | {s.get("rel_id") for s in d.get("sources", []) if s.get("rel_id")}

    reject = set(ov.get("reject", []))
    edits = ov.get("edit", {})
    approved = set(ov.get("approved", []))
    out = []
    for d in deals:
        k = keys(d)
        if k & reject:
            continue
        for key in sorted(k & edits.keys()):
            d.update({f: v for f, v in edits[key].items() if not f.startswith("_")})
            d["review"] = "edited"
        if k & approved:
            d["review"] = "reviewed"
        out.append(d)
    for d in ov.get("add", []):
        d = {**d, "review": "manual", "category": TYPES[d["type"]][0]}
        out.append(d)
    return out


def build(corpus: Corpus, budget: Budget | None) -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    verified = verify_all(corpus)
    clusters = resolve(verified, budget)
    deals = [assemble(c, today) for c in clusters]
    deals = apply_overrides(deals)
    # carry first_seen forward so the UI can show what is new
    prev = {d["deal_id"]: d for d in json.loads(DEALS_OUT.read_text()).get("deals", [])} \
        if DEALS_OUT.exists() and DEALS_OUT.stat().st_size > 2 else {}
    for d in deals:
        d["first_seen"] = prev.get(d["deal_id"], {}).get("first_seen", today)
    deals.sort(key=lambda d: (d["date"] or "", d["deal_id"]), reverse=True)

    queue = [d["deal_id"] for d in deals
             if d["review"] == "auto" and (d.get("amount_usd") or 0) >= REVIEW_THRESHOLD_USD
             and d["first_seen"] == today and prev]
    REVIEW_QUEUE.write_text(json.dumps({"generated": today, "pending": queue}, indent=1))

    stats = {
        "extracted_rows": len(verified),
        "verified_rows": sum(r["verified"] for r in verified),
        "quote_exact": sum(r["checks"]["quote"] == "exact" for r in verified),
        "quote_fuzzy": sum(r["checks"]["quote"] == "fuzzy" for r in verified),
        "quote_missing": sum(r["checks"]["quote"] == "missing" for r in verified),
        "amount_removed": sum(r["checks"].get("amount") == "removed_ungrounded" for r in verified),
        "amount_grounded": sum(r["checks"].get("amount") == "grounded" for r in verified),
        "deals": len(deals),
        "financing_deals": sum(d["category"] == "financing" for d in deals),
        "deals_with_amount": sum(bool(d["amount_usd"]) for d in deals),
    }
    DEALS_OUT.write_text(json.dumps({"generated": today, "stats": stats, "deals": deals},
                                    indent=1, ensure_ascii=False))
    write_graph(deals, today)
    update_valuations(deals)
    return stats


def write_graph(deals: list[dict], today: str):
    ids = sorted({d["from"] for d in deals} | {d["to"] for d in deals})
    deg = Counter([d["from"] for d in deals] + [d["to"] for d in deals])
    nodes = [{"id": k, "name": BY_KEY[k].name if k in BY_KEY else k,
              "sector": BY_KEY[k].sector if k in BY_KEY else "",
              "status": BY_KEY[k].status if k in BY_KEY else "",
              **({"acquired_by": BY_KEY[k].acquired_by, "acquirer_ticker": BY_KEY[k].acquirer_ticker}
                 if k in BY_KEY and BY_KEY[k].status == "acquired" else {}),
              "size": max(1, min(5, 1 + deg[k] // 3))} for k in ids]
    edges = [{
        "deal_id": d["deal_id"], "source": d["from"], "target": d["to"],
        "category": d["category"], "type": d["type"], "name": d["name"], "summary": d["summary"],
        "date": d["date"], "amount_usd": d["amount_usd"], "amount_qualifier": d["amount_qualifier"],
        "capacity_gw": d["capacity_gw"], "text": d["quote"], "source_url": d["source_url"],
        "n_sources": d.get("n_sources", 1), "confidence": d["confidence"],
        "status": d["status"], "review": d["review"], "last_verified": d.get("last_verified"),
    } for d in deals]
    GRAPH_OUT.write_text(json.dumps({"generated": today, "nodes": nodes, "edges": edges},
                                    indent=1, ensure_ascii=False))


def update_valuations(deals: list[dict]):
    """Latest stated post-money valuation per private company, from verified
    equity deals. Keeps hand-entered values that are more recent."""
    current = json.loads(VALUATIONS_OUT.read_text()) if VALUATIONS_OUT.exists() else {}
    # a company that has since listed is valued by its market cap: drop the stale private mark
    listed = json.loads(LISTINGS_OUT.read_text()).get("companies", {}) if LISTINGS_OUT.exists() else {}
    for k, v in listed.items():
        if v.get("status") == "public":
            current.pop(k, None)
    for d in sorted(deals, key=lambda d: d["date"] or ""):
        tgt = d["to"]
        if d["type"] != "equity_investment" or not d.get("valuation_usd"):
            continue
        if tgt not in BY_KEY or BY_KEY[tgt].status != "private":
            continue
        prev = current.get(tgt, {})
        if (d["date"] or "") >= (prev.get("as_of") or ""):
            current[tgt] = {"valuation_usd": d["valuation_usd"], "as_of": d["date"],
                            "source": d["name"], "source_url": d["source_url"], "method": "extracted"}
    VALUATIONS_OUT.write_text(json.dumps(current, indent=2, ensure_ascii=False))
