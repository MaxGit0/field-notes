#!/usr/bin/env python3
"""
Optimise "which companies are worth buying, and when" on the past, using only
information that existed at each date, and check it walk-forward.

Why this is fairer than backtest.py: there the stocks were picked by me knowing
they won. Here the universe is EVERY listed company that mentioned a need in
its SEC filings after that need's signal fired (winners, losers, and duds).

  1. build   For every need (backtest.py cases + needs.json), find the month its
             filing signal fired. For the next 24 months, every company that
             mentions the need in an operating filing (8-K/10-K/10-Q/6-K/20-F)
             becomes a candidate from the end of that quarter. For each candidate:
             point-in-time fundamentals (fundamentals.py), price features, and
             the entry week under each timing rule, plus 12/24m return after entry
             and the return vs the S&P 500 (SPY) over the same 12 months.
  2. search  Grid over entry rule x quality filters (revenue growth, acceleration,
             dilution, cash flow, gross margin, prior run-up, market cap).
             Walk-forward: for each test year, pick the best config using only
             trades that had finished BEFORE that year, then record how that pick
             did in the test year. The out-of-sample result is the honest number.
             The config chosen on all data is saved to params.json; scanner.py
             uses it to mark candidates "worth buying".

Usage: python optimize.py [build|search|all]
Known biases: companies that later delisted usually have no ticker in EDGAR and
drop out (survivorship, flatters results); the needs list itself was written
with hindsight; only SEC filers (US + ADRs/foreign filers) can be tested.
"""
import concurrent.futures as cf
import itertools
import json
import os
import re
import sys
import warnings
from datetime import date, timedelta

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402

import fundamentals as fu  # noqa: E402
from backtest import CASES, first_signal  # noqa: E402
from backtest_entry import entries  # noqa: E402
from edgar import OPERATING_FORMS, monthly_counts, search  # noqa: E402
from radar import build_queries, flatten  # noqa: E402

EVENTS = os.path.join(HERE, ".cache", "opt_events.csv.gz")
PARAMS = os.path.join(HERE, "params.json")
REPORT = os.path.join(HERE, "optimize_report.md")
START = date(2019, 1, 1)
UNIVERSE_MONTHS = 24
SHELL = re.compile(r"acquisition|merger|\bspac\b|blank check|capital corp|holdings corp\b|\btrust\b|\bfund\b|\betf\b|"
                   r"bancorp|\bbank\b|financial|reit|properties|realty", re.I)
ENTITY = re.compile(r"^(.*?)\s+\(([^)]*)\)\s+\(CIK (\d+)\)")
RULES = {"A": ("A", None), "C": ("C", None), "E": ("E", None),
         "D15": ("D", 0.15), "D20": ("D", 0.20), "D30": ("D", 0.30)}


def log(m):
    print(m, flush=True)


# ------------------------------------------------------------------ build ---

def need_list():
    """(name, [queries]) for every need: backtest cases + needs.json (plain and with-driver)."""
    out = [(n, q) for n, q, _ in CASES]
    with open(os.path.join(HERE, "needs.json")) as f:
        nodes = flatten(json.load(f)["drivers"])
    for n in nodes:
        out.append((n["need"], build_queries(n["terms"])))
        ctx = n.get("context") or []
        if ctx:
            out.append((n["need"] + " +driver", [f"{n['terms'][0]} {ctx[0]}"]))
    return out


_done = [0]


def series(queries):
    _done[0] += 1
    if _done[0] % 10 == 0:
        log(f"  … {_done[0]} needs counted")
    tot = None
    for q in queries:
        s = monthly_counts(q, START, date.today().replace(day=1) - timedelta(days=1))
        tot = s if tot is None else tot.add(s, fill_value=0)
    return tot


def universe(queries, sig):
    """{cik: (name, ticker, first quarter end it is known, mentions)} after the signal."""
    seen = {}
    start = sig.start_time.date() - timedelta(days=62)  # the signal quarter itself
    for k in range(0, UNIVERSE_MONTHS + 1, 3):
        a = start + timedelta(days=int(k * 30.44))
        b = a + timedelta(days=91)
        if b >= date.today():
            break
        for q in queries:
            for key, n in search(q, a, b, forms=OPERATING_FORMS)["entities"]:
                m = ENTITY.match(key)
                if not m or not m.group(2).strip():
                    continue
                name, tick, cik = m.group(1).strip(), m.group(2).split(",")[0].strip(), int(m.group(3))
                if SHELL.search(name) or not re.fullmatch(r"[A-Z][A-Z.\-]{0,5}", tick):
                    continue
                if cik not in seen:
                    seen[cik] = [name, tick, max(b, sig.end_time.date()), 0]
                seen[cik][3] += n
    return seen


def weekly(tickers):
    frames = []
    for i in range(0, len(tickers), 80):
        chunk = tickers[i:i + 80]
        df = yf.download(chunk, start="2018-01-01", interval="1wk", progress=False,
                         auto_adjust=True, actions=True, group_by="column", threads=True)
        if df.empty:
            continue
        c, s = df["Close"], df["Stock Splits"]
        if isinstance(c, pd.Series):
            c, s = c.to_frame(chunk[0]), s.to_frame(chunk[0])
        frames.append((c, s))
    close = pd.concat([f[0] for f in frames], axis=1)
    splits = pd.concat([f[1] for f in frames], axis=1).fillna(0)
    return close, splits


def build():
    needs = need_list()
    log(f"{len(needs)} need queries; monthly SEC counts since {START} (cached after first run)…")
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        sers = list(ex.map(lambda x: series(x[1]), needs))
    fired = []
    for (name, qs), s in zip(needs, sers):
        sig, rec, base = first_signal(s)
        if sig is not None and sig.end_time.date() < date.today() - timedelta(days=200):
            fired.append((name, qs, sig))
    log(f"{len(fired)} needs fired between 2020 and mid-2026; collecting companies that mention them…")
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        unis = list(ex.map(lambda x: universe(x[1], x[2]), fired))
    cand = []
    for (name, qs, sig), u in zip(fired, unis):
        for cik, (nm, tk, avail, n) in u.items():
            cand.append({"need": name, "signal": str(sig), "cik": cik, "name": nm, "ticker": tk,
                         "avail": pd.Timestamp(avail), "mentions": n})
    cand = pd.DataFrame(cand)
    log(f"{len(cand)} need/company pairs, {cand.ticker.nunique()} tickers. Prices…")
    close, splits = weekly(sorted(cand.ticker.unique().tolist() + ["SPY"]))
    spy = close["SPY"].dropna()
    log(f"prices for {close.shape[1]} tickers. Fundamentals from SEC (cached)…")
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(fu.facts, cand.cik.unique().tolist()))

    rows = []
    for c in cand.itertuples():
        if c.ticker not in close:
            continue
        p = close[c.ticker].dropna()
        if len(p) < 60:
            continue
        i0 = int(np.searchsorted(p.index.values, np.datetime64(c.avail)))
        if i0 >= len(p) - 4 or p.index[0] > c.avail - pd.Timedelta(days=200):
            continue  # not listed long enough before it became a candidate
        sp = splits[c.ticker].reindex(p.index).fillna(0).replace(0, 1.0)
        fac_after = sp[::-1].cumprod()[::-1].shift(-1).fillna(1.0)  # splits after each week
        for rname, (rule, dip) in RULES.items():
            ent = entries(p, i0, dip=dip or 0.20)
            i = ent.get(rule)
            r = {"need": c.need, "signal": c.signal, "cik": c.cik, "ticker": c.ticker, "name": c.name,
                 "avail": c.avail.date(), "mentions": c.mentions, "rule": rname}
            if i is None:
                rows.append({**r, "entered": False})
                continue
            d = p.index[i]
            e = p.iloc[i]
            fwd = p.iloc[i:]
            m = fu.metrics_asof(c.cik, str(d.date()))
            px6 = p.iloc[max(0, i - 26)]
            mcap = e * fac_after.iloc[i] * m["shares"] if m.get("shares") else None
            s0 = spy.asof(d)
            s12 = spy.asof(d + pd.Timedelta(weeks=52)) if d + pd.Timedelta(weeks=52) <= spy.index[-1] else None
            ret12 = float(fwd.iloc[52] / e - 1) if len(fwd) > 52 else None
            rows.append({**r, "entered": True, "entry": d.date(), "wait_w": i - i0,
                         "ret12": ret12, "ret24": float(fwd.iloc[104] / e - 1) if len(fwd) > 104 else None,
                         "ex12": (ret12 - (s12 / s0 - 1)) if ret12 is not None and s12 else None,
                         "dd12": float((fwd.iloc[:53] / fwd.iloc[:53].cummax() - 1).min()),
                         "run6": float(e / px6 - 1), "mcap": mcap,
                         **{k: m.get(k) for k in ("rev_g", "rev_accel", "gm", "gm_chg", "ocf", "dil", "cash", "rev_ttm", "age_days")}})
    df = pd.DataFrame(rows)
    os.makedirs(os.path.dirname(EVENTS), exist_ok=True)
    df.to_csv(EVENTS, index=False)
    log(f"saved {len(df)} rows ({df[df.rule == 'A'].shape[0]} candidates) -> {EVENTS}")
    return df


# ----------------------------------------------------------------- search ---

# Only knobs that showed a consistent effect in both halves of the data (see NOTES.md):
# revenue growth / acceleration / margin trend did not, so they are off by default
# (a big grid over noisy knobs picked a different "best" every year = overfitting).
GRID = {
    "rule": list(RULES),
    "g_min": [None],                       # revenue growth at least (no robust effect)
    "accel": [False],                      # revenue growth accelerating (no robust effect)
    "dil_max": [None, 0.10, 0.25],         # share count growth at most
    "ocf_pos": [False, True],              # operating cash flow positive
    "gm_up": [False],                      # gross margin not falling (no robust effect)
    "run_max": [None, 1.0],                # 6-month price run-up at entry at most
    "cap": [None, "gt300m", "gt1b"],
}
CAPS = {"lt2b": (0, 2e9), "lt10b": (0, 10e9), "gt300m": (3e8, 1e15), "gt1b": (1e9, 1e15)}


def mask(df, c):
    m = (df.rule == c["rule"]).values & df.entered.values
    if c["g_min"] is not None:
        m &= (df.rev_g >= c["g_min"]).values
    if c["accel"]:
        m &= (df.rev_accel > 0).values
    if c["dil_max"] is not None:
        m &= (df.dil.fillna(0) <= c["dil_max"]).values
    if c["ocf_pos"]:
        m &= (df.ocf > 0).values
    if c["gm_up"]:
        m &= (df.gm_chg >= 0).values
    if c["run_max"] is not None:
        m &= (df.run6 <= c["run_max"]).values
    if c["cap"]:
        lo, hi = CAPS[c["cap"]]
        m &= ((df.mcap >= lo) & (df.mcap < hi)).values
    return m


def dedupe(d):
    """Same company via several needs around the same time counts once."""
    d = d.sort_values("entry")
    return d.drop_duplicates(subset=["ticker", "q"])


def stats(d):
    x = d.ex12.dropna()
    if len(x) == 0:
        return {"n": 0}
    return {"n": int(len(x)), "med_ex12": float(x.median()), "mean_ex12": float(x.clip(-1, 3).mean()),
            "hit": float((x > 0).mean()), "med_ret12": float(d.ret12.dropna().median()),
            "needs": int(d.need.nunique())}


def score(s, min_n=25):
    if s.get("n", 0) < min_n or s.get("needs", 0) < 4:
        return -9
    return 0.5 * s["med_ex12"] + 0.5 * s["mean_ex12"]


def n_filters(c):
    return sum(v not in (None, False) for k, v in c.items() if k != "rule")


def best_config(df, configs, min_n=25):
    best, best_s = None, -9
    for c in configs:
        d = dedupe(df[mask(df, c)])
        sc = score(stats(d), min_n)
        sc -= 0.01 * n_filters(c)  # tie-break: simpler wins
        if sc > best_s:
            best, best_s = c, sc
    return best, best_s


def search_grid():
    df = pd.read_csv(EVENTS, parse_dates=["entry", "avail"])
    df["q"] = df.entry.dt.to_period("Q").astype(str)
    df = df[df.entry.isna() | (df.entry >= "2020-01-01")] if "entry" in df else df
    keys = list(GRID)
    configs = [dict(zip(keys, v)) for v in itertools.product(*GRID.values())]
    log(f"{len(df[df.rule == 'A'])} candidates, {df.ticker.nunique()} companies, {df.need.nunique()} needs; "
        f"{len(configs)} configs")

    done = df[df.ex12.notna()]
    base = {"A": {"rule": "A", **{k: GRID[k][0] for k in keys[1:]}},
            "D20": {"rule": "D20", **{k: GRID[k][0] for k in keys[1:]}}}

    # walk-forward: choose on trades whose 12m outcome was known before the test year
    wf = []
    for yr in (2022, 2023, 2024, 2025):  # 2022 needs >=15 finished trades before it
        cutoff = pd.Timestamp(f"{yr}-01-01")
        train = done[done.entry + pd.Timedelta(weeks=52) < cutoff]
        test = done[(done.entry >= cutoff) & (done.entry < pd.Timestamp(f"{yr + 1}-01-01"))]
        c, sc = best_config(train, configs, min_n=15)
        if c is None:
            continue
        pick = dedupe(test[mask(test, c)])
        row = {"year": yr, "train_n": int(len(dedupe(train[train.rule == 'A']))), "config": c,
               "pick": stats(pick)}
        for b, bc in base.items():
            row[b] = stats(dedupe(test[mask(test, bc)]))
        wf.append(row)
        log(f"  {yr}: chosen {fmt(c)} -> test n={row['pick'].get('n')} "
            f"median vs SPY {pct(row['pick'].get('med_ex12'))} | all@signal {pct(row['A'].get('med_ex12'))} "
            f"| dip+trend {pct(row['D20'].get('med_ex12'))}")

    # pooled out-of-sample trades
    oos_pick, oos_a, oos_d = [], [], []
    for r in wf:
        yr = r["year"]
        test = done[(done.entry >= f"{yr}-01-01") & (done.entry < f"{yr + 1}-01-01")]
        oos_pick.append(dedupe(test[mask(test, r["config"])]))
        oos_a.append(dedupe(test[mask(test, base["A"])]))
        oos_d.append(dedupe(test[mask(test, base["D20"])]))
    pooled = {k: stats(pd.concat(v)) if v else {} for k, v in
              {"pick": oos_pick, "A": oos_a, "D20": oos_d}.items()}

    final, fsc = best_config(done, configs)
    fin = dedupe(done[mask(done, final)])
    # top configs on all data, to show how stable the winner is
    ranked = []
    for c in configs:
        s = stats(dedupe(done[mask(done, c)]))
        ranked.append((score(s), c, s))
    ranked.sort(key=lambda x: -x[0])

    params = {"updated": str(date.today()), "config": final, "in_sample": stats(fin),
              "out_of_sample": pooled, "walk_forward": [
                  {"year": r["year"], "config": r["config"], "pick": r["pick"], "all_at_signal": r["A"],
                   "dip_trend_no_filter": r["D20"]} for r in wf]}
    with open(PARAMS, "w") as f:
        json.dump(params, f, indent=1, default=str)
    write_report(params, ranked[:15], fin, done, base)
    log(f"\nchosen on all data: {fmt(final)}  in-sample {fmt_s(stats(fin))}")
    log(f"OUT-OF-SAMPLE pooled: pick {fmt_s(pooled['pick'])} | all@signal {fmt_s(pooled['A'])} | "
        f"dip+trend {fmt_s(pooled['D20'])}")
    log(f"-> {PARAMS}, {REPORT}")
    return params


def pct(v):
    return "-" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v * 100:+.0f}%"


def fmt(c):
    parts = [f"entry {c['rule']}"]
    if c["g_min"] is not None:
        parts.append(f"rev growth ≥{c['g_min']*100:.0f}%")
    if c["accel"]:
        parts.append("growth accelerating")
    if c["dil_max"] is not None:
        parts.append(f"dilution ≤{c['dil_max']*100:.0f}%")
    if c["ocf_pos"]:
        parts.append("cash flow > 0")
    if c["gm_up"]:
        parts.append("margin not falling")
    if c["run_max"] is not None:
        parts.append(f"6m run-up ≤{c['run_max']*100:.0f}%")
    if c["cap"]:
        parts.append({"lt2b": "cap < $2B", "lt10b": "cap < $10B", "gt300m": "cap > $300M", "gt1b": "cap > $1B"}[c["cap"]])
    return ", ".join(parts)


def fmt_s(s):
    if not s or not s.get("n"):
        return "n=0"
    return (f"n={s['n']} median 12m {pct(s['med_ret12'])}, vs SPY median {pct(s['med_ex12'])} "
            f"mean {pct(s['mean_ex12'])}, beat SPY {s['hit']*100:.0f}%")


def write_report(params, ranked, fin, done, base):
    L = [f"# Optimiser report ({params['updated']})", "",
         "Universe: every SEC-filing company that mentioned a need after its signal fired "
         "(not hand-picked). Returns: 12 months after entry, vs SPY over the same 12 months.", "",
         "## Out-of-sample (walk-forward: each year chosen only with earlier data)", "",
         "| Test year | Chosen rules | Picks | Median vs SPY | Beat SPY | All mentioners at signal | Dip+trend, no filter |",
         "|---|---|---|---|---|---|---|"]
    for r in params["walk_forward"]:
        p, a, d = r["pick"], r["all_at_signal"], r["dip_trend_no_filter"]
        hit = "-" if not p.get("n") else f"{p['hit'] * 100:.0f}%"
        L.append(f"| {r['year']} | {fmt(r['config'])} | {p.get('n', 0)} | {pct(p.get('med_ex12'))} | "
                 f"{hit} | {pct(a.get('med_ex12'))} (n={a.get('n', 0)}) | "
                 f"{pct(d.get('med_ex12'))} (n={d.get('n', 0)}) |")
    o = params["out_of_sample"]
    L += ["", f"**Pooled out-of-sample:** chosen rules {fmt_s(o['pick'])}; all mentioners at signal {fmt_s(o['A'])}; "
          f"dip+trend without filters {fmt_s(o['D20'])}.", "",
          f"## Rules chosen on all data (used by the daily scan)", "", f"`{fmt(params['config'])}` — {fmt_s(params['in_sample'])}", "",
          "## Top 15 configs on all data (stability check)", "", "| Score | Rules | n | Median vs SPY | Beat SPY |", "|---|---|---|---|---|"]
    for sc, c, s in ranked:
        L.append(f"| {sc:.2f} | {fmt(c)} | {s.get('n')} | {pct(s.get('med_ex12'))} | {s.get('hit', 0)*100:.0f}% |")
    L += ["", "## Trades of the chosen rules (in-sample)", "", "| Need | Stock | Entry | 12m | vs SPY |", "|---|---|---|---|---|"]
    for r in fin.sort_values("entry").itertuples():
        L.append(f"| {r.need} | {r.ticker} | {str(r.entry)[:10]} | {pct(r.ret12)} | {pct(r.ex12)} |")
    with open(REPORT, "w") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("build", "all"):
        build()
    if cmd in ("search", "all"):
        search_grid()
