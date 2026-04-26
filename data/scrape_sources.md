# Scrape Sources & API Registry
> Auto-updated by `scripts/scraper.py`. Last updated: see `data/scrape_status.json`

---

## APIs Used

| API / Service | Used For | Auth Required | Notes |
|---|---|---|---|
| **SEC EDGAR Submissions API** | 10-Q, 10-K, 8-K filings for US-listed companies | None | `https://data.sec.gov/submissions/CIK{cik}.json` |
| **SEC EDGAR Full-Text Search** | Filing document download | None | `https://www.sec.gov/Archives/edgar/` |
| **Yahoo Finance v6 Quote API** | Live market caps for all public companies | None | `https://query1.finance.yahoo.com/v6/finance/quote?symbols=...` |
| **RSS / Atom feeds** | IR newsroom press releases, earnings transcripts | None | Per-company URLs listed below |
| **WSJ RSS feeds** | Financial news headlines mentioning tracked companies | None | Free tier only — no full article text |
| **Reuters RSS** | Tech & finance news headlines | None | Public feed |
| **HTML scraping (requests + BS4)** | IR pages without RSS | None | Some may require Playwright for JS-rendered pages |

---

## Company IR Sources

| Company | Source Type | URL | Notes |
|---|---|---|---|
| Nvidia | RSS | `https://nvidianews.nvidia.com/rss/all.rss` | Full press releases |
| Microsoft | RSS | `https://news.microsoft.com/feed/` | Corporate newsroom |
| Amazon | RSS | `https://press.aboutamazon.com/rss.xml` | Press releases |
| Google / Alphabet | RSS | `https://blog.google/rss/` | Google blog |
| Meta | HTML | `https://investor.fb.com/investor-news/` | JS-rendered, basic scrape |
| OpenAI | HTML | `https://openai.com/news` | No RSS; HTML scrape |
| Anthropic | HTML | `https://www.anthropic.com/news` | No RSS; HTML scrape |
| xAI | HTML | `https://x.ai/blog` | No RSS; HTML scrape |
| AMD | RSS | `https://ir.amd.com/rss/news-releases.xml` | IR press releases |
| Intel | HTML | `https://www.intel.com/content/www/us/en/newsroom/home.html` | HTML scrape |
| Broadcom | HTML | `https://investors.broadcom.com/news-releases` | HTML scrape |
| Marvell Technology | HTML | `https://investor.marvell.com/news-releases` | HTML scrape |
| Oracle | HTML | `https://www.oracle.com/news/announcement/` | HTML scrape |
| CoreWeave | HTML | `https://www.coreweave.com/blog` | HTML scrape; new IR site at ir.coreweave.com |
| Lambda Labs | HTML | `https://lambdalabs.com/blog` | HTML scrape |
| Nebius | HTML | `https://nebius.com/blog` | HTML scrape |
| Crusoe | HTML | `https://crusoe.ai/blog` | HTML scrape |
| Nscale | HTML | `https://www.nscale.com/blog` | HTML scrape |
| Fluidstack | HTML | `https://www.fluidstack.io/blog` | HTML scrape |
| IREN | HTML | `https://ir.iren.com/news-releases` | HTML scrape |
| TSMC | HTML | `https://www.tsmc.com/english/news/press.htm` | HTML scrape |
| SK Hynix | HTML | `https://news.skhynix.com/` | HTML scrape; English newsroom |
| Micron | RSS | `https://investors.micron.com/rss/news-releases.xml` | IR press releases |
| Samsung Electronics | HTML | `https://news.samsung.com/global/` | HTML scrape |
| ASML | HTML | `https://www.asml.com/en/news/press-releases` | HTML scrape |
| Supermicro | HTML | `https://ir.supermicro.com/news-releases` | HTML scrape |
| Arista Networks | HTML | `https://investors.arista.com/news-releases` | HTML scrape |
| Arm Holdings | HTML | `https://newsroom.arm.com/` | HTML scrape |
| Lumentum | HTML | `https://ir.lumentum.com/news-releases` | HTML scrape |
| Equinix | RSS | `https://www.equinix.com/newsroom/press-releases/feed` | RSS if available |
| Digital Realty | HTML | `https://investor.digitalrealty.com/news-releases` | HTML scrape |
| Vertiv | HTML | `https://investors.vertiv.com/news-releases` | HTML scrape |
| Constellation Energy | HTML | `https://investors.constellationenergy.com/news-releases` | HTML scrape |
| NRG Energy | HTML | `https://investors.nrg.com/news-releases` | HTML scrape |
| SoftBank | HTML | `https://group.softbank/en/news` | HTML scrape; TYO listed |
| Blackstone | HTML | `https://ir.blackstone.com/news-releases` | HTML scrape |
| Blue Owl Capital | HTML | `https://ir.blueowl.com/news-releases` | HTML scrape |
| Carlyle Group | HTML | `https://ir.carlyle.com/news-releases` | HTML scrape |

---

## News Feed Sources

| Source | Feed URL | Content |
|---|---|---|
| WSJ Markets | `https://feeds.a.dj.com/rss/RSSMarketsMain.xml` | Market news headlines |
| WSJ Tech | `https://feeds.a.dj.com/rss/RSSWSJD.xml` | Tech news headlines |
| WSJ Business | `https://feeds.a.dj.com/rss/WSJcomUSBusiness.xml` | Business headlines |
| Reuters Tech | `https://feeds.reuters.com/reuters/technologyNews` | Tech news |
| Reuters Finance | `https://feeds.reuters.com/reuters/businessNews` | Business/finance news |

> **Bloomberg**: RSS feeds deprecated. Not included. Manual monitoring recommended.

---

## Output Folder Structure

```
data/raw/
├── sec/
│   └── {company}/          # SEC filings (10-Q, 10-K, 8-K)
│       └── {type}_{date}.txt
├── ir/
│   └── {company}/          # IR press releases, earnings transcripts
│       └── {date}_{slug}.txt
└── news/
    ├── wsj/                # WSJ headlines + snippets
    │   └── {date}_{slug}.txt
    └── reuters/            # Reuters headlines + snippets
        └── {date}_{slug}.txt
```

Each `.txt` file begins with a YAML-like metadata header:
```
SOURCE_URL: https://...
SCRAPED_AT: 2025-04-08T16:00:00
COMPANY: nvidia
TYPE: sec_10q
TITLE: NVIDIA Corporation 10-Q Q3 FY2025
COMPANIES_MENTIONED: microsoft, openai
---
[article / filing text]
```

---

## Schedule

- **Auto-schedule**: Disabled (set `SCRAPE_SCHEDULE_ENABLED = True` in `scripts/scraper.py` to enable)
- **Target time**: Friday 16:15 ET (15 min after US market close)
- **Manual trigger**: `python scripts/scraper.py` or "Scrape Now" button in website header

---

## SEC Company CIK Registry

| Company | Ticker | CIK | Filing Types Tracked |
|---|---|---|---|
| Nvidia | NVDA | 0001045810 | 10-Q, 10-K, 8-K |
| Microsoft | MSFT | 0000789019 | 10-Q, 10-K, 8-K |
| Amazon | AMZN | 0001018724 | 10-Q, 10-K, 8-K |
| Alphabet / Google | GOOGL | 0001652044 | 10-Q, 10-K, 8-K |
| Meta | META | 0001326801 | 10-Q, 10-K, 8-K |
| AMD | AMD | 0000002488 | 10-Q, 10-K, 8-K |
| Intel | INTC | 0000050863 | 10-Q, 10-K, 8-K |
| Broadcom | AVGO | 0001730168 | 10-Q, 10-K, 8-K |
| Marvell Technology | MRVL | 0001058057 | 10-Q, 10-K, 8-K |
| Oracle | ORCL | 0001341439 | 10-Q, 10-K, 8-K |
| CoreWeave | CRWV | lookup | 10-Q, 10-K, 8-K |
| Nebius | NBIS | lookup | 20-F, 6-K |
| IREN | IREN | lookup | 20-F, 6-K |
| TSMC | TSM | 0001046179 | 20-F, 6-K |
| Micron | MU | 0000723125 | 10-Q, 10-K, 8-K |
| ASML | ASML | 0000937556 | 20-F, 6-K |
| Supermicro | SMCI | 0000890447 | 10-Q, 10-K, 8-K |
| Arista Networks | ANET | 0001313925 | 10-Q, 10-K, 8-K |
| Arm Holdings | ARM | 0001874178 | 20-F, 6-K |
| Lumentum | LITE | 0001548681 | 10-Q, 10-K, 8-K |
| Equinix | EQIX | 0001101239 | 10-Q, 10-K, 8-K |
| Digital Realty | DLR | 0001297996 | 10-Q, 10-K, 8-K |
| Vertiv | VRT | 0001801170 | 10-Q, 10-K, 8-K |
| Constellation Energy | CEG | 0001868275 | 10-Q, 10-K, 8-K |
| NRG Energy | NRG | 0001013871 | 10-Q, 10-K, 8-K |
| Blackstone | BX | 0001393818 | 10-Q, 10-K, 8-K |
| Blue Owl Capital | OWL | 0001809104 | 10-Q, 10-K, 8-K |
| Carlyle Group | CG | 0001527166 | 10-Q, 10-K, 8-K |

> **Not on US SEC**: SoftBank (TYO), SK Hynix (KRX), Samsung Electronics (KRX), OpenAI (private), Anthropic (private), xAI (private), Mistral (private), Lambda Labs (private), Crusoe (private), Nscale (private), Fluidstack (private)
