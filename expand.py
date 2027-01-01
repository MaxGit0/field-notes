#!/usr/bin/env python3
"""
Automatic "what does it need?" expansion from company filings (free, no LLM).

For a new thing X (e.g. "generative AI"):
  1. pull recent SEC filings that mention X (one per company)
  2. in sentences about X, extract what companies say is needed / in demand /
     short / being built: "demand for Y", "Y to support X", "capacity for Y"…
  3. keep needs that several different companies mention, and check that
     filings mentioning Y together with X are accelerating
  4. repeat for the top needs -> level 2 (what the need needs)

Usage:
  python expand.py "generative AI" --asof 2023-06-30     # point-in-time test
  python expand.py "humanoid robots"                     # today
"""
import argparse
import concurrent.futures as cf
import os
import math
import re
import sys
import time
import urllib.parse
from collections import defaultdict
from datetime import date, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from edgar import HEADERS, OPERATING_FORMS, _throttle, parse_entity, search  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DOC_CACHE = os.path.join(HERE, ".cache", "docs")

LEAD = (r"(?:demand for|need for|needs for|requires?|requiring|supply of|shortage of|shortages of|capacity for|"
        r"capacity of|investments? in|build-?out of|buildout of|deployment of|orders for|constraints? (?:in|on)|"
        r"lead times for|spending on|purchases of|procurement of|availability of)")
ADJ = r"(?:our |the |more |additional |new |advanced |high-performance |next-generation |critical |key |sufficient )*"
PAT_AFTER = re.compile(LEAD + r"\s+" + ADJ + r"([a-z][a-z0-9\-/ ]{2,45})", re.I)
TAIL = r"(?:to support|to power|to enable|to meet|required for|needed for|necessary for|used (?:in|for)|optimized for|designed for|for)"

STOPW = set("""the a an our its their this that these those of in for to and or with by from on at as is are was were
be been we us company companies industry global overall general certain various other some any all such which
continued continue ongoing significant significantly increased increasing higher strong robust growing rapid
demand supply capacity customers customer products product solutions solution services service offerings offering
fiscal quarter year years period results revenue revenues growth market markets business operations new current
including include includes also well both each more most future potential applications application use uses
technology technologies capabilities capability opportunities opportunity workloads workload systems system
data information value approach ability efforts initiatives platform platforms environment environments
it them they he she you your i will would could may might can shall should there here than then""".split())


def search_hits(q, start, end, forms="8-K,10-Q,10-K,6-K,20-F", pages=3):
    out = []
    for page in range(pages):
        params = {"q": q, "dateRange": "custom", "startdt": str(start), "enddt": str(end), "forms": forms,
                  "from": page * 100}
        hits = None
        for attempt in range(4):
            _throttle()
            try:
                r = requests.get("https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode(params),
                                 headers=HEADERS, timeout=30)
                hits = r.json()["hits"]["hits"]
                break
            except Exception:
                time.sleep(2 + 3 * attempt)
        if hits is None:
            break
        for h in hits:
            src = h["_source"]
            adsh, _, fname = h["_id"].partition(":")
            cik = (src.get("ciks") or ["0"])[0].lstrip("0")
            out.append({"url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/{fname}",
                        "entity": (src.get("display_names") or [""])[0], "cik": cik})
        if len(hits) < 100:
            break
    return out


# Physical supply chain industries (SEC SIC codes): where bottlenecks live
SUPPLY_SIC = [(1000, 1499), (1600, 1799), (2800, 2899), (3000, 3099), (3200, 3299), (3300, 3399), (3400, 3599),
              (3600, 3699), (3700, 3799), (3800, 3899), (4900, 4991), (5000, 5099)]


def sic_of(cik):
    import json
    os.makedirs(os.path.join(HERE, ".cache", "sic"), exist_ok=True)
    p = os.path.join(HERE, ".cache", "sic", cik + ".txt")
    if os.path.exists(p):
        with open(p) as f:
            return int(f.read() or 0)
    _throttle()
    sic = None
    for attempt in range(3):
        try:
            r = requests.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", headers=HEADERS, timeout=30)
            sic = int(r.json().get("sic") or 0)
            break
        except Exception:
            time.sleep(2 + 2 * attempt)
    if sic is None:
        return 0  # don't cache failures
    with open(p, "w") as f:
        f.write(str(sic))
    return sic


def is_supplier(cik):
    s = sic_of(cik)
    return any(a <= s <= b for a, b in SUPPLY_SIC)


def fetch_text(url):
    os.makedirs(DOC_CACHE, exist_ok=True)
    p = os.path.join(DOC_CACHE, re.sub(r"\W", "_", url)[-150:])
    if os.path.exists(p):
        with open(p) as f:
            return f.read()
    _throttle()
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        t = re.sub(r"<[^>]+>", " ", r.text)
        t = re.sub(r"&#?\w+;", " ", t)
        t = re.sub(r"\s+", " ", t)[:600000]
    except Exception:
        t = ""
    with open(p, "w") as f:
        f.write(t)
    return t


def clean(ph, term):
    toks = [t.strip(".,;:()'\"").lower() for t in re.split(r"\s+", ph)]
    out = []
    for t in toks:  # stop at the first function word after content started
        if t in STOPW or not t:
            if out:
                break
            continue
        out.append(t)
        if len(out) == 3:
            break
    while out and out[-1] in STOPW:
        out.pop()
    p = " ".join(out)
    if len(p) < 3 or p in term.lower() or term.lower() in p or re.fullmatch(r"[\d\-/ ]+", p):
        return None
    return p


DEMAND_CUE = re.compile(r"demand|orders|shipments|backlog|capacity|ramp|growth|driven by|supply|shortage|constrain|"
                        r"build-?out|deploy|infrastructure|requires?|need", re.I)
WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-/]*")


def extract_needs(term, start, end, max_docs=60, suppliers_only=True):
    """Terms many different companies use in sentences that tie the new thing to demand."""
    hits = search_hits(f'"{term}"', start, end)
    first = {}
    for h in hits:  # one filing per company: count companies, not documents
        first.setdefault(h["cik"], h)
    if suppliers_only:
        ciks = list(first)
        with cf.ThreadPoolExecutor(max_workers=4) as ex:
            keep = dict(zip(ciks, ex.map(is_supplier, ciks)))
        docs = [h for c, h in first.items() if keep[c]][:max_docs]
    else:
        docs = list(first.values())[:max_docs]
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        texts = list(ex.map(lambda d: fetch_text(d["url"]), docs))
    t_re = re.compile(re.escape(term), re.I)
    term_words = set(term.lower().split())
    who, quote = defaultdict(set), {}
    for d, txt in zip(docs, texts):
        ent = parse_entity(d["entity"])
        label = ent[1] or ent[0][:25]
        for sent in re.split(r"(?<=[.;!?])\s+", txt):
            if len(sent) > 600 or not t_re.search(sent) or not DEMAND_CUE.search(sent):
                continue
            words = WORD.findall(sent)
            low = [w.lower() for w in words]
            grams = set()
            for n in (1, 2, 3):
                for i in range(len(low) - n + 1):
                    g = low[i:i + n]
                    if g[0] in STOPW or g[-1] in STOPW or any(w in term_words for w in g):
                        continue
                    if n == 1 and not (words[i].isupper() and 2 <= len(words[i]) <= 6):
                        continue  # single words only as acronyms: HBM, GPU, ASIC
                    if any(w in STOPW for w in g[1:-1]) or any(len(w) < 2 for w in g):
                        continue
                    grams.add(" ".join(g))
            for g in grams:
                who[g].add(label)
                quote.setdefault(g, (label, sent.strip()[:220]))
    return who, quote, len(docs)


def comention_signal(need, term, T):
    r0 = T - timedelta(days=91)
    b0 = r0 - timedelta(days=365)
    ttl_r = 3650 if T < date.today() else 0.5
    ttl_b = 3650 if T < date.today() else 7
    q = f'"{need}" "{term}"'
    r = search(q, r0, T, ttl_days=ttl_r)["total"]
    b = search(q, b0, r0 - timedelta(days=1), ttl_days=ttl_b)["total"] / 4.0
    return r, b, r / max(b, 1.0)


def term_accel(term, T):
    r0 = T - timedelta(days=91)
    b0 = r0 - timedelta(days=365)
    ttl = 3650 if T < date.today() else 0.5
    r = search(f'"{term}"', r0, T, ttl_days=ttl)["total"]
    b = search(f'"{term}"', b0, r0 - timedelta(days=1), ttl_days=ttl)["total"] / 4.0
    return r / max(b, 1.0)


def expand(term, T, top=8, min_companies=2, max_cands=45):
    who, quote, n_docs = extract_needs(term, T - timedelta(days=180), T)
    cands = sorted(who, key=lambda p: -len(who[p]))
    cands = [p for p in cands if len(who[p]) >= min_companies][:max_cands]
    base_accel = term_accel(term, T)
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        sigs = dict(zip(cands, ex.map(lambda p: comention_signal(p, term, T), cands)))
    rows = []
    for p in cands:
        r, b, a = sigs[p]
        lift = a / max(base_accel, 1.0)  # grows faster than the new thing itself = specifically tied to it
        rows.append({"need": p, "companies": sorted(who[p]), "n": len(who[p]), "co3m": r, "cobase": b,
                     "accel": a, "lift": lift, "quote": quote[p]})
    rows = [r for r in rows if r["co3m"] >= 3]
    rows.sort(key=lambda x: -(x["n"] ** 0.5 * min(x["lift"], 4)))
    return rows[:top], n_docs


def catalog_scan(term, T, days=180, top=12, exclude=()):
    """Which generic components are unusually tied to `term` in filings (point-in-time at T)?
    association = P(component | filing mentions term) / P(component | any filing)."""
    import json
    with open(os.path.join(HERE, "components.json")) as f:
        comps = [c for c in json.load(f)["components"] if c.lower() not in term.lower() and c not in exclude]
    a, b = T - timedelta(days=days), T
    ttl = 3650 if T < date.today() else 0.5
    n_term = search(f'"{term}"', a, b, ttl_days=ttl, forms=OPERATING_FORMS)["total"]
    n_all = search('"revenue"', a, b, ttl_days=ttl, forms=OPERATING_FORMS)["total"]  # proxy for total filing volume
    if n_term < 10 or n_all == 0:
        return [], n_term

    def one(c):
        co = search(f'"{c}" "{term}"', a, b, ttl_days=ttl, forms=OPERATING_FORMS)
        alone = search(f'"{c}"', a, b, ttl_days=max(ttl, 7), forms=OPERATING_FORMS)["total"]
        return c, co, alone

    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(one, comps))
    rows = []
    for c, co, alone in res:
        k = co["total"]
        if k < 3 or alone == 0:
            continue
        assoc = (k / n_term) / (alone / n_all)
        ents = [parse_entity(e)[1] or parse_entity(e)[0][:20] for e, _ in co["entities"][:8]]
        rows.append({"need": c, "co": k, "assoc": assoc, "share": k / n_term, "companies": ents,
                     "score": math.log1p(k) * math.log(max(assoc, 1.0))})
    rows.sort(key=lambda r: -r["score"])
    return rows[:top], n_term


def tree(term, T, depth=2, top1=8, top2=4, expand_n=3):
    lvl1, n = catalog_scan(term, T, top=top1)
    out = {"term": term, "filings": n, "needs": []}
    for i, r in enumerate(lvl1):
        node = dict(r)
        if depth >= 2 and i < expand_n:
            node["needs"], _ = catalog_scan(r["need"], T, top=top2, exclude=(term,))
        out["needs"].append(node)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("term")
    ap.add_argument("--asof", default=str(date.today()))
    ap.add_argument("--depth", type=int, default=2)
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--text", action="store_true", help="use filing-text extraction instead of the component catalog")
    a = ap.parse_args()
    T = date.fromisoformat(a.asof)
    if not a.text:
        t = tree(a.term, T, depth=a.depth, top1=a.top)
        print(f"\n{a.term!r} as of {T}: {t['filings']} filings in the prior 6 months\n")
        for r in t["needs"]:
            print(f"L1  {r['need']:<26} tie x{r['assoc']:<6.1f} {r['co']:>5} filings  {', '.join(r['companies'][:6])}")
            for x in r.get("needs", []):
                print(f"      L2  {x['need']:<24} tie x{x['assoc']:<6.1f} {x['co']:>5} filings  {', '.join(x['companies'][:5])}")
        return
    lvl1, n = expand(a.term, T, a.top)
    print(f"\n{a.term!r} as of {T}: read {n} filings (one per company)\n")
    for r in lvl1:
        print(f"L1  {r['need']:<32} {r['n']:>2} cos  co-mention 3m={r['co3m']:<4} x{r['accel']:<4.1f} lift {r['lift']:<4.1f} "
              f"{', '.join(r['companies'][:6])}")
    if a.depth >= 2:
        for r in lvl1[:4]:
            lvl2, n2 = expand(r["need"], T, 5)
            print(f"\n  {r['need']} needs ({n2} filings):")
            for x in lvl2:
                print(f"  L2  {x['need']:<30} {x['n']:>2} cos  x{x['accel']:<4.1f} lift {x['lift']:<4.1f} {', '.join(x['companies'][:6])}")


if __name__ == "__main__":
    main()
