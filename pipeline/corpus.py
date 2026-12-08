"""Document store.

Full text lives in data/corpus/<doc_id>.json (gitignored: news text is not ours
to republish; CI persists it with actions/cache). Metadata for every document
lives in data/corpus_index.jsonl, which is committed so the pipeline is
auditable and incremental runs know what they have already seen.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Iterator

import requests

from .config import CORPUS_DIR, CORPUS_INDEX, WEB_USER_AGENT, companies_mentioned


@dataclass
class Document:
    url: str
    source: str              # sec | newsroom | news
    title: str
    published: str           # YYYY-MM-DD ("" if unknown)
    text: str = ""
    company: str = ""        # owner for filings / newsroom posts
    publisher: str = ""
    form: str = ""           # SEC form type, e.g. 8-K, 10-Q
    fetched_at: str = ""
    mentions: list[str] = field(default_factory=list)
    doc_id: str = ""

    def __post_init__(self):
        if not self.doc_id:
            self.doc_id = doc_id_for(self.url)
        if not self.fetched_at:
            self.fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if self.text and not self.mentions:
            self.mentions = sorted(companies_mentioned(self.title + "\n" + self.text))

    def meta(self) -> dict:
        d = asdict(self)
        d.pop("text")
        d["n_chars"] = len(self.text)
        return d


def doc_id_for(url: str) -> str:
    return hashlib.sha1(url.strip().encode()).hexdigest()[:16]


class Corpus:
    def __init__(self):
        CORPUS_DIR.mkdir(parents=True, exist_ok=True)
        self.index: dict[str, dict] = {}
        if CORPUS_INDEX.exists():
            for line in CORPUS_INDEX.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    m = json.loads(line)
                    self.index[m["doc_id"]] = m
        self._new = 0

    def has(self, url: str) -> bool:
        return doc_id_for(url) in self.index

    def add(self, doc: Document) -> bool:
        """Store a document; returns False if it was already present or empty."""
        if doc.doc_id in self.index or len(doc.text.strip()) < 200:
            return False
        (CORPUS_DIR / f"{doc.doc_id}.json").write_text(
            json.dumps(asdict(doc), ensure_ascii=False), encoding="utf-8")
        self.index[doc.doc_id] = doc.meta()
        self._new += 1
        if self._new % 25 == 0:
            self.save_index()
        return True

    def text(self, doc_id: str) -> str | None:
        p = CORPUS_DIR / f"{doc_id}.json"
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))["text"]

    def docs(self) -> Iterator[dict]:
        return iter(sorted(self.index.values(), key=lambda m: (m["published"], m["doc_id"])))

    def save_index(self):
        CORPUS_INDEX.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(m, ensure_ascii=False, sort_keys=True)
                 for m in sorted(self.index.values(), key=lambda m: (m["published"], m["doc_id"]))]
        CORPUS_INDEX.write_text("\n".join(lines) + "\n", encoding="utf-8")

    @property
    def added(self) -> int:
        return self._new


# ── HTTP helpers ──────────────────────────────────────────────────────────────
_session = requests.Session()
_last_call: dict[str, float] = {}


def http_get(url: str, *, ua: str = WEB_USER_AGENT, min_interval: float = 0.0,
             timeout: int = 30, params: dict | None = None) -> requests.Response | None:
    """GET with per-host politeness delay. Returns None on any failure."""
    host = requests.utils.urlparse(url).netloc
    wait = _last_call.get(host, 0) + min_interval - time.time()
    if wait > 0:
        time.sleep(wait)
    _last_call[host] = time.time()
    try:
        r = _session.get(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"},
                         timeout=timeout, params=params)
        if r.status_code == 429:
            time.sleep(10)
            r = _session.get(url, headers={"User-Agent": ua}, timeout=timeout, params=params)
        r.raise_for_status()
        return r
    except Exception as e:  # noqa: BLE001 - network errors are expected and non-fatal
        print(f"    ! GET {url[:100]}: {type(e).__name__}: {str(e)[:120]}")
        return None


def html_to_text(html: bytes | str, keep_tables: bool = True) -> str:
    """Readable text from HTML. Tables are kept as ' | '-joined rows, because
    filings put deal amounts in tables."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "svg", "form"]):
        tag.decompose()
    if keep_tables:
        for table in soup.find_all("table"):
            rows = []
            for tr in table.find_all("tr"):
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                cells = [c for c in cells if c]
                if cells:
                    rows.append(" | ".join(cells))
            table.replace_with(soup.new_string("\n" + "\n".join(rows) + "\n"))
    else:
        for table in soup.find_all("table"):
            table.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    text = root.get_text("\n", strip=True)
    # collapse runs of blank lines / whitespace
    lines = [ln.strip() for ln in text.splitlines()]
    out, blank = [], 0
    for ln in lines:
        if not ln:
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        out.append(ln)
    return "\n".join(out).strip()
