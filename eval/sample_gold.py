"""Draw the gold-set sample and pre-fill draft labels for human review.

  python -m eval.sample_gold --n 100            # sample docs -> eval/gold.jsonl (labels empty)
  python -m eval.sample_gold --prefill          # copy pipeline output in as *draft* labels

The sample is stratified by source (SEC / newsroom / news / discovered) and
includes ~25% documents that name fewer than two tracked companies, which
should yield no relationships (tests false positives). The sample is fixed
by a seed so it can be regenerated.

Draft labels are a starting point only: every document must be checked by a
person and set to "label_status": "reviewed" before it counts in the score
(run_eval scores reviewed docs only unless --all is passed). Drafts copied
from the model would make the eval circular if left unreviewed.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict

from pipeline import passages
from pipeline.config import EXTRACT_OUT
from pipeline.corpus import Corpus
from pipeline.extract import load_jsonl

from .run_eval import GOLD, load

SEED = 20240701


def sample(n: int):
    corpus = Corpus()
    strata = defaultdict(list)
    for meta in corpus.docs():
        text = corpus.text(meta["doc_id"])
        if not text:
            continue
        passage, _ = passages.select(text, meta.get("company", ""))
        if not passage:
            continue
        neg = len(meta.get("mentions") or []) < 2
        strata[("neg" if neg else "pos", meta["source"])].append((meta, passage))
    rng = random.Random(SEED)
    n_neg = n // 4
    picked = []
    for kind, quota in (("neg", n_neg), ("pos", n - n_neg)):
        groups = {k: v for k, v in strata.items() if k[0] == kind}
        total = sum(len(v) for v in groups.values()) or 1
        for key, items in sorted(groups.items()):
            rng.shuffle(items)
            k = max(1, round(quota * len(items) / total)) if items else 0
            picked += items[:k]
    # rounding per stratum can leave the sample short: top up at random
    ids = {m["doc_id"] for m, _ in picked}
    rest = [it for items in strata.values() for it in items if it[0]["doc_id"] not in ids]
    rng.shuffle(rest)
    picked += rest[:max(0, n - len(picked))]
    rng.shuffle(picked)
    rows = [{
        "doc_id": m["doc_id"], "url": m["url"], "title": m.get("title"), "published": m.get("published"),
        "publisher": m.get("publisher"), "source": m["source"], "owner": m.get("company"),
        "text": p, "relationships": [], "label_status": "draft", "notes": "",
    } for m, p in picked[:n]]
    GOLD.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"wrote {len(rows)} docs to {GOLD}")


def prefill():
    gold = load(GOLD)
    by_doc = defaultdict(list)
    for r in load_jsonl(EXTRACT_OUT):
        if r.get("from_company"):
            by_doc[r["doc_id"]].append({
                "from": r["from_company"], "to": r["to_company"], "type": r["type"],
                "amount_usd": r.get("amount_usd"), "capacity_gw": r.get("capacity_gw"),
                "quote": r.get("quote"),
            })
    filled = 0
    for g in gold:
        if g["label_status"] == "draft" and not g["relationships"] and by_doc.get(g["doc_id"]):
            g["relationships"] = by_doc[g["doc_id"]]
            g["notes"] = "prefilled from pipeline output; needs review"
            filled += 1
    GOLD.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in gold), encoding="utf-8")
    print(f"prefilled {filled} of {len(gold)} docs")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--prefill", action="store_true")
    args = ap.parse_args(argv)
    prefill() if args.prefill else sample(args.n)


if __name__ == "__main__":
    main()
