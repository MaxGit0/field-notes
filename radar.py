"""
Early radar: find needs BEFORE they are hot.

1. Needs graph (needs.json): driver -> what it needs -> what that needs.
   Each need is scored on how fast companies start mentioning it in SEC filings
   (the signal tested in backtest.py: last 3 months vs the 12 months before).
2. New-term discovery: candidate technical terms are harvested from fresh
   industry/tech headlines, then checked in SEC filings. A term companies barely
   mentioned last year but mention a lot now = something new that is being
   adopted -> look at what it needs.
3. Companies: who mentions a need in filings now, and who started only recently.
"""
import concurrent.futures as cf
import json
import os
import re
from collections import Counter
from datetime import date, timedelta

import pandas as pd

from edgar import OPERATING_FORMS, parse_entity, search

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_RECENT, ACCEL = 6, 3.0  # same thresholds as backtest.py


# ------------------------------------------------------------ term signal ---

def _windows():
    today = date.today()
    r0 = today - timedelta(days=91)
    b0 = r0 - timedelta(days=365)
    return (r0, today), (b0, r0 - timedelta(days=1))


def _quarters(n=8):
    q = pd.Period(date.today(), "Q")
    return [(str(p), p.start_time.date(), p.end_time.date()) for p in [q - i for i in range(n, 0, -1)]]


def build_queries(terms, context=None):
    """Few EDGAR queries for a need. Plain single phrases are OR-ed into one query
    (EDGAR supports OR, not parentheses); co-mention adds the driver's context word."""
    if context:
        return [f"{t} {context}" for t in terms]
    single = [t for t in terms if t.count('"') == 2 and t.startswith('"') and t.endswith('"')]
    multi = [t for t in terms if t not in single]
    return ([" OR ".join(single)] if single else []) + multi


def history(queries, n=8):
    """Mentions per calendar quarter (past quarters are cached forever)."""
    return [sum(search(q, a, b)["total"] for q in queries) for _, a, b in _quarters(n)]


def term_signal(terms, history=False, entities=True):
    """Rolling signal + entities for a list of EDGAR queries (summed)."""
    (ra, rb), (ba, bb) = _windows()
    recent = base_y = 0
    rec_ent, base_ent, names = Counter(), Counter(), {}
    for t in terms:
        # counts over all filings (what the backtest measured)
        recent += search(t, ra, rb, ttl_days=0.5)["total"]
        base_y += search(t, ba, bb, ttl_days=7)["total"]
        if not entities:
            continue
        # companies only from operating-company filings (no SPAC / IPO paperwork)
        r = search(t, ra, rb, ttl_days=0.5, forms=OPERATING_FORMS)
        b = search(t, ba, bb, ttl_days=7, forms=OPERATING_FORMS)
        for key, n in r["entities"]:
            nm, tk = parse_entity(key)
            if tk:
                rec_ent[tk] += n
                names[tk] = nm
        for key, n in b["entities"]:
            nm, tk = parse_entity(key)
            if tk:
                base_ent[tk] += n
    base = base_y / 4.0
    accel = recent / max(base, 1.0)
    fired = bool(recent >= MIN_RECENT and accel >= ACCEL)
    building = (not fired) and recent >= 3 and accel >= 1.8
    hist = globals()["history"](terms) if history else []
    ments = [{"ticker": tk, "name": names.get(tk, tk), "mentions": n, "new": base_ent.get(tk, 0) == 0}
             for tk, n in rec_ent.most_common(40)]  # all of them feed the niche baskets (small caps mention less often)
    return {"recent3m": int(recent), "base3m": round(base, 1), "accel": round(accel, 2),
            "fired": fired, "building": building, "history": hist, "mentioners": ments}


# ----------------------------------------------------------- needs graph ---

def flatten(drivers):
    out = []

    def walk(node, driver, context, path):
        out.append({**{k: v for k, v in node.items() if k != "needs"}, "driver": driver,
                    "context": context, "path": path + [node["need"]]})
        for ch in node.get("needs", []):
            walk(ch, driver, context, path + [node["need"]])

    for d in drivers:
        for n in d["needs"]:
            walk(n, d["driver"], d.get("context", []), [])
    return out


def early_score(n):
    stage = "building" if n["building"] else ("fired" if n["fired"] else "quiet")
    n["stage"] = stage
    layer_bonus = {1: 0.0, 2: 0.6, 3: 1.2}.get(n.get("layer", 1), 0.0)
    low_base = 1.0 if n["base3m"] < 10 else (0.5 if n["base3m"] < 40 else 0.0)
    n["early_score"] = round(min(n["accel"], 6) + layer_bonus + low_base
                             + {"building": 1.0, "fired": 0.8}.get(stage, 0), 2)
    return n


def score_needs(needs_path):
    with open(needs_path) as f:
        drivers = json.load(f)["drivers"]
    nodes = flatten(drivers)
    def both(n):
        pq = build_queries(n["terms"])
        plain = term_signal(pq)
        ctx = n.get("context") or []
        if not ctx:
            return {**plain, "signal_type": "plain", "queries": pq}
        cq = build_queries(n["terms"], ctx[0])
        co = term_signal(cq)
        # co-mention (need + driver in the same filing) catches needs whose words were already common
        def strength(x):
            return (x["fired"], x["building"], min(x["accel"], 10) if x["recent3m"] >= 3 else 0)
        best = co if strength(co) > strength(plain) else plain
        best = dict(best)
        best["signal_type"] = "with driver" if best is co else "plain"
        best["queries"] = cq if best is co else pq
        best["mentioners"] = co["mentioners"] or plain["mentioners"]
        return best

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        sigs = list(ex.map(both, nodes))
    scored = [early_score({**n, **s}) for n, s in zip(nodes, sigs)]
    scored.sort(key=lambda n: -n["early_score"])
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        hists = list(ex.map(lambda n: history(n["queries"]), scored[:15]))
    for n, h in zip(scored, hists):
        n["history"] = h
    return scored


# ------------------------------------------------------ term discovery ---

ADOPTION_QUERIES = [
    '"next-generation" (chip OR network OR power OR battery OR material)',
    '"mass production" technology', '"production ramp"', '"capacity expansion" orders',
    '"design win"', '"first commercial"', '"breakthrough" manufacturing',
    '"supply chain" (AI OR "data center" OR defense OR robotics)', '"new standard" industry',
    '"orders surge"', '"record backlog"', '"qualification" supplier', '"adoption" accelerates technology',
]

TECH_STOP = set("""the a an and or of in on for to with by from at as is are was were be been its it this that new
next first says say said will could may might would can than more most less over after into up down out amid
year years quarter month week day today report reports stock stocks shares share price prices market markets
company companies inc corp ltd group global world industry business ceo deal deals record growth sales revenue
how why what who when where top best big biggest major key plan plans set sets launch launches unveils unveiled
announces announced expands expand expansion production mass ramp orders order backlog breakthrough adoption
standard supply chain commercial generation next-generation design win qualification supplier suppliers surge
billion million percent us u.s china chinese japan korea taiwan europe european india via amid while about""".split())


EVENT = re.compile(r"(19|20)\d\d|q[1-4]|h[12]|fy\d*|ces|mwc|computex|earnings|results|guidance|outlook|"
                   r"conference|summit|expo|show|ipo|dividend|buyback|week|quarterly|annual|analyst|rating|upgrade|downgrade|"
                   r"stock|shares|etf|fund|index|nasdaq|nyse|investors?|price|target")


def harvest_terms(fetch_news, days=14, max_terms=120):
    from scanner import dedupe  # local import to avoid cycle at module load
    items = []
    for q in ADOPTION_QUERIES:
        items += fetch_news(q, days)
    items = dedupe(items)
    c = Counter()
    for it in items:
        words = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\.]*", it["title"])
        low = [w.lower().strip(".") for w in words]
        # Proper nouns (Ather Energy, Agility Robotics) are names, not technologies
        proper = [len(w) > 1 and w[0].isupper() and w[1:].islower() and i > 0 for i, w in enumerate(words)]
        seen = set()
        for n in (2, 3):
            for i in range(len(low) - n + 1):
                g = low[i:i + n]
                if g[0] in TECH_STOP or g[-1] in TECH_STOP or any(w.isdigit() and len(w) < 3 for w in g):
                    continue
                if sum(w in TECH_STOP for w in g) > (n - 2):
                    continue
                if all(proper[i:i + n]) or any(EVENT.fullmatch(w) for w in g):
                    continue
                ph = " ".join(g)
                if ph not in seen:
                    seen.add(ph)
                    c[ph] += 1
    return [p for p, k in c.most_common(max_terms * 2) if k >= 2][:max_terms], len(items)


def discover_terms(fetch_news, max_terms=90):
    cands, n_items = harvest_terms(fetch_news, max_terms=max_terms)

    def sig(p):
        quick = term_signal([f'"{p}"'], entities=False)
        if quick["recent3m"] < 5 or quick["accel"] < 2.0 or quick["recent3m"] >= 5000:
            return p, quick
        return p, term_signal([f'"{p}"'])

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(sig, cands))
    from scanner import yahoo_search
    out = []
    for p, s in res:
        if s["recent3m"] < 5 or s["accel"] < 2.0 or len(s.get("mentioners", [])) < 2:
            continue
        if re.search(r"\bs\b", p):  # possessive fragments like "hynix s"
            continue
        # a term that is a listed company's name is not a technology
        if any(p in (q.get("name") or "").lower() for q in yahoo_search(p)):
            continue
        out.append({"term": p, **s, "new": s["base3m"] < 3})
    out.sort(key=lambda r: -(min(r["accel"], 10) + (2 if r["new"] else 0)))
    # history only for the ones we show
    for r in out[:10]:
        r["history"] = history([f'"{r["term"]}"'])
    return out[:20], len(cands), n_items
