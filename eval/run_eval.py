"""Score the extractor against the hand-checked gold set.

  python -m eval.run_eval                 # run extraction on gold docs, score, write results
  python -m eval.run_eval --score-only    # re-score saved predictions (no API calls)
  python -m eval.run_eval --from-pipeline # score the published extractions (no API calls)
  python -m eval.run_eval --budget 6

Gold format (eval/gold.jsonl), one document per line:
  {"doc_id", "url", "title", "published", "owner", "text",
   "relationships": [{"from", "to", "type", "amount_usd", "capacity_gw"}],
   "label_status": "draft" | "reviewed", "notes"}

Matching: a predicted row matches a gold row when (from, to, category) agree
(category = financing vs relationship, from pipeline.schema.TYPES). On matched
pairs we also score exact type and amount (both null, or within 2%). A
prediction counts only if it also passes the production verifier, so the
score reflects what would be published.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path

from pipeline.config import DATA, EXTRACT_MODEL
from pipeline.extract import EXTRACT_SYSTEM, PROMPT_VERSION, _doc_header, _system
from pipeline.llm import BatchJob, Budget, run_batches, text_of
from pipeline.schema import EXTRACT_SCHEMA, TYPES, company_guide, type_guide
from pipeline.verify import verify

HERE = Path(__file__).parent
GOLD = HERE / "gold.jsonl"
PRED = HERE / "predictions.jsonl"
RESULTS = DATA / "eval_results.json"


def load(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def predict(gold: list[dict], budget: Budget):
    system = EXTRACT_SYSTEM.format(companies=company_guide(), types=type_guide())
    jobs = [BatchJob(g["doc_id"], {
        "model": EXTRACT_MODEL, "max_tokens": 16000, "system": _system(system),
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": EXTRACT_SCHEMA}},
        "messages": [{"role": "user", "content": _doc_header(g) + "\n<document>\n" + g["text"] + "\n</document>"}],
    }, 0.05) for g in gold]
    out = {}

    def on_result(doc_id, msg):
        out[doc_id] = json.loads(text_of(msg))["relationships"]

    run_batches("eval", jobs, budget, on_result, chunk_size=200)
    PRED.write_text("".join(json.dumps({"doc_id": k, "relationships": v}) + "\n" for k, v in out.items()))


def _cat(t: str) -> str:
    return TYPES[t][0]


def _amount_ok(a, b) -> bool:
    if not a and not b:
        return True
    if not a or not b:
        return False
    return abs(a - b) <= 0.02 * max(a, b)


def score(gold: list[dict], preds: dict[str, list[dict]], only_reviewed: bool) -> dict:
    tp = fp = fn = 0
    type_ok = amt_ok = matched = 0
    errors = Counter()
    per_doc = []
    docs = [g for g in gold if g.get("label_status") == "reviewed"] if only_reviewed else gold
    for g in docs:
        raw = preds.get(g["doc_id"], [])
        pv = [verify(r, g["text"], owner=g.get("owner") or None) for r in raw]
        pv = [r for r in pv if r["verified"] and (r.get("confidence") or 0) >= 0.5]
        gold_rows = list(g["relationships"])
        used = set()
        doc_tp = 0
        for p in pv:
            key = (p["from_company"], p["to_company"], _cat(p["type"]))
            hit = next((i for i, gr in enumerate(gold_rows)
                        if i not in used and (gr["from"], gr["to"], _cat(gr["type"])) == key), None)
            if hit is None:
                fp += 1
                errors["false_positive:" + _cat(p["type"])] += 1
                continue
            used.add(hit)
            tp += 1
            doc_tp += 1
            matched += 1
            gr = gold_rows[hit]
            if gr["type"] == p["type"]:
                type_ok += 1
            else:
                errors[f"type:{gr['type']}->{p['type']}"] += 1
            if _amount_ok(gr.get("amount_usd"), p.get("amount_usd")):
                amt_ok += 1
            else:
                errors["amount_mismatch"] += 1
        missed = len(gold_rows) - len(used)
        fn += missed
        if missed:
            errors["missed"] += missed
        per_doc.append({"doc_id": g["doc_id"], "gold": len(gold_rows), "pred": len(pv), "tp": doc_tp})
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    return {
        "date": date.today().isoformat(), "model": EXTRACT_MODEL, "prompt_version": PROMPT_VERSION,
        "only_reviewed": only_reviewed, "n_docs": len(docs),
        "n_gold": sum(len(g["relationships"]) for g in docs),
        "n_negative_docs": sum(not g["relationships"] for g in docs),
        "tp": tp, "fp": fp, "fn": fn,
        "precision": p, "recall": r, "f1": (2 * p * r / (p + r)) if p and r else None,
        "type_accuracy": type_ok / matched if matched else None,
        "amount_accuracy": amt_ok / matched if matched else None,
        "errors": dict(errors.most_common()),
        "per_doc": per_doc,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--score-only", action="store_true")
    ap.add_argument("--budget", type=float, default=6.0)
    ap.add_argument("--all", action="store_true", help="include draft (unreviewed) gold labels")
    ap.add_argument("--from-pipeline", action="store_true",
                    help="score the production extractions already in data/ledger (no API calls)")
    args = ap.parse_args(argv)
    gold = load(GOLD)
    if args.from_pipeline:
        from pipeline.config import EXTRACT_OUT
        from pipeline.extract import load_jsonl
        by_doc = {}
        for r in load_jsonl(EXTRACT_OUT):
            by_doc.setdefault(r["doc_id"], [])
            if r.get("rel_id"):
                by_doc[r["doc_id"]].append(r)
        PRED.write_text("".join(json.dumps({"doc_id": g["doc_id"], "relationships": by_doc.get(g["doc_id"], [])}) + "\n"
                                for g in gold))
    elif not args.score_only:
        predict(gold, Budget(args.budget))
    preds = {x["doc_id"]: x["relationships"] for x in load(PRED)}
    res = score(gold, preds, only_reviewed=not args.all)
    RESULTS.write_text(json.dumps(res, indent=1))
    show = {k: v for k, v in res.items() if k != "per_doc"}
    print(json.dumps(show, indent=1))


if __name__ == "__main__":
    main()
