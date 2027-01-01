#!/usr/bin/env python3
"""
Given a bottleneck (need) whose filing signal fired, can we pick THE company in
the niche early and DCA into it? Point-in-time test.

For every fired need (same set as optimize.py) and for each decision date
t = signal + 0/3/6/9/12 months:
  - members = companies that had mentioned the need in operating filings by t
  - features known at t: mentions so far, quarters with mentions (persistence),
    price strength since the signal and over 3/6 months, fundamentals as filed
    (revenue growth and its change since the signal, cash flow, dilution, size)
  - pick the top 1 / top 3 members by a score and DCA into them: equal buys
    every month for 12 months starting at t, valued 24 months after t
    (also lump-sum 12m / 24m return)

Prints, per score: average and median DCA result per need-pick, % of picks
that doubled, and how often the pick was the need's eventual best stock.

Usage: python niche_select.py
"""
import os
import re
import sys
import warnings
from collections import defaultdict
from datetime import date, timedelta

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import fundamentals as fu  # noqa: E402
import optimize as opt  # noqa: E402
from backtest import first_signal  # noqa: E402
from edgar import OPERATING_FORMS, search  # noqa: E402

PRICES = os.path.join(HERE, ".cache", "niche_prices.pkl")
OUT = os.path.join(HERE, ".cache", "niche_rows.csv.gz")
LAGS = [0, 3, 6, 9, 12]


def mention_history(queries, sig):
    """{cik: {"name","ticker","q": [(window_end, n), ...]}} from signal-2m to +24m."""
    out = {}
    start = sig.start_time.date() - timedelta(days=62)
    for k in range(0, opt.UNIVERSE_MONTHS + 1, 3):
        a = start + timedelta(days=int(k * 30.44))
        b = a + timedelta(days=91)
        if b >= date.today():
            break
        for q in queries:
            for key, n in search(q, a, b, forms=OPERATING_FORMS)["entities"]:
                m = opt.ENTITY.match(key)
                if not m or not m.group(2).strip():
                    continue
                name, tick, cik = m.group(1).strip(), m.group(2).split(",")[0].strip(), int(m.group(3))
                if opt.SHELL.search(name) or not re.fullmatch(r"[A-Z][A-Z.\-]{0,5}", tick):
                    continue
                d = out.setdefault(cik, {"name": name, "ticker": tick, "q": []})
                d["q"].append((pd.Timestamp(max(b, sig.end_time.date())), n))
    return out


def load_prices(tickers):
    if os.path.exists(PRICES):
        px = pd.read_pickle(PRICES)
        if set(tickers) <= set(px.columns):
            return px
    close, _ = opt.weekly(sorted(set(tickers) | {"SPY"}))
    m = close.resample("M").last()
    m.to_pickle(PRICES)
    return m


def dca(p, t_i, months=12, horizon=24):
    """Buy equal amounts monthly for `months` from index t_i; value at t_i+horizon / invested."""
    if t_i + horizon >= len(p):
        return None
    buys = p.iloc[t_i:t_i + months].dropna()
    if len(buys) < months * 0.75:
        return None
    units = (1.0 / buys).sum()
    return float(units * p.iloc[t_i + horizon] / len(buys) - 1)


def build():
    needs = opt.need_list()
    fired = []
    for name, qs in needs:
        s = opt.series(qs)
        sig, _, _ = first_signal(s)
        if sig is not None and sig.end_time.date() < date.today() - timedelta(days=200):
            fired.append((name, qs, sig))
    print(f"{len(fired)} fired needs", flush=True)
    hist = {name: mention_history(qs, sig) for name, qs, sig in fired}
    tickers = sorted({d["ticker"] for h in hist.values() for d in h.values()})
    px = load_prices(tickers)
    print(f"monthly prices for {px.shape[1]} tickers", flush=True)
    rows = []
    for name, qs, sig in fired:
        s_end = sig.end_time.normalize()
        for lag in LAGS:
            t = (s_end + pd.offsets.MonthEnd(lag)).normalize()
            if t > pd.Timestamp(date.today()) - pd.Timedelta(days=380):
                continue
            for cik, d in hist[name].items():
                known = [(e, n) for e, n in d["q"] if e <= t]
                if not known or d["ticker"] not in px:
                    continue
                p = px[d["ticker"]]
                ti = int(np.searchsorted(p.index.values, np.datetime64(t)))
                if ti >= len(p) or pd.isna(p.iloc[ti]) or p.loc[:s_end].dropna().empty:
                    continue
                if p.dropna().index[0] > s_end - pd.Timedelta(days=180):
                    continue
                si = int(np.searchsorted(p.index.values, np.datetime64(s_end)))
                m = fu.metrics_asof(cik, str(t.date()))
                m0 = fu.metrics_asof(cik, str(s_end.date()))
                e = p.iloc[ti]

                def back(k):
                    v = p.iloc[ti - k] if ti - k >= 0 else np.nan
                    return float(e / v - 1) if v and not pd.isna(v) else None
                fwd12 = float(p.iloc[ti + 12] / e - 1) if ti + 12 < len(p) and not pd.isna(p.iloc[ti + 12]) else None
                fwd24 = float(p.iloc[ti + 24] / e - 1) if ti + 24 < len(p) and not pd.isna(p.iloc[ti + 24]) else None
                best36 = float(p.iloc[ti:ti + 37].max() / e) if ti + 6 < len(p) else None
                mcap = e * m["shares"] if m.get("shares") else None  # approx (ignores later splits)
                rows.append({
                    "need": name, "signal": str(sig), "lag": lag, "t": t.date(), "cik": cik, "ticker": d["ticker"],
                    "name": d["name"], "mentions": sum(n for _, n in known), "quarters": len({e2 for e2, _ in known}),
                    "rs_sig": float(e / p.iloc[si] - 1) if not pd.isna(p.iloc[si]) else None,
                    "r3": back(3), "r6": back(6), "r12": back(12),
                    "rev_g": m.get("rev_g"), "rev_g0": m0.get("rev_g"), "rev_accel": m.get("rev_accel"),
                    "rev_ttm": m.get("rev_ttm"), "ocf": m.get("ocf"), "dil": m.get("dil"), "mcap": mcap,
                    "fwd12": fwd12, "fwd24": fwd24, "best36": best36, "dca24": dca(p, ti),
                })
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print(f"saved {len(df)} rows", flush=True)
    return df


def scores(df):
    d = df.copy()
    d["rev_jump"] = d.rev_g - d.rev_g0
    d["intensity"] = d.mentions / np.log10(d.rev_ttm.clip(lower=1e6)).fillna(8)
    g = d.groupby(["need", "lag"])
    rk = lambda c, asc=True: g[c].rank(pct=True, ascending=asc)  # noqa: E731
    d["ok"] = (d.ocf > 0) & (d.dil.fillna(0) <= 0.25)
    S = {
        "random member (baseline)": pd.Series(np.random.RandomState(1).rand(len(d)), index=d.index),
        "most mentions": d.mentions,
        "most persistent (quarters) then mentions": d.quarters * 1000 + d.mentions,
        "intensity (mentions / size)": d.intensity,
        "strongest since signal": d.rs_sig,
        "strongest 6m": d.r6,
        "revenue jump since signal": d.rev_jump,
        "rev growth now": d.rev_g,
        "combo: mentions+strength+rev jump": rk("mentions") + rk("rs_sig") + rk("rev_jump").fillna(0.5),
        "combo + quality (cash flow>0, dilution<=25%)": (rk("mentions") + rk("rs_sig") + rk("rev_jump").fillna(0.5)) + d.ok * 3,
        "strength + quality": rk("rs_sig") + d.ok * 3,
    }
    return d, S


def evaluate(df):
    d, S = scores(df)
    d = d[d.dca24.notna()]
    best_by_need = d.groupby(["need", "lag"]).fwd24.transform("max")
    print(f"\n{d.need.nunique()} needs, {len(d)} member-date rows with a 24m outcome\n")
    # niche-level filter: the niche itself working (median member up since signal)
    niche_up = d.groupby(["need", "lag"]).rs_sig.transform("median") > 0
    for lag in LAGS:
        dl = d[d.lag == lag]
        if dl.empty:
            continue
        print(f"=== decision {lag} months after the signal  (needs: {dl.need.nunique()}, "
              f"all members DCA median {dl.dca24.median()*100:+.0f}% mean {dl.dca24.clip(upper=10).mean()*100:+.0f}%)")
        print(f"  {'score':<46}{'top':>4}{'picks':>6}{'DCA24 med':>10}{'DCA24 avg':>10}{'2x+':>6}{'lump24 med':>11}{'=best':>6}"
              f"{'| niche up: med':>15}{'avg':>7}{'n':>4}")
        for sname, sc in S.items():
            for k in (1, 3):
                x = dl.assign(sc=sc.reindex(dl.index)).dropna(subset=["sc"])
                top = x.sort_values("sc", ascending=False).groupby("need").head(k)
                top = top.drop_duplicates(["ticker", "t"])
                hit = (top.fwd24 >= best_by_need.reindex(top.index) - 1e-9).mean()
                tu = top[niche_up.reindex(top.index).fillna(False)]
                print(f"  {sname[:45]:<46}{k:>4}{len(top):>6}{top.dca24.median()*100:>9.0f}%{top.dca24.clip(upper=10).mean()*100:>9.0f}%"
                      f"{(top.dca24 >= 1).mean()*100:>5.0f}%{top.fwd24.median()*100:>10.0f}%{hit*100:>5.0f}%"
                      f"{tu.dca24.median()*100:>14.0f}%{tu.dca24.clip(upper=10).mean()*100:>6.0f}%{len(tu):>4}")
        print()


def basket_grid(df):
    """Equal-weight supplier basket per niche, DCA 12 months from signal+lag, valued at +hold months.
    Picks the start/hold with the best median (>=15 niches) and saves it to params.json["basket"]."""
    import json

    import basket
    import expand
    df = df[df.ticker.isin(pd.read_pickle(PRICES).columns)].reset_index(drop=True)
    px = pd.read_pickle(PRICES)
    spy = px["SPY"]

    def pos(p, t):
        return int(np.searchsorted(p.index.values, np.datetime64(pd.Timestamp(t))))
    df["sic"] = df.cik.map({c: expand.sic_of(str(int(c))) for c in df.cik.unique()})
    sup = df.sic.map(lambda x: basket.member_ok(x, "suppliers"))
    wide = df.sic.map(lambda x: basket.member_ok(x, "suppliers+telecom+software"))
    has_sup = sup.groupby([df.need, df.lag]).transform("any")
    df = df[(has_sup & sup) | (~has_sup & wide)]  # same member rule as the live baskets
    res = []
    for hold in (24, 36):
        d = df.assign(v=[dca(px[r.ticker], pos(px[r.ticker], r.t), 12, hold) for r in df.itertuples()],
                      s=[dca(spy, pos(spy, r.t), 12, hold) for r in df.itertuples()]).dropna(subset=["v"])
        b = (d.groupby(["need", "lag"]).agg(n=("v", "size"), bask=("v", "mean"), spy=("s", "first"), sig=("signal", "first"))
             .reset_index().drop_duplicates(["sig", "lag", "n", "bask"]))
        for lag in LAGS:
            x = b[(b.lag == lag) & (b.n >= 2)]
            if len(x):
                res.append({"start_lag": lag, "hold_months": hold, "niches": len(x), "avg": x.bask.mean(),
                            "median": x.bask.median(), "spy": x.spy.mean(), "beat": (x.bask > x.spy).mean()})
    r = pd.DataFrame(res)
    ok = r[r.niches >= 20]  # enough niches to trust it
    best = ok.sort_values("median", ascending=False).iloc[0] if len(ok) else None
    L = [f"# Niche basket report ({date.today()})", "",
         "Equal-weight basket of companies mentioning the need in SEC filings (manufacturers; telecom/software only when a niche has no manufacturers); DCA 12 equal monthly buys "
         "starting `start` months after the signal; value `hold` months after the first buy. S&P = same DCA into SPY.", "",
         "| Start (months after signal) | Valued after | Niches | Average | Median | S&P 500 | Beat S&P |", "|---|---|---|---|---|---|---|"]
    for x in r.itertuples():
        L.append(f"| {x.start_lag} | {x.hold_months} m | {x.niches} | {x.avg*100:+.0f}% | {x.median*100:+.0f}% | {x.spy*100:+.0f}% | {x.beat*100:.0f}% |")
    with open(os.path.join(HERE, "niche_report.md"), "w") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L))
    if best is not None:
        pth = os.path.join(HERE, "params.json")
        params = json.load(open(pth)) if os.path.exists(pth) else {}
        params["basket"] = {"start_lag": int(best.start_lag), "dca_months": 12, "hold_months": int(best.hold_months),
                            "members": "suppliers, else telecom/software",
                            "backtest": {"niches": int(best.niches), "avg": round(float(best.avg), 3),
                                         "median": round(float(best["median"]), 3), "spy": round(float(best.spy), 3),
                                         "beat": round(float(best.beat), 3)}}
        with open(pth, "w") as f:
            json.dump(params, f, indent=1, default=str)
        print(f"\nbasket settings -> params.json: {params['basket']}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    df = pd.read_csv(OUT, keep_default_na=False, na_values=[""]) if (cmd in ("eval", "baskets") and os.path.exists(OUT)) else build()
    if cmd in ("all", "eval"):
        evaluate(df)
    basket_grid(df)
