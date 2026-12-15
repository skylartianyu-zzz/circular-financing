"""Network and market analytics over the verified deal ledger.

Outputs data/analytics.json, consumed by the site and the notebook:
  loops         – directed financing cycles (A funds B, B buys from C, C funds A…)
  round_trip    – per supplier: how much of its disclosed customer commitments
                  come from customers it has itself financed
  concentration – per commitment recipient: counterparty concentration (HHI),
                  and disclosed commitments relative to reported RPO (XBRL)
  circulation   – how much disclosed financing can travel round a loop back to
                  where it started (max circulation, LP), overall and per company
  timeline      – disclosed financing by quarter and type
  event_study   – abnormal stock returns around deal announcements
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, timedelta

import networkx as nx

from .config import ANALYTICS_OUT, BY_KEY, DEALS_OUT, FUNDAMENTALS_OUT

COUNTABLE = {"exact", "approximately", "up_to"}        # amounts summed at face value
SPEND = {"compute_commitment", "hardware_commitment", "infrastructure_lease"}
CAPITAL = {"equity_investment", "debt_financing", "vendor_financing", "equity_grant"}


def _amt(d: dict) -> float:
    return d["amount_usd"] if d.get("amount_usd") and d.get("amount_qualifier") in COUNTABLE else 0.0


def _quarter(s: str) -> str:
    y, m = int(s[:4]), int(s[5:7])
    return f"{y}Q{(m - 1) // 3 + 1}"


def financing_graph(deals: list[dict]) -> nx.DiGraph:
    g = nx.DiGraph()
    for d in deals:
        if d["category"] != "financing" or d["type"] == "acquisition":
            continue
        a, b = d["from"], d["to"]
        if not g.has_edge(a, b):
            g.add_edge(a, b, usd=0.0, tranche_usd=0.0, cumulative_usd=0.0, n=0, undisclosed=0,
                       deals=[], types=set())
        e = g[a][b]
        # A "cumulative" figure already includes earlier tranches: never add it
        # to them. The edge total is the larger of the two readings.
        if d.get("amount_qualifier") == "cumulative":
            e["cumulative_usd"] = max(e["cumulative_usd"], d.get("amount_usd") or 0.0)
        else:
            e["tranche_usd"] += _amt(d)
        e["usd"] = max(e["tranche_usd"], e["cumulative_usd"])
        e["n"] += 1
        e["undisclosed"] += 0 if _amt(d) else 1
        e["deals"].append(d["deal_id"])
        e["types"].add(d["type"])
    return g


def loops(g: nx.DiGraph, max_len: int = 4, top: int = 40) -> list[dict]:
    out = []
    for cyc in nx.simple_cycles(g, length_bound=max_len):
        if len(cyc) < 2:
            continue
        # rotate so the cycle starts at its lexicographically smallest node
        i = cyc.index(min(cyc))
        cyc = cyc[i:] + cyc[:i]
        hops = []
        for a, b in zip(cyc, cyc[1:] + cyc[:1]):
            e = g[a][b]
            hops.append({"from": a, "to": b, "usd": e["usd"], "n_deals": e["n"],
                         "types": sorted(e["types"]), "deal_ids": e["deals"]})
        disclosed = [h["usd"] for h in hops if h["usd"] > 0]
        out.append({
            "nodes": cyc,
            "length": len(cyc),
            "hops": hops,
            "fully_disclosed": len(disclosed) == len(hops),
            # the most money that could have gone all the way round
            "bottleneck_usd": min(disclosed) if len(disclosed) == len(hops) else None,
            "disclosed_usd": sum(disclosed),
        })
    out.sort(key=lambda c: (c["bottleneck_usd"] or 0, c["disclosed_usd"]), reverse=True)
    return out[:top]


def round_trip(deals: list[dict]) -> list[dict]:
    """For supplier S: commitments into S from customers that S financed."""
    fin_out = defaultdict(lambda: defaultdict(float))     # S -> C -> $ S provided to C
    spend_in = defaultdict(lambda: defaultdict(float))    # S -> C -> $ C committed to S
    for d in deals:
        if d["type"] in CAPITAL:
            fin_out[d["from"]][d["to"]] += _amt(d)   # key registers even when undisclosed
        elif d["type"] in SPEND:
            spend_in[d["to"]][d["from"]] += _amt(d)
    rows = []
    for s, customers in spend_in.items():
        total = sum(customers.values())
        financed = {c: v for c, v in customers.items() if c in fin_out.get(s, {})}
        if not financed:
            continue
        rows.append({
            "supplier": s,
            "commitments_in_usd": total,
            "from_financed_customers_usd": sum(financed.values()),
            "share_from_financed": (sum(financed.values()) / total) if total else None,
            "financing_out_to_those_customers_usd": sum(fin_out[s][c] for c in financed),
            "customers": sorted(financed),
        })
    rows.sort(key=lambda r: r["from_financed_customers_usd"], reverse=True)
    return rows


def _max_circulation(edges: list[tuple], nodes: list[str], weights) -> list[float] | None:
    """Flows f_e in [0, cap_e] with inflow = outflow at every node, maximizing
    sum(weights_e * f_e). Returns per-edge flows, or None if scipy is missing."""
    try:
        import numpy as np
        from scipy.optimize import linprog
    except ImportError:
        return None
    ix = {n: i for i, n in enumerate(nodes)}
    a = np.zeros((len(nodes), len(edges)))
    for j, (u, v, _) in enumerate(edges):
        a[ix[u], j] -= 1
        a[ix[v], j] += 1
    res = linprog(-np.asarray(weights, float), A_eq=a, b_eq=np.zeros(len(nodes)),
                  bounds=[(0, w) for *_, w in edges], method="highs")
    return [float(x) for x in res.x] if res.success else None


def circulation(g: nx.DiGraph, fundamentals: dict) -> dict:
    """The circular part of the disclosed financing network.

    Money that leaves a company and can come back to it along disclosed links is
    counted once per hop by every company on the way. The maximum circulation
    bounds that from above: the most money that could be going round, given the
    disclosed amount on each link. Per company, a separate LP maximizes only that
    company's circular inflow, so each row is its own upper bound (the network
    optimum is not unique, so one shared solution would split it arbitrarily).
      self_funded_commitments – compute, hardware and lease commitments the
          company receives that could be its own money coming back
      recycled_capital – investment and credit the company receives that could
          return to its funders as purchases
    """
    edges = [(u, v, e["usd"]) for u, v, e in g.edges(data=True) if e["usd"] > 0]
    nodes = sorted({x for u, v, _ in edges for x in (u, v)})
    if not edges:
        return {}
    flows = _max_circulation(edges, nodes, [1.0] * len(edges))
    if flows is None:
        return {}
    total = sum(w for *_, w in edges)
    hop_usd = sum(flows)
    # decompose the circulation into cycles: the money actually going round,
    # as opposed to the same money counted at every hop
    rem = {(u, v): f for (u, v, _), f in zip(edges, flows) if f > 1e6}
    cycles = []
    while rem:
        h = nx.DiGraph(list(rem))
        try:
            cyc = nx.find_cycle(h)
        except nx.NetworkXNoCycle:
            break
        amt = min(rem[(u, v)] for u, v, *_ in cyc)
        cycles.append({"nodes": [u for u, *_ in cyc], "usd": amt})
        for u, v, *_ in cyc:
            rem[(u, v)] -= amt
            if rem[(u, v)] <= 1e6:
                del rem[(u, v)]
    cycles.sort(key=lambda c: -c["usd"])

    def kind(u, v):
        t = g[u][v]["types"]
        return ("spend" if t & SPEND else "") + ("capital" if t & CAPITAL else "")

    rows = []
    for n in nodes:
        row = {"company": n}
        for col, k in (("self_funded_commitments", "spend"), ("recycled_capital", "capital")):
            into = [j for j, (u, v, _) in enumerate(edges) if v == n and k in kind(u, v)]
            inflow = sum(edges[j][2] for j in into)
            if not inflow:
                continue
            f = _max_circulation(edges, nodes, [1.0 if j in into else 0.0 for j in range(len(edges))])
            circ = sum(f[j] for j in into) if f else 0.0
            row[f"{col}_in_usd"] = inflow
            row[f"{col}_usd"] = round(circ)
            row[f"{col}_share"] = round(circ / inflow, 3)
        if not (row.get("self_funded_commitments_usd") or row.get("recycled_capital_usd")):
            continue
        rpo_series = fundamentals.get(n, {}).get("rpo") or []
        rpo = rpo_series[-1] if rpo_series else None
        if rpo and (date.today() - date.fromisoformat(rpo["end"])).days > 460:
            rpo = None
        row["latest_rpo_usd"] = rpo["val"] if rpo else None
        row["rpo_period_end"] = rpo["end"] if rpo else None
        sf = row.get("self_funded_commitments_usd")
        row["self_funded_vs_rpo"] = round(sf / rpo["val"], 3) if sf and rpo and rpo["val"] else None
        rows.append(row)
    rows.sort(key=lambda r: -max(r.get("self_funded_commitments_usd", 0), r.get("recycled_capital_usd", 0)))
    return {
        "disclosed_usd": total,
        "circular_hop_usd": round(hop_usd),
        "circular_share": round(hop_usd / total, 3) if total else None,
        "circulating_usd": round(sum(c["usd"] for c in cycles)),
        "cycles": cycles[:20],
        "companies": rows,
    }


def concentration(deals: list[dict], fundamentals: dict) -> list[dict]:
    by_recipient = defaultdict(lambda: defaultdict(float))
    for d in deals:
        if d["type"] in SPEND and _amt(d):
            by_recipient[d["to"]][d["from"]] += _amt(d)
    rows = []
    for r, cps in by_recipient.items():
        total = sum(cps.values())
        shares = {k: v / total for k, v in cps.items()}
        top_cp, top_share = max(shares.items(), key=lambda kv: kv[1])
        rpo_series = fundamentals.get(r, {}).get("rpo") or []
        rpo = rpo_series[-1] if rpo_series else None
        # an RPO more than ~15 months old says nothing about today's commitments
        if rpo and (date.today() - date.fromisoformat(rpo["end"])).days > 460:
            rpo = None
        rows.append({
            "company": r, "disclosed_commitments_usd": total, "n_counterparties": len(cps),
            "hhi": round(sum(s * s for s in shares.values()), 3),
            "top_counterparty": top_cp, "top_share": round(top_share, 3),
            "latest_rpo_usd": rpo["val"] if rpo else None, "rpo_period_end": rpo["end"] if rpo else None,
            "top_counterparty_vs_rpo": round(cps[top_cp] / rpo["val"], 3) if rpo and rpo["val"] else None,
        })
    rows.sort(key=lambda r: r["disclosed_commitments_usd"], reverse=True)
    return rows


def timeline(deals: list[dict]) -> dict:
    q = defaultdict(lambda: defaultdict(float))
    counts = defaultdict(lambda: defaultdict(int))
    for d in deals:
        if not d.get("date") or d["category"] != "financing":
            continue
        k = _quarter(d["date"])
        q[k][d["type"]] += _amt(d)
        counts[k][d["type"]] += 1
    keys = sorted(q)
    return {"quarters": keys,
            "usd_by_type": {k: dict(q[k]) for k in keys},
            "count_by_type": {k: dict(counts[k]) for k in keys}}


# ── event study ───────────────────────────────────────────────────────────────
BENCHMARK = "QQQ"


def _prices(tickers: list[str], start: str):
    import yfinance as yf

    df = yf.download(tickers + [BENCHMARK], start=start, auto_adjust=True, progress=False,
                     group_by="column", threads=True)["Close"]
    return df.pct_change(fill_method=None)


def event_study(deals: list[dict], est_window=(-250, -11), windows=((-1, 1), (0, 5))) -> dict:
    """Market-model CARs for public parties to dated financing deals."""
    import numpy as np

    events = []
    for d in deals:
        if d["category"] != "financing" or d.get("date_basis") != "announced" or not d.get("date"):
            continue
        for role, k in (("provider", d["from"]), ("recipient", d["to"])):
            c = BY_KEY.get(k)
            if c and c.ticker and c.status == "public":
                events.append({"deal_id": d["deal_id"], "ticker": c.ticker, "company": k, "role": role,
                               "type": d["type"], "date": d["date"], "usd": _amt(d)})
    if not events:
        return {"n_events": 0}
    start = (min(date.fromisoformat(e["date"]) for e in events) - timedelta(days=420)).isoformat()
    rets = _prices(sorted({e["ticker"] for e in events}), start)
    idx = rets.index
    results = []
    for e in events:
        if e["ticker"] not in rets:
            continue
        pos = idx.searchsorted(np.datetime64(e["date"]))
        if pos - est_window[0] <= 0 or pos + max(w[1] for w in windows) >= len(idx):
            continue
        est = rets.iloc[pos + est_window[0]:pos + est_window[1] + 1][[e["ticker"], BENCHMARK]].dropna()
        if len(est) < 120:
            continue
        beta, alpha = np.polyfit(est[BENCHMARK], est[e["ticker"]], 1)
        resid_sd = float(np.std(est[e["ticker"]] - (alpha + beta * est[BENCHMARK]), ddof=2))
        row = dict(e)
        for lo, hi in windows:
            win = rets.iloc[pos + lo:pos + hi + 1][[e["ticker"], BENCHMARK]].dropna()
            ar = win[e["ticker"]] - (alpha + beta * win[BENCHMARK])
            row[f"car_{lo}_{hi}"] = float(ar.sum())
            row[f"t_{lo}_{hi}"] = float(ar.sum() / (resid_sd * math.sqrt(len(win)))) if resid_sd else None
        results.append(row)

    def agg(rows, key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        if len(vals) < 3:
            return None
        m, s = float(np.mean(vals)), float(np.std(vals, ddof=1))
        return {"n": len(vals), "mean": m, "median": float(np.median(vals)),
                "t": m / (s / math.sqrt(len(vals))) if s else None,
                "pct_positive": float(np.mean([v > 0 for v in vals]))}

    groups = defaultdict(list)
    for r in results:
        groups[f"{r['role']}"].append(r)
        groups[f"{r['role']}:{r['type']}"].append(r)
    summary = {g: {f"car_{lo}_{hi}": agg(rows, f"car_{lo}_{hi}") for lo, hi in windows}
               for g, rows in sorted(groups.items())}
    return {"n_events": len(results), "benchmark": BENCHMARK, "estimation_window": est_window,
            "method": "market model (OLS on daily returns vs QQQ), CAR = sum of abnormal returns",
            "summary": summary, "events": results}


def run(with_event_study: bool = True) -> dict:
    deals = json.loads(DEALS_OUT.read_text())["deals"]
    fundamentals = json.loads(FUNDAMENTALS_OUT.read_text())["companies"] if FUNDAMENTALS_OUT.exists() else {}
    g = financing_graph(deals)
    out = {
        "generated": date.today().isoformat(),
        "n_deals": len(deals),
        "n_financing": sum(d["category"] == "financing" for d in deals),
        "disclosed_financing_usd": sum(e["usd"] for _, _, e in g.edges(data=True)),
        "centrality": {k: round(v, 4) for k, v in sorted(
            nx.pagerank(g, weight="usd").items(), key=lambda kv: -kv[1])} if g.number_of_edges() else {},
        "loops": loops(g),
        "round_trip": round_trip(deals),
        "concentration": concentration(deals, fundamentals),
        "circulation": circulation(g, fundamentals),
        "timeline": timeline(deals),
    }
    if with_event_study:
        try:
            out["event_study"] = event_study(deals)
        except Exception as e:  # noqa: BLE001 - market data outages must not block the build
            print(f"  [analytics] event study skipped: {e}")
            out["event_study"] = {"n_events": 0, "error": str(e)[:200]}
    ANALYTICS_OUT.write_text(json.dumps(out, indent=1, default=list))
    return out
