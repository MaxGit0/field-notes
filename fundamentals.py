#!/usr/bin/env python3
"""
Point-in-time company quality from free SEC XBRL data (data.sec.gov companyfacts).

metrics_asof(cik, "2023-02-15") only uses numbers that had been FILED on or
before that date, so a backtest sees exactly what an investor could have seen.
Works for US filers (10-K/10-Q) and foreign filers that file IFRS XBRL (20-F).

Returned metrics (None when not reported):
  rev_g      revenue growth, latest period vs same period a year earlier
  rev_g_prev same, one period earlier (to see acceleration)
  rev_accel  rev_g - rev_g_prev
  gm, gm_chg gross margin and its change vs a year earlier
  ocf        operating cash flow of the latest reported (year-to-date) period
  dil        growth in shares outstanding over ~1 year (dilution)
  shares     latest shares outstanding
  cash       latest cash & equivalents
  rev_ttm    approximate trailing revenue (annualised latest period)
  age_days   how old the latest revenue number is at the as-of date

For non-SEC stocks (Europe/Asia) live_metrics_yf() computes the same fields
from Yahoo Finance statements (only valid for *today*, not for backtests).
"""
import gzip
import json
import os
import threading
import time
from datetime import date, datetime, timedelta

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "facts")
HEADERS = {"User-Agent": "bottleneck-scanner research-tool (open source)"}
_lock = threading.Lock()
_last = [0.0]

REV = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
       "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet", "Revenue"]
GP = ["GrossProfit"]
COST = ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfSales"]
OCF = ["NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities",
       "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]
CASH = ["CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"]


def _throttle(gap=0.12):
    with _lock:
        w = _last[0] + gap - time.time()
        if w > 0:
            time.sleep(w)
        _last[0] = time.time()


def facts(cik, ttl_days=7):
    """companyfacts JSON for a CIK, cached gzip on disk. Returns None if not available."""
    cik = int(cik)
    path = os.path.join(CACHE, f"{cik}.json.gz")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl_days * 86400:
        with gzip.open(path, "rt") as f:
            d = json.load(f)
        return d or None
    d = None
    for attempt in range(3):
        _throttle()
        try:
            r = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                             headers=HEADERS, timeout=40)
            if r.status_code == 404:
                d = {}
                break
            if r.status_code in (429, 503):
                time.sleep(2 + 3 * attempt)
                continue
            r.raise_for_status()
            j = r.json()
            # keep only what we use (files are big)
            keep = {}
            for ns in ("us-gaap", "ifrs-full", "dei"):
                for k, v in j.get("facts", {}).get(ns, {}).items():
                    if k in REV + GP + COST + OCF + CASH + ["EntityCommonStockSharesOutstanding"]:
                        keep[k] = v["units"]
            d = {"name": j.get("entityName"), "facts": keep}
            break
        except Exception:
            time.sleep(1 + 2 * attempt)
    if d is None:
        return None  # transient failure: don't cache
    os.makedirs(CACHE, exist_ok=True)
    with gzip.open(path, "wt") as f:
        json.dump(d, f)
    return d or None


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def _rows(fx, concepts, asof, instant=False):
    """All facts of the first concept that has data, filed <= asof, any currency (first unit)."""
    best = []
    for c in concepts:
        units = fx.get(c)
        if not units:
            continue
        unit = "USD" if "USD" in units else ("shares" if "shares" in units else list(units)[0])
        rows = []
        for r in units[unit]:
            if r.get("filed", "9999") > asof:
                continue
            if instant:
                rows.append((_d(r["end"]), None, r["val"], r["filed"]))
            elif "start" in r:
                s, e = _d(r["start"]), _d(r["end"])
                rows.append((e, (e - s).days, r["val"], r["filed"]))
        if rows:
            # prefer the concept with the most recent data
            if not best or max(x[0] for x in rows) > max(x[0] for x in best):
                best = rows
    return best


def _period_growth(rows, nth=0):
    """Growth of the nth-latest period vs the same-length period ending ~1y earlier."""
    # index by (end, duration bucket) keeping the latest filing (restatements)
    def bucket(days):
        for b, (lo, hi) in {"q": (80, 100), "h": (170, 195), "9m": (260, 285), "y": (350, 380)}.items():
            if lo <= days <= hi:
                return b
        return None

    idx = {}
    for e, dur, v, filed in rows:
        b = bucket(dur)
        if b is None:
            continue
        k = (e, b)
        if k not in idx or filed > idx[k][1]:
            idx[k] = (v, filed)
    periods = sorted({e for e, b in idx}, reverse=True)
    out = []
    for e in periods:
        for b in ("q", "h", "9m", "y"):
            if (e, b) not in idx:
                continue
            v = idx[(e, b)][0]
            prev = [pv for (pe, pb), (pv, _) in idx.items() if pb == b and abs((e - pe).days - 365) <= 20]
            if prev and prev[0] and prev[0] > 0:
                out.append({"end": e, "b": b, "val": v, "prev": prev[0], "g": v / prev[0] - 1})
                break
        if len(out) > nth:
            break
    return out[nth] if len(out) > nth else None


def metrics_asof(cik, asof=None):
    asof = str(asof or date.today())
    d = facts(cik)
    if not d:
        return {}
    fx = d["facts"]
    m = {}
    rev = _rows(fx, REV, asof)
    g0 = _period_growth(rev, 0)
    g1 = _period_growth(rev, 1)
    if g0:
        m["rev_g"] = round(g0["g"], 3)
        mult = {"q": 4, "h": 2, "9m": 4 / 3, "y": 1}[g0["b"]]
        m["rev_ttm"] = g0["val"] * mult
        m["age_days"] = (_d(asof) - g0["end"]).days
        if g1:
            m["rev_g_prev"] = round(g1["g"], 3)
            m["rev_accel"] = round(g0["g"] - g1["g"], 3)
        # gross margin for the same period and a year before
        rng = {"q": (80, 100), "h": (170, 195), "9m": (260, 285), "y": (350, 380)}[g0["b"]]
        gp = [(e, v) for e, dur, v, _ in _rows(fx, GP, asof) if rng[0] <= dur <= rng[1]]
        cost = [(e, v) for e, dur, v, _ in _rows(fx, COST, asof) if rng[0] <= dur <= rng[1]]

        def gm_at(end, rv):
            for e, v in gp:
                if e == end and rv:
                    return v / rv
            for e, v in cost:
                if e == end and rv:
                    return 1 - v / rv
            return None
        gm_now = gm_at(g0["end"], g0["val"])
        prev_end = [e for e, dur, v, _ in rev if v == g0["prev"] and rng[0] <= dur <= rng[1]]
        gm_prev = gm_at(prev_end[0], g0["prev"]) if prev_end else None
        if gm_now is not None and -1 < gm_now < 1:
            m["gm"] = round(gm_now, 3)
            if gm_prev is not None and -1 < gm_prev < 1:
                m["gm_chg"] = round(gm_now - gm_prev, 3)
    ocf = _rows(fx, OCF, asof)
    if ocf:
        e, dur, v, _ = max(ocf, key=lambda r: (r[0], -r[1]))
        m["ocf"] = v
    cash = _rows(fx, CASH, asof, instant=True)
    if cash:
        m["cash"] = max(cash)[2]
    sh = _rows(fx, ["EntityCommonStockSharesOutstanding"], asof, instant=True)
    if sh:
        sh = sorted(sh)
        e, _, v, _ = sh[-1]
        m["shares"] = v
        old = [r for r in sh if 300 <= (e - r[0]).days <= 430]
        if old and old[-1][2]:
            ratio = v / old[-1][2]
            # a stock split looks like 2x/3x/4x/10x (or 1/n): not dilution, skip it
            split = any(abs(ratio - k) / k < 0.04 or abs(ratio - 1 / k) * k < 0.04 for k in (2, 3, 4, 5, 8, 10, 20))
            if not split:
                m["dil"] = round(ratio - 1, 3)
    return m


def live_metrics_yf(sym):
    """Same fields from Yahoo statements for non-SEC stocks. Today only."""
    import yfinance as yf
    m = {}
    try:
        t = yf.Ticker(sym)
        def revrow(df):
            for k in ("Total Revenue", "Operating Revenue"):
                if df is not None and not df.empty and k in df.index:
                    return df.loc[k].dropna()
            return None
        q = t.quarterly_income_stmt
        rv = revrow(q)
        if rv is not None:
            if len(rv) >= 5 and rv.iloc[4] > 0:
                m["rev_g"] = round(float(rv.iloc[0] / rv.iloc[4] - 1), 3)
                if len(rv) >= 6 and rv.iloc[5] > 0:
                    m["rev_g_prev"] = round(float(rv.iloc[1] / rv.iloc[5] - 1), 3)
                    m["rev_accel"] = round(m["rev_g"] - m["rev_g_prev"], 3)
            if "Gross Profit" in q.index and len(rv) and "gm" not in m:
                gp = q.loc["Gross Profit"].dropna()
                if len(gp) and rv.iloc[0]:
                    m["gm"] = round(float(gp.iloc[0] / rv.iloc[0]), 3)
                    if len(gp) >= 5 and len(rv) >= 5 and rv.iloc[4]:
                        m["gm_chg"] = round(m["gm"] - float(gp.iloc[4] / rv.iloc[4]), 3)
        if "rev_g" not in m:  # many EU/Asian firms report half-yearly: fall back to annual
            rv = revrow(t.income_stmt)
            if rv is not None:
                if len(rv) >= 2 and rv.iloc[1] > 0:
                    m["rev_g"] = round(float(rv.iloc[0] / rv.iloc[1] - 1), 3)
                    if len(rv) >= 3 and rv.iloc[2] > 0:
                        m["rev_g_prev"] = round(float(rv.iloc[1] / rv.iloc[2] - 1), 3)
                        m["rev_accel"] = round(m["rev_g"] - m["rev_g_prev"], 3)
        cf = t.cashflow
        if cf is not None and not cf.empty and "Operating Cash Flow" in cf.index:
            v = cf.loc["Operating Cash Flow"].dropna()
            if len(v):
                m["ocf"] = float(v.iloc[0])
        bs = t.quarterly_balance_sheet
        if bs is not None and not bs.empty and "Ordinary Shares Number" in bs.index:
            s = bs.loc["Ordinary Shares Number"].dropna()
            if len(s):
                m["shares"] = float(s.iloc[0])
                if len(s) >= 5 and s.iloc[4]:
                    m["dil"] = round(float(s.iloc[0] / s.iloc[4] - 1), 3)
    except Exception:
        pass
    return m


if __name__ == "__main__":
    import sys
    cik = sys.argv[1] if len(sys.argv) > 1 else "1158114"  # AAOI
    for a in sys.argv[2:] or ["2021-06-30", "2023-02-15", str(date.today())]:
        print(a, metrics_asof(cik, a))
