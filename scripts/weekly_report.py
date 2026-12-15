#!/usr/bin/env python3
"""Weekly newsletter: new financing deals and partnerships from the ledger.

Builds an email-safe HTML report (inline styles, tables) plus a plain-text
version from data/deals.json and data/analytics.json. No LLM calls.

  python scripts/weekly_report.py                      # 7 days to today
  python scripts/weekly_report.py --end 2026-12-09 --days 14
  python scripts/weekly_report.py --send-buttondown    # create the issue (draft by default)

Output: data/reports/weekly-<end>.html and .txt
Sending: subscribers live in Buttondown (free tier). With BUTTONDOWN_API_KEY set,
--send-buttondown creates the issue; BUTTONDOWN_STATUS=about_to_send sends it,
anything else (default 'draft') leaves it for review in the Buttondown dashboard.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SITE = "https://circular-financing.onrender.com"

TYPE_LABEL = {
    "equity_investment": "Equity investment", "debt_financing": "Debt financing",
    "vendor_financing": "Vendor financing / backstop", "equity_grant": "Warrants / equity grant",
    "compute_commitment": "Compute commitment", "hardware_commitment": "Hardware purchase",
    "infrastructure_lease": "Data-center / power lease", "acquisition": "Acquisition",
    "customer": "Customer", "partnership": "Partnership",
}
QUAL = {"up_to": "up to ", "approximately": "~", "cumulative": "cumulative ", "per_year": "", "exact": ""}

ORANGE, INK, INK2, INK3, LINE, BG = "#e76624", "#14161f", "#3d4252", "#6b7180", "#e6e8ee", "#ffffff"


def fmt_usd(n: float | None) -> str:
    if not n:
        return "undisclosed"
    if n >= 1e12:
        return f"${n / 1e12:.2f}T"
    if n >= 1e9:
        return f"${n / 1e9:.1f}B"
    if n >= 1e6:
        return f"${n / 1e6:.0f}M"
    return f"${n:,.0f}"


def amount(d: dict) -> str:
    if not d.get("amount_usd"):
        return "undisclosed"
    return QUAL.get(d.get("amount_qualifier") or "exact", "") + fmt_usd(d["amount_usd"])


def load():
    deals = json.loads((DATA / "deals.json").read_text())["deals"]
    graph = json.loads((DATA / "graph.json").read_text())
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    analytics = json.loads((DATA / "analytics.json").read_text()) if (DATA / "analytics.json").exists() else {}
    return deals, names, analytics


def build(end: dt.date, days: int) -> dict:
    deals, names, analytics = load()
    start = end - dt.timedelta(days=days)
    lo, hi = start.isoformat(), end.isoformat()
    # "new" = announced in the window (the date is the announcement/filing date)
    new = [d for d in deals if lo < (d.get("date") or "") <= hi]
    fin = sorted((d for d in new if d["category"] == "financing"),
                 key=lambda d: (-(d.get("amount_usd") or 0), d.get("date") or ""))
    rel = sorted((d for d in new if d["category"] != "financing"), key=lambda d: d.get("date") or "", reverse=True)
    # same rule as the site: no acquisitions in the headline, cumulative never added
    fin_usd = sum(d.get("amount_usd") or 0 for d in fin
                  if d["type"] != "acquisition" and d.get("amount_qualifier") in ("exact", "approximately", "up_to"))
    new_pairs = {(d["from"], d["to"]) for d in fin}
    loops = [lp for lp in analytics.get("loops", [])
             if any((h["from"], h["to"]) in new_pairs for h in lp.get("hops", []))][:5]
    return {"start": start, "end": end, "fin": fin, "rel": rel, "fin_usd": fin_usd,
            "loops": loops, "names": names, "n_deals_total": len(deals)}


def nm(r, k):
    return r["names"].get(k, k.title())


def render_html(r: dict) -> str:
    e = html.escape
    past, arch = r.get("past") or [], r.get("archive")
    past_html = ""
    if past or arch:
        items = "".join(
            f'<li style="margin:4px 0;"><a href="{e(p["url"])}" style="color:{ORANGE};text-decoration:none;">{e(p["subject"])}</a>'
            f' <span style="color:{INK3};">({e(p["date"])})</span></li>' for p in past)
        more = (f'<p style="font:13px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:8px 0 0;">'
                f'<a href="{e(arch)}" style="color:{ORANGE};text-decoration:none;">All past issues &rarr;</a></p>') if arch else ""
        past_html = (f'<h2 style="font:700 17px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};margin:28px 0 6px;">Past issues</h2>'
                     + (f'<ul style="font:14px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK2};padding-left:18px;margin:0;">{items}</ul>' if items else "")
                     + more)
    e = html.escape
    period = f"{r['start'] + dt.timedelta(days=1):%b %-d} – {r['end']:%b %-d, %Y}"
    big = [d for d in r["fin"] if d.get("amount_usd")]

    def deal_row(d):
        src = d.get("source_url") or ""
        host = src.split("/")[2].replace("www.", "") if src.count("/") >= 2 else "source"
        return f"""
        <tr><td style="padding:12px 0;border-top:1px solid {LINE};">
          <div style="font:600 15px/1.35 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};">
            {e(nm(r, d['from']))} &rarr; {e(nm(r, d['to']))}
            <span style="color:{ORANGE};white-space:nowrap;">&nbsp;{e(amount(d))}</span></div>
          <div style="font:13px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK2};margin-top:2px;">
            {e(TYPE_LABEL.get(d['type'], d['type']))} &middot; {e(d.get('date') or '')} &middot; {e(d.get('name') or '')}</div>
          {f'<div style="font:italic 13px/1.5 Georgia,serif;color:{INK3};margin-top:6px;border-left:3px solid {LINE};padding-left:10px;">&ldquo;{e((d.get("quote") or "")[:260])}{"…" if len(d.get("quote") or "") > 260 else ""}&rdquo;</div>' if d.get('quote') else ''}
          <div style="font:12px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin-top:6px;">
            <a href="{e(src)}" style="color:{ORANGE};text-decoration:none;">{e(host)} &rarr;</a></div>
        </td></tr>"""

    def rel_row(d):
        return (f'<tr><td style="padding:6px 0;border-top:1px solid {LINE};font:13px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK2};">'
                f'<b style="color:{INK};">{e(nm(r, d["from"]))} &rarr; {e(nm(r, d["to"]))}</b> &middot; '
                f'{e(TYPE_LABEL.get(d["type"], d["type"]))} &middot; {e(d.get("name") or "")} '
                f'<span style="color:{INK3};">({e(d.get("date") or "")})</span></td></tr>')

    loops_html = ""
    if r["loops"]:
        def loop_li(lp):
            path = " &rarr; ".join(e(nm(r, n)) for n in lp["nodes"] + lp["nodes"][:1])
            rt = lp.get("bottleneck_usd")
            return f'<li style="margin:4px 0;">{path}' + (f" &middot; max round-trip {fmt_usd(rt)}" if rt else "") + "</li>"
        items = "".join(loop_li(lp) for lp in r["loops"])
        loops_html = f"""
        <h2 style="font:700 17px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};margin:28px 0 6px;">Loops these deals touch</h2>
        <p style="font:13px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};margin:0 0 6px;">Circles of money that include one of these deals.</p>
        <ul style="font:14px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK2};padding-left:18px;margin:0;">{items}</ul>"""

    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AI Circular Financing · {period}</title></head>
<body style="margin:0;background:#f3f4f7;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f7;"><tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:620px;background:{BG};border-radius:10px;">
<tr><td style="padding:26px 28px 8px;">
  <div style="font:600 12px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;letter-spacing:.08em;text-transform:uppercase;color:{ORANGE};">{e(r.get("kicker") or "AI Circular Financing · Weekly")}</div>
  <h1 style="font:700 24px/1.25 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};margin:8px 0 4px;">New AI financing &amp; partnership deals</h1>
  <div style="font:14px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};">{period}</div>
</td></tr>
<tr><td style="padding:14px 28px;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
    <td style="padding:12px;background:#fbf3ee;border-radius:8px;" width="33%"><div style="font:700 22px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};">{len(r['fin'])}</div><div style="font:12px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};">financing deals</div></td>
    <td width="8"></td>
    <td style="padding:12px;background:#fbf3ee;border-radius:8px;" width="33%"><div style="font:700 22px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};">{fmt_usd(r['fin_usd']) if r['fin_usd'] else '—'}</div><div style="font:12px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};">disclosed financing</div></td>
    <td width="8"></td>
    <td style="padding:12px;background:#eef3fb;border-radius:8px;" width="33%"><div style="font:700 22px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};">{len(r['rel'])}</div><div style="font:12px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};">partnerships &amp; customer links</div></td>
  </tr></table>
</td></tr>
<tr><td style="padding:4px 28px 0;">
  <h2 style="font:700 17px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};margin:14px 0 2px;">Financing deals</h2>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{''.join(deal_row(d) for d in r['fin']) or f'<tr><td style="padding:10px 0;color:{INK3};font:14px sans-serif;">No new financing deals in this period.</td></tr>'}</table>
  {loops_html}
  <h2 style="font:700 17px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK};margin:28px 0 2px;">Partnerships &amp; customer links</h2>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{''.join(rel_row(d) for d in r['rel'][:25]) or f'<tr><td style="padding:10px 0;color:{INK3};font:14px sans-serif;">None in this period.</td></tr>'}</table>
  {f'<p style="font:12px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};">+{len(r["rel"]) - 25} more in the ledger.</p>' if len(r['rel']) > 25 else ''}
  {past_html}
</td></tr>
<tr><td style="padding:24px 28px 28px;">
  <a href="{SITE}" style="display:inline-block;background:{ORANGE};color:#fff;text-decoration:none;font:600 14px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;padding:10px 18px;border-radius:20px;">Explore the network &rarr;</a>
  &nbsp; <a href="{SITE}/ledger.html" style="color:{ORANGE};text-decoration:none;font:600 14px -apple-system,Segoe UI,Helvetica,Arial,sans-serif;">Deal ledger</a>
  <p style="font:12px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:{INK3};margin:18px 0 0;">
    Every deal is extracted from company filings and press releases by an LLM pipeline and kept only if its quote matches the source word for word.
    Amounts are as disclosed; "up to" figures are ceilings. Dates are announcement dates, or the first report where none is stated. Not investment advice.</p>
</td></tr>
</table></td></tr></table></body></html>"""


def render_text(r: dict) -> str:
    lines = [f"{r.get('kicker') or 'AI Circular Financing · Weekly'} · {r['start'] + dt.timedelta(days=1):%b %-d} – {r['end']:%b %-d, %Y}", "",
             f"{len(r['fin'])} financing deal{'s' * (len(r['fin']) != 1)} ({fmt_usd(r['fin_usd']) if r['fin_usd'] else 'no disclosed amounts'}), "
             f"{len(r['rel'])} partnerships & customer links.", "", "FINANCING"]
    for d in r["fin"]:
        lines.append(f"- {nm(r, d['from'])} -> {nm(r, d['to'])}: {amount(d)} · {TYPE_LABEL.get(d['type'], d['type'])} · {d.get('date')} · {d.get('source_url')}")
    lines += ["", "PARTNERSHIPS & CUSTOMER LINKS"]
    for d in r["rel"][:25]:
        lines.append(f"- {nm(r, d['from'])} -> {nm(r, d['to'])}: {d.get('name')} ({d.get('date')})")
    if r.get("past") or r.get("archive"):
        lines += ["", "PAST ISSUES"] + [f"- {p['subject']} ({p['date']}): {p['url']}" for p in r.get("past") or []]
        if r.get("archive"):
            lines.append(f"All past issues: {r['archive']}")
    lines += ["", f"Explore: {SITE}"]
    return "\n".join(lines)


def archive_url() -> str | None:
    user = os.environ.get("NEWSLETTER_BUTTONDOWN_USER")
    return f"https://buttondown.com/{user}/archive" if user else None


def past_issues(n: int = 3) -> list[dict]:
    """The latest sent issues (subject, link, date), newest first. Needs the API
    key; without it, or if Buttondown is unreachable, the issue just omits them."""
    key = os.environ.get("BUTTONDOWN_API_KEY")
    if not key:
        return []
    try:
        import requests
        r = requests.get("https://api.buttondown.com/v1/emails",
                         headers={"Authorization": f"Token {key}"}, timeout=30)
        r.raise_for_status()
        rows = [e for e in r.json().get("results", [])
                if e.get("status") in ("sent", "imported") and e.get("absolute_url") and e.get("subject")]
    except Exception as e:  # noqa: BLE001 - the digest must not fail over its footer
        print(f"  past issues skipped: {e}")
        return []
    rows.sort(key=lambda e: e.get("publish_date") or "", reverse=True)
    return [{"subject": e["subject"], "url": e["absolute_url"], "date": (e.get("publish_date") or "")[:10]}
            for e in rows[:n]]


def send_buttondown(subject: str, body_html: str, publish_date: str | None = None) -> None:
    """Create the issue in Buttondown. Default: a draft to review and send by
    hand (BUTTONDOWN_STATUS). With publish_date: an archive-only issue dated
    then, shown in the web archive and never emailed; if Buttondown refuses
    that, a draft is created instead so nothing is lost."""
    import requests

    key = os.environ.get("BUTTONDOWN_API_KEY")
    if not key:
        sys.exit("BUTTONDOWN_API_KEY is not set")
    url, hdr = "https://api.buttondown.com/v1/emails", {"Authorization": f"Token {key}"}
    if publish_date:
        r = requests.post(url, headers=hdr, timeout=30, json={
            "subject": subject, "body": body_html, "status": "imported", "publish_date": publish_date})
        if r.ok:
            print(f"Buttondown: archived issue dated {publish_date}: {r.json().get('absolute_url')}")
            return
        print(f"Buttondown refused the archive-only issue ({r.status_code}: {r.text[:300]}); creating a draft instead")
    status = os.environ.get("BUTTONDOWN_STATUS", "draft")
    r = requests.post(url, headers=hdr, json={"subject": subject, "body": body_html, "status": status}, timeout=30)
    r.raise_for_status()
    print(f"Buttondown: created email ({status})")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--end", default=dt.date.today().isoformat(), help="last day included (YYYY-MM-DD)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--send-buttondown", action="store_true")
    ap.add_argument("--publish-date", help="with --send-buttondown: archive-only issue dated this (YYYY-MM-DD), never emailed")
    ap.add_argument("--subject", help="override the subject line")
    ap.add_argument("--kicker", help="override the small header line, e.g. 'Issue #1 · Launch edition'")
    a = ap.parse_args()
    r = build(dt.date.fromisoformat(a.end), a.days)
    r["past"], r["archive"], r["kicker"] = past_issues(), archive_url(), a.kicker
    out = DATA / "reports"
    out.mkdir(exist_ok=True)
    h, t = render_html(r), render_text(r)
    (out / f"weekly-{a.end}.html").write_text(h, encoding="utf-8")
    (out / f"weekly-{a.end}.txt").write_text(t, encoding="utf-8")
    n = len(r['fin'])
    when = "this week" if a.days == 7 else f"the last {a.days} days"
    subject = (f"AI financing {when}: {n} deal{'s' * (n != 1)}, "
               f"{fmt_usd(r['fin_usd']) + ' disclosed' if r['fin_usd'] else 'amounts undisclosed'}")
    subject = a.subject or subject
    print(subject)
    print(f"wrote {out / f'weekly-{a.end}.html'}")
    if a.send_buttondown:
        send_buttondown(subject, h, f"{a.publish_date}T13:15:00Z" if a.publish_date else None)


if __name__ == "__main__":
    main()
