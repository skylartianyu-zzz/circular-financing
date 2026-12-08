# Circular Financing in AI

An audited, source-linked ledger of the money flowing between AI companies (equity stakes, vendor financing, compute and chip commitments, leases) and of the loops it forms. One example: an investor funds a lab, the lab commits the money to a cloud provider, and the cloud provider buys chips from the investor.

**Live:** https://circular-financing.onrender.com · **Ledger & analysis:** [`/ledger.html`](https://circular-financing.onrender.com/ledger.html)

Coverage: July 2024 to present, backfilled to 2023 for context. 47 companies across labs, hyperscalers, neoclouds, chips, data-center infrastructure and investors.

## What it does

1. **Collects primary sources.**
   - SEC EDGAR full-text search (8-K, 10-K, 10-Q, 6-K, 20-F, S-1).
   - Company newsroom sitemaps and RSS.
   - Targeted web search for private companies without SEC filings. The model only proposes URLs; the pipeline fetches every page itself.
2. **Extracts structured deals with an LLM.**
   - A cheap screening pass (Claude Haiku) drops irrelevant documents.
   - Extraction (Claude Opus) uses a strict JSON schema for each relationship: direction, type, amount and qualifier (exact / up to / cumulative / per year), GW capacity, implied valuation, date and status, plus a **verbatim quote**.
3. **Verifies deterministically.** Nothing reaches the site unless a program confirms it against the source text:
   - The quote must appear in the document, either exactly or as a fuzzy match at 0.93 or above with identical digits.
   - Every dollar amount and GW figure must appear in the quote or the surrounding passage.
   - Both companies must be named.
4. **Resolves deals.** The same deal is reported by both parties, by the SEC and by follow-ups. Deterministic clustering merges these reports into one deal per real-world transaction, and an LLM decides the ambiguous cases. Each deal keeps every source, its first-seen date and a `last_verified` date.
5. **Analyses the graph.**
   - Capital loops: directed cycles of length 4 or less, each with its bottleneck dollar value.
   - Round-trip ratios.
   - Customer concentration (HHI) against reported remaining performance obligations (XBRL).
   - Quarterly deal volume.
   - An event study of announcement-day abnormal returns (market model against QQQ; CAR over [-1,+1] and [0,+5]).
6. **Visualises it.**
   - A 3D force graph. Financing edges are thick orange, scaled by log-$; operating relationships (customer, partnership) are thin blue.
   - A filterable ledger in which every row links to its source.

```
sources ─► corpus ─► screen (Haiku) ─► extract (Opus, JSON schema) ─► verify ─► resolve ─► ledger ─► analytics ─► site
 SEC/RSS/web   dedup    batch, cached        batch, cached           deterministic  union-find+LLM   graph.json  networkx/yfinance
```

## Evaluation

`eval/` holds a hand-labelled gold set of about 100 documents, stratified by source, with about 25% negatives. `python -m eval.run_eval` reports:

- precision, recall and F1 at the (from, to, category) level;
- type accuracy and amount accuracy (within 2%) on matched pairs.

Predictions are scored after the production verifier, so the numbers describe what actually gets published. The latest results appear on the ledger page under *Methodology*.

## Cost control

Every API call goes through a hard `Budget`:

- Batches are submitted in chunks sized to the remaining budget.
- Each stage has its own allowance.
- Prompts are cached, and the Batch API cuts cost by 50%.
- Every charge is logged to `data/ledger/cost_log.jsonl`.

The initial full backfill was capped at $100. Weekly maintenance runs default to $5.

```bash
pip install -r requirements-pipeline.txt
export ANTHROPIC_API_KEY=...                                # or: ant auth login
export SEC_USER_AGENT="YourProject you@example.com"          # SEC requires a contact

python -m pipeline.run --mode full --budget 100 --dry-run    # estimate only
python -m pipeline.run --mode full --budget 100              # backfill
python -m pipeline.run --mode maintenance --budget 5         # incremental
python -m pipeline.run --stages build,analytics              # rebuild from cached extractions (free)
pytest -q
```

## Refresh toggle

`.github/workflows/refresh.yml` runs the pipeline in GitHub Actions and commits the updated data. The repository variable `REFRESH_MODE` controls it:

| mode | behaviour |
|---|---|
| `auto` | weekly (Mon 13:15 UTC), and manual runs allowed |
| `manual` (default) | only *Actions → Refresh data → Run workflow* |
| `off` | nothing runs |

```bash
scripts/refresh_mode.sh status
scripts/refresh_mode.sh auto | manual | off
scripts/refresh_mode.sh budget 5
scripts/refresh_mode.sh run 5        # trigger one run now
```

It needs the repo secrets `ANTHROPIC_API_KEY` and `SEC_USER_AGENT`. New deals of $10B or more are listed in the run summary for human review. Corrections go in `data/ledger/overrides.json` (reject / edit / add); see the **Flag** link on any deal.

## Limitations

- **Coverage.** Sources are public filings and press releases only, so undisclosed terms are missing. Many deals report "up to" or cumulative amounts, which the ledger records as given and does not sum blindly.
- **Valuations** are as reported at announcement, not marked to market.
- **The event study** uses few events, and they overlap. Treat it as descriptive.

## Layout

```
pipeline/      config, sources/ (sec, newsroom, discover), corpus, passages,
               schema, extract, verify, build, analytics, run
eval/          gold set, sampler, scorer
data/          graph.json, analytics.json, ledger/ (relationships, deals, overrides, costs)
index.html     3D graph       ledger.html   tables, charts, methodology
server.py      Flask static + live market caps
```
