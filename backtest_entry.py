#!/usr/bin/env python3
"""
Entry-timing backtest: once the SEC-filing signal has fired for a need, WHEN
should you buy its stocks?

Rules (weekly closes, only past data at each step, max 36 months after signal):
  A  signal      buy the week after the signal fires (baseline)
  B  dip+bounce  wait for a >=20% drop from the post-signal high, then buy when
                 price is 15% off the low AND back above its 10-week average
  C  trend       buy when price > 40-week average (~200 days), that average is
                 rising, and price > 10-week average
  D  dip+trend   B's dip must happen first, then C's trend condition
  E  52w high    first new 52-week closing high after the signal
  F  B or C      dip+bounce if a dip comes, otherwise trend (whichever first)

Outcome per trade: weeks waited, return 12 and 24 months after entry, worst
drawdown in the first 12 months, best multiple within 36 months.

Usage: python backtest_entry.py
"""
import os
import sys
import warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402

from backtest import CASES, first_signal, need_series  # noqa: E402

MAX_WAIT_W = 156  # 36 months


def weekly(tickers):
    df = yf.download(tickers, start="2018-01-01", interval="1wk", progress=False, auto_adjust=True)["Close"]
    if isinstance(df, pd.Series):
        df = df.to_frame(tickers[0])
    return df


def entries(p, start_i, dip=0.20, bounce_pct=0.15):
    """Return {rule: index of entry week or None} using only data up to each week."""
    ma10 = p.rolling(10).mean()
    ma40 = p.rolling(40).mean()
    hi52 = p.rolling(52, min_periods=20).max()
    out = {"A": start_i if start_i < len(p) else None}
    run_max, dip_low, dipped = -np.inf, None, False
    found = {k: None for k in "BCDEF"}
    for i in range(start_i, min(len(p), start_i + MAX_WAIT_W)):
        c = p.iloc[i]
        run_max = max(run_max, c)
        if not dipped and c <= run_max * (1 - dip):
            dipped, dip_low = True, c
        if dipped:
            dip_low = min(dip_low, c)
        trend = (not np.isnan(ma40.iloc[i]) and i >= 4 and c > ma40.iloc[i]
                 and ma40.iloc[i] > ma40.iloc[i - 4] and c > ma10.iloc[i])
        bounce = dipped and c >= dip_low * (1 + bounce_pct) and c > ma10.iloc[i]
        if found["B"] is None and bounce:
            found["B"] = i
        if found["C"] is None and trend:
            found["C"] = i
        if found["D"] is None and dipped and trend:
            found["D"] = i
        if found["E"] is None and i > start_i and c >= hi52.iloc[i - 1] and c >= hi52.iloc[i]:
            found["E"] = i
        if found["F"] is None and (bounce or trend):
            found["F"] = i
    out.update(found)
    return out


def outcome(p, i):
    e = p.iloc[i]
    fwd = p.iloc[i:]

    def at(weeks):
        return float(fwd.iloc[weeks] / e - 1) if len(fwd) > weeks else None

    first12 = fwd.iloc[:53]
    dd = float((first12 / first12.cummax() - 1).min()) if len(first12) > 1 else None
    best = float(fwd.iloc[:157].max() / e)
    return {"ret12": at(52), "ret24": at(104), "dd12": dd, "best36": best}


def main():
    tickers = sorted({t for c in CASES for t in c[2]})
    print(f"Weekly prices for {len(tickers)} tickers…", flush=True)
    px = weekly(tickers)
    rows = []
    for name, terms, tks in CASES:
        sig, _, _ = first_signal(need_series(terms))
        if sig is None:
            continue
        sig_ts = sig.end_time  # signal known at month end
        for t in tks:
            if t not in px:
                continue
            p = px[t].dropna()
            idx = np.searchsorted(p.index.values, np.datetime64(sig_ts))
            if idx >= len(p) - 10:
                continue
            if p.index[0] > sig_ts:  # listed after the signal: skip (no fair baseline)
                continue
            for rule, i in entries(p, idx).items():
                r = {"need": name, "ticker": t, "rule": rule, "signal": str(sig)}
                if i is None:
                    r["entered"] = False
                else:
                    r.update({"entered": True, "entry": str(p.index[i].date()),
                              "wait_m": round((i - idx) / 4.345, 1), **outcome(p, i)})
                rows.append(r)
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "backtest_entry_results.csv"), index=False)

    names = {"A": "Buy at signal", "B": "Dip 20% + bounce", "C": "Trend (>200d, rising)",
             "D": "Dip, then trend", "E": "New 52w high", "F": "Dip+bounce OR trend"}
    n_pairs = df[df.rule == "A"].shape[0]
    print(f"\n{n_pairs} stock/need pairs (stocks listed after their signal excluded)\n")
    print(f"{'Rule':<24}{'entered':>8}{'wait(m)':>9}{'12m med':>9}{'12m >0':>8}{'24m med':>9}"
          f"{'worst DD12':>11}{'best36 med':>11}")
    for rule in "ABCDEF":
        d = df[(df.rule == rule) & df.entered]
        if d.empty:
            continue
        r12, r24 = d.ret12.dropna(), d.ret24.dropna()
        print(f"{names[rule]:<24}{len(d):>5}/{n_pairs:<3}{d.wait_m.median():>8.1f}"
              f"{r12.median()*100:>8.0f}%{(r12 > 0).mean()*100:>7.0f}%{r24.median()*100:>8.0f}%"
              f"{d.dd12.median()*100:>10.0f}%{d.best36.median():>10.1f}x")
    print("\nPer stock (12m return after entry):")
    piv = df[df.entered].pivot_table(index=["need", "ticker"], columns="rule", values="ret12")
    wait = df[df.entered].pivot_table(index=["need", "ticker"], columns="rule", values="wait_m")
    for (need, t), row in piv.iterrows():
        cells = []
        for rule in "ABCF":
            v, w = row.get(rule), wait.loc[(need, t)].get(rule) if (need, t) in wait.index else None
            cells.append(f"{rule}:{'   -   ' if pd.isna(v) else f'{v*100:+5.0f}%'}"
                         f"{'' if w is None or pd.isna(w) else f' @{w:.0f}m':<6}")
        print(f"  {need[:26]:<26} {t:<10} " + "  ".join(cells))


if __name__ == "__main__":
    main()
