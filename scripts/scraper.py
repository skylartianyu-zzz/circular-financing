#!/usr/bin/env python3
"""
scraper.py
----------
Scrapes IR newsrooms, SEC EDGAR filings (10-Q / 10-K / 8-K),
and WSJ / Reuters RSS headlines for all tracked companies.

Usage (manual):
  python scripts/scraper.py                   # scrape everything
  python scripts/scraper.py --company nvidia  # single company
  python scripts/scraper.py --type sec        # SEC filings only
  python scripts/scraper.py --type ir         # IR newsrooms only
  python scripts/scraper.py --type news       # RSS news only

Schedule (auto, disabled by default):
  Set SCRAPE_SCHEDULE_ENABLED = True to activate Friday 16:15 ET auto-run.
  Run with: python scripts/scraper.py --schedule
"""

import argparse
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

# ── Configuration ─────────────────────────────────────────────────────────────

SCRAPE_SCHEDULE_ENABLED = False        # Set True to enable Friday auto-run
SCHEDULE_DAY  = "friday"
SCHEDULE_TIME = "16:15"               # ET (UTC-4 during summer, UTC-5 winter)

RAW_DIR     = Path("data/raw")
STATUS_FILE = Path("data/scrape_status.json")
SOURCES_LOG = Path("data/scrape_sources.md")  # updated after each run

# Look back this many days when determining what's "new"
LOOKBACK_DAYS = 30

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; AICircularFinancingBot/1.0; research)"
}

# All tracked company names (lowercase) for mention-detection in articles
ALL_COMPANIES = [
    "nvidia", "openai", "anthropic", "google", "alphabet", "xai",
    "meta", "mistral", "amd", "intel", "broadcom", "marvell",
    "microsoft", "amazon", "oracle", "coreweave", "lambda labs", "lambda",
    "nebius", "crusoe", "nscale", "fluidstack", "iren",
    "tsmc", "sk hynix", "hynix", "micron", "samsung",
    "asml", "supermicro", "arista", "arm", "lumentum",
    "equinix", "digital realty", "vertiv",
    "constellation energy", "nrg energy", "nrg",
    "softbank", "blackstone", "blue owl", "carlyle",
]

# ── Company source registry ───────────────────────────────────────────────────

COMPANY_SOURCES = {
    "nvidia": {
        "cik": "0001045810", "ticker": "NVDA",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": ["https://nvidianews.nvidia.com/rss/all.rss"],
        "ir_html": [],
    },
    "microsoft": {
        "cik": "0000789019", "ticker": "MSFT",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": ["https://news.microsoft.com/feed/"],
        "ir_html": [],
    },
    "amazon": {
        "cik": "0001018724", "ticker": "AMZN",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": ["https://press.aboutamazon.com/rss.xml"],
        "ir_html": [],
    },
    "google": {
        "cik": "0001652044", "ticker": "GOOGL",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": ["https://blog.google/rss/"],
        "ir_html": [],
    },
    "meta": {
        "cik": "0001326801", "ticker": "META",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investor.fb.com/investor-news/"],
    },
    "openai": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://openai.com/news"],
    },
    "anthropic": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://www.anthropic.com/news"],
    },
    "xai": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://x.ai/blog"],
    },
    "amd": {
        "cik": "0000002488", "ticker": "AMD",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": ["https://ir.amd.com/rss/news-releases.xml"],
        "ir_html": [],
    },
    "intel": {
        "cik": "0000050863", "ticker": "INTC",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://www.intel.com/content/www/us/en/newsroom/home.html"],
    },
    "broadcom": {
        "cik": "0001730168", "ticker": "AVGO",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investors.broadcom.com/news-releases"],
    },
    "marvell": {
        "cik": "0001058057", "ticker": "MRVL",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investor.marvell.com/news-releases"],
    },
    "oracle": {
        "cik": "0001341439", "ticker": "ORCL",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://www.oracle.com/news/announcement/"],
    },
    "coreweave": {
        "cik": "lookup", "ticker": "CRWV",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://www.coreweave.com/blog", "https://ir.coreweave.com/news-releases"],
    },
    "lambda labs": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://lambdalabs.com/blog"],
    },
    "nebius": {
        "cik": "lookup", "ticker": "NBIS",
        "sec_types": ["20-F", "6-K"],
        "ir_rss": [],
        "ir_html": ["https://nebius.com/blog"],
    },
    "crusoe": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://crusoe.ai/blog"],
    },
    "nscale": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://www.nscale.com/blog"],
    },
    "fluidstack": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://www.fluidstack.io/blog"],
    },
    "iren": {
        "cik": "lookup", "ticker": "IREN",
        "sec_types": ["20-F", "6-K"],
        "ir_rss": [],
        "ir_html": ["https://ir.iren.com/news-releases"],
    },
    "tsmc": {
        "cik": "0001046179", "ticker": "TSM",
        "sec_types": ["20-F", "6-K"],
        "ir_rss": [],
        "ir_html": ["https://www.tsmc.com/english/news/pressReleases"],
    },
    "sk hynix": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://news.skhynix.com/"],
    },
    "micron": {
        "cik": "0000723125", "ticker": "MU",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": ["https://investors.micron.com/rss/news-releases.xml"],
        "ir_html": [],
    },
    "samsung": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://news.samsung.com/global/"],
    },
    "asml": {
        "cik": "0000937556", "ticker": "ASML",
        "sec_types": ["20-F", "6-K"],
        "ir_rss": [],
        "ir_html": ["https://www.asml.com/en/news/press-releases"],
    },
    "supermicro": {
        "cik": "0000890447", "ticker": "SMCI",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://ir.supermicro.com/news-releases"],
    },
    "arista": {
        "cik": "0001313925", "ticker": "ANET",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investors.arista.com/news-releases"],
    },
    "arm": {
        "cik": "0001874178", "ticker": "ARM",
        "sec_types": ["20-F", "6-K"],
        "ir_rss": [],
        "ir_html": ["https://newsroom.arm.com/"],
    },
    "lumentum": {
        "cik": "0001548681", "ticker": "LITE",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://ir.lumentum.com/news-releases"],
    },
    "equinix": {
        "cik": "0001101239", "ticker": "EQIX",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://www.equinix.com/newsroom/press-releases"],
    },
    "digital realty": {
        "cik": "0001297996", "ticker": "DLR",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investor.digitalrealty.com/news-releases"],
    },
    "vertiv": {
        "cik": "0001801170", "ticker": "VRT",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investors.vertiv.com/news-releases"],
    },
    "constellation energy": {
        "cik": "0001868275", "ticker": "CEG",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investors.constellationenergy.com/news-releases"],
    },
    "nrg energy": {
        "cik": "0001013871", "ticker": "NRG",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://investors.nrg.com/news-releases"],
    },
    "softbank": {
        "cik": None, "ticker": "9984.T",
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://group.softbank/en/news"],
    },
    "blackstone": {
        "cik": "0001393818", "ticker": "BX",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://ir.blackstone.com/news-releases"],
    },
    "blue owl": {
        "cik": "0001809104", "ticker": "OWL",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://ir.blueowl.com/news-releases"],
    },
    "carlyle": {
        "cik": "0001527166", "ticker": "CG",
        "sec_types": ["10-Q", "10-K", "8-K"],
        "ir_rss": [],
        "ir_html": ["https://ir.carlyle.com/news-releases"],
    },
    "mistral": {
        "cik": None, "ticker": None,
        "sec_types": [],
        "ir_rss": [],
        "ir_html": ["https://mistral.ai/news/"],
    },
}

NEWS_RSS_FEEDS = [
    ("wsj_markets",  "https://feeds.a.dj.com/rss/RSSMarketsMain.xml"),
    ("wsj_tech",     "https://feeds.a.dj.com/rss/RSSWSJD.xml"),
    ("wsj_business", "https://feeds.a.dj.com/rss/WSJcomUSBusiness.xml"),
    ("reuters_tech",    "https://feeds.reuters.com/reuters/technologyNews"),
    ("reuters_finance", "https://feeds.reuters.com/reuters/businessNews"),
    # TechCrunch — comprehensive AI/funding coverage, fully free
    ("techcrunch",      "https://techcrunch.com/feed/"),
    # Bloomberg — headlines may be paywalled but article links are specific
    ("bloomberg_tech",  "https://feeds.bloomberg.com/technology/news.rss"),
    ("bloomberg_mkts",  "https://feeds.bloomberg.com/markets/news.rss"),
    # Axios — short-form AI/finance deal reporting, free
    ("axios_tech",      "https://api.axios.com/feed/technology"),
]

# ── Helpers ───────────────────────────────────────────────────────────────────

def slugify(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text.lower())
    return re.sub(r"[\s_-]+", "_", text).strip("_")[:60]


def mentions_any_company(text: str) -> list[str]:
    """Return list of tracked companies mentioned in text."""
    text_low = text.lower()
    return [c for c in ALL_COMPANIES if c in text_low]


def cutoff_date() -> datetime:
    return datetime.utcnow() - timedelta(days=LOOKBACK_DAYS)


def save_article(company: str, source_type: str, title: str,
                 url: str, date_str: str, body: str, extra_meta: dict = None) -> Path:
    """Write a single article/filing to disk and return the path."""
    date_slug = date_str.replace("-", "")[:8] if date_str else "unknown"
    filename  = f"{date_slug}_{slugify(title)}.txt"
    out_dir   = RAW_DIR / source_type / company
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path  = out_dir / filename

    meta_lines = [
        f"SOURCE_URL: {url}",
        f"SCRAPED_AT: {datetime.utcnow().isoformat()}",
        f"COMPANY: {company}",
        f"TYPE: {source_type}",
        f"TITLE: {title}",
        f"DATE: {date_str}",
    ]
    if extra_meta:
        for k, v in extra_meta.items():
            meta_lines.append(f"{k.upper()}: {v}")
    mentions = mentions_any_company(title + " " + body[:500])
    meta_lines.append(f"COMPANIES_MENTIONED: {', '.join(set(mentions))}")
    meta_lines.append("---")

    out_path.write_text("\n".join(meta_lines) + "\n\n" + body,
                        encoding="utf-8", errors="replace")
    return out_path


def get(url: str, timeout: int = 20) -> requests.Response | None:
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        return r
    except Exception as e:
        print(f"    ⚠  GET {url}: {e}")
        return None


# ── SEC EDGAR scraper ─────────────────────────────────────────────────────────

def lookup_cik(company_name: str) -> str | None:
    """Search EDGAR for a company CIK by name."""
    url = (f"https://efts.sec.gov/LATEST/search-index?q=%22{requests.utils.quote(company_name)}%22"
           f"&forms=10-Q&dateRange=custom&startdt=2024-01-01&hits.hits.total.value=true")
    r = get(url)
    if not r:
        return None
    try:
        data = r.json()
        hits = data.get("hits", {}).get("hits", [])
        if hits:
            return hits[0]["_source"].get("entity_id")
    except Exception:
        pass
    return None


def scrape_sec(company: str, config: dict, verbose: bool = True) -> int:
    """Download recent SEC filings for one company. Returns count saved."""
    cik = config.get("cik")
    if not cik or cik == "lookup":
        if cik == "lookup":
            print(f"  [SEC] {company}: CIK unknown, attempting EDGAR search…")
            cik = lookup_cik(company)
            if not cik:
                print(f"  [SEC] {company}: CIK not found, skipping.")
                return 0
        else:
            return 0

    cik_padded = cik.lstrip("0").zfill(10)
    sub_url = f"https://data.sec.gov/submissions/CIK{cik_padded}.json"
    r = get(sub_url)
    if not r:
        return 0

    try:
        data = r.json()
    except Exception:
        return 0

    filings = data.get("filings", {}).get("recent", {})
    forms   = filings.get("form", [])
    dates   = filings.get("filingDate", [])
    accns   = filings.get("accessionNumber", [])
    docs    = filings.get("primaryDocument", [])

    cutoff = cutoff_date()
    saved  = 0
    target_types = config.get("sec_types", ["10-Q", "10-K", "8-K"])

    for form, date_str, accn, doc in zip(forms, dates, accns, docs):
        if form not in target_types:
            continue
        try:
            filing_date = datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            continue
        if filing_date < cutoff:
            continue

        # Build document URL
        accn_clean = accn.replace("-", "")
        base_url = f"https://www.sec.gov/Archives/edgar/data/{cik_padded.lstrip('0')}/{accn_clean}/"
        doc_url  = base_url + doc

        # Check if already saved
        date_slug = date_str.replace("-", "")
        existing = list((RAW_DIR / "sec" / company).glob(f"{date_slug}*_{form.lower().replace('-','_')}*")) if \
                   (RAW_DIR / "sec" / company).exists() else []
        if existing:
            continue

        if verbose:
            print(f"  [SEC] {company} {form} {date_str} → fetching…")

        r2 = get(doc_url)
        if not r2:
            continue

        # Strip HTML to plain text
        content_type = r2.headers.get("Content-Type", "")
        if "html" in content_type.lower():
            soup = BeautifulSoup(r2.content, "lxml")
            for tag in soup(["script", "style", "table"]):
                tag.decompose()
            body = soup.get_text(separator="\n", strip=True)
        else:
            body = r2.text

        # Truncate very large filings to 150k chars
        body = body[:150_000]

        title = f"{company.upper()} {form} {date_str}"
        save_article(company, "sec", title, doc_url, date_str, body,
                     {"FILING_TYPE": form, "ACCESSION": accn})
        saved += 1
        time.sleep(0.15)  # be polite to EDGAR

    if verbose:
        print(f"  [SEC] {company}: {saved} new filing(s) saved.")
    return saved


# ── IR / Newsroom RSS scraper ─────────────────────────────────────────────────

def parse_rss(url: str) -> list[dict]:
    """Parse an RSS/Atom feed and return list of {title, link, published, summary}."""
    r = get(url)
    if not r:
        return []

    items = []
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        return []

    ns = {"atom": "http://www.w3.org/2005/Atom"}

    # Atom feed
    if root.tag.endswith("feed"):
        for entry in root.findall("atom:entry", ns) or root.findall("{http://www.w3.org/2005/Atom}entry"):
            title   = (entry.findtext("atom:title", namespaces=ns) or
                       entry.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
            link_el = entry.find("atom:link", ns) or entry.find("{http://www.w3.org/2005/Atom}link")
            link    = (link_el.get("href") if link_el is not None else "") or ""
            pub     = (entry.findtext("atom:published", namespaces=ns) or
                       entry.findtext("{http://www.w3.org/2005/Atom}published") or "")[:10]
            summary = (entry.findtext("atom:summary", namespaces=ns) or
                       entry.findtext("{http://www.w3.org/2005/Atom}summary") or "")
            items.append({"title": title, "link": link, "published": pub, "summary": summary})
        return items

    # RSS 2.0 (channel/item)
    for item in root.iter("item"):
        title   = (item.findtext("title") or "").strip()
        link    = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "")[:30]
        summary = (item.findtext("description") or "").strip()
        # Normalise date to YYYY-MM-DD
        pub = ""
        for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
            try:
                pub = datetime.strptime(pub_raw[:25], fmt[:len(pub_raw)])  # type: ignore[arg-type]
                pub = pub.strftime("%Y-%m-%d")
                break
            except ValueError:
                pass
        if not pub:
            pub = pub_raw[:10]
        items.append({"title": title, "link": link, "published": pub, "summary": summary})

    return items


def fetch_article_body(url: str) -> str:
    """Fetch and extract plain text from an article URL."""
    r = get(url)
    if not r:
        return ""
    soup = BeautifulSoup(r.content, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    # Try article tag first
    article = soup.find("article") or soup.find("main") or soup.body
    if not article:
        return ""
    return article.get_text(separator="\n", strip=True)[:30_000]


def scrape_ir_rss(company: str, rss_urls: list[str], verbose: bool = True) -> int:
    saved = 0
    cutoff = cutoff_date()

    for url in rss_urls:
        items = parse_rss(url)
        if verbose:
            print(f"  [IR-RSS] {company} ← {url}: {len(items)} item(s)")

        for item in items:
            title = item["title"]
            link  = item["link"]
            pub   = item["published"] or datetime.utcnow().strftime("%Y-%m-%d")

            try:
                pub_dt = datetime.strptime(pub[:10], "%Y-%m-%d")
            except ValueError:
                pub_dt = datetime.utcnow()

            if pub_dt < cutoff:
                continue

            # Check if already saved
            date_slug = pub[:10].replace("-", "")
            existing = list((RAW_DIR / "ir" / company).glob(f"{date_slug}_{slugify(title)}*")) if \
                       (RAW_DIR / "ir" / company).exists() else []
            if existing:
                continue

            body = item["summary"]
            # Fetch full article if we only have a snippet
            if link and len(body) < 300:
                body = fetch_article_body(link) or body

            # Only save if relevant (mentions another tracked company, or is from company's own IR)
            save_article(company, "ir", title, link, pub[:10], body)
            saved += 1
            time.sleep(0.3)

    return saved


def scrape_ir_html(company: str, html_urls: list[str], verbose: bool = True) -> int:
    """Generic HTML scraper for IR / blog pages."""
    saved = 0
    cutoff = cutoff_date()

    for url in html_urls:
        r = get(url)
        if not r:
            continue

        soup = BeautifulSoup(r.content, "lxml")

        # Find article links — look for <a> tags inside common containers
        article_links = []
        for container_cls in ["news-releases", "press-releases", "blog", "articles",
                               "newsroom", "news", "article", "post"]:
            found = soup.find_all("a", class_=re.compile(container_cls, re.I))
            article_links.extend(found)

        # Fallback: find all internal links
        if not article_links:
            base = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
            for a in soup.find_all("a", href=True):
                href = a["href"]
                full = urljoin(url, href)
                if full.startswith(base) and len(a.get_text(strip=True)) > 10:
                    article_links.append(a)

        seen_hrefs = set()
        for a in article_links[:40]:  # cap at 40 per page
            href = urljoin(url, a.get("href", ""))
            title = a.get_text(strip=True)
            if not href or href in seen_hrefs or not title:
                continue
            seen_hrefs.add(href)

            # Filter: must mention a tracked company in title, or be dated recently
            if not mentions_any_company(title) and not any(
                c in href.lower() for c in ["press", "release", "news", "blog", "article"]
            ):
                continue

            body = fetch_article_body(href)
            pub  = datetime.utcnow().strftime("%Y-%m-%d")  # date unknown from list page
            save_article(company, "ir", title, href, pub, body)
            saved += 1
            time.sleep(0.5)

        if verbose:
            print(f"  [IR-HTML] {company} ← {url}: {saved} item(s) so far")

    return saved


# ── News RSS scraper (WSJ / Reuters) ─────────────────────────────────────────

def scrape_news(verbose: bool = True) -> int:
    saved = 0
    cutoff = cutoff_date()

    for source_name, url in NEWS_RSS_FEEDS:
        items = parse_rss(url)
        if verbose:
            print(f"  [NEWS] {source_name}: {len(items)} headline(s)")

        for item in items:
            title   = item["title"]
            link    = item["link"]
            pub     = item["published"] or datetime.utcnow().strftime("%Y-%m-%d")
            summary = item["summary"]

            try:
                pub_dt = datetime.strptime(pub[:10], "%Y-%m-%d")
            except ValueError:
                pub_dt = datetime.utcnow()
            if pub_dt < cutoff:
                continue

            companies = mentions_any_company(title + " " + summary)
            if not companies:
                continue

            # Save title + summary only (full articles are paywalled)
            body = f"HEADLINE: {title}\n\nSUMMARY: {BeautifulSoup(summary, 'lxml').get_text()}\n\nFULL ARTICLE: {link}"

            # Deduplicate by link
            source_type = "news/" + source_name.split("_")[0]
            date_slug   = pub[:10].replace("-", "")
            dest_dir    = RAW_DIR / source_type
            dest_dir.mkdir(parents=True, exist_ok=True)
            existing    = list(dest_dir.glob(f"{date_slug}_{slugify(title)}*"))
            if existing:
                continue

            save_article("_news", source_type, title, link, pub[:10], body,
                         {"MENTIONED_COMPANIES": ", ".join(companies), "SOURCE": source_name})
            saved += 1

    if verbose:
        print(f"  [NEWS] Total new headlines saved: {saved}")
    return saved


# ── Orchestration ─────────────────────────────────────────────────────────────

def run_scrape(companies_filter: list[str] | None = None,
               type_filter: str | None = None,
               verbose: bool = True) -> dict:
    """Run the full scrape pipeline. Returns summary dict."""

    start = datetime.utcnow()
    print(f"\n{'='*60}")
    print(f"Scrape started: {start.isoformat()}")
    print(f"{'='*60}")

    totals = {"sec": 0, "ir": 0, "news": 0, "errors": 0}

    companies_to_scrape = COMPANY_SOURCES
    if companies_filter:
        companies_to_scrape = {
            k: v for k, v in COMPANY_SOURCES.items()
            if k in companies_filter or any(f in k for f in companies_filter)
        }

    # ── SEC ──────────────────────────────────────────────────────────────────
    if not type_filter or type_filter == "sec":
        print("\n── SEC EDGAR ────────────────────────────────────────────")
        for company, cfg in companies_to_scrape.items():
            if not cfg.get("sec_types") or not cfg.get("cik"):
                continue
            try:
                n = scrape_sec(company, cfg, verbose=verbose)
                totals["sec"] += n
            except Exception as e:
                print(f"  ⚠  SEC {company}: {e}")
                totals["errors"] += 1

    # ── IR ───────────────────────────────────────────────────────────────────
    if not type_filter or type_filter == "ir":
        print("\n── IR Newsrooms ─────────────────────────────────────────")
        for company, cfg in companies_to_scrape.items():
            rss_urls  = cfg.get("ir_rss", [])
            html_urls = cfg.get("ir_html", [])
            if not rss_urls and not html_urls:
                continue
            try:
                n = scrape_ir_rss(company, rss_urls, verbose=verbose)
                n += scrape_ir_html(company, html_urls, verbose=verbose)
                totals["ir"] += n
            except Exception as e:
                print(f"  ⚠  IR {company}: {e}")
                totals["errors"] += 1

    # ── News ─────────────────────────────────────────────────────────────────
    if not type_filter or type_filter == "news":
        print("\n── News RSS Feeds ───────────────────────────────────────")
        try:
            totals["news"] = scrape_news(verbose=verbose)
        except Exception as e:
            print(f"  ⚠  News feeds: {e}")
            totals["errors"] += 1

    end = datetime.utcnow()
    elapsed = (end - start).total_seconds()

    summary = {
        "last_scrape": end.isoformat(),
        "duration_seconds": round(elapsed, 1),
        "new_sec_filings": totals["sec"],
        "new_ir_articles": totals["ir"],
        "new_news_items":  totals["news"],
        "errors": totals["errors"],
    }

    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Merge with existing status
    existing = {}
    if STATUS_FILE.exists():
        try:
            existing = json.loads(STATUS_FILE.read_text())
        except Exception:
            pass
    existing.update(summary)
    STATUS_FILE.write_text(json.dumps(existing, indent=2))

    print(f"\n{'='*60}")
    print(f"Done in {elapsed:.1f}s  |  SEC:{totals['sec']}  IR:{totals['ir']}  NEWS:{totals['news']}  Errors:{totals['errors']}")
    print(f"{'='*60}\n")
    return summary


# ── Scheduler ─────────────────────────────────────────────────────────────────

def run_scheduler():
    """Weekly Friday scheduler — only active if SCRAPE_SCHEDULE_ENABLED=True."""
    try:
        import schedule
    except ImportError:
        print("Install 'schedule' package to use auto-scheduling: pip install schedule")
        return

    print(f"Scheduler active. Will run every {SCHEDULE_DAY} at {SCHEDULE_TIME} ET.")
    getattr(schedule.every(), SCHEDULE_DAY).at(SCHEDULE_TIME).do(run_scrape)

    while True:
        schedule.run_pending()
        time.sleep(60)


# ── CLI entry point ───────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="AI Circular Financing scraper")
    parser.add_argument("--company", nargs="+", help="Company key(s) to scrape (e.g. nvidia microsoft)")
    parser.add_argument("--type", choices=["sec", "ir", "news"], help="Limit to one source type")
    parser.add_argument("--schedule", action="store_true", help="Run in scheduler mode (weekly Friday)")
    parser.add_argument("--quiet", action="store_true", help="Suppress per-item logs")
    args = parser.parse_args()

    if args.schedule:
        if not SCRAPE_SCHEDULE_ENABLED:
            print("Scheduler is disabled. Set SCRAPE_SCHEDULE_ENABLED = True in scraper.py first.")
            sys.exit(0)
        run_scheduler()
    else:
        run_scrape(
            companies_filter=args.company,
            type_filter=args.type,
            verbose=not args.quiet,
        )


if __name__ == "__main__":
    main()
