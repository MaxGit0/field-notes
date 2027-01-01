#!/usr/bin/env python3
"""
"Worth buying?" check for today's candidates, using the rules optimize.py chose
on past data (params.json). US/SEC filers use SEC numbers (same source as the
backtest); other stocks use Yahoo Finance statements.

Also keeps a forward track record: every run appends its picks to
history/picks.csv, and track_record() shows how earlier picks have done since.
That is the only test with zero hindsight.
"""
import csv
import json
import os
import time
from datetime import date, datetime

import requests

import fundamentals as fu

HERE = os.path.dirname(os.path.abspath(__file__))
PARAMS = os.path.join(HERE, "params.json")
PICKS = os.path.join(HERE, "history", "picks.csv")
TICKERS_CACHE = os.path.join(HERE, ".cache", "sec_tickers.json")
DEFAULT = {"rule": "D20", "g_min": None, "accel": False, "dil_max": None, "ocf_pos": False,
           "gm_up": False, "run_max": None, "cap": None}
CAPS = {"lt2b": (0, 2e9), "lt10b": (0, 10e9), "gt300m": (3e8, 1e15), "gt1b": (1e9, 1e15)}


def load_params():
    if os.path.exists(PARAMS):
        with open(PARAMS) as f:
            p = json.load(f)
        return p
    return {"config": DEFAULT, "updated": None}


def cik_map():
    if not (os.path.exists(TICKERS_CACHE) and time.time() - os.path.getmtime(TICKERS_CACHE) < 7 * 86400):
        try:
            r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=fu.HEADERS, timeout=30)
            r.raise_for_status()
            os.makedirs(os.path.dirname(TICKERS_CACHE), exist_ok=True)
            with open(TICKERS_CACHE, "w") as f:
                json.dump({v["ticker"]: v["cik_str"] for v in r.json().values()}, f)
        except Exception:
            if not os.path.exists(TICKERS_CACHE):
                return {}
    with open(TICKERS_CACHE) as f:
        return json.load(f)


def metrics(sym, ciks):
    cik = ciks.get(sym.upper().replace(".", "-")) if "." not in sym or sym.endswith((".A", ".B")) else None
    if cik:
        m = fu.metrics_asof(cik)
        if m.get("rev_g") is not None:
            m["source"] = "SEC"
            return m
    m = fu.live_metrics_yf(sym)
    m["source"] = "Yahoo"
    return m


def entry_ok(rule, r):
    """Is today's price action an entry under the chosen rule? (from scanner.price_metrics)"""
    if rule == "A":
        return True
    if rule == "C":
        return bool(r.get("trend_ok"))
    if rule == "E":
        return (r.get("from_high") or -1) >= -0.01
    dip = {"D15": 0.15, "D20": 0.20, "D30": 0.30}.get(rule, 0.20)
    return bool(r.get("trend_ok")) and (r.get("dd12") or 0) <= -dip


def check(r, m, cfg):
    fails = []
    if cfg.get("g_min") is not None and not (m.get("rev_g") is not None and m["rev_g"] >= cfg["g_min"]):
        fails.append(f"revenue growth < {cfg['g_min']*100:.0f}%")
    if cfg.get("accel") and not ((m.get("rev_accel") or 0) > 0):
        fails.append("growth not accelerating")
    if cfg.get("dil_max") is not None and (m.get("dil") or 0) > cfg["dil_max"]:
        fails.append(f"dilution {m['dil']*100:.0f}%")
    if cfg.get("ocf_pos") and not ((m.get("ocf") or 0) > 0):
        fails.append("cash flow negative")
    if cfg.get("gm_up") and not ((m.get("gm_chg") if m.get("gm_chg") is not None else -1) >= 0):
        fails.append("margin falling")
    if cfg.get("run_max") is not None and (r.get("ret_6m") or 0) > cfg["run_max"]:
        fails.append(f"already +{r['ret_6m']*100:.0f}% in 6m")
    if cfg.get("cap"):
        lo, hi = CAPS[cfg["cap"]]
        cap = r.get("mcap_usd")
        if not cap or not (lo <= cap < hi):
            fails.append("market cap outside range")
    ent = entry_ok(cfg.get("rule", "D20"), r)
    if fails:
        verdict = "no"
    elif ent:
        verdict = "BUY"
    else:
        verdict = "quality ok, wait entry"
    return {"verdict": verdict, "fails": fails, "entry_now": ent}


def annotate(rows, workers=6):
    """Add r['q'] = metrics + verdict to each candidate row."""
    import concurrent.futures as cf
    cfg = load_params()["config"]
    ciks = cik_map()
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        ms = list(ex.map(lambda r: metrics(r["symbol"], ciks), rows))
    for r, m in zip(rows, ms):
        r["q"] = {**m, **check(r, m, cfg)}
    return rows


def describe(cfg):
    parts = [{"A": "buy at signal", "C": "price above rising 200d avg", "E": "new 52-week high",
              "D15": "15% dip, then trend up", "D20": "20% dip, then trend up",
              "D30": "30% dip, then trend up"}.get(cfg.get("rule"), cfg.get("rule"))]
    if cfg.get("g_min") is not None:
        parts.append(f"revenue growth ≥{cfg['g_min']*100:.0f}%")
    if cfg.get("accel"):
        parts.append("growth accelerating")
    if cfg.get("dil_max") is not None:
        parts.append(f"share dilution ≤{cfg['dil_max']*100:.0f}%/yr")
    if cfg.get("ocf_pos"):
        parts.append("positive operating cash flow")
    if cfg.get("gm_up"):
        parts.append("gross margin not falling")
    if cfg.get("run_max") is not None:
        parts.append(f"6m run-up ≤{cfg['run_max']*100:.0f}%")
    if cfg.get("cap"):
        parts.append({"lt2b": "market cap < $2B", "lt10b": "market cap < $10B", "gt300m": "market cap > $300M", "gt1b": "market cap > $1B"}[cfg["cap"]])
    return " · ".join(parts)


# ----------------------------------------------------------- track record ---

def record_picks(rows):
    """Append today's BUY / quality-ok picks (once per symbol per day)."""
    os.makedirs(os.path.dirname(PICKS), exist_ok=True)
    today = str(date.today())
    seen = set()
    if os.path.exists(PICKS):
        with open(PICKS) as f:
            seen = {(r["date"], r["symbol"]) for r in csv.DictReader(f)}
    new = not os.path.exists(PICKS)
    with open(PICKS, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "symbol", "verdict", "price", "need", "score"])
        for r in rows:
            v = r.get("q", {}).get("verdict")
            if v in ("BUY", "quality ok, wait entry") and (today, r["symbol"]) not in seen and r.get("price"):
                w.writerow([today, r["symbol"], v, round(r["price"], 4), r.get("theme", "")[:80], r.get("score")])


def track_record():
    """First BUY signal per symbol and its return since (uses current prices)."""
    if not os.path.exists(PICKS):
        return []
    import yfinance as yf
    with open(PICKS) as f:
        rows = [r for r in csv.DictReader(f) if r["verdict"] == "BUY"]
    first = {}
    for r in rows:
        first.setdefault(r["symbol"], r)
    if not first:
        return []
    px = yf.download(sorted(first), period="5d", progress=False, auto_adjust=True)["Close"]
    out = []
    for s, r in first.items():
        try:
            last = float(px[s].dropna().iloc[-1]) if hasattr(px, "columns") and s in px else float(px.dropna().iloc[-1])
        except Exception:
            continue
        out.append({"symbol": s, "date": r["date"], "price": float(r["price"]), "now": last,
                    "ret": last / float(r["price"]) - 1, "need": r["need"],
                    "days": (date.today() - datetime.strptime(r["date"], "%Y-%m-%d").date()).days})
    return sorted([o for o in out if o["days"] >= 7], key=lambda x: x["date"])  # ignore brand-new picks
