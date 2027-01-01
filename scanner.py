#!/usr/bin/env python3
"""
Bottleneck Scanner — finds emerging supply bottlenecks / niches from free news
data, then lists listed companies (US / EU / Asia) that fit them, with price
momentum and "confirmation" signals such as partnerships with big players.

Free data only:
  * Google News RSS   -> bottleneck headlines, theme news momentum, catalysts
  * Yahoo Finance     -> prices, volume, market cap, ticker lookup (yfinance)

Usage:
  python scanner.py                # full scan, writes report to ./reports/
  python scanner.py --quick        # skip per-company catalyst news (faster)
  python scanner.py --region EU    # only show EU candidates
  python scanner.py --open         # open the HTML report when done

Not investment advice. Signals are heuristics meant to shortlist names for
your own research.
"""
import argparse
import concurrent.futures as cf
import csv
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.parse
import warnings
import webbrowser
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

warnings.filterwarnings("ignore")

import requests  # noqa: E402

try:
    import yfinance as yf  # noqa: E402
    import pandas as pd  # noqa: E402
except ImportError:
    sys.exit("Missing deps. Run: pip install -r requirements.txt")

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, ".cache")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) bottleneck-scanner/1.0"}

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SIGNAL_WORDS = ('(shortage OR shortages OR bottleneck OR "supply crunch" OR "sold out" '
                'OR "lead times" OR "capacity constraints" OR "supply deficit" OR "demand outstrips")')

SECTOR_CONTEXTS = [
    "AI", "\"data center\"", "semiconductor", "chip", "power grid", "energy",
    "defense", "materials", "metals", "cybersecurity", "space", "robotics",
    "automotive", "biotech OR pharma", "telecom OR network", "manufacturing",
]

BIG_PARTNERS = [
    "nvidia", "microsoft", "google", "alphabet", "amazon", "aws", "meta", "apple",
    "openai", "anthropic", "xai", "oracle", "tesla", "spacex", "tsmc", "samsung",
    "broadcom", "amd", "intel corp", "qualcomm", "cisco", "ibm", "softbank", "coreweave",
    "lockheed", "raytheon", "rtx", "northrop", "boeing", "airbus", "general dynamics",
    "pentagon", "department of defense", "dod", "us army", "us navy", "us air force",
    "nato", "european commission", "siemens", "schneider", "hitachi", "toyota",
    "sk hynix", "foxconn", "hon hai", "arm holdings", "asml", "dell", "supermicro", "hpe",
]

CATALYST_WORDS = [
    "partnership", "partners with", "partner", "contract", "agreement", "order",
    "selected", "collaboration", "collaborate", "supply deal", "supplier", "stake",
    "investment", "invests", "awarded", "wins", "win", "deal", "joint venture",
    "qualif", "design win", "mou", "acquire", "acquisition", "backlog",
]

STOP = set("""a an the and or of in on for to with by from at as is are was were be been
its it this that these those amid over after before into up down out new says say said
will could may might would can than more most less least global world worldwide us u.s
uk eu china chinese japan europe european america american india amid due report reports
warning warns warn fears fear risk risks looming ongoing severe major huge big massive
growing worsening worst biggest record looms hits hit could cause causing caused amidst
supply supplies demand shortage shortages bottleneck bottlenecks crunch squeeze deficit
constraint constraints crisis lead times time sold capacity why how what who when where
amid industry market markets sector companies company firms firm prices price analysts
expected expects ahead years year month months week weeks day today latest first next
facing faces face police tech deepening persistent potential possible continued continue chronic
nationwide local regional massive acute urgent dire extreme ease easing eases end ending""".split())

GENERIC_PHRASES = {"global", "supply chain", "chain", "labor", "worker", "workers",
                   "talent", "housing", "skills", "staff", "staffing", "nurse",
                   "teacher", "driver", "truck driver", "doctor", "water", "food",
                   "egg", "eggs", "medicine", "drug", "drugs", "blood", "baby formula"}

NAME_STOP = set("""The A An And Or Of In On For To With By From At As Is Are AI US U.S. UK EU
China Chinese Japan Japanese Korea Korean Taiwan Europe European America American India
Asia Asian Germany German France French Data Center Centers Chip Chips Stock Stocks Shares
Why How What Who When Where New Says Report Reports Market Markets Global World Supply
Demand Shortage Bottleneck CEO CFO Inc Corp Ltd Group Holdings Top Best Buy Sell Here
This That These Those Q1 Q2 Q3 Q4 FY Wall Street Nasdaq NYSE Dow S&P Trump Biden Fed
Big Tech Energy Power Grid Defense Pentagon NATO Analysts Investors Earnings Price Prices
Is Could Will May Should Its It Their Our Your Why Breaking Update Exclusive Week Today
January February March April May June July August September October November December
Monday Tuesday Wednesday Thursday Friday Saturday Sunday Billion Million Record""".split())

FX_FALLBACK = {"USD": 1.0}

# Headlines about these are rarely investable bottlenecks -> ignored in discovery
NOISE = re.compile(r"\b(cuba|gaza|sudan|haiti|venezuela|yemen|north korea|hospital|patients?|blood|nurses?|"
                   r"doctors?|teachers?|schools?|students?|housing|rent|homeless|egg|eggs|baby|infant|"
                   r"medication|medicines?|drug shortage|vaccines?|organ|refugees?|famine|hunger|food bank|"
                   r"crew|pilots?|staffing|workers?|labou?r|football|soccer|nba|nfl|tickets?|concert)\b", re.I)

# ---------------------------------------------------------------------------
# Small helpers: cache, http
# ---------------------------------------------------------------------------


def _cache_path(key):
    h = hashlib.sha1(key.encode()).hexdigest()
    return os.path.join(CACHE_DIR, h + ".json")


def cache_get(key, ttl_hours):
    p = _cache_path(key)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) < ttl_hours * 3600:
        try:
            with open(p) as f:
                return json.load(f)
        except Exception:
            return None
    return None


def cache_set(key, value):
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(_cache_path(key), "w") as f:
        json.dump(value, f)


def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Google News RSS
# ---------------------------------------------------------------------------


def fetch_news(query, days, ttl_hours=6):
    """Return list of {title, source, link, date} for a Google News query."""
    q = f"{query} when:{days}d"
    key = "news:" + q
    cached = cache_get(key, ttl_hours)
    if cached is not None:
        return cached
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    items = []
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=20)
            if r.status_code == 429:
                time.sleep(3 * (attempt + 1))
                continue
            r.raise_for_status()
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                source = (it.findtext("source") or "").strip()
                if source and title.endswith(" - " + source):
                    title = title[: -len(source) - 3]
                d = it.findtext("pubDate")
                try:
                    iso = parsedate_to_datetime(d).astimezone(timezone.utc).isoformat() if d else ""
                except Exception:
                    iso = ""
                items.append({"title": title, "source": source,
                              "link": it.findtext("link") or "", "date": iso})
            break
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    cache_set(key, items)
    return items


def parallel_news(queries, days, workers=6):
    out = {}
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_news, q, days): q for q in queries}
        for f in cf.as_completed(futs):
            out[futs[f]] = f.result()
    return out


def dedupe(items):
    seen, out = set(), []
    for it in items:
        k = re.sub(r"\W+", " ", it["title"].lower()).strip()[:90]
        if k and k not in seen:
            seen.add(k)
            out.append(it)
    return out


# ---------------------------------------------------------------------------
# Step 1: discover emerging bottleneck phrases
# ---------------------------------------------------------------------------

KW = r"(shortages?|bottlenecks?|crunch|squeeze|deficit|scarcity|constraints?|sold[- ]out|lead[- ]times?|allocation)"
PAT_BEFORE = re.compile(r"([a-z0-9][a-z0-9\-\./+ ]{1,50}?)\s+" + KW + r"\b")
PAT_AFTER = re.compile(r"\b(?:shortages?|bottlenecks?|crunch|scarcity|squeeze)\s+(?:of|in|for|on)\s+([a-z0-9][a-z0-9\-\./+ ]{1,50})")
PAT_PRICE = re.compile(r"([a-z0-9][a-z0-9\-\./+ ]{1,40}?)\s+prices?\s+(?:soar|surge|spike|jump|skyrocket|double|triple|climb)")


def _clean_tokens(text):
    toks = [t.strip(".,:;'\"()[]!?-") for t in text.split()]
    # drop years / quarters so "2027 hbm" -> "hbm"
    return [t for t in toks if t and not re.fullmatch(r"(19|20)\d\d|q[1-4]|h[12]|\d+(\.\d+)?%?", t)]


def _tail_phrases(text, n=3):
    """Phrases made of the last 1..n meaningful tokens (the thing that is short)."""
    toks = _clean_tokens(text)
    # cut at a stopword boundary from the right
    tail = []
    for t in reversed(toks):
        if t in STOP or t.isdigit() and len(t) < 3:
            break
        tail.insert(0, t)
        if len(tail) >= n:
            break
    return [" ".join(tail[-k:]) for k in range(1, len(tail) + 1)]


def _head_phrases(text, n=3):
    toks = _clean_tokens(text)
    head = []
    for t in toks:
        if t in STOP:
            if head:
                break
            continue
        head.append(t)
        if len(head) >= n:
            break
    return [" ".join(head[:k]) for k in range(1, len(head) + 1)]


def extract_phrases(title):
    t = " " + title.lower().replace("’", "'") + " "
    t = re.sub(r"'s\b", "", t)
    found = set()
    for m in PAT_BEFORE.finditer(t):
        found.update(_tail_phrases(m.group(1)))
    for m in PAT_AFTER.finditer(t):
        found.update(_head_phrases(m.group(1)))
    for m in PAT_PRICE.finditer(t):
        found.update(_tail_phrases(m.group(1)))
    good = set()
    for p in found:
        if len(p) < 3 or p in GENERIC_PHRASES or p in STOP:
            continue
        if all(w in STOP for w in p.split()):
            continue
        good.add(p)
    return good


def discover_bottlenecks(recent_days=7, base_days=90, top=30):
    queries = [f"{SIGNAL_WORDS} {ctx}" for ctx in SECTOR_CONTEXTS] + [SIGNAL_WORDS]
    log(f"Discovery: {len(queries)} queries x 2 windows on Google News…")
    recent = parallel_news(queries, recent_days)
    base = parallel_news(queries, base_days)

    def collect(res):
        items = dedupe([it for v in res.values() for it in v])
        counts, examples = Counter(), defaultdict(list)
        for it in items:
            if NOISE.search(it["title"]):
                continue
            for p in extract_phrases(it["title"]):
                counts[p] += 1
                if len(examples[p]) < 4:
                    examples[p].append(it)
        return items, counts, examples

    r_items, r_counts, r_ex = collect(recent)
    b_items, b_counts, _ = collect(base)
    nr, nb = max(len(r_items), 1), max(len(b_items), 1)
    log(f"  {nr} recent headlines, {nb} baseline headlines")

    rows = []
    for p, c in r_counts.items():
        if c < 2 or (c < 3 and " " not in p):  # single words need more evidence
            continue
        bc = b_counts.get(p, 0)
        r_share, b_share = c / nr, bc / nb
        accel = r_share / (b_share + 0.5 / nb)
        score = math.log1p(c) * min(accel, 8.0)
        rows.append({"phrase": p, "recent": c, "baseline": bc,
                     "accel": round(accel, 2), "score": round(score, 3),
                     "new": bc <= 1, "examples": r_ex[p]})
    # prefer most specific phrase: drop sub-phrases whose count is mostly explained by a longer one
    rows.sort(key=lambda r: (-len(r["phrase"].split()), -r["recent"]))
    keep = []
    for r in rows:
        redundant = False
        for k in keep:
            if r["phrase"] in k["phrase"].split() or (" " + r["phrase"] + " ") in (" " + k["phrase"] + " "):
                if k["recent"] >= 0.6 * r["recent"]:
                    redundant = True
                    break
        if not redundant:
            keep.append(r)
    keep.sort(key=lambda r: -r["score"])
    return keep[:top], nr, nb


# ---------------------------------------------------------------------------
# Step 2: theme heat (news momentum)
# ---------------------------------------------------------------------------


def theme_query(theme):
    return "(" + " OR ".join(f'"{k}"' for k in theme["keywords"]) + ")"


def theme_news_heat(themes):
    qs = [theme_query(t) for t in themes]
    log(f"Theme news momentum for {len(themes)} themes…")
    r7 = parallel_news(qs, 7)
    r30 = parallel_news(qs, 30)
    out = {}
    for t, q in zip(themes, qs):
        a, b = len(dedupe(r7[q])), len(dedupe(r30[q]))
        # Google caps results at ~100, so use the 7d share of 30d volume
        ratio = (a / 7) / (max(b, 1) / 30)
        out[t["name"]] = {"news7": a, "news30": b, "news_accel": round(ratio, 2),
                          "headlines": dedupe(r7[q])[:5]}
    return out


def match_theme(phrase, themes):
    weak = {"ai", "data", "center", "new", "tech", "chip", "direct", "to"}
    words = set(w for w in re.split(r"[\s\-/]+", phrase) if w and w not in STOP and w not in weak)
    best, best_n = None, 0
    for t in themes:
        vocab = set()
        for k in t["keywords"] + [t["name"]]:
            vocab.update(w for w in re.split(r"[\s\-/,&]+", k.lower()) if w and w not in STOP and w not in weak)
        n = len(words & vocab)
        if n > best_n:
            best, best_n = t["name"], n
    return best


# ---------------------------------------------------------------------------
# Step 3: discover companies for unmapped niches
# ---------------------------------------------------------------------------

TICKER_IN_TEXT = re.compile(r"\((?:NASDAQ|NYSE(?: American)?|TSX(?:V)?|ASX|LSE|AIM|OTC\w*|Euronext|XETRA|TSE|KRX|TWSE)\s*:\s*([A-Z0-9\.\-]{1,8})\)", re.I)
CASHTAG = re.compile(r"\$([A-Z]{2,5})\b")
CAP_SEQ = re.compile(r"\b([A-Z][a-zA-Z0-9&\.\-]+(?:\s+[A-Z][a-zA-Z0-9&\.\-]+){0,2})\b")


def yahoo_search(name):
    key = "ysearch:" + name.lower()
    cached = cache_get(key, 24 * 14)
    if cached is not None:
        return cached
    res = []
    try:
        s = yf.Search(name, max_results=5, news_count=0)
        for q in s.quotes or []:
            if q.get("quoteType") == "EQUITY":
                res.append({"symbol": q.get("symbol"), "exchange": q.get("exchange"),
                            "name": q.get("shortname") or q.get("longname") or ""})
    except Exception:
        pass
    cache_set(key, res)
    return res


OTC_EXCH = {"PNK", "OTC", "OQB", "OQX", "OEM", "NCM"}


def best_listing(results, name):
    """Prefer primary listing over OTC ADR/foreign lines."""
    if not results:
        return None
    nm = name.lower().split()[0]
    cand = [r for r in results if nm in (r["name"] or "").lower()] or results[:1]
    prim = [r for r in cand if r["exchange"] not in OTC_EXCH]
    return (prim or cand)[0]


def discover_companies_for(phrase, max_names=8):
    items = dedupe(fetch_news(f'"{phrase}" (stock OR shares OR supplier OR maker OR orders)', 30)
                   + fetch_news(f'"{phrase}" shortage', 30))
    tickers, names = Counter(), Counter()
    for it in items:
        title = it["title"]
        for m in TICKER_IN_TEXT.finditer(title):
            tickers[m.group(1).upper()] += 2
        for m in CASHTAG.finditer(title):
            tickers[m.group(1)] += 1
        for m in CAP_SEQ.finditer(title):
            seq = m.group(1).strip(".-")
            words = seq.split()
            if all(w in NAME_STOP for w in words) or len(seq) < 3:
                continue
            words = [w for w in words if w not in NAME_STOP]
            if not words:
                continue
            seq = " ".join(words)
            if seq.lower() in phrase:
                continue
            names[seq] += 1
    found = {}
    for t, _ in tickers.most_common(5):
        found[t] = {"symbol": t, "name": t, "mentions": tickers[t], "via": "ticker in headline"}
    for nm, c in names.most_common(max_names * 2):
        if c < 2 or len(found) >= max_names:
            continue
        bl = best_listing(yahoo_search(nm), nm)
        if bl and bl["symbol"] not in found:
            found[bl["symbol"]] = {"symbol": bl["symbol"], "name": bl["name"], "mentions": c,
                                   "via": f'name "{nm}" in headlines'}
    return list(found.values()), items[:5]


# ---------------------------------------------------------------------------
# Step 4: market data
# ---------------------------------------------------------------------------


def region_of(sym):
    s = sym.upper()
    eu = (".PA", ".DE", ".AS", ".MI", ".ST", ".OL", ".CO", ".HE", ".SW", ".L", ".WA", ".BR",
          ".MC", ".LS", ".VI", ".IR", ".F")
    asia = (".T", ".KS", ".KQ", ".TW", ".TWO", ".SS", ".SZ", ".HK", ".AX", ".SI", ".NS", ".BO")
    if s.endswith(eu):
        return "EU"
    if s.endswith(asia):
        return "ASIA"
    if s.endswith((".TO", ".V")):
        return "US"  # North America
    return "US"


def get_info(sym):
    key = "info:" + sym
    cached = cache_get(key, 24)
    if cached is not None:
        return cached
    info = {}
    try:
        raw = yf.Ticker(sym).info or {}
        info = {k: raw.get(k) for k in ("shortName", "longName", "marketCap", "currency",
                                         "sector", "industry", "country", "exchange")}
    except Exception:
        pass
    if not info.get("marketCap"):
        try:
            fi = yf.Ticker(sym).fast_info
            info["marketCap"] = fi.get("marketCap")
            info["currency"] = info.get("currency") or fi.get("currency")
        except Exception:
            pass
    cache_set(key, info)
    return info


def fx_rates(currencies):
    rates = dict(FX_FALLBACK)
    need = sorted({c for c in currencies if c and c.upper() not in ("USD",)})
    pairs = {}
    for c in need:
        base = "GBP" if c in ("GBp", "GBX") else ("ILS" if c == "ILA" else c.upper())
        pairs[c] = f"{base}USD=X"
    if not pairs:
        return rates
    try:
        df = yf.download(sorted(set(pairs.values())), period="5d", progress=False,
                         auto_adjust=True, threads=True)["Close"]
        if isinstance(df, pd.Series):
            df = df.to_frame(list(pairs.values())[0])
        for c, p in pairs.items():
            if p in df:
                v = df[p].dropna()
                if len(v):
                    r = float(v.iloc[-1])
                    if c in ("GBp", "GBX", "ILA"):
                        r /= 100.0
                    rates[c] = r
    except Exception:
        pass
    return rates


def price_metrics(symbols):
    symbols = sorted(set(symbols))
    log(f"Downloading 1y prices for {len(symbols)} tickers…")
    data = yf.download(symbols + ["ACWI"], period="1y", progress=False, auto_adjust=True,
                       threads=True, group_by="column")
    close, vol = data["Close"], data["Volume"]
    bench = close["ACWI"].dropna()

    def ret(s, days):
        s = s.dropna()
        if len(s) < 5:
            return None
        idx = s.index[-1] - pd.Timedelta(days=days)
        past = s[s.index <= idx]
        if past.empty:
            return None
        return float(s.iloc[-1] / past.iloc[-1] - 1)

    b1m = ret(bench, 30) or 0.0
    out = {}
    for sym in symbols:
        if sym not in close:
            continue
        s, v = close[sym].dropna(), vol[sym].dropna()
        if len(s) < 30:
            continue
        last = float(s.iloc[-1])
        hi = float(s.max())
        v20 = float(v.tail(20).mean()) if len(v) else 0
        v90 = float(v.tail(90).mean()) if len(v) else 0
        ma50 = float(s.tail(50).mean())
        ma200 = float(s.tail(200).mean()) if len(s) >= 150 else None
        r1m = ret(s, 30)
        # entry timing (backtested in backtest_entry.py: "dip, then trend" was best)
        dd12 = float((s / s.cummax() - 1).min())
        ma200_series = s.rolling(200, min_periods=150).mean()
        ma200_now = ma200_series.iloc[-1]
        ma200_prev = ma200_series.iloc[-21] if len(s) > 21 else float("nan")
        trend_ok = bool(not pd.isna(ma200_now) and not pd.isna(ma200_prev) and last > ma200_now
                        and ma200_now > ma200_prev and last > ma50)
        dipped = dd12 <= -0.20
        entry = ("buy zone" if dipped and trend_ok else "dip, wait trend" if dipped
                 else "trend, no dip" if trend_ok else "wait")
        out[sym] = {
            "dd12": dd12, "trend_ok": trend_ok, "entry": entry,
            "price": last, "ret_1w": ret(s, 7), "ret_1m": r1m, "ret_3m": ret(s, 91),
            "ret_6m": ret(s, 182), "ret_1y": ret(s, 365),
            "rs_1m": (r1m - b1m) if r1m is not None else None,
            "vol_surge": (v20 / v90) if v90 else None,
            "from_high": last / hi - 1 if hi else None,
            "above_50d": last > ma50, "above_200d": (last > ma200) if ma200 else None,
            "spark": [round(float(x), 4) for x in s.iloc[::5].tail(52).tolist()],
            "last_date": str(s.index[-1].date()),
        }
    return out


# ---------------------------------------------------------------------------
# Step 5: catalysts (partnerships / contracts with big players)
# ---------------------------------------------------------------------------

SUFFIXES = re.compile(r"\b(inc|inc\.|corp|corp\.|corporation|co|co\.|ltd|ltd\.|limited|plc|ag|se|sa|s\.a\.|"
                      r"n\.v\.|nv|asa|ab|oyj|a/s|spa|s\.p\.a\.|holdings?|group|company|technologies|"
                      r"technology|incorporated|class [ab]|kgaa|& co)\b\.?", re.I)


def clean_name(name):
    n = SUFFIXES.sub("", name or "").replace(",", " ")
    n = re.sub(r"\s+", " ", n).strip(" .-&")
    return n


def catalyst_scan(sym, name):
    cname = clean_name(name)
    if len(cname) < 3:
        return {"partners": [], "catalysts": [], "news30": 0}
    q = f'"{cname}" (partnership OR contract OR agreement OR order OR selected OR collaboration OR supply OR stake OR awarded)'
    items = dedupe(fetch_news(q, 30))
    first = cname.lower().split()[0]
    partners, cats = Counter(), []
    for it in items:
        t = it["title"].lower()
        if first not in t:
            continue
        hit_p = [p for p in BIG_PARTNERS if re.search(r"\b" + re.escape(p) + r"\b", t) and p not in cname.lower()]
        hit_c = any(w in t for w in CATALYST_WORDS)
        if hit_p and hit_c:
            for p in hit_p:
                partners[p] += 1
        if hit_c and len(cats) < 4:
            cats.append({**it, "partners": hit_p})
    cats.sort(key=lambda c: (-len(c["partners"]), c["date"]), reverse=False)
    return {"partners": [p for p, _ in partners.most_common(5)], "catalysts": cats[:4],
            "news30": len(items)}


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def pct_rank(values):
    vals = sorted(v for v in values if v is not None)
    def f(v):
        if v is None or not vals:
            return 0.5
        lo = sum(1 for x in vals if x < v)
        return lo / max(len(vals) - 1, 1)
    return f


def score_companies(rows):
    r3 = pct_rank([r.get("ret_3m") for r in rows])
    r1 = pct_rank([r.get("rs_1m") for r in rows])
    vs = pct_rank([r.get("vol_surge") for r in rows])
    for r in rows:
        s = 30 * r3(r.get("ret_3m")) + 15 * r1(r.get("rs_1m")) + 15 * vs(r.get("vol_surge"))
        cap = r.get("mcap_usd") or 0
        if cap and cap < 2e9:
            s += 15
        elif cap and cap < 10e9:
            s += 8
        if r.get("partners"):
            s += 20 + 3 * min(len(r["partners"]), 3)
        elif r.get("catalysts"):
            s += 6
        s *= 0.85 + 0.15 * min(r.get("theme_heat", 1.0), 2.0)
        r["score"] = round(s, 1)
        r["stage"] = stage_label(r)
    return rows


def stage_label(r):
    cap = r.get("mcap_usd") or 0
    r6, r1, fh = r.get("ret_6m") or 0, r.get("ret_1m") or 0, r.get("from_high")
    vs = r.get("vol_surge") or 1
    if r6 > 1.5 and fh is not None and fh > -0.15:
        return "Extended"
    if r.get("partners") and r1 > 0:
        return "Confirmed"
    if (cap and cap < 5e9) and (vs > 1.4 or r1 > 0.1) and (fh is None or fh < -0.1):
        return "Early"
    if r.get("above_50d") and r1 > 0:
        return "Trending"
    return "Watch"


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def fmt_pct(v, extra=""):
    if v is None:
        return f'<td class="n {extra}" data-v="-999">–</td>'
    cls = "pos" if v > 0 else "neg"
    return f'<td class="n {cls} {extra}" data-v="{v:.4f}">{v*100:+.0f}%</td>'


def fmt_cap(v):
    if not v:
        return '<td class="n" data-v="0">–</td>'
    if v >= 1e12:
        s = f"${v/1e12:.1f}T"
    elif v >= 1e9:
        s = f"${v/1e9:.1f}B"
    else:
        s = f"${v/1e6:.0f}M"
    return f'<td class="n" data-v="{v:.0f}">{s}</td>'


def spark_svg(vals, w=90, h=22):
    if not vals or len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pts = " ".join(f"{i*(w/(len(vals)-1)):.1f},{h-2-(v-lo)/rng*(h-4):.1f}" for i, v in enumerate(vals))
    col = "var(--pos)" if vals[-1] >= vals[0] else "var(--neg)"
    return f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}"><polyline fill="none" stroke="{col}" stroke-width="1.5" points="{pts}"/></svg>'


def esc(s):
    return html.escape(str(s or ""))


def news_links(items, n=3):
    out = []
    for it in items[:n]:
        d = (it.get("date") or "")[:10]
        out.append(f'<a href="{esc(it["link"])}" target="_blank" rel="noopener">{esc(it["title"])}</a>'
                   f' <span class="muted">{esc(it.get("source"))} {d}</span>')
    return "<br>".join(out)


def verdict_html(q):
    if not q:
        return ""
    cls = {"BUY": "v-buy", "quality ok, wait entry": "v-ok"}.get(q["verdict"], "v-no")
    bits = []
    if q.get("rev_g") is not None:
        bits.append(f"rev {q['rev_g']*100:+.0f}%")
    if q.get("dil") is not None:
        bits.append(f"shares {q['dil']*100:+.0f}%")
    if q.get("ocf") is not None:
        bits.append("cash+" if q["ocf"] > 0 else "cash−")
    why = "; ".join(q.get("fails") or [])
    return (f'<div class="small {cls}" title="{esc(why)}">{esc(q["verdict"])}</div>'
            f'<div class="muted small">{esc(" · ".join(bits))}{(" — " + esc(why)) if why else ""}</div>')


def company_table(rows, show_theme=False):
    head = ("<tr><th>Score</th><th>Stage</th><th>Ticker</th><th>Name</th>"
            + ("<th>Theme</th>" if show_theme else "")
            + "<th class=hm>Region</th><th>Mkt cap</th><th class=hm>1W</th><th>1M</th><th>3M</th><th class=hm>6M</th>"
              "<th class=hm>Vol 20/90</th><th class=hm>From high</th><th class=hm>1Y</th><th>Partners / catalysts (30d)</th></tr>")
    body = []
    for r in rows:
        partners = ", ".join(r.get("partners") or [])
        cat = news_links(r.get("catalysts") or [], 2)
        body.append(
            f'<tr><td class="n" data-v="{r["score"]}"><b>{r["score"]:.0f}</b></td>'
            f'<td><span class="tag {r["stage"].lower()}">{r["stage"]}</span>'
            f'<div class="small entry-{r.get("entry", "wait").split(",")[0].replace(" ", "-")}">{esc(r.get("entry", ""))}</div>'
            f'{verdict_html(r.get("q"))}</td>'
            f'<td><a href="https://finance.yahoo.com/quote/{esc(r["symbol"])}" target="_blank" rel="noopener">{esc(r["symbol"])}</a></td>'
            f'<td>{esc(r.get("name"))}<div class="muted small">{r["region"]} · {esc(r.get("industry"))}</div></td>'
            + (f'<td class="small">{esc(r.get("theme"))}</td>' if show_theme else "")
            + f'<td class=hm>{r["region"]}</td>{fmt_cap(r.get("mcap_usd"))}'
            f'{fmt_pct(r.get("ret_1w"), "hm")}{fmt_pct(r.get("ret_1m"))}{fmt_pct(r.get("ret_3m"))}{fmt_pct(r.get("ret_6m"), "hm")}'
            f'<td class="n hm" data-v="{(r.get("vol_surge") or 0):.3f}">{(r.get("vol_surge") or 0):.2f}x</td>'
            f'{fmt_pct(r.get("from_high"), "hm")}<td class=hm>{spark_svg(r.get("spark"))}</td>'
            f'<td class="small">{("<b>🤝 " + esc(partners) + "</b><br>") if partners else ""}{cat}</td></tr>')
    return f'<table class="sortable">{head}{"".join(body)}</table>'


CSS = """
:root{--bg:#fbfbfa;--fg:#1d1d1f;--muted:#6b6b70;--line:#e4e4e2;--card:#fff;--pos:#14804a;--neg:#c0392b;--acc:#2f5bea}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--fg:#ececec;--muted:#9a9aa0;--line:#2c2c30;--card:#1c1c1f;--pos:#3ccf7d;--neg:#ff6b5e;--acc:#7c9bff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,Inter,Segoe UI,sans-serif}
main{max-width:1500px;margin:0 auto;padding:24px 16px 80px}h1{font-size:26px;margin:0 0 4px}h2{margin:36px 0 8px;font-size:19px}
h3{margin:22px 0 6px;font-size:16px}.muted{color:var(--muted)}.small{font-size:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:10px 0;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{position:sticky;top:0;background:var(--card);cursor:pointer;white-space:nowrap;font-weight:600}td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.pos{color:var(--pos)}.neg{color:var(--neg)}a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
.tag{display:inline-block;padding:1px 7px;border-radius:99px;font-size:11px;font-weight:600;border:1px solid var(--line)}
.tag.early{background:#e7f0ff;color:#1f4fd1}.tag.confirmed{background:#e3f6ea;color:#11703f}.tag.extended{background:#fdecea;color:#a3271b}
.tag.trending{background:#fff5dd;color:#8a5a00}.tag.building{background:#e7f0ff;color:#1f4fd1}.tag.fired{background:#e3f6ea;color:#11703f}.tag.quiet{color:var(--muted)}.entry-buy-zone{color:var(--pos);font-weight:700}.entry-dip{color:var(--acc)}.tag.watch{color:var(--muted)}.v-buy{color:var(--pos);font-weight:800}.v-ok{color:var(--acc);font-weight:600}.v-no{color:var(--muted)}.tag.new{background:#f3e8ff;color:#6b21a8}
@media (prefers-color-scheme:dark){.tag.early{background:#1d2b4d;color:#a9c1ff}.tag.confirmed{background:#173323;color:#8ee0b0}.tag.extended{background:#3b1d1a;color:#ffaaa0}.tag.trending{background:#3a2e12;color:#ffd27a}.tag.new{background:#2e1f45;color:#d7b5ff}}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px}
.bar{height:6px;background:var(--line);border-radius:3px;overflow:hidden}.bar>i{display:block;height:100%;background:var(--acc)}
details summary{cursor:pointer;font-weight:600}
@media (max-width:760px){.hm{display:none}main{padding:14px 10px 60px}h1{font-size:22px}table{font-size:12px}th,td{padding:5px 5px}.card{padding:10px}.grid{grid-template-columns:1fr}}
"""

JS = """
document.querySelectorAll('table.sortable').forEach(t=>{const hs=t.querySelectorAll('tr:first-child th');
hs.forEach((h,i)=>h.addEventListener('click',()=>{const rows=[...t.querySelectorAll('tr')].slice(1);const asc=h.dataset.asc!=='1';h.dataset.asc=asc?'1':'0';
rows.sort((a,b)=>{const A=a.children[i],B=b.children[i];const x=A.dataset.v??A.innerText,y=B.dataset.v??B.innerText;
const nx=parseFloat(x),ny=parseFloat(y);const c=(!isNaN(nx)&&!isNaN(ny))?nx-ny:String(x).localeCompare(String(y));return asc?c:-c});
rows.forEach(r=>t.appendChild(r))}))});
"""


SHELL = re.compile(r"acquisition|merger corp|\bspac\b|blank check|capital corp\b", re.I)


def early_candidates(needs_rows, by_sym, top=30):
    """Stocks tied to needs that are rising in filings, favouring ones that have NOT run yet."""
    best = {}
    for n in needs_rows:
        if n["stage"] == "quiet":
            continue
        new_m = {m["ticker"] for m in n["mentioners"] if m["new"]}
        cands = list(dict.fromkeys(n.get("tickers", []) + [m["ticker"] for m in n["mentioners"]][:6]))
        for s in cands:
            r = by_sym.get(s)
            if not r or SHELL.search(r.get("long_name") or r.get("name") or ""):
                continue
            e = n["early_score"] * 8
            cap = r.get("mcap_usd") or 0
            e += 12 if cap and cap < 2e9 else (6 if cap and cap < 10e9 else 0)
            r6 = r.get("ret_6m") or 0
            e -= 25 if r6 > 1.5 else (12 if r6 > 0.8 else 0)      # already ran: late
            e += 8 if (r.get("rs_1m") or 0) > 0 and r6 < 0.8 else 0  # turning up from a base
            e += 10 if r.get("partners") else 0
            e += 6 if s in new_m else 0
            e += 15 if r.get("entry") == "buy zone" else (5 if r.get("entry") == "dip, wait trend" else 0)
            need = " › ".join(n["path"]) + (" · new in filings" if s in new_m else "")
            if s not in best or e > best[s]["score"]:
                best[s] = {**r, "score": round(e, 1), "theme": need}
    return sorted(best.values(), key=lambda r: -r["score"])[:top]


def bars_svg(vals, w=80, h=22):
    if not vals:
        return ""
    m = max(vals) or 1
    bw = w / len(vals)
    rects = "".join(f'<rect x="{i*bw+1:.1f}" y="{h-(v/m)*(h-2):.1f}" width="{bw-2:.1f}" height="{(v/m)*(h-2):.1f}" fill="var(--acc)" opacity="{0.45+0.55*(i+1)/len(vals):.2f}"/>'
                    for i, v in enumerate(vals))
    return f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">{rects}</svg>'


def basket_html(baskets):
    import quality
    bc = quality.load_params().get("basket") or {"start_lag": 6, "dca_months": 12, "hold_months": 36}
    bt = bc.get("backtest") or {}
    res = (f" → average <b>{bt['avg']*100:+.0f}%</b>, median <b>{bt['median']*100:+.0f}%</b> per niche vs {bt['spy']*100:+.0f}% for the same "
           f"DCA into the S&amp;P 500, better than the S&amp;P in {bt['beat']*100:.0f}% of {bt['niches']} niches" if bt else "")
    p = ["<h2>Niche DCA baskets — the main strategy</h2><div class='muted small'>Backtest 2020–2025 (every supplier company "
         "that mentioned a need in filings, no hand-picking): picking the single winner early did not work — no score beat a random member. "
         f"Owning the whole niche did: start buying <b>{bc['start_lag']} months after the signal</b>, equal amounts <b>every month for "
         f"{bc['dca_months']} months</b>, value at <b>{bc['hold_months']} months</b> after the first buy{res}. "
         "Members = hand-picked suppliers (global) + companies mentioning the need in SEC filings (★ = new): manufacturers, mining, "
         "chemicals and engineering; only when a niche has none of those (satellite, quantum, AI software) telecom and software companies "
         "are used instead. Utilities, pharma and finance are dropped. Equal weight. Settings re-optimised monthly.</div>"]
    tag = {"DCA": "fired", "wait": "building", "hold": "confirmed", "review": "quiet"}
    for b in baskets:
        rows = b.get("rows") or []
        cells = "".join(
            f"<tr><td><a href='https://finance.yahoo.com/quote/{esc(r['symbol'])}' target=_blank rel=noopener><b>{esc(r['symbol'])}</b></a>"
            f"<span class=muted> {esc(r.get('src', ''))}</span></td><td>{esc((r.get('name') or '')[:32])}</td><td class=hm>{r['region']}</td>"
            f"{fmt_cap(r.get('mcap_usd'))}{fmt_pct(r.get('ret_3m'))}{fmt_pct(r.get('ret_6m'))}{fmt_pct(r.get('from_high'), 'hm')}</tr>"
            for r in rows)
        p.append(f"<details class=card {'open' if b['phase'] == 'DCA' else ''}><summary><span class='tag {tag[b['phase']]}'>{b['phase']}</span> "
                 f"{esc(b['need'])} <span class='muted small'>· signal {esc(b['signal'])} · {esc(b['note'])} · {len(rows)} stocks</span></summary>"
                 f"<div class='muted small'>{esc(b['driver'])} › {esc(' › '.join(b['path']))}"
                 f"{(' · dropped (not a supplier): ' + esc(', '.join(b['dropped']))) if b['dropped'] else ''}</div>"
                 f"<table class=sortable><tr><th>Stock</th><th>Name</th><th class=hm>Region</th><th>Mkt cap</th><th>3M</th><th>6M</th>"
                 f"<th class=hm>From high</th></tr>{cells}</table></details>")
    return "".join(p)


def radar_html(ctx):
    p = []
    if not ctx.get("needs"):
        return ""
    p.append("<h2>Early radar — needs that are starting to pick up</h2>"
             "<div class='muted small'>How often companies mention each need in SEC filings (press releases, 10-K/Q, 6-K): last 3 months vs "
             "the 12 months before. <span class='tag building'>building</span> = rising but below the trigger (earliest) · "
             "<span class='tag fired'>fired</span> = ≥3x and ≥6 mentions (the backtested trigger) · L1/L2/L3 = how deep in the supply chain "
             "(deeper = less crowded). Bars = mentions per quarter, last 8 quarters.</div>")
    rows = []
    for n in ctx["needs"]:
        ments = ", ".join(f"<b>{esc(m['ticker'])}</b>★" if m["new"] else esc(m["ticker"]) for m in n["mentioners"][:6])
        tick = ", ".join(f'<a href="https://finance.yahoo.com/quote/{esc(t)}" target="_blank" rel="noopener">{esc(t)}</a>' for t in n.get("tickers", [])[:7])
        rows.append(f"<tr><td class=n data-v={n['early_score']}><b>{n['early_score']:.1f}</b></td>"
                    f"<td><b>{esc(n['need'])}</b><div class='muted small'>{esc(n['driver'])} › {esc(' › '.join(n['path'][:-1]))}</div></td>"
                    f"<td>L{n.get('layer', 1)}</td><td><span class='tag {n['stage']}'>{n['stage']}</span></td>"
                    f"<td class=n data-v={n['recent3m']}>{n['recent3m']}</td><td class='n hm' data-v={n['base3m']}>{n['base3m']:.0f}</td>"
                    f"<td class=n data-v={n['accel']}>{n['accel']:.1f}x</td><td class=hm>{bars_svg(n.get('history'))}</td>"
                    f"<td class=small>{tick}</td><td class='small hm'>{ments}</td></tr>")
    p.append("<div class=card><table class=sortable><tr><th>Early</th><th>Need</th><th>Layer</th><th>Stage</th><th>3M</th>"
             "<th class=hm>Base</th><th>Accel</th><th class=hm>8Q</th><th>Candidates</th><th class=hm>Mentioning in filings (★ = new)</th></tr>"
             + "".join(rows) + "</table></div>")

    if ctx.get("baskets"):
        p.append(basket_html(ctx["baskets"]))
    if ctx.get("early"):
        p.append("<h2>Early candidates — rising need, stock not yet extended</h2><div class='muted small'>"
                 "<b>Entry timing</b> (backtested): buying right when the need fires gave a median −6% after 12 months; waiting for a "
                 "≥20% dip and then the trend turning back up (price above a rising 200-day average and above the 50-day) gave a median +47% after 12 months and +138% after 24, "
                 "about 10 months after the signal. <span class=entry-buy-zone>buy zone</span> = dip done and trend back up · "
                 "<span class=entry-dip>dip, wait trend</span> = dip happened, trend not back yet · trend, no dip = running without a shakeout · wait. Score favours needs that are "
                 "rising in filings, deeper supply-chain layers, small caps, stocks turning up from a base, big-partner news, and companies that "
                 "only recently started mentioning the need. Stocks that already ran >80% in 6 months are penalised.</div>")
        if ctx.get("params"):
            import quality
            pr = ctx["params"]
            oos = (pr.get("out_of_sample") or {}).get("pick") or {}
            base = (pr.get("out_of_sample") or {}).get("A") or {}
            test = (f" Out-of-sample test (rules picked each year only with earlier data, n={oos['n']}): median 12m return "
                    f"{oos['med_ret12']*100:+.0f}% ({oos['med_ex12']*100:+.0f}% vs S&P 500, beat it {oos['hit']*100:.0f}% of the time); "
                    f"buying every mentioner at the signal: {base.get('med_ret12', 0)*100:+.0f}% "
                    f"({base.get('med_ex12', 0)*100:+.0f}% vs S&P 500)." if oos.get("n") else "")
            p.append(f"<div class='muted small' style='margin-top:6px'><b>Worth buying?</b> Rules optimised on past data"
                     f"{(' (' + esc(pr['updated']) + ')') if pr.get('updated') else ''}: <b>{esc(quality.describe(pr['config']))}</b>. "
                     f"<span class=v-buy>BUY</span> = passes the quality rules and the entry condition is met today · "
                     f"<span class=v-ok>quality ok, wait entry</span> · <span class=v-no>no</span> = fails a rule (hover/see reason).{esc(test)}</div>")
        p.append(f"<div class=card>{company_table(ctx['early'], show_theme=True)}</div>")
    if ctx.get("track"):
        rows = "".join(f"<tr><td>{esc(t['date'])}</td><td><b>{esc(t['symbol'])}</b></td><td class=small>{esc(t['need'])}</td>"
                       f"<td class=n>{t['days']}d</td>{fmt_pct(t['ret'])}</tr>" for t in ctx["track"])
        rets = [t["ret"] for t in ctx["track"]]
        med = sorted(rets)[len(rets) // 2]
        p.append(f"<h2>Track record — earlier BUY signals of this tool</h2><div class='muted small'>Price at the first BUY vs now. "
                 f"No hindsight: recorded on the day. {len(rets)} picks, median {med*100:+.0f}%, {sum(r > 0 for r in rets)} up.</div>"
                 f"<div class=card><table class=sortable><tr><th>First BUY</th><th>Stock</th><th>Need</th><th>Held</th><th>Return</th></tr>{rows}</table></div>")

    for t in ctx.get("trees") or []:
        p.append(f"<h2>Auto need tree: {esc(t['term'])}</h2><div class='muted small'>Generic component catalog (same list for every "
                 f"driver) checked in {t['filings']} operating-company filings from the last 6 months. Tie = how much more often the component "
                 "appears in filings that mention the driver than in filings overall. Experimental: use as ideas, verify yourself.</div><div class=card>")
        for r in t["needs"]:
            p.append(f"<div><b>L1 {esc(r['need'])}</b> <span class=muted>tie x{r['assoc']:.1f} · {r['co']} filings · "
                     f"{esc(', '.join(r['companies'][:6]))}</span></div>")
            for x in r.get("needs", []):
                p.append(f"<div style='margin-left:18px' class=small>L2 {esc(x['need'])} <span class=muted>tie x{x['assoc']:.1f} · "
                         f"{x['co']} filings · {esc(', '.join(x['companies'][:6]))}</span></div>")
        p.append("</div>")
    if ctx.get("terms"):
        p.append(f"<h2>New terms companies started using</h2><div class='muted small'>{ctx['n_terms']} candidate terms taken from "
                 "fresh tech/industry headlines, checked in SEC filings. Shown when filing mentions are ≥2x the prior-year pace. "
                 "Ask yourself: if this takes off, what does it need?</div>")
        rows = []
        for t in ctx["terms"]:
            comps = ", ".join(f"<b>{esc(m['ticker'])}</b>★" if m["new"] else esc(m["ticker"]) for m in t["mentioners"][:8])
            newtag = "<span class='tag new'>NEW</span>" if t["new"] else ""
            rows.append(f"<tr><td><b>{esc(t['term'])}</b> {newtag}</td><td class=n data-v={t['recent3m']}>{t['recent3m']}</td>"
                        f"<td class=n data-v={t['base3m']}>{t['base3m']:.0f}</td><td class=n data-v={t['accel']}>{t['accel']:.1f}x</td>"
                        f"<td class=hm>{bars_svg(t.get('history'))}</td><td class=small>{comps}</td></tr>")
        p.append("<div class=card><table class=sortable><tr><th>Term</th><th>3M</th><th>Base</th><th>Accel</th><th class=hm>8Q</th>"
                 "<th>Companies mentioning (★ = new)</th></tr>" + "".join(rows) + "</table></div>")
    return "".join(p)


def summary_md(ctx, url=""):
    """Short daily digest (GitHub issue body -> phone notification)."""
    L = [f"**Bottleneck scan {ctx['generated']}**" + (f" — [full report]({url})" if url else ""), ""]
    hot = [n for n in ctx.get("needs") or [] if n["stage"] in ("fired", "building")][:8]
    if hot:
        L.append("### Needs picking up in SEC filings")
        for n in hot:
            L.append(f"- **{n['need']}** ({n['stage']}, x{n['accel']:.1f}, L{n.get('layer', 1)}) — {n['driver']}"
                     + (f" › {' › '.join(n['path'][:-1])}" if n['path'][:-1] else ""))
        L.append("")
    early = ctx.get("early") or []
    buys = [r for r in early if r.get("q", {}).get("verdict") == "BUY"]
    waits = [r for r in early if r.get("q", {}).get("verdict") == "quality ok, wait entry"]

    def line(r):
        q = r.get("q", {})
        cap = r.get("mcap_usd")
        bits = [f"${cap/1e9:.1f}B" if cap else "", f"6m {((r.get('ret_6m') or 0)*100):+.0f}%"]
        if q.get("rev_g") is not None:
            bits.append(f"rev {q['rev_g']*100:+.0f}%")
        return f"- **{r['symbol']}** {r.get('name', '')[:30]} — {r.get('theme', '')[:70]} ({', '.join(b for b in bits if b)})"
    bs = ctx.get("baskets") or []
    if bs:
        L.append("### Niche DCA baskets (main strategy)")
        for b in bs:
            if b["phase"] in ("DCA", "wait"):
                rs = b.get("rows") or []
                syms = ", ".join(r["symbol"] for r in rs[:15]) + (f" +{len(rs) - 15} more" if len(rs) > 15 else "")
                L.append(f"- **{b['phase']}** {b['need']} — signal {b['signal']}, {b['note']}: {syms}")
        held = [b["need"] for b in bs if b["phase"] == "hold"]
        if held:
            L.append(f"- hold: {', '.join(held)}")
        L.append("")
    if ctx.get("params"):
        import quality
        L.append(f"Single-stock rules (optimised on past data): {quality.describe(ctx['params']['config'])}")
        L.append("")
    L.append(f"### BUY now ({len(buys)})")
    L += [line(r) for r in buys[:10]] or ["- none today"]
    L.append("")
    L.append(f"### Quality OK, waiting for entry ({len(waits)})")
    L += [line(r) for r in waits[:10]] or ["- none"]
    L.append("")
    for t in (ctx.get("trees") or [])[:1]:
        L.append(f"### Need tree: {t['term']}")
        for r in t["needs"][:5]:
            subs = ", ".join(x["need"] for x in r.get("needs", [])[:3])
            L.append(f"- {r['need']} ({', '.join(r['companies'][:3])})" + (f" → {subs}" if subs else ""))
        L.append("")
    tr = ctx.get("track") or []
    if tr:
        rets = sorted(t["ret"] for t in tr)
        L.append(f"Track record: {len(tr)} earlier BUY signals, median {rets[len(rets)//2]*100:+.0f}% since, "
                 f"{sum(r > 0 for r in rets)} up.")
    L.append("\n_Not investment advice. Ideas to research, not orders._")
    return "\n".join(L) + "\n"


def build_html(ctx):
    now = ctx["generated"]
    p = []
    p.append(f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<meta name=robots content='noindex,nofollow'><title>Notes</title><style>{CSS}</style></head><body><main>")
    p.append(f"<h1>Bottleneck Scanner</h1><div class=muted>Generated {now} · {ctx['n_recent']} recent / {ctx['n_base']} baseline bottleneck headlines · "
             f"{ctx['n_companies']} companies scored · free data: Google News RSS + Yahoo Finance · not investment advice</div>")

    p.append(radar_html(ctx))

    # Top picks
    p.append("<h2>Momentum shortlist — highest scores across all themes</h2>"
             "<div class=muted small>Stage: <span class='tag early'>Early</span> small/mid cap waking up, still well below its high · "
             "<span class='tag confirmed'>Confirmed</span> big-partner deal in the news + positive momentum · "
             "<span class='tag trending'>Trending</span> · <span class='tag extended'>Extended</span> already ran >150% in 6M, near highs · Click headers to sort.</div>")
    p.append(f"<div class=card>{company_table(ctx['shortlist'], show_theme=True)}</div>")

    # Emerging phrases
    p.append("<h2>Emerging bottlenecks in the news</h2><div class='muted small'>What headlines say is short / constrained. "
             "Accel = share of headlines in the last 7 days vs the last 90 days. <span class='tag new'>NEW</span> = barely mentioned before.</div>")
    rows = []
    for e in ctx["emerging"]:
        theme = e.get("theme") or "<span class='tag new'>unmapped niche</span>"
        newtag = "<span class='tag new'>NEW</span>" if e['new'] else ""
        rows.append(f"<tr><td><b>{esc(e['phrase'])}</b> {newtag}</td>"
                    f"<td class=n data-v={e['score']}>{e['score']:.2f}</td><td class=n data-v={e['recent']}>{e['recent']}</td>"
                    f"<td class=n data-v={e['baseline']}>{e['baseline']}</td><td class=n data-v={e['accel']}>{e['accel']:.1f}x</td>"
                    f"<td class=small>{theme}</td><td class=small>{news_links(e['examples'], 2)}</td></tr>")
    p.append("<div class=card><table class=sortable><tr><th>Phrase</th><th>Score</th><th>7d</th><th>90d</th><th>Accel</th><th>Theme</th><th>Example headlines</th></tr>"
             + "".join(rows) + "</table></div>")

    # Discovered companies for new niches
    if ctx["niches"]:
        p.append("<h2>New niches → companies found in the headlines</h2><div class='muted small'>Unmapped bottleneck phrases; "
                 "companies extracted from related news and resolved on Yahoo Finance. Verify the link to the niche yourself.</div>")
        for n in ctx["niches"]:
            p.append(f"<div class=card><h3>{esc(n['phrase'])}</h3><div class=small>{news_links(n['headlines'], 3)}</div>")
            if n["companies"]:
                p.append(company_table(n["companies"]))
            else:
                p.append("<div class=muted>No listed companies resolved from headlines.</div>")
            p.append("</div>")

    # Themes
    p.append("<h2>Themes ranked by heat</h2><div class='muted small'>Heat = news acceleration (7d vs 30d) × basket price momentum. "
             "Edit <code>themes.json</code> to add themes or tickers.</div>")
    maxh = max([t["heat"] for t in ctx["themes"]] + [1])
    p.append("<div class=grid>")
    for t in ctx["themes"]:
        p.append(f"<div class=card><b>{esc(t['name'])}</b><div class=bar><i style='width:{100*t['heat']/maxh:.0f}%'></i></div>"
                 f"<div class='small muted'>heat {t['heat']:.2f} · news 7d {t['news7']} ({t['news_accel']:.1f}x pace) · "
                 f"basket 1M {t['basket_1m']*100:+.0f}% · 3M {t['basket_3m']*100:+.0f}%</div>"
                 f"<div class=small style='margin-top:6px'>{news_links(t['headlines'], 2)}</div></div>")
    p.append("</div>")
    for t in ctx["themes"]:
        p.append(f"<details class=card><summary>{esc(t['name'])} — {len(t['companies'])} companies</summary>{company_table(t['companies'])}</details>")

    p.append(f"<script>{JS}</script></main></body></html>")
    return "".join(p)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description="Find emerging bottlenecks and the companies that fit them.")
    ap.add_argument("--themes", default=os.path.join(HERE, "themes.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "reports"))
    ap.add_argument("--quick", action="store_true", help="skip per-company catalyst news scan")
    ap.add_argument("--region", choices=["US", "EU", "ASIA"], help="only show this region")
    ap.add_argument("--niches", type=int, default=6, help="how many unmapped niches to research")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--needs", default=os.path.join(HERE, "needs.json"))
    ap.add_argument("--no-radar", action="store_true", help="skip the SEC-filings early radar")
    ap.add_argument("--expand", type=int, default=0,
                    help="auto-build a 2-level need tree (component catalog) for the top N rising needs/terms (~4 min each)")
    ap.add_argument("--open", action="store_true", help="open the HTML report when done")
    ap.add_argument("--no-quality", action="store_true", help="skip the worth-buying fundamentals check")
    ap.add_argument("--no-baskets", action="store_true", help="skip the niche DCA baskets")
    ap.add_argument("--record", action="store_true", help="append today's picks to history/picks.csv (track record)")
    ap.add_argument("--summary", help="also write a short Markdown summary (for the daily GitHub issue) to this path")
    ap.add_argument("--site-url", default="", help="link to the full report, used in the summary")
    args = ap.parse_args()

    if args.no_cache and os.path.isdir(CACHE_DIR):
        for f in os.listdir(CACHE_DIR):
            os.remove(os.path.join(CACHE_DIR, f))

    with open(args.themes) as f:
        themes = json.load(f)["themes"]

    # 0. early radar: needs graph + new terms, measured in SEC filings
    needs_rows, terms_found, n_terms, n_term_items = [], [], 0, 0
    if not args.no_radar:
        import radar
        log("Early radar: scoring the needs graph in SEC filings…")
        needs_rows = radar.score_needs(args.needs)
        log("Early radar: harvesting new tech terms from news and checking them in SEC filings…")
        terms_found, n_terms, n_term_items = radar.discover_terms(fetch_news)
    trees = []
    if args.expand and needs_rows:
        import expand
        from datetime import date as _date
        seeds = [t["term"] for t in terms_found] + [n["terms"][0].split('"')[1] for n in needs_rows
                                                   if n["stage"] != "quiet" and n["terms"][0].count('"') >= 2]
        for seed in list(dict.fromkeys(seeds))[: args.expand]:
            log(f"Auto need tree for '{seed}' (component catalog in SEC filings)…")
            trees.append(expand.tree(seed, _date.today(), depth=2, top1=8, top2=4, expand_n=2))

    # 1. emerging bottleneck phrases
    emerging, n_recent, n_base = discover_bottlenecks()
    for e in emerging:
        e["theme"] = match_theme(e["phrase"], themes)

    # 2. theme news heat
    heat = theme_news_heat(themes)

    # 3. niches not covered by known themes -> discover companies
    niches = []
    unmapped = [e for e in emerging if not e["theme"]][: args.niches]
    if unmapped:
        log(f"Researching {len(unmapped)} unmapped niches for companies…")
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        res = list(ex.map(lambda e: discover_companies_for(e["phrase"]), unmapped))
    for e, (comps, heads) in zip(unmapped, res):
        niches.append({"phrase": e["phrase"], "companies": comps, "headlines": heads})

    # 4. build universe
    universe = {}  # sym -> base row
    for t in themes:
        for reg, syms in t["tickers"].items():
            for s in syms:
                universe.setdefault(s, {"symbol": s, "themes": []})["themes"].append(t["name"])
    for n in niches:
        for c in n["companies"]:
            universe.setdefault(c["symbol"], {"symbol": c["symbol"], "themes": []})["themes"].append("niche: " + n["phrase"])

    baskets = []
    if needs_rows and not args.no_baskets:
        import basket
        import quality as _q
        log("Niche DCA baskets: finding when each need's signal fired…")
        baskets = basket.build(needs_rows, (_q.load_params().get("basket") or {}))
        for b in baskets:
            for m in b["members"]:
                universe.setdefault(m["symbol"], {"symbol": m["symbol"], "themes": []})["themes"].append("basket: " + b["need"])
    for n in needs_rows:
        cands = list(n.get("tickers", []))
        if n["stage"] != "quiet":
            cands += [m["ticker"] for m in n["mentioners"]][:6]
        for sym in cands:
            universe.setdefault(sym, {"symbol": sym, "themes": []})["themes"].append("need: " + n["need"])
    for t in terms_found[:10]:
        for m in t["mentioners"][:4]:
            universe.setdefault(m["ticker"], {"symbol": m["ticker"], "themes": []})["themes"].append("term: " + t["term"])

    syms = list(universe)
    pm = price_metrics(syms)
    log(f"Fetching company info for {len(pm)} tickers…")
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        infos = dict(zip(pm.keys(), ex.map(get_info, pm.keys())))
    rates = fx_rates([i.get("currency") for i in infos.values()])

    rows = {}
    for s, m in pm.items():
        info = infos.get(s, {})
        cur = info.get("currency") or "USD"
        cap = info.get("marketCap")
        rows[s] = {**universe[s], **m, "symbol": s,
                   "name": info.get("shortName") or info.get("longName") or s,
                   "long_name": info.get("longName") or info.get("shortName") or s,
                   "industry": info.get("industry") or "", "region": region_of(s),
                   # Yahoo reports London market caps in GBP even when prices are in pence
                   "mcap_usd": cap * rates.get(cur, 0) * (100 if cur in ("GBp", "GBX", "ILA") else 1) if cap else None,
                   "theme": universe[s]["themes"][0], "partners": [], "catalysts": []}

    # theme price momentum + heat
    theme_rows = []
    for t in themes:
        members = [rows[s] for reg in t["tickers"].values() for s in reg if s in rows]
        b1 = pd.Series([m["ret_1m"] for m in members if m.get("ret_1m") is not None]).median() if members else 0
        b3 = pd.Series([m["ret_3m"] for m in members if m.get("ret_3m") is not None]).median() if members else 0
        b1 = 0.0 if pd.isna(b1) else float(b1)
        b3 = 0.0 if pd.isna(b3) else float(b3)
        h = heat[t["name"]]
        heat_score = max(0.05, (0.5 + min(h["news_accel"], 3) / 2) * (1 + b1 * 2 + b3))
        theme_rows.append({"name": t["name"], "heat": heat_score, "basket_1m": b1, "basket_3m": b3, **h})
    heat_by = {t["name"]: t["heat"] for t in theme_rows}
    for r in rows.values():
        r["theme_heat"] = max([heat_by.get(t, 1.0) for t in r["themes"]] + [1.0 if r["theme"].startswith("niche") else 0])

    # 5. catalysts
    if not args.quick:
        targets = list(rows.values())
        log(f"Scanning 30d partnership/contract news for {len(targets)} companies…")
        with cf.ThreadPoolExecutor(max_workers=6) as ex:
            cats = list(ex.map(lambda r: catalyst_scan(r["symbol"], r["long_name"]), targets))
        for r, c in zip(targets, cats):
            r.update(c)

    scored = score_companies(list(rows.values()))
    if args.region:
        scored = [r for r in scored if r["region"] == args.region]
    scored.sort(key=lambda r: -r["score"])
    by_sym = {r["symbol"]: r for r in scored}

    for t, tr in zip(themes, theme_rows):
        members = []
        for reg in t["tickers"].values():
            for s in reg:
                if s in by_sym and by_sym[s] not in members:
                    members.append(by_sym[s])
        tr["companies"] = sorted(members, key=lambda r: -r["score"])
    theme_rows.sort(key=lambda t: -t["heat"])
    for n in niches:
        n["companies"] = sorted([by_sym[c["symbol"]] for c in n["companies"] if c["symbol"] in by_sym],
                                key=lambda r: -r["score"])

    for b in baskets:
        b["rows"] = [{**by_sym[m["symbol"]], "src": m["src"]} for m in b["members"] if m["symbol"] in by_sym]
    if baskets and args.record:
        import basket
        basket.record(baskets)
    early = early_candidates(needs_rows, by_sym)
    params, track = None, []
    if early and not args.no_quality:
        import quality
        log("Quality check of early candidates (SEC / Yahoo fundamentals, rules from params.json)…")
        quality.annotate(early)
        rank = {"BUY": 0, "quality ok, wait entry": 1}
        early.sort(key=lambda r: (rank.get(r["q"]["verdict"], 2), -r["score"]))
        params = quality.load_params()
        if args.record:
            quality.record_picks(early)
        track = quality.track_record()
    for t in terms_found:
        t["companies"] = [by_sym[m["ticker"]] for m in t["mentioners"][:4] if m["ticker"] in by_sym]

    ctx = {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "n_recent": n_recent, "n_base": n_base,
           "n_companies": len(scored), "shortlist": scored[:25], "emerging": emerging,
           "niches": niches, "themes": theme_rows, "needs": needs_rows, "terms": terms_found,
           "n_terms": n_terms, "early": early, "trees": trees,
           "params": params, "track": track, "baskets": baskets}

    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    html_path = os.path.join(args.out, f"bottlenecks-{stamp}.html")
    with open(html_path, "w") as f:
        f.write(build_html(ctx))
    csv_path = os.path.join(args.out, f"candidates-{stamp}.csv")
    cols = ["score", "stage", "symbol", "name", "region", "theme", "mcap_usd", "ret_1w", "ret_1m", "ret_3m",
            "ret_6m", "ret_1y", "rs_1m", "vol_surge", "from_high", "partners", "industry"]
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in scored:
            w.writerow([";".join(r.get(c) or []) if c == "partners" else r.get(c) for c in cols])
    with open(os.path.join(args.out, f"emerging-{stamp}.json"), "w") as f:
        json.dump([{k: v for k, v in e.items()} for e in emerging], f, indent=1, default=str)

    if args.summary:
        with open(args.summary, "w") as f:
            f.write(summary_md(ctx, args.site_url))

    # console summary
    if needs_rows:
        print("\n=== Early radar: needs picking up in SEC filings (3m vs prior 12m) ===")
        for n in needs_rows[:15]:
            print(f"  {n['early_score']:>5.2f} {n['stage']:<9} L{n.get('layer', 1)} {' > '.join(n['path'])[:60]:<60} "
                  f"3m={n['recent3m']:<4} base={n['base3m']:<6} x{n['accel']:.1f}")
        print("\n=== Early radar: new terms companies started using ===")
        for t in terms_found[:12]:
            print(f"  {t['term'][:40]:<40} 3m={t['recent3m']:<4} base={t['base3m']:<6} x{t['accel']:.1f} "
                  f"{'NEW ' if t['new'] else ''}{', '.join(m['ticker'] for m in t['mentioners'][:5])}")
        print("\n=== Early candidates (rising need, stock not yet extended) ===")
        for r in early[:20]:
            cap = r.get("mcap_usd")
            print(f"  {r['score']:>5.1f} {r['symbol']:<11} {r['name'][:26]:<26} {r['region']:<4} "
                  f"{(f'${cap/1e9:.1f}B' if cap else '?'):>8}  6M {((r.get('ret_6m') or 0)*100):+5.0f}%  "
                  f"{r.get('entry', ''):<16} {r['theme'][:45]}")
    print("\n=== Emerging bottleneck phrases (7d vs 90d) ===")
    for e in emerging[:15]:
        print(f"  {e['phrase'][:40]:<40} 7d={e['recent']:<3} 90d={e['baseline']:<4} accel={e['accel']:>5.1f}x"
              f"  {'NEW ' if e['new'] else ''}{('→ ' + e['theme']) if e['theme'] else '→ (unmapped niche)'}")
    print("\n=== Themes by heat ===")
    for t in theme_rows:
        print(f"  {t['name']:<40} heat={t['heat']:.2f}  news x{t['news_accel']:.1f}  1M {t['basket_1m']*100:+.0f}%")
    print("\n=== Shortlist ===")
    for r in scored[:20]:
        cap = r.get("mcap_usd")
        caps = f"${cap/1e9:.1f}B" if cap else "?"
        print(f"  {r['score']:>5.1f} {r['stage']:<9} {r['symbol']:<11} {r['name'][:28]:<28} {r['region']:<4} {caps:>8}"
              f"  3M {((r.get('ret_3m') or 0)*100):+5.0f}%  {', '.join(r.get('partners') or [])}")
    print(f"\nReport: {html_path}\nCSV:    {csv_path}")
    if args.open:
        webbrowser.open("file://" + html_path)


if __name__ == "__main__":
    main()
