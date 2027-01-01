#!/usr/bin/env python3
"""
Backtest: would an "emerging need" signal from SEC filings have flagged
past winners BEFORE their big move?

Signal (point-in-time, no look-ahead): at each month-end, count SEC filings
(8-K/press releases, 10-K/Q, 6-K, 20-F…) mentioning the need's terms.
  recent = mentions in the last 3 months
  base   = average 3-month mentions over the 12 months before that
  FIRE when recent >= MIN_RECENT and recent >= ACCEL x max(base, 1)

"Hot" date = first month the stock's trailing 6-month return >= +100%
(roughly when everyone notices).

Usage: python backtest.py
"""
import concurrent.futures as cf
import os
import sys
import time
import warnings
from datetime import date

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from edgar import monthly_counts  # noqa: E402

import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402

MIN_RECENT, ACCEL = 6, 3.0
START = date(2019, 1, 1)

# need terms -> stocks that later became winners on that need
CASES = [
    ("Generative AI (driver)", ['"generative AI"'], ["NVDA", "SMCI"]),
    ("HBM memory", ['"high bandwidth memory"', '"HBM3"'], ["000660.KS", "MU", "042700.KS"]),
    ("AI optics 800G / CPO", ['"800G"', '"co-packaged optics"', '"1.6T"'], ["AAOI", "300308.SZ", "LITE", "FN"]),
    ("Data center liquid cooling", ['"liquid cooling"', '"direct-to-chip"'], ["VRT", "3017.TW", "MOD"]),
    ("Advanced packaging (CoWoS)", ['"CoWoS"', '"hybrid bonding"'], ["BESI.AS", "CAMT", "6146.T"]),
    ("Grid / transformers", ['"transformer shortage"', '"interconnection queue"', '"grid constraints"'], ["267260.KS", "POWL", "ENR.DE", "6501.T"]),
    ("Nuclear SMR / fuel", ['"small modular reactor"', '"HALEU"'], ["CCJ", "LEU", "SMR", "OKLO"]),
    ("Onsite power for data centers", ['"behind-the-meter"', '"onsite power"'], ["BE", "GEV"]),
    ("Rare earth magnets", ['"rare earth magnet"', '"rare earth magnets"'], ["MP", "LYC.AX"]),
    ("Counter-drone / drones", ['"counter-UAS"', '"counter-drone"', '"loitering munition"'], ["AVAV", "KTOS", "RCAT", "ONDS"]),
    ("Quantum error correction", ['"logical qubits"', '"quantum error correction"'], ["IONQ", "RGTI", "QBTS"]),
    ("Satellite direct-to-device", ['"direct-to-device"', '"direct-to-cell"'], ["ASTS"]),
    ("NAND / enterprise SSD", ['"enterprise SSD"', '"NAND shortage"'], ["SNDK", "WDC", "STX"]),
    # co-mention: need + new driver in the same filing (two quoted phrases = AND)
    ("AI optics, co-mention with AI", ['"800G" "artificial intelligence"', '"optical transceivers" "artificial intelligence"', '"800G" "AI"'], ["AAOI", "300308.SZ", "LITE", "FN"]),
    ("Onsite power, co-mention with data center", ['"behind-the-meter" "data center"', '"onsite power" "data center"'], ["BE", "GEV"]),
    ("NAND/SSD, co-mention with AI", ['"enterprise SSD" "AI"', '"NAND" "AI inference"'], ["SNDK", "WDC", "STX"]),
]


def need_series(terms):
    total = None
    for t in terms:
        s = monthly_counts(t, START)
        total = s if total is None else total.add(s, fill_value=0)
    return total


def first_signal(s, after="2019-12-31"):
    s = s.sort_index()
    for i in range(15, len(s)):
        m = s.index[i]
        if str(m) <= after:
            continue
        recent = s.iloc[i - 2:i + 1].sum()
        base = s.iloc[i - 14:i - 2].sum() / 4.0
        if recent >= MIN_RECENT and recent >= ACCEL * max(base, 1.0):
            return m, int(recent), round(base, 1)
    return None, None, None


def prices(tickers):
    df = yf.download(tickers, start="2018-01-01", interval="1mo", progress=False, auto_adjust=True)["Close"]
    if isinstance(df, pd.Series):
        df = df.to_frame(tickers[0])
    df.index = df.index.to_period("M")
    return df


def analyse(case, px):
    name, terms, tickers = case
    s = need_series(terms)
    sig, recent, base = first_signal(s)
    rows = []
    for t in tickers:
        if t not in px:
            continue
        p = px[t].dropna()
        if len(p) < 8:
            continue
        r6 = p / p.shift(6) - 1
        hot = r6[r6 >= 1.0]
        hot_m = hot.index[0] if len(hot) else None
        row = {"need": name, "ticker": t, "signal": str(sig) if sig else "never", "hot": str(hot_m) if hot_m else "no 2x move"}
        if sig is not None:
            sig_p = p[p.index >= sig]
            if len(sig_p):
                p0 = sig_p.iloc[0]
                after = p[p.index >= sig]
                row["px_at_signal"] = p0
                row["peak_after_signal_x"] = round(after.max() / p0, 1)
                row["now_vs_signal_x"] = round(p.iloc[-1] / p0, 1)
                row["12m_after_signal_x"] = round(after.iloc[min(12, len(after) - 1)] / p0, 2)
        if hot_m is not None:
            hp = p[p.index >= hot_m].iloc[0]
            row["peak_after_hot_x"] = round(p[p.index >= hot_m].max() / hp, 1)
            if sig is not None:
                row["lead_months"] = (hot_m - sig).n
        rows.append(row)
    return name, terms, sig, recent, base, s, rows


def main():
    all_t = sorted({t for c in CASES for t in c[2]})
    print(f"Downloading monthly prices for {len(all_t)} tickers…", flush=True)
    px = prices(all_t)
    print("Querying SEC EDGAR full-text search (monthly counts since 2019, cached)…", flush=True)
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        results = list(ex.map(lambda c: analyse(c, px), CASES))
    out = []
    for name, terms, sig, recent, base, s, rows in results:
        print(f"\n=== {name}  terms={', '.join(terms)}")
        yearly = s.groupby(s.index.year).sum().astype(int)
        print("  filings/yr: " + "  ".join(f"{y}:{v}" for y, v in yearly.items()))
        print(f"  first signal: {sig}  (3m mentions {recent} vs base {base})" if sig else "  first signal: never fired")
        for r in rows:
            lead = r.get("lead_months")
            lead_s = (f"lead {lead:+d}m" if lead is not None else "")
            print(f"   {r['ticker']:<10} hot={r['hot']:<11} {lead_s:<10} "
                  f"signal->peak x{r.get('peak_after_signal_x', '-')}  signal->+12m x{r.get('12m_after_signal_x', '-')}  "
                  f"signal->now x{r.get('now_vs_signal_x', '-')}  | hot->peak x{r.get('peak_after_hot_x', '-')}")
            out.append(r)
    pd.DataFrame(out).to_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "backtest_results.csv"), index=False)


if __name__ == "__main__":
    main()
