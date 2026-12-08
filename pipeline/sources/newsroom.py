"""Company newsrooms: sitemaps for history, RSS for the weekly refresh.

Sitemaps list every article URL a newsroom has published, which lets us
backfill 2023+ without a paid news API. URLs are kept only when the slug
names another tracked company or uses deal vocabulary; the publish date is
read from the article's own metadata.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime

from ..config import BACKFILL_START, BY_KEY, COMPANIES, companies_mentioned
from ..corpus import Corpus, Document, http_get, html_to_text

# company key -> (sitemap URLs, URL path must contain one of these)
SITEMAPS: dict[str, tuple[list[str], list[str]]] = {
    "openai": (["https://openai.com/sitemap.xml"], ["/index/", "/global-affairs/"]),
    "anthropic": (["https://www.anthropic.com/sitemap.xml"], ["/news/"]),
    "nvidia": (["https://nvidianews.nvidia.com/sitemap.xml"], ["/news/"]),
    "amd": (["https://ir.amd.com/sitemap.xml"], ["/press-releases/"]),
    "coreweave": (["https://www.coreweave.com/sitemap.xml"], ["/news/", "/blog/"]),
    "lambda labs": (["https://lambda.ai/sitemap.xml"], ["/blog/"]),
    "crusoe": (["https://www.crusoe.ai/sitemap.xml"], ["/resources/newsroom/", "/newsroom/", "/blog/"]),
    "nscale": (["https://www.nscale.com/sitemap.xml"], ["/press-releases/", "/news/", "/blog/"]),
    "microsoft": (["https://news.microsoft.com/sitemap.xml"], ["/source/", "/20"]),
    "amazon": (["https://www.aboutamazon.com/sitemap.xml"], ["/news/"]),
    "google": (["https://blog.google/sitemap.xml"], ["/technology/ai/", "/inside-google/company-announcements/",
                                                      "/products/google-cloud/"]),
    "softbank": (["https://group.softbank/en/sitemap.xml"], ["/en/news/press/"]),
}

DEAL_WORDS = re.compile(
    r"invest|partner|agreement|collaborat|deal|compute|capacity|gigawatt|\bgw\b|billion|fund|financ|"
    r"acqui|strategic|stargate|supply|data[-_]?center|infrastructure|cluster|supercomputer|expand|"
    r"select|chooses|power|lease|warrant|stake|round|valuation", re.I)


def _sitemap_urls(url: str, depth: int = 0) -> list[tuple[str, str]]:
    """(loc, lastmod) pairs, following sitemap indexes."""
    r = http_get(url, min_interval=0.5)
    if r is None:
        return []
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        return []
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    out = []
    if root.tag.endswith("sitemapindex"):
        if depth > 2:
            return []
        for sm in root.iter(f"{ns}sitemap"):
            loc = (sm.findtext(f"{ns}loc") or "").strip()
            lastmod = (sm.findtext(f"{ns}lastmod") or "")[:10]
            if loc and (not lastmod or lastmod >= BACKFILL_START):
                out.extend(_sitemap_urls(loc, depth + 1))
    else:
        for u in root.iter(f"{ns}url"):
            loc = (u.findtext(f"{ns}loc") or "").strip()
            out.append((loc, (u.findtext(f"{ns}lastmod") or "")[:10]))
    return out


def _slug_relevant(url: str, owner: str) -> bool:
    slug = url.rsplit("/", 2)[-2] + " " + url.rsplit("/", 1)[-1]
    words = slug.replace("-", " ").replace("_", " ")
    others = companies_mentioned(words.title()) | companies_mentioned(words)
    others.discard(owner)
    return bool(others) or bool(DEAL_WORDS.search(words))


_DATE_META = ["article:published_time", "og:article:published_time", "datePublished",
              "publish_date", "date", "dc.date", "sailthru.date", "parsely-pub-date"]


def published_date(html: bytes) -> str:
    """Best-effort publish date (YYYY-MM-DD) from page metadata."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for name in _DATE_META:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name}) \
            or soup.find("meta", attrs={"itemprop": name})
        if tag and tag.get("content"):
            d = _parse_date(tag["content"])
            if d:
                return d
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for item in data if isinstance(data, list) else [data, *data.get("@graph", [])] if isinstance(data, dict) else []:
            if isinstance(item, dict) and item.get("datePublished"):
                d = _parse_date(item["datePublished"])
                if d:
                    return d
    t = soup.find("time", attrs={"datetime": True})
    if t:
        return _parse_date(t["datetime"]) or ""
    return ""


def _parse_date(s: str) -> str:
    s = s.strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return m.group(0)
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%a, %d %b %Y %H:%M:%S %z"):
        try:
            return datetime.strptime(s[:31], fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def _title(html: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        return og["content"].strip()
    return (soup.title.string or "").strip() if soup.title else ""


def fetch_article(corpus: Corpus, url: str, owner: str, source: str = "newsroom",
                  publisher: str = "", fallback_date: str = "") -> bool:
    r = http_get(url, min_interval=1.0)
    if r is None or "html" not in r.headers.get("Content-Type", "html"):
        return False
    pub = published_date(r.content) or fallback_date
    if pub and pub < BACKFILL_START:
        return False
    doc = Document(url=url, source=source, title=_title(r.content), published=pub,
                   text=html_to_text(r.content)[:60_000], company=owner,
                   publisher=publisher or (BY_KEY[owner].name if owner in BY_KEY else ""))
    return corpus.add(doc)


def backfill_sitemaps(corpus: Corpus, only: set[str] | None = None, per_site: int = 250) -> int:
    added = 0
    for owner, (maps, path_filters) in SITEMAPS.items():
        if only and owner not in only:
            continue
        urls = []
        for sm in maps:
            urls.extend(_sitemap_urls(sm))
        cands = [(u, lm) for u, lm in urls
                 if any(p in u for p in path_filters)
                 and (not lm or lm >= BACKFILL_START)
                 and _slug_relevant(u, owner)
                 and not corpus.has(u)]
        print(f"  [NEWSROOM] {owner}: {len(urls)} sitemap URLs, {len(cands)} candidate(s)")
        n = 0
        for u, lm in cands[:per_site * 2]:
            if fetch_article(corpus, u, owner, fallback_date=lm):
                n += 1
                if n >= per_site:
                    break
        added += n
        print(f"  [NEWSROOM] {owner}: +{n}")
    corpus.save_index()
    return added


# ── RSS (weekly refresh) ──────────────────────────────────────────────────────
def refresh_rss(corpus: Corpus, since: str) -> int:
    import feedparser

    added = 0
    for c in COMPANIES:
        for feed in c.ir_rss:
            r = http_get(feed, min_interval=0.5)
            if r is None:
                continue
            for e in feedparser.parse(r.content).entries:
                link = e.get("link", "")
                pub = ""
                if e.get("published_parsed"):
                    pub = datetime(*e.published_parsed[:3]).strftime("%Y-%m-%d")
                if not link or corpus.has(link) or (pub and pub < since):
                    continue
                if not _slug_relevant(link + " " + e.get("title", "").replace(" ", "-"), c.key):
                    continue
                if fetch_article(corpus, link, c.key, fallback_date=pub):
                    added += 1
    return added
