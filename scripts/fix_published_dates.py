#!/usr/bin/env python3
"""Re-read publish dates for documents whose date may be a sitemap 'lastmod'.

Newsroom sitemaps report when a page was last modified, which some sites bump
for every page at once (OpenAI re-touched 100+ old posts in Dec 2026). Those
dates were used as a fallback when a page had no publish-date metadata, so old
announcements looked new. This refetches recent-dated web documents and keeps
only a date found in the page's own metadata; otherwise the date becomes
unknown ('') rather than wrong. No LLM calls.

  python scripts/fix_published_dates.py --since 2026-11-15 [--dry-run]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.config import CORPUS_DIR  # noqa: E402
from pipeline.corpus import Corpus, http_get  # noqa: E402
from pipeline.sources.newsroom import published_date  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-15")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    corpus = Corpus()
    todo = [m for m in corpus.index.values()
            if m.get("source") in ("newsroom", "discovered") and (m.get("published") or "") >= a.since]
    # A date shared by many pages of one publisher is a bulk sitemap touch;
    # a lone date may have come from an RSS feed and is kept if the page has none.
    from collections import Counter
    bulk = Counter((m.get("publisher"), m.get("published")) for m in corpus.index.values())
    print(f"{len(todo)} documents to re-date")
    # phase 1: fetch every page's own metadata date
    found = {}
    failed = 0
    for i, m in enumerate(todo, 1):
        r = http_get(m["url"], min_interval=1.0)
        if r is None:
            failed += 1
            continue
        found[m["doc_id"]] = published_date(r.content)
        if i % 25 == 0:
            print(f"  … fetched {i}/{len(todo)}")
    # phase 2: a date many pages of one publisher share (in the index or in the
    # fresh metadata) is a bulk 'modified' stamp, not a publish date
    fresh = Counter((corpus.index[k].get("publisher"), d) for k, d in found.items() if d)

    def is_bulk(pub, d):
        return bool(d) and (bulk[(pub, d)] >= 4 or fresh[(pub, d)] >= 4)

    changed = unknown = same = 0
    for k, d in found.items():
        m = corpus.index[k]
        pub, old = m.get("publisher"), m["published"]
        # a page is never published after its sitemap last-modified date, so a
        # later date is a modified stamp too
        real = d if d and not is_bulk(pub, d) and d <= old else ""
        new = real or ("" if is_bulk(pub, old) or d else old)
        if new == old:
            same += 1
            continue
        print(f"  {old} -> {new or 'unknown'}  {m['url'][:100]}")
        changed += bool(new)
        unknown += not new
        if not a.dry_run:
            m["published"] = new
            p = CORPUS_DIR / f"{k}.json"
            if p.exists():
                doc = json.loads(p.read_text())
                doc["published"] = new
                p.write_text(json.dumps(doc, ensure_ascii=False))
    if not a.dry_run:
        corpus.save_index()
    print(f"same {same} · re-dated {changed} · now unknown {unknown} · fetch failed {failed}")


if __name__ == "__main__":
    main()
