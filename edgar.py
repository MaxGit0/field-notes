"""
Free SEC EDGAR full-text search helpers (filings since 2001, includes 8-K press
releases, 10-K/10-Q, and 6-K/20-F/40-F from foreign issuers listed in the US).
Rate limit: SEC allows ~10 requests/second; we stay well under it.
"""
import hashlib
import json
import os
import threading
import time
import urllib.parse
from datetime import date

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "edgar")
# SEC asks automated clients to identify themselves; a generic tool name is used here.
HEADERS = {"User-Agent": "bottleneck-scanner research-tool (open source)"}
URL = "https://efts.sec.gov/LATEST/search-index"

_lock = threading.Lock()
_last = [0.0]


def _throttle(min_gap=0.15):
    with _lock:
        wait = _last[0] + min_gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()


OPERATING_FORMS = "8-K,10-K,10-Q,6-K,20-F,40-F"  # excludes SPAC/IPO paperwork (S-1, S-4, 424B…)


def search(q, start, end, ttl_days=None, forms=None):
    """Raw EDGAR FTS query. Past windows are cached forever, current ones for 12h."""
    key = f"{q}|{start}|{end}" + (f"|{forms}" if forms else "")
    path = os.path.join(CACHE, hashlib.sha1(key.encode()).hexdigest() + ".json")
    if ttl_days is None:
        ttl_days = 3650 if end < date.today().replace(day=1) else 0.5
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl_days * 86400:
        with open(path) as f:
            return json.load(f)
    params = {"q": q, "dateRange": "custom", "startdt": str(start), "enddt": str(end)}
    if forms:
        params["forms"] = forms
    data = None
    for attempt in range(5):
        _throttle()
        try:
            r = requests.get(URL + "?" + urllib.parse.urlencode(params), headers=HEADERS, timeout=30)
            if r.status_code in (429, 503):
                time.sleep(2 + 3 * attempt)
                continue
            r.raise_for_status()
            j = r.json()
            data = {
                "total": j["hits"]["total"]["value"],
                "entities": [(b["key"], b["doc_count"]) for b in
                             j.get("aggregations", {}).get("entity_filter", {}).get("buckets", [])],
            }
            break
        except Exception:
            time.sleep(0.5 + attempt)  # SEC returns random 500s: quick retry
    if data is None:
        return {"total": 0, "entities": [], "error": True}
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f)
    return data


def month_ranges(start, end=None):
    end = end or date.today()
    p = pd.Period(start, "M")
    last = pd.Period(end, "M")
    while p <= last:
        yield p, p.start_time.date(), min(p.end_time.date(), end)
        p += 1


def monthly_counts(q, start, end=None):
    vals = {}
    for p, a, b in month_ranges(start, end):
        vals[p] = search(q, a, b)["total"]
    return pd.Series(vals, dtype=float)


def parse_entity(key):
    """'COHERENT CORP.  (COHR)  (CIK 0000820318)' -> ('COHERENT CORP.', 'COHR')"""
    parts = [x.strip() for x in key.split("(")]
    name = parts[0].strip()
    ticker = None
    for x in parts[1:]:
        x = x.rstrip(")").strip()
        if x and not x.startswith("CIK"):
            ticker = x.split(",")[0].strip()
            break
    return name, ticker
