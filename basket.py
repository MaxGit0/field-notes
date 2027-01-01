#!/usr/bin/env python3
"""
Niche DCA baskets: the strategy that held up best in niche_select.py.

When a need's filing signal fires, the niche = supplier companies (manufacturing,
mining, chemicals, construction/engineering, wholesale of components) that
mention the need in their filings, plus the hand-picked global tickers in
needs.json. Don't try to guess the single winner (no point-in-time score
could); own the niche equally, so the one that explodes is in the basket.

Plan (backtested 2020–2025, US-listed members, see NOTES.md):
  months 0..START-1 after the signal  -> wait (let the first hype cool)
  months START..START+DCA-1            -> buy equal amounts every month
  until START+HOLD                      -> hold, then review / take profit
Result in the backtest (START=6, DCA=12, value 36 months after the first buy):
  average +118%, median +110% per niche vs +47% for DCA into the S&P 500.
"""
import csv
import os
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(HERE, "history", "baskets.csv")
DEFAULT = {"start_lag": 6, "dca_months": 12, "hold_months": 36, "members": "suppliers, else telecom/software"}

# SEC industry codes of companies that SUPPLY physical bottlenecks
SUPPLIER_SIC = [(1000, 1499), (1600, 1799), (2800, 2899), (3000, 3099), (3200, 3599), (3600, 3699),
                (3700, 3799), (3800, 3899), (5000, 5099), (8700, 8711)]
EXCLUDE_SIC = [(2830, 2836)]  # pharma


# Wider member sets tested in backtest_portfolio.py --compare (params.json["basket"]["members"] picks one)
TELECOM = [(4800, 4899)]          # satellite / network operators (e.g. AST SpaceMobile)
SOFTWARE = [(7370, 7379)]         # software & IT (e.g. IonQ, cybersecurity)
SERVICES = [(7380, 7389), (8711, 8748)]  # engineering / technical services
NOT_SUPPLY = [(4900, 4991), (6000, 6799), (2830, 2836), (8000, 8099)]  # utilities, finance/REIT, pharma, health services
MEMBER_SETS = {
    "suppliers": lambda s: is_supplier_sic(s),
    "suppliers+telecom": lambda s: is_supplier_sic(s) or _inr(s, TELECOM),
    "suppliers+software": lambda s: is_supplier_sic(s) or _inr(s, SOFTWARE),
    "suppliers+telecom+software": lambda s: is_supplier_sic(s) or _inr(s, TELECOM + SOFTWARE),
    "suppliers+telecom+software+services": lambda s: is_supplier_sic(s) or _inr(s, TELECOM + SOFTWARE + SERVICES),
    "all except utilities/finance/pharma": lambda s: bool(s) and not _inr(s, NOT_SUPPLY),
    "all": lambda s: True,
}
FALLBACK = "suppliers, else telecom/software"  # handled per niche in build() / backtest_portfolio.run()


def _inr(sic, ranges):
    return bool(sic) and any(a <= sic <= b for a, b in ranges)


def member_ok(sic, members="suppliers"):
    return bool(MEMBER_SETS.get(members, MEMBER_SETS["suppliers"])(sic))


def is_supplier_sic(sic):
    if not sic:
        return None
    if any(a <= sic <= b for a, b in EXCLUDE_SIC):
        return False
    return any(a <= sic <= b for a, b in SUPPLIER_SIC)


def fire_month(queries, lookback_m=36):
    """Month the need's current signal episode first fired (within the last `lookback_m` months), else None."""
    from backtest import first_signal
    from edgar import monthly_counts
    today = pd.Timestamp(date.today())
    start = (today - pd.DateOffset(months=lookback_m + 16)).date().replace(day=1)
    end = (today.replace(day=1) - pd.Timedelta(days=1)).date()
    tot = None
    for q in queries:
        s = monthly_counts(q, start, end)
        tot = s if tot is None else tot.add(s, fill_value=0)
    after = str(pd.Period(today, "M") - lookback_m)
    sig, _, _ = first_signal(tot, after=after)
    return sig


def phase(months, cfg):
    s, d, h = cfg["start_lag"], cfg["dca_months"], cfg["hold_months"]
    if months < s:
        return "wait", f"DCA starts in {s - months} month(s)"
    if months < s + d:
        return "DCA", f"buy month {months - s + 1} of {d}"
    if months < s + h:
        return "hold", f"hold until month {s + h} ({s + h - months} to go)"
    return "review", "cycle done: review / take profit"


def build(needs_rows, cfg=None):
    """Baskets for needs whose signal fired in the last 36+6 months."""
    import concurrent.futures as cf

    import expand
    import quality
    cfg = {**DEFAULT, **(cfg or {})}
    fired = list(needs_rows)  # a need that fired 2 years ago may be quiet now but still in its hold phase
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        sigs = list(ex.map(lambda n: fire_month(n["queries"], cfg["start_lag"] + cfg["hold_months"]), fired))
    ciks = quality.cik_map()
    out = []
    for n, sig in zip(fired, sigs):
        if sig is None:
            continue
        months = (pd.Period(date.today(), "M") - sig).n
        ph, note = phase(months, cfg)
        members, dropped = [], []
        for t in n.get("tickers", []):
            members.append({"symbol": t, "src": "curated"})
        rule = cfg.get("members", DEFAULT["members"])
        cand = []
        for m in n.get("mentioners", []):
            t = m["ticker"]
            if any(x["symbol"] == t for x in members):
                continue
            cik = ciks.get(t.upper().replace(".", "-"))
            cand.append((t, m, expand.sic_of(str(cik)) if cik else None))
        if rule == FALLBACK:
            # manufacturers if the niche has any; otherwise widen to telecom/software (satellite, quantum, AI niches)
            has_sup = any(sic and member_ok(sic, "suppliers") for _, _, sic in cand)
            rule = "suppliers" if has_sup else "suppliers+telecom+software"
        for t, m, sic in cand:
            if sic is not None and not member_ok(sic, rule):
                dropped.append(t)
                continue
            members.append({"symbol": t, "src": "filings" + ("★" if m.get("new") else "")})
        out.append({"need": n["need"], "driver": n["driver"], "path": n["path"], "signal": str(sig),
                    "months": months, "phase": ph, "note": note, "members": members, "dropped": dropped,
                    "accel": n.get("accel"), "stage": n["stage"]})
    order = {"DCA": 0, "wait": 1, "hold": 2, "review": 3}
    out.sort(key=lambda b: (order[b["phase"]], b["months"]))
    # one basket per niche: near-duplicate needs (same signal month and members) collapse
    seen, uniq = set(), []
    for b in out:
        k = (b["need"].split(" +")[0], b["signal"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(b)
    return uniq


def record(baskets):
    os.makedirs(os.path.dirname(HIST), exist_ok=True)
    new = not os.path.exists(HIST)
    today = str(date.today())
    with open(HIST, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "need", "signal", "months", "phase", "members"])
        for b in baskets:
            if b["phase"] == "DCA":
                w.writerow([today, b["need"], b["signal"], b["months"], b["phase"],
                            " ".join(m["symbol"] for m in b["members"])])
