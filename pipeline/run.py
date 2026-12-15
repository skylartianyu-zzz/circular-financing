"""Pipeline entry point.

  python -m pipeline.run --mode full --budget 100      # one-time backfill (2023 → today)
  python -m pipeline.run --mode maintenance --budget 5 # weekly incremental refresh
  python -m pipeline.run --stages build,analytics      # rebuild outputs, no API spend
  python -m pipeline.run --mode full --dry-run         # collect + estimate cost, no API spend

Stages: sources → screen → extract → build → analytics. Every LLM stage
draws from one capped budget; unfinished work is picked up by the next run.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone

from .config import (BACKFILL_START, EXTRACT_MODEL, PRICING, SCREEN_MODEL, STATUS_OUT)
from .corpus import Corpus
from .config import CORPUS_DIR, COST_LOG
from .llm import Budget, estimate_tokens

ALL_STAGES = ["listings", "sources", "fundamentals", "discover", "screen", "extract", "build", "analytics"]
# share of the run budget each LLM stage may use
STAGE_SHARE = {"discover": 0.25, "screen": 0.06, "extract": 0.62, "resolve": 0.12}


def _status() -> dict:
    return json.loads(STATUS_OUT.read_text()) if STATUS_OUT.exists() else {}


def collect(corpus: Corpus, mode: str, since: str) -> dict:
    from .sources import newsroom, sec

    counts = {}
    print("── SEC EDGAR full-text search ─────────────────────────")
    counts["sec"] = sec.backfill_filings(corpus, start=since)
    corpus.save_index()
    print("── Newsroom sitemaps ──────────────────────────────────")
    counts["newsroom"] = newsroom.backfill_sitemaps(corpus, per_site=250 if mode == "full" else 40)
    if mode == "maintenance":
        print("── Newsroom RSS ───────────────────────────────────────")
        counts["rss"] = newsroom.refresh_rss(corpus, since)
    corpus.save_index()
    return counts


def dry_run_estimate(corpus: Corpus) -> dict:
    """Projected spend if every candidate were screened and ~40% extracted."""
    from .extract import EXTRACT_SYSTEM, candidate_docs

    cands = candidate_docs(corpus)
    toks = [estimate_tokens(p) for _, p in cands]
    sp, ep = PRICING[SCREEN_MODEL], PRICING[EXTRACT_MODEL]
    screen_usd = sum(min(t, 3400) * sp["in"] + 600 * sp["out"] for t in toks) / 1e6 * 0.5
    extract_usd = sum(t * ep["in"] + 2500 * ep["out"] + estimate_tokens(EXTRACT_SYSTEM) * ep["cache_read"]
                      for t in toks) / 1e6 * 0.5 * 0.4
    return {"candidates": len(cands), "passage_tokens": sum(toks),
            "screen_usd": round(screen_usd, 2), "extract_usd_if_40pct_relevant": round(extract_usd, 2)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["full", "maintenance"], default="maintenance")
    ap.add_argument("--budget", type=float, default=5.0, help="hard USD cap for LLM spend this run")
    ap.add_argument("--stages", default=",".join(ALL_STAGES))
    ap.add_argument("--since", help="collect documents from this date (default: full=2023-01-01, "
                                    "maintenance=last run - 14 days)")
    ap.add_argument("--limit", type=int, help="cap documents per LLM stage (testing)")
    ap.add_argument("--dry-run", action="store_true", help="no API calls; print cost estimate")
    ap.add_argument("--no-event-study", action="store_true")
    args = ap.parse_args(argv)

    stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    prev = _status()
    if args.since:
        since = args.since
    elif args.mode == "full":
        since = BACKFILL_START
    else:
        last = (prev.get("last_run") or BACKFILL_START)[:10]
        since = (date.fromisoformat(last) - timedelta(days=14)).isoformat()

    corpus = Corpus()
    budget = Budget(0.0 if args.dry_run else args.budget)
    print(f"Run {budget.run_id}: mode={args.mode} since={since} budget=${budget.cap:.2f} stages={stages}")
    report: dict = {"mode": args.mode, "since": since, "stages": stages}

    if "sources" in stages:
        report["collected"] = collect(corpus, args.mode, since)
    elif "sec" in stages:
        # SEC filings only (e.g. run from a network that www.sec.gov accepts;
        # then bring data/corpus back with scripts/import_corpus.py)
        from .sources import sec
        print("── SEC EDGAR full-text search ─────────────────────────")
        report["collected"] = {"sec": sec.backfill_filings(corpus, start=since)}
        corpus.save_index()
    if "listings" in stages:
        from . import listings
        print("── Listings: private companies that went public ───────")
        report["listings"] = listings.scan()
    if "fundamentals" in stages:
        from .sources import sec
        print("── SEC XBRL fundamentals ──────────────────────────────")
        sec.fetch_fundamentals()

    if args.dry_run and stages == ["sec"]:
        print(f"SEC documents added: {report['collected']['sec']}. Corpus folder: {CORPUS_DIR}")
        return 0
    if args.dry_run:
        est = dry_run_estimate(corpus)
        print(json.dumps(est, indent=1))
        corpus.save_index()
        return 0

    if "discover" in stages:
        from .sources import discover
        print("── Source discovery (web search) ──────────────────────")
        targets = None if args.mode == "full" else ["openai", "anthropic", "xai", "coreweave", "nebius",
                                                    "crusoe", "nscale", "softbank"]
        report["discovered"] = discover.discover(
            corpus, budget.stage("discover", STAGE_SHARE["discover"]), targets=targets,
            since=since, max_searches=8 if args.mode == "full" else 3,
            per_target_usd=1.5 if args.mode == "full" else 0.6)
    if "screen" in stages:
        from . import extract
        print("── Screen ─────────────────────────────────────────────")
        report["screen"] = extract.screen(corpus, budget.stage("screen", STAGE_SHARE["screen"]), args.limit)
    if "extract" in stages:
        from . import extract
        print("── Extract ────────────────────────────────────────────")
        report["extract"] = extract.extract(corpus, budget.stage("extract", STAGE_SHARE["extract"]), args.limit)
    if "build" in stages:
        from . import build
        print("── Verify / resolve / build ───────────────────────────")
        report["build"] = build.build(corpus, budget.stage("resolve", STAGE_SHARE["resolve"]))
        print(json.dumps(report["build"], indent=1))
    if "analytics" in stages:
        from . import analytics
        print("── Analytics ──────────────────────────────────────────")
        a = analytics.run(with_event_study=not args.no_event_study)
        report["analytics"] = {"loops": len(a["loops"]), "event_study_n": a.get("event_study", {}).get("n_events")}

    corpus.save_index()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = {
        **prev,
        "last_run": now,
        "last_mode": args.mode,
        "last_budget": budget.summary(),
        "total_llm_usd": round(sum(json.loads(l)["usd"] for l in COST_LOG.read_text().splitlines() if l.strip()), 2)
                         if COST_LOG.exists() else 0.0,
        "corpus_documents": len(corpus.index),
        "corpus_by_source": _count(corpus, "source"),
        "last_report": report,
    }
    if "build" in stages:
        status["last_data_refresh"] = now
    STATUS_OUT.write_text(json.dumps(status, indent=1, default=str))
    print(f"\nSpent ${budget.spent:.2f} of ${budget.cap:.2f}: {budget.by_stage}")
    return 0


def _count(corpus: Corpus, field: str) -> dict:
    out: dict = {}
    for m in corpus.index.values():
        out[m.get(field) or "?"] = out.get(m.get(field) or "?", 0) + 1
    return out


if __name__ == "__main__":
    sys.exit(main())
