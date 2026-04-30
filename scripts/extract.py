#!/usr/bin/env python3
"""
extract.py
----------
Reads every .txt file under data/ recursively (raw scrapes + data_demo/),
uses an LLM to extract financial relationships, and writes:
  - data/extractions.json   (raw per-file results)
  - data/graph.json         (deduplicated nodes + edges for the visualizer)

Usage:
  pip install anthropic
  python scripts/extract.py

Set ANTHROPIC_API_KEY (or GEMINI_API_KEY — see MODEL config below).
"""

import os
import json
import re
from pathlib import Path
import anthropic

# ── Config ────────────────────────────────────────────────────────────────────
DATA_DIRS       = [Path("data/raw"), Path("data_demo")]   # both raw scrapes + demo
OUT_DIR         = Path("data")
EXTRACTIONS_OUT = OUT_DIR / "extractions.json"
GRAPH_OUT       = OUT_DIR / "graph.json"
MAX_CHARS       = 8000
MIN_CONFIDENCE  = 0.55
MODEL           = "claude-opus-4-6"

# ── Canonical company keys (used as node IDs in graph.json) ───────────────────
# These are the lowercase keys the LLM should emit and that main.js uses.
KNOWN_COMPANIES = {
    "nvidia",
    "openai",
    "anthropic",
    "google",
    "xai",
    "meta",
    "mistral",
    "amd",
    "intel",
    "broadcom",
    "marvell",
    "microsoft",
    "amazon",
    "oracle",
    "coreweave",
    "lambda labs",
    "nebius",
    "crusoe",
    "nscale",
    "fluidstack",
    "iren",
    "tsmc",
    "sk hynix",
    "micron",
    "samsung",
    "asml",
    "supermicro",
    "arista",
    "arm",
    "lumentum",
    "equinix",
    "digital realty",
    "vertiv",
    "constellation energy",
    "nrg energy",
    "softbank",
    "blackstone",
    "blue owl",
    "carlyle",
}

# Aliases: LLM may say these → normalise to canonical key
COMPANY_ALIASES = {
    "alphabet":              "google",
    "google cloud":          "google",
    "google deepmind":       "google",
    "deepmind":              "google",
    "alphabet inc":          "google",
    "amazon aws":            "amazon",
    "amazon web services":   "amazon",
    "aws":                   "amazon",
    "microsoft azure":       "microsoft",
    "azure":                 "microsoft",
    "oracle cloud":          "oracle",
    "oracle cloud infrastructure": "oracle",
    "oci":                   "oracle",
    "arm holdings":          "arm",
    "hynix":                 "sk hynix",
    "sk hynix inc":          "sk hynix",
    "samsung electronics":   "samsung",
    "samsung semiconductor": "samsung",
    "lambda":                "lambda labs",
    "lambda labs inc":       "lambda labs",
    "blue owl capital":      "blue owl",
    "marvell technology":    "marvell",
    "arista networks":       "arista",
    "constellation":         "constellation energy",
    "nrg":                   "nrg energy",
    "xai corp":              "xai",
    "x.ai":                  "xai",
    "carlyle group":         "carlyle",
}

def normalise_company(name: str) -> str | None:
    """Return canonical company key or None if unrecognised."""
    if not name:
        return None
    n = name.lower().strip()
    # Direct match
    if n in KNOWN_COMPANIES:
        return n
    # Alias lookup
    if n in COMPANY_ALIASES:
        return COMPANY_ALIASES[n]
    # Partial prefix match (e.g. "nvidia corporation" → "nvidia")
    for canonical in KNOWN_COMPANIES:
        if n.startswith(canonical) or canonical in n:
            return canonical
    return None


# ── System prompt ─────────────────────────────────────────────────────────────
COMPANY_LIST = ", ".join(sorted(KNOWN_COMPANIES))

SYSTEM_PROMPT = f"""You are a financial analyst extracting capital flow relationships
from AI industry news articles and SEC / regulatory filings.

Return ONLY a JSON array (no markdown, no explanation).
Each element must have exactly these keys:
  "company_paying"    : string  (canonical company name from the list below, or null)
  "company_receiving" : string  (canonical company name from the list below, or null)
  "amount_usd"        : number | null
  "snippet"           : string  (≤200 chars — the exact quote that implies the flow)
  "confidence"        : number  (0.0–1.0)
  "date"              : string  (YYYY-MM-DD, or "unknown")

Tracked companies (use EXACTLY these names):
{COMPANY_LIST}

Rules:
- Only emit relationships where BOTH companies are in the list above.
- "company_paying" is whoever transfers money / buys / invests / pays for services / takes on debt to finance spending.
- "company_receiving" is whoever gets the money / sells / receives investment / is paid.
- Include: investments, chip purchases, cloud spend commitments, data center deals, loans, equity stakes.
- If you are unsure of direction, set both to null and skip the row.
- If no qualifying relationships exist, return [].
- For mentions like "Amazon AWS", "Microsoft Azure", "Google Cloud": use "amazon", "microsoft", "google".
- For "Arm Holdings", "Marvell Technology", "Arista Networks", "Carlyle Group": use "arm", "marvell", "arista", "carlyle".
"""


# ── Helpers ───────────────────────────────────────────────────────────────────
def extract_from_text(client: anthropic.Anthropic, text: str, filename: str) -> list[dict]:
    snippet  = text[:MAX_CHARS]
    user_msg = f'Source file: "{filename}"\n\n{snippet}'

    try:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_msg}],
        )
        raw = resp.content[0].text.strip()
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
        rows = json.loads(raw)
    except (json.JSONDecodeError, IndexError, anthropic.APIError) as exc:
        print(f"    [!] parse/API error for {filename}: {exc}")
        return []

    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        row["source_file"] = filename
        paying    = normalise_company(row.get("company_paying") or "")
        receiving = normalise_company(row.get("company_receiving") or "")
        if paying is None or receiving is None:
            continue
        if paying == receiving:
            continue
        row["company_paying"]    = paying
        row["company_receiving"] = receiving
        out.append(row)
    return out


_GARBAGE_PATTERNS = ("skip_to_", "footer", "main_content", "cookie", "navigation")

def build_graph(extractions: list[dict]) -> dict:
    # Filter out scraper artifacts (navigation elements, footers, etc.)
    extractions = [
        e for e in extractions
        if not any(pat in (e.get("source_file") or "").lower() for pat in _GARBAGE_PATTERNS)
    ]

    # Count company appearances to derive node size
    counts: dict[str, int] = {}
    for e in extractions:
        for key in ("company_paying", "company_receiving"):
            c = e.get(key)
            if c:
                counts[c] = counts.get(c, 0) + 1

    # All companies that appear at least once get a node
    nodes = []
    for company in sorted(counts):
        raw_size = counts.get(company, 1)
        size = max(1, min(5, 1 + raw_size // 2))
        nodes.append({"id": company, "size": size})

    # Deduplicate edges: keep highest-confidence row per (src, tgt, source_file) triplet.
    # This preserves multiple real transactions between the same pair (different articles)
    # while collapsing repeated extractions from the same article.
    best: dict[tuple, dict] = {}
    for e in extractions:
        src  = e.get("company_paying")
        tgt  = e.get("company_receiving")
        conf = float(e.get("confidence") or 0)
        if not src or not tgt or conf < MIN_CONFIDENCE:
            continue
        source_file = e.get("source_file") or ""
        key = (src, tgt, source_file)
        if key not in best:
            best[key] = e
        else:
            cur_conf = float(best[key].get("confidence", 0))
            cur_has_url = bool(best[key].get("source_url"))
            new_has_url = bool(e.get("source_url"))
            if conf > cur_conf or (new_has_url and not cur_has_url and conf >= cur_conf - 0.1):
                best[key] = e

    # Sort by (src, tgt, confidence desc) so highest-confidence edges come first
    sorted_best = sorted(best.items(), key=lambda kv: (kv[0][0], kv[0][1], -float(kv[1].get("confidence", 0))))

    # Cap parallel edges per (src, tgt) direction to keep the scene readable
    MAX_PARALLEL = 5
    pair_count: dict[tuple, int] = {}
    edges = []
    for (src, tgt, _), e in sorted_best:
        pair = (src, tgt)
        if pair_count.get(pair, 0) >= MAX_PARALLEL:
            continue
        pair_count[pair] = pair_count.get(pair, 0) + 1
        edge: dict = {
            "source":      src,
            "target":      tgt,
            "date":        e.get("date") or "unknown",
            "amount_usd":  e.get("amount_usd"),
            "text":        e.get("snippet") or "",
            "source_file": e.get("source_file") or "",
            "confidence":  float(e.get("confidence") or 0),
        }
        if e.get("source_url"):
            edge["source_url"] = e["source_url"]
        edges.append(edge)

    return {"nodes": nodes, "edges": edges}


def get_source_url(path: Path) -> str:
    """Extract SOURCE_URL from the header block of a scraped txt file."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("SOURCE_URL:"):
                    return line[len("SOURCE_URL:"):].strip()
                if line.strip() == "---":
                    break
    except Exception:
        pass
    return ""


# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Extract financial relationships from scraped articles")
    parser.add_argument("--rebuild-only", action="store_true",
                        help="Rebuild graph.json from existing extractions only — no API calls")
    args = parser.parse_args()

    OUT_DIR.mkdir(exist_ok=True)

    # ── Load existing extractions ────────────────────────────────────────────
    existing_extractions: list[dict] = []
    already_processed: set[str] = set()
    if EXTRACTIONS_OUT.exists():
        try:
            existing_extractions = json.loads(EXTRACTIONS_OUT.read_text(encoding="utf-8"))
            already_processed = {e["source_file"] for e in existing_extractions if "source_file" in e}
        except Exception:
            pass

    if args.rebuild_only:
        print(f"--rebuild-only: rebuilding graph from {len(existing_extractions)} existing extractions…")
        graph = build_graph(existing_extractions)
        GRAPH_OUT.write_text(json.dumps(graph, indent=2), encoding="utf-8")
        print(f"Built graph: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges -> {GRAPH_OUT}")
        return

    client = anthropic.Anthropic()

    # Collect all .txt files from both raw scrape dirs and demo dir
    txt_files = []
    for data_dir in DATA_DIRS:
        if data_dir.exists():
            txt_files.extend(sorted(data_dir.rglob("*.txt")))

    # Skip metadata-only files (header lines only, < 300 chars)
    txt_files = [p for p in txt_files if p.stat().st_size > 300]

    # ── Build filename → path index for backfilling source_url ───────────────
    file_index: dict[str, Path] = {}
    for data_dir in DATA_DIRS:
        if data_dir.exists():
            for p in data_dir.rglob("*.txt"):
                file_index[p.name] = p

    # Patch any existing extraction missing source_url
    backfilled = 0
    for e in existing_extractions:
        if not e.get("source_url") and e.get("source_file"):
            p = file_index.get(e["source_file"])
            if p:
                url = get_source_url(p)
                if url:
                    e["source_url"] = url
                    backfilled += 1
    if backfilled:
        print(f"Backfilled source_url for {backfilled} existing extraction(s)")
        EXTRACTIONS_OUT.write_text(json.dumps(existing_extractions, indent=2, ensure_ascii=False), encoding='utf-8')

    new_files = [p for p in txt_files if p.name not in already_processed]
    print(f"Found {len(txt_files)} total file(s), {len(already_processed)} already processed, "
          f"{len(new_files)} new to extract\n")

    if not new_files:
        print("Nothing new to process. Re-building graph from existing extractions…")
        graph = build_graph(existing_extractions)
        GRAPH_OUT.write_text(json.dumps(graph, indent=2), encoding='utf-8')
        print(f"Built graph: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges → {GRAPH_OUT}")
        return

    new_extractions: list[dict] = []

    for i, path in enumerate(new_files, 1):
        try:
            rel = path.relative_to(Path("."))
        except ValueError:
            rel = path
        print(f"[{i}/{len(new_files)}] {rel}")
        text = path.read_text(encoding="utf-8", errors="ignore")
        rows = extract_from_text(client, text, path.name)

        # Attach source URL from file header so the visualizer can link back
        source_url = get_source_url(path)
        if source_url:
            for row in rows:
                row.setdefault("source_url", source_url)

        print(f"    → {len(rows)} relationship(s) found")
        new_extractions.extend(rows)

    all_extractions = existing_extractions + new_extractions
    EXTRACTIONS_OUT.write_text(json.dumps(all_extractions, indent=2), encoding='utf-8')
    print(f"\nSaved {len(all_extractions)} total extractions "
          f"(+{len(new_extractions)} new) → {EXTRACTIONS_OUT}")

    graph = build_graph(all_extractions)
    GRAPH_OUT.write_text(json.dumps(graph, indent=2), encoding='utf-8')
    print(f"Built graph: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges → {GRAPH_OUT}")
    print("\nDone. Open http://localhost:8000 (run server.py first) to view.")


if __name__ == "__main__":
    main()
