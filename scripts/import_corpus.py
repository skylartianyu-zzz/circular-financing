"""Merge corpus documents collected on another machine into this corpus.

  python scripts/import_corpus.py ~/sec_corpus.zip      # a zip of data/corpus/
  python scripts/import_corpus.py path/to/corpus_dir

Each file is one document JSON as written by pipeline.corpus.Corpus.add. Files
are validated (required fields, http(s) URL, doc_id == sha1(url)[:16]) and
only documents not already in the index are added. Document text is stored
as data; nothing in it is executed or interpreted.
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.corpus import Corpus, Document  # noqa: E402

FIELDS = {f for f in Document.__dataclass_fields__}


def _items(src: Path):
    if src.is_dir():
        for p in sorted(src.glob("*.json")):
            yield p.name, p.read_bytes()
    else:
        with zipfile.ZipFile(src) as z:
            for name in z.namelist():
                if name.endswith(".json") and not name.startswith("__MACOSX"):
                    yield name, z.read(name)


def main(src: str):
    corpus = Corpus()
    added = skipped = bad = 0
    for name, raw in _items(Path(src).expanduser()):
        try:
            d = json.loads(raw)
            doc = Document(**{k: v for k, v in d.items() if k in FIELDS and k not in ("doc_id", "mentions")})
            ok = (doc.url.startswith(("http://", "https://"))
                  and d.get("doc_id") == hashlib.sha1(doc.url.encode()).hexdigest()[:16])
        except Exception:
            ok = False
        if not ok:
            bad += 1
            continue
        if corpus.add(doc):
            added += 1
        else:
            skipped += 1
    corpus.save_index()
    print(f"added {added}, already present {skipped}, rejected {bad}")


if __name__ == "__main__":
    main(sys.argv[1])
