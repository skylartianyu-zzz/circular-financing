"""Deterministic checks on every extracted relationship.

1. Quote grounding: the quote must appear in the source document (after
   normalising whitespace, quotes and dashes). A close fuzzy match (>= 0.93)
   is accepted but flagged. Anything else is rejected.
2. Amount grounding: a non-null amount_usd must equal (within 2%) a dollar
   figure written in the quote. Otherwise the amount is removed, but the
   relationship is kept.
3. Capacity grounding: the same rule for gigawatts.
4. Entity check: both companies must be named somewhere in the document.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from .config import companies_mentioned

_SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "mn": 1e6, "m": 1e6, "mm": 1e6,
          "billion": 1e9, "bn": 1e9, "b": 1e9, "trillion": 1e12, "tn": 1e12, "t": 1e12}
_USD = re.compile(
    r"(?:US\$|USD\s?|\$)\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(thousand|million|billion|trillion|mn|bn|tn|mm|[kmbt])?\b", re.I)
_USD_WORDS = re.compile(
    r"(\d+(?:\.\d+)?)\s*(million|billion|trillion)\s+(?:US\s)?dollars", re.I)
_GW = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-\s*)?(gigawatts?|GW|megawatts?|MW)\b", re.I)


def normalise(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def dollar_amounts(text: str) -> list[float]:
    out = []
    for num, scale in _USD.findall(text):
        v = float(num.replace(",", ""))
        out.append(v * _SCALE.get((scale or "").lower(), 1))
    for num, scale in _USD_WORDS.findall(text):
        out.append(float(num) * _SCALE[scale.lower()])
    return out


def gigawatts(text: str) -> list[float]:
    out = []
    for num, unit in _GW.findall(text):
        v = float(num)
        out.append(v / 1000 if unit.lower().startswith(("mw", "megawatt")) else v)
    return out


def _close(a: float, b: float, tol: float = 0.02) -> bool:
    return abs(a - b) <= tol * max(abs(a), abs(b))


def ground_quote(quote: str, doc_text: str) -> tuple[str, float]:
    """('exact'|'fuzzy'|'missing', score)."""
    q, d = normalise(quote), normalise(doc_text)
    if not q:
        return "missing", 0.0
    if q in d:
        return "exact", 1.0
    # Models sometimes drop an ellipsis span or a footnote marker: try each
    # sentence-ish fragment of the quote and require all to be present.
    frags = [f.strip() for f in re.split(r"\s*(?:\.\.\.|…|\[…\])\s*", q) if len(f.strip()) > 25]
    if frags and all(f in d for f in frags):
        return "exact", 1.0
    # Fuzzy: best window around the longest matching block
    sm = SequenceMatcher(None, d, q, autojunk=False)
    m = sm.find_longest_match(0, len(d), 0, len(q))
    if m.size < 20:
        return "missing", 0.0
    start = m.a - m.b   # where the quote would begin if aligned on that block
    best, window = 0.0, ""
    for k in (-3, 0, 3):
        w = d[max(0, start + k):max(0, start + k) + len(q)]
        s = SequenceMatcher(None, w, q, autojunk=False).ratio()
        if s > best:
            best, window = s, w
    # A near-identical quote with a different number is a fabricated figure.
    if re.findall(r"\d+", q) != re.findall(r"\d+", window):
        return "missing", best
    return ("fuzzy", best) if best >= 0.93 else ("missing", best)


def verify(rel: dict, doc_text: str, owner: str | None = None) -> dict:
    """Return the relationship with a `checks` dict and possibly cleared fields.
    rel['verified'] is False when the row must not be published.

    owner: the company that filed or published the document. A filer writes
    about itself as "we", so it counts as named even when its name is absent."""
    r = dict(rel)
    checks: dict = {}
    status, score = ground_quote(r.get("quote", ""), doc_text)
    checks["quote"] = status
    checks["quote_score"] = round(score, 3)

    amt = r.get("amount_usd")
    if amt:
        found = dollar_amounts(r.get("quote", ""))
        if any(_close(amt, f) for f in found):
            checks["amount"] = "grounded"
        else:
            checks["amount"] = "removed_ungrounded"
            checks["amount_claimed"] = amt
            r["amount_usd"] = None
            r["amount_qualifier"] = "not_disclosed"
    gw = r.get("capacity_gw")
    if gw:
        if any(_close(gw, f, 0.05) for f in gigawatts(r.get("quote", ""))):
            checks["capacity"] = "grounded"
        else:
            checks["capacity"] = "removed_ungrounded"
            r["capacity_gw"] = None
    val = r.get("recipient_valuation_usd")
    if val and not any(_close(val, f) for f in dollar_amounts(r.get("quote", ""))):
        r["recipient_valuation_usd"] = None
        checks["valuation"] = "removed_ungrounded"

    named = companies_mentioned(doc_text) | ({owner} if owner else set())
    checks["entities"] = "ok" if {r["from_company"], r["to_company"]} <= named else "not_named"

    r["checks"] = checks
    r["verified"] = (status in ("exact", "fuzzy") and checks["entities"] == "ok"
                     and r["from_company"] != r["to_company"])
    return r
