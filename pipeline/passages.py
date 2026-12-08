"""Deterministic passage selection: what text the LLM actually sees.

Short documents (press releases) are sent whole. Long ones (10-K/10-Q) are cut
down to paragraphs that name a tracked counterparty *and* use money or deal
vocabulary, plus one paragraph of context on each side. This is the main cost
control: a 400k-character 10-K becomes a few thousand characters.
"""
from __future__ import annotations

import re

from .config import companies_mentioned

WHOLE_DOC_CHARS = 14_000
MAX_PASSAGE_CHARS = 16_000

MONEY = re.compile(
    r"(\$|US\$|USD|€|£)\s?\d|\d[\d,.]*\s?(billion|million|trillion|bn|mn)\b|\b\d+(\.\d+)?\s?(GW|gigawatts?|MW|megawatts?)\b",
    re.I)
DEAL = re.compile(
    r"invest|stake|equity|warrant|agreement|contract|commit|purchase|order|lease|loan|credit|"
    r"financ|fund|capacity|compute|partnership|partner|collaborat|acqui|backlog|"
    r"remaining performance obligation|customer|supplier|supply|deploy|cluster", re.I)


def _paragraphs(text: str) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z•\-\d])", text) if p.strip()]
    # glue very short lines (table rows, headings) to the next paragraph
    out, buf = [], ""
    for p in paras:
        buf = f"{buf}\n{p}" if buf else p
        if len(buf) > 160:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def select(text: str, owner: str = "") -> tuple[str, set[str]]:
    """Return (passage_text, companies_in_passage). Empty text = nothing worth
    sending to the model."""
    mentioned = companies_mentioned(text)
    others = mentioned - {owner} if owner else mentioned
    if (owner and not others) or (not owner and len(mentioned) < 2):
        return "", mentioned
    if len(text) <= WHOLE_DOC_CHARS:
        return text, mentioned

    paras = _paragraphs(text)
    keep: set[int] = set()
    scored = []
    for i, p in enumerate(paras):
        cos = companies_mentioned(p) - ({owner} if owner else set())
        if not cos:
            continue
        money, deal = bool(MONEY.search(p)), bool(DEAL.search(p))
        if not (money or deal):
            continue
        scored.append((2 * money + deal + len(cos) * 0.5, i))
    for _, i in sorted(scored, reverse=True):
        for j in (i - 1, i, i + 1):
            if 0 <= j < len(paras):
                keep.add(j)
        if sum(len(paras[k]) for k in keep) > MAX_PASSAGE_CHARS:
            break
    if not keep:
        return "", mentioned
    parts, prev = [], None
    for k in sorted(keep):
        if prev is not None and k != prev + 1:
            parts.append("[…]")
        parts.append(paras[k])
        prev = k
    passage = "\n\n".join(parts)[:MAX_PASSAGE_CHARS + 2000]
    return passage, companies_mentioned(passage)
