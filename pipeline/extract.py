"""LLM stages 1–2: relevance screen (Haiku) and relationship extraction (Opus).

Both run through the Batches API with fixed, cacheable system prompts and
strict JSON-schema structured outputs, so every response parses.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import passages
from .config import (EXTRACT_MODEL, EXTRACT_OUT, PRICING, SCREEN_MODEL, SCREEN_OUT)
from .corpus import Corpus
from .llm import BatchJob, Budget, estimate_tokens, run_batches, text_of
from .schema import EXTRACT_SCHEMA, SCREEN_SCHEMA, company_guide, type_guide

PROMPT_VERSION = "extract-v2.0"

SCREEN_SYSTEM = """You triage documents for a dataset of business relationships between AI-industry companies.

Answer relevant=true only if the text describes a specific relationship between two or more of the tracked companies listed below: an investment, loan or other financing; a purchase, compute, cloud, supply, power or lease agreement; an acquisition; warrants or equity granted as part of a deal; a named customer relationship; or a named technical or commercial partnership.

Answer relevant=false for: competitor lists, risk-factor boilerplate that lists companies, product compatibility notes ("supports NVIDIA GPUs"), conference or event mentions, executive biographies, stock-market commentary, and documents in which a tracked company is only mentioned in passing.

Tracked companies:
{companies}

Give a one-sentence reason."""

EXTRACT_SYSTEM = """You are a financial data analyst building an audited ledger of relationships between AI-industry companies, with emphasis on capital flows: who pays, invests in, lends to, or commits spending to whom. Your output is checked by a program against the source text, so precision matters more than recall.

## Companies
Use only these keys in from_company / to_company. Skip any relationship whose counterparty is not on this list.
{companies}

## Relationship types
{types}

## Direction
- Financing types: `from` is where the money, credit or equity value comes from; `to` receives it. Examples: an investor (from) buys equity in a startup (to); a cloud customer (from) commits spend to a cloud provider (to); a chipmaker that issues warrants (from) to its customer (to).
- customer: from = the customer, to = the supplier.
- partnership: put the company that made the announcement (or the first-named party) in `from`.
- One announcement often creates relationships in BOTH directions. Example: "Nvidia will invest up to $100 billion in OpenAI; OpenAI will deploy 10 gigawatts of Nvidia systems" is two rows: nvidia→openai equity_investment (up_to, $100B) and openai→nvidia hardware_commitment (10 GW). Extract both.

## Fields
- amount_usd: the dollar amount stated for this relationship, as a plain number (e.g. 1.5e9). Fill it only if the quote itself contains that dollar figure. If the amount is in another currency, is not stated, or applies to a broader program, use null.
- amount_qualifier: exact | up_to ("up to", "as much as") | approximately ("about", "~") | cumulative (a running total across several deals) | per_year | not_disclosed (when amount_usd is null).
- capacity_gw: stated power capacity in gigawatts, if any (convert MW to GW).
- recipient_valuation_usd: the post-money (or stated) valuation of the company receiving an equity investment, only if stated.
- announced_date: YYYY-MM-DD when the text states when the deal was announced or signed. For a press release announcing the deal, use the document date. Otherwise null.
- status: announced | completed | expanded (adds to an earlier deal) | referenced (the text mentions an earlier deal in passing, e.g. in a quarterly filing) | terminated.
- deal_name: a short neutral label, e.g. "OpenAI–AMD 6 GW GPU agreement".
- quote: copy, character for character, one to three consecutive sentences from the document that state the relationship (and the amount, when you give one). Do not paraphrase, merge separated sentences, or fix typos. Keep it under 400 characters.
- confidence: your probability (0–1) that the row is correct in direction, type and amount.

## Do not extract
- Competitor lists, risk factors, "compatible with" or "available on" product statements, event sponsorships.
- Relationships you have to infer rather than read. If the text does not say it, leave it out.
- Self-relationships, or relationships involving untracked companies.

Return {{"relationships": []}} when there are none."""


def _system(text: str) -> list[dict]:
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def _doc_header(meta: dict) -> str:
    return (f"Title: {meta.get('title')}\nPublisher: {meta.get('publisher') or meta.get('source')}\n"
            f"Document date: {meta.get('published') or 'unknown'}\nURL: {meta.get('url')}\n"
            + (f"Form: {meta['form']}\n" if meta.get("form") else ""))


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_jsonl(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def candidate_docs(corpus: Corpus) -> list[tuple[dict, str]]:
    """(meta, passage) for every document whose passage is non-empty."""
    out = []
    for meta in corpus.docs():
        text = corpus.text(meta["doc_id"])
        if not text:
            continue
        passage, _ = passages.select(text, meta.get("company", ""))
        if passage:
            out.append((meta, passage))
    return out


# ── Stage 1: screen ───────────────────────────────────────────────────────────
def screen(corpus: Corpus, budget: Budget, limit: int | None = None) -> dict:
    done = {r["doc_id"] for r in load_jsonl(SCREEN_OUT)}
    cands = [(m, p) for m, p in candidate_docs(corpus) if m["doc_id"] not in done]
    if limit:
        cands = cands[:limit]
    print(f"  [screen] {len(cands)} document(s) to screen ({len(done)} already screened)")
    system = SCREEN_SYSTEM.format(companies=company_guide())
    price = PRICING[SCREEN_MODEL]
    jobs = []
    for meta, passage in cands:
        content = _doc_header(meta) + "\n" + passage[:12_000]
        est = (estimate_tokens(system) * price["cache_read"] + estimate_tokens(content) * price["in"]
               + 600 * price["out"]) / 1e6 * 0.5
        jobs.append(BatchJob(meta["doc_id"], {
            "model": SCREEN_MODEL, "max_tokens": 2000, "system": _system(system),
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCREEN_SCHEMA}},
            "messages": [{"role": "user", "content": content}],
        }, est))

    def on_result(doc_id, msg):
        r = json.loads(text_of(msg))
        append_jsonl(SCREEN_OUT, [{"doc_id": doc_id, "relevant": r["relevant"], "reason": r["reason"],
                                   "model": SCREEN_MODEL}])

    return run_batches("screen", jobs, budget, on_result, chunk_size=1000)


# ── Stage 2: extract ──────────────────────────────────────────────────────────
def extract(corpus: Corpus, budget: Budget, limit: int | None = None,
            doc_ids: list[str] | None = None) -> dict:
    relevant = {r["doc_id"] for r in load_jsonl(SCREEN_OUT) if r["relevant"]}
    done = {r["doc_id"] for r in load_jsonl(EXTRACT_OUT)}
    cands = [(m, p) for m, p in candidate_docs(corpus)
             if (m["doc_id"] in relevant or (doc_ids and m["doc_id"] in doc_ids))
             and m["doc_id"] not in done]
    if doc_ids:
        cands = [(m, p) for m, p in cands if m["doc_id"] in doc_ids]
    # newest first: if the budget runs out, recent deals matter most
    cands.sort(key=lambda mp: mp[0].get("published") or "", reverse=True)
    if limit:
        cands = cands[:limit]
    print(f"  [extract] {len(cands)} document(s) to extract ({len(done)} already done)")
    system = EXTRACT_SYSTEM.format(companies=company_guide(), types=type_guide())
    price = PRICING[EXTRACT_MODEL]
    jobs = []
    for meta, passage in cands:
        content = _doc_header(meta) + "\n<document>\n" + passage + "\n</document>"
        # thinking + JSON output; 2.5k output tokens is a conservative mean
        est = (estimate_tokens(system) * price["cache_read"] + estimate_tokens(content) * price["in"]
               + 2500 * price["out"]) / 1e6 * 0.5
        jobs.append(BatchJob(meta["doc_id"], {
            "model": EXTRACT_MODEL, "max_tokens": 16000, "system": _system(system),
            "output_config": {"effort": "medium",
                              "format": {"type": "json_schema", "schema": EXTRACT_SCHEMA}},
            "messages": [{"role": "user", "content": content}],
        }, est))

    passage_by_id = {m["doc_id"]: p for m, p in cands}

    def on_result(doc_id, msg):
        if msg.stop_reason == "refusal":
            raise ValueError("refusal")
        rels = json.loads(text_of(msg))["relationships"]
        rows = []
        for i, r in enumerate(rels):
            r.update({"rel_id": f"{doc_id}-{i}", "doc_id": doc_id, "model": EXTRACT_MODEL,
                      "prompt_version": PROMPT_VERSION})
            rows.append(r)
        # a sentinel row records "processed, nothing found" so reruns skip it
        rows = rows or [{"doc_id": doc_id, "rel_id": None, "model": EXTRACT_MODEL,
                         "prompt_version": PROMPT_VERSION}]
        append_jsonl(EXTRACT_OUT, rows)
        cache_passage(doc_id, passage_by_id[doc_id])

    return run_batches("extract", jobs, budget, on_result,
                       chunk_size=int(os.environ.get("EXTRACT_CHUNK", "200")))


PASSAGE_CACHE = EXTRACT_OUT.parent / "passages"


def cache_passage(doc_id: str, passage: str):
    """Keep the exact text the model saw, for grounding checks (gitignored)."""
    PASSAGE_CACHE.mkdir(parents=True, exist_ok=True)
    (PASSAGE_CACHE / f"{doc_id}.txt").write_text(passage, encoding="utf-8")
