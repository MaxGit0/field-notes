#!/usr/bin/env python3
"""
Blind test: would the tool have spotted NEW sectors nobody had told it about?

For each past date T it uses only information available at T:
  1. harvest candidate terms from generic "adoption" headlines in the 45 days
     before T (no hand-picked themes; Google News after:/before: operators)
  2. measure each term in SEC filings: last 3 months before T vs the 12 months before that
  3. rank by acceleration; show what it would have flagged

Usage: python blind_test.py [YYYY-MM-DD ...]
"""
import concurrent.futures as cf
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from edgar import parse_entity, search  # noqa: E402
from radar import ADOPTION_QUERIES, EVENT, TECH_STOP  # noqa: E402
from scanner import UA, cache_get, cache_set, dedupe, yahoo_search  # noqa: E402

EXTRA_QUERIES = ['"new technology"', '"startup raises"', '"demand for"', '"invests in"', '"partnership" technology',
                 '"pilot" deployment', '"emerging" technology']


def news_range(query, start, end):
    q = f"{query} after:{start} before:{end}"
    key = "newsr:" + q
    c = cache_get(key, 24 * 365)
    if c is not None:
        return c
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    items = []
    try:
        r = requests.get(url, headers=UA, timeout=20)
        for it in ET.fromstring(r.content).iter("item"):
            t = (it.findtext("title") or "").strip()
            src = (it.findtext("source") or "").strip()
            if src and t.endswith(" - " + src):
                t = t[: -len(src) - 3]
            items.append({"title": t, "link": "", "source": src, "date": ""})
    except Exception:
        pass
    cache_set(key, items)
    return items


def harvest(T, days=45, max_terms=150):
    start = T - timedelta(days=days)
    items = []
    for q in ADOPTION_QUERIES + EXTRA_QUERIES:
        items += news_range(q, start, T)
    items = dedupe(items)
    c = Counter()
    for it in items:
        words = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\.]*", it["title"])
        low = [w.lower().strip(".") for w in words]
        seen = set()
        for n in (2, 3):
            for i in range(len(low) - n + 1):
                g = low[i:i + n]
                if g[0] in TECH_STOP or g[-1] in TECH_STOP or any(EVENT.fullmatch(w) for w in g):
                    continue
                if sum(w in TECH_STOP for w in g) > n - 2 or any(w.isdigit() and len(w) < 3 for w in g):
                    continue
                ph = " ".join(g)
                if ph not in seen:
                    seen.add(ph)
                    c[ph] += 1
    return [p for p, k in c.most_common(max_terms * 2) if k >= 2][:max_terms], len(items)


def signal_at(term, T):
    r0 = T - timedelta(days=91)
    b0 = r0 - timedelta(days=365)
    r = search(f'"{term}"', r0, T, ttl_days=3650)
    if r["total"] < 5 or r["total"] >= 5000:  # EDGAR caps at 10k: generic words, not new tech
        return None
    b = search(f'"{term}"', b0, r0 - timedelta(days=1), ttl_days=3650)
    base = b["total"] / 4.0
    ents = [parse_entity(k)[1] for k, _ in r["entities"]]
    return {"term": term, "recent3m": r["total"], "base3m": base, "accel": r["total"] / max(base, 1.0),
            "companies": [e for e in ents if e][:6]}


def run(T):
    cands, n = harvest(T)
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        res = [x for x in ex.map(lambda p: signal_at(p, T), cands) if x]
    res = [x for x in res if x["accel"] >= 2.0 and len(x["companies"]) >= 2 and not re.search(r"\bs\b", x["term"])]
    res = [x for x in res if not any(x["term"] in (q.get("name") or "").lower() for q in yahoo_search(x["term"]))]
    res.sort(key=lambda x: -x["accel"])
    return T, n, len(cands), res[:15]


def main():
    dates = [date.fromisoformat(a) for a in sys.argv[1:]] or [
        date(2021, 6, 30), date(2022, 12, 31), date(2023, 6, 30), date(2023, 12, 31), date(2024, 12, 31), date(2025, 6, 30)]
    for T in dates:
        T, n, nc, res = run(T)
        print(f"\n=== As of {T}: {n} headlines -> {nc} candidate terms -> flagged (filings 3m vs prior 12m)")
        for x in res:
            print(f"  {x['term'][:36]:<36} x{x['accel']:<5.1f} 3m={x['recent3m']:<5} base={x['base3m']:<7.1f} {', '.join(x['companies'][:5])}")


if __name__ == "__main__":
    main()
