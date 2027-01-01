# Bottleneck Scanner

Finds **emerging supply bottlenecks / niches** in the news and lists **listed companies (US, EU, Asia)** that fit them, ranked by momentum and "confirmation" signals such as partnerships with big players (Nvidia, Microsoft, Pentagon, NATO…).

100% free data: SEC EDGAR full-text search + Google News RSS + Yahoo Finance. No API keys.

## The idea: find the need before it is hot

"Shortage" headlines and price momentum show up when a trade is already crowded. So the scanner starts one step earlier:

1. **Something new is being adopted** (generative AI, humanoid robots, rearmament, GLP-1…).
2. **What does it need?** `needs.json` maps each driver to what it needs, and what *that* needs (L1 → L3; deeper = less crowded). Example: AI data centers → optical interconnect → InP lasers & substrates.
3. **Are companies starting to talk about that need?** Free SEC EDGAR full-text search counts filings (press releases, 10-K/Q, 6-K/20-F from foreign issuers) that mention it. The signal fires when the last 3 months are ≥3x the pace of the 12 months before (and ≥6 mentions). Needs whose words were already common (e.g. "800G" in telecom) are also measured **together with the driver** ("800G" + "AI" in the same filing).
4. **Which stocks fit, and have they run yet?** Curated global tickers plus companies that newly started mentioning the need in filings, scored to favour small caps, deep layers, stocks turning up from a base and big-partner news, and to penalise stocks that already ran.

### Backtest (`python backtest.py`)

Would the filing signal have fired before past winners ran? Multiples are from the signal month's price to the later peak.

| Need | Signal fired | Then |
|---|---|---|
| Generative AI (driver) | Jul 2021 | SMCI up to 27x, NVDA 12x |
| Liquid cooling | Sep 2020 | Vertiv 19x, Modine 45x, AVC 58x |
| Grid / transformers | Jul 2021 | HD Hyundai Electric 56x, Powell 32x, Siemens Energy 8x |
| AI optics (800G + AI) | Dec 2020 | AAOI 19x, Innolight 25x, Lumentum 10x |
| Onsite power (+ data center) | Feb 2021 | Bloom 11x, GE Vernova 9x (from its 2024 listing) |
| SMR / nuclear fuel | May 2022 | Oklo 14x (from listing), Centrus 14x, Cameco 5x |
| HBM | Jan 2024 | SK Hynix 20x |
| NAND/SSD (+ AI) | Jul 2022 | WDC 17x, Seagate 14x |
| Satellite direct-to-device | Mar 2022 | AST SpaceMobile 11x |
| Rare earth magnets | Jan 2025 | MP 3.2x (2.7x within 12 months) |
| CoWoS / hybrid bonding | Apr 2021 | BESI 5x, Camtek 6x, Disco 7x, but flat to down for 2+ years first |
| Quantum error correction | Aug 2021 | IonQ 7x, Rigetti 5x, but −40 to −60% in the first year |

**How to read this:** the signal is *early*, often 1–3 years early, and stocks frequently fell 20–60% after it fired before the real move (AAOI fell ~40% in the first 12 months). Use it to build a watchlist, then wait for a confirmation trigger (a big-partner deal, a price breakout or a volume surge) before buying. Caveat: these cases were picked knowing they became winners. The backtest shows the signal would have caught them, not how many false alarms it gives.

### When to buy after the signal (`python backtest_entry.py`)

Same signals, 36 stock/need pairs (stocks listed after their signal excluded), weekly prices, median outcomes:

| Entry rule | Waits | 12m return | Up after 12m | 24m return |
|---|---|---|---|---|
| Buy at signal | 0 m | −6% | 42% | +24% |
| ≥20% dip, then 15% bounce above 10-week average | ~8 m | +17% | 56% | +118% |
| Trend: above rising 200-day average | ~1 m | +7% | 53% | +84% |
| **≥20% dip, then trend turns back up** | **~10 m** | **+47%** | **65%** | **+138%** |
| First new 52-week high | ~3 m | +21% | 65% | +113% |

"Dip, then trend" won in every setting tested (dip 15–30%, bounce 10–20%). The scanner shows each candidate's status: `buy zone` (dip done, trend back up), `dip, wait trend`, `trend, no dip`, or `wait`. Caveats: small sample (13 needs), mostly the 2020–2025 bull market, and a worst drawdown of about −40% in the first year is still typical, so size positions accordingly.

### Can it spot a sector nobody told it about? (`python blind_test.py`)

At past dates it harvests candidate terms from generic "adoption" headlines (no hand-picked themes) and checks them in SEC filings using only data available then.

- **Caught early:** "data centre" (Jun 2021, 3.1x), "AI workloads" (Dec 2023), "agentic AI" (Jun 2025, 6.6x), "AI agents", "fusion power" and "geothermal project" (Jun 2025), "electric air taxi", "offshore wind turbine".
- **Missed:** "generative AI" in Dec 2022, right after ChatGPT launched, because the generic headlines didn't contain the phrase yet. There is also a lot of noise.

So blind discovery is an idea generator. The reliable engine is the needs map, plus your own "if X takes off, what does it need?" thinking.

### Automatic need tree (`python expand.py "humanoid"`, or `scanner.py --expand 1`)

It checks a fixed catalog of about 150 physical components (`components.json`, the same list for every driver) in operating-company filings and ranks the ones unusually tied to the driver, two levels deep. Example for "humanoid" (Dec 2026): lidar → thermal imaging → germanium (LightPath, AXT), and silicon photonics (POET, Aeva). Tested on "generative AI" as of mid-2023, it found liquid cooling under GPUs (Super Micro), but not HBM or power. Treat it as experimental.

### Main strategy: DCA into the whole niche (`python niche_select.py`)

Can you pick THE company once you know the bottleneck? Tested point-in-time on every company that mentioned a fired need: at 0/3/6/9/12 months after the signal, the top pick by mentions, persistence, mention intensity, price strength, revenue jump, revenue growth, quality, or combinations, did **not** reliably beat a random member of the niche (median DCA results roughly +0–25%). The winners (AAOI, AEHR, MU…) are obvious afterwards, not before.

But the *average* of a niche is high, because one or two members explode. So own the niche instead:

- members: supplier companies (manufacturing, mining, chemicals, construction and engineering, component wholesale) that mention the need, plus the hand-picked global suppliers in `needs.json`. Utilities, pharma and finance are dropped; this cleaning was the biggest improvement.
- start 6 months after the signal, buy equal amounts every month for 12 months, value at month 36

| Basket (US-listed members, 2020–2025) | Niches | Average | Median | Same DCA into S&P 500 | Beat S&P |
|---|---|---|---|---|---|
| All mentioners, start +6m, value at 36m | 33 | +111% | +64% | +46% | 58% |
| **Suppliers only, start +6m, value at 36m** | 23 | **+114%** | **+114%** | +47% | 74% |
| Suppliers only, start +3m, value at 36m | 17 | +128% | +126% | +47% | 76% |
| Suppliers only, start +6m, value at 24m | 31 | +79% | +26% | +23% | 55% |

**Which companies count as members?** (portfolio replay, `python backtest_portfolio.py`: €100/month per niche, same cash flows into ACWI as benchmark)

| Member filter | Niches | Put in | Value end 2026 | Per year | Global ETF per year | Niche median | Beat ETF |
|---|---|---|---|---|---|---|---|
| Manufacturers only | 41 | €49,200 | €96,302 | 19.6% | 8.7% | +92% | 71% |
| + telecom + software everywhere | 47 | €56,400 | €137,676 | 26.3% | 9.0% | +90% | 70% |
| **Manufacturers; telecom/software only if a niche has no manufacturers** (default) | 47 | €56,400 | **€139,976** | **26.8%** | 9.0% | **+98%** | **74%** |
| Everything except utilities/finance/pharma | 48 | €57,600 | €137,487 | 25.6% | 9.1% | +82% | 69% |
| Everything | 50 | €60,000 | €124,950 | 21.2% | 8.9% | +62% | 62% |

Adding software names to niches that already have manufacturers made them worse (Baidu, Cadence, BlackBerry diluted the real suppliers); widening only for niches that have no manufacturers (satellite direct-to-device, quantum, AI software) added AST SpaceMobile, IonQ, Innodata and kept the rest clean. Without its single best niche the default still returns x2.26 vs x1.86 for manufacturers-only.

Patience matters: the 24-month value is much lower than the 36-month one. Niches that were *down* 6 months after their signal did even better (DCA buys cheap), so a drop after the signal is not a reason to stop. The daily report lists every niche basket with its phase (wait / DCA month x of 12 / hold / review) and its members. `niche_report.md` has the full grid; the monthly workflow re-optimises the start and hold settings.

Biggest caveat: the list of needs (`needs.json`) was written in 2026 knowing which bottlenecks became big, so the niches tested lean towards ones that worked. Real-time results will be lower; the forward record in `history/` will show by how much.

### Worth buying? Optimised on the past, checked walk-forward (`python optimize.py`)

`optimize.py build` takes every need whose filing signal fired since 2020 and, for the 24 months after, **every** listed company that mentioned it in an operating filing (not only the winners I know about). For each one it records the fundamentals *as filed at that date* (SEC XBRL: revenue growth and acceleration, gross margin trend, operating cash flow, share dilution, market cap), the entry week under each timing rule, and the 12-month return against the S&P 500.

`optimize.py search` tries every combination of entry rule × quality filters. Walk-forward: for each test year it picks the rules using only trades that had finished before that year, then scores that pick on the test year. The out-of-sample result is in `optimize_report.md`. The rules chosen on all data go to `params.json`, and the daily scan marks each early candidate **BUY** (passes the rules and the entry condition holds today), **quality ok, wait entry**, or **no** (with the reason). A monthly workflow re-runs the optimisation, so the rules keep updating as new data comes in.

First run (1 Jan 2027): 75 needs fired since 2020, 991 company candidates (524 companies), 12-month outcome known for most.

| | Median 12m return | vs S&P 500 (median) | Beat S&P |
|---|---|---|---|
| Buy every mentioner at the signal (out-of-sample 2023–25) | +14% | −3% | 47% |
| Rules chosen each year from earlier data only (out-of-sample 2023–25) | **+22%** | −1% | 49% |
| Final rules, in-sample (all years, n=116) | +38% | +22% | 62% |

What held up in both halves of the data: **positive operating cash flow** (median about 25 points better), **not a micro-cap** (the smallest quarter lost about 34% vs the S&P), **low share dilution**, and waiting for a **30% dip and then the trend turning up**. What did not: revenue growth, growth acceleration, gross-margin trend, and whether the need kept growing after the signal. A big grid over all knobs picked a different "best" each year (overfitting), so the search now only uses the robust knobs. Honest reading: the filters avoid a lot of losers and add about 8 points a year over buying everything, but on this broad universe they only about match the S&P 500 (2023–24 were megacap-led years). The large multiples in the hand-picked backtest came from the few needs that became real booms. Choosing the right need is still where the edge is.

Every daily run also appends its picks to `history/picks.csv`. The report shows how earlier BUY signals have done since then. That forward record is the only test with no hindsight at all.

## What it does

1. **Discovers bottlenecks.** Pulls hundreds of headlines containing *shortage / bottleneck / supply crunch / sold out / lead times / capacity constraints* across 16 sectors, extracts *what* is short ("transformer", "hbm", "jet engine"…) and compares the last 7 days with the last 90 days. Rising and `NEW` phrases rank highest.
2. **Scores known themes** in `themes.json` (AI optics, grid, nuclear, cooling, HBM, packaging, cybersecurity, defense, rare earths, space, robotics, copper, turbines, quantum) on news acceleration × basket price momentum.
3. **Finds companies for new niches.** For bottleneck phrases that match no known theme, it searches related news, extracts company names / tickers from headlines and resolves them on Yahoo Finance (all exchanges).
4. **Scores every company:** 3M momentum, 1M strength vs world index, volume surge, size (small caps get an "early" bonus), and 30-day news of **partnerships / contracts with big players**.
5. **Labels the stage:** `Early` (small/mid cap waking up, still well below its high), `Confirmed` (big-partner deal + momentum), `Trending`, `Extended` (already ran >150% in 6M), `Watch`.

Output: a mobile-friendly HTML report, a CSV of all candidates, and a JSON of emerging phrases.

## Run it on your phone (no PC needed)

The GitHub Actions workflow in `.github/workflows/scan.yml` runs the scan every weekday at 05:30 UTC and publishes the report to GitHub Pages.

- Open `https://<your-github-user>.github.io/bottleneck-scanner/` on your phone (add it to your home screen).
- To run a scan on demand: GitHub mobile app → the repo → Actions → *Bottleneck scan* → **Run workflow**.
- **Daily push notification:** each run opens a GitHub issue "Bottlenecks YYYY-MM-DD" with the digest: rising needs, BUY list, waiting list, need tree and track record. The previous one is closed. Install the GitHub mobile app and *Watch* the repo to get it as a push notification. Alternatively, set a repo secret `NTFY_TOPIC` and subscribe to that topic in the free ntfy app.
- `.github/workflows/optimize.yml` re-optimises the rules on the 2nd of every month and commits `params.json` + `optimize_report.md`.
- Free: public repos get unlimited Actions minutes and free Pages.

## Run it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scanner.py --open          # full scan (~3 min; the very first run builds the SEC cache and takes longer)
.venv/bin/python scanner.py --quick         # skip partnership news scan
.venv/bin/python scanner.py --region EU     # only European candidates
.venv/bin/python scanner.py --no-radar      # skip the SEC-filing early radar
.venv/bin/python backtest.py                # historical test of the early signal
```

## Customize

Edit `needs.json` to add a driver or a need (its search terms, layer and candidate tickers). This is where your own thinking goes: "if X takes off, what does it need?"

Edit `themes.json` to add a theme: its news keywords and tickers per region (Yahoo suffixes: `.PA` Paris, `.DE` Xetra, `.AS` Amsterdam, `.BR` Brussels, `.ST` Stockholm, `.L` London, `.T` Tokyo, `.KS` Korea, `.TW` Taiwan, `.SZ`/`.SS` China, `.HK` Hong Kong, `.AX` Australia…). When a new niche keeps showing up in the "New niches" section, promote it to a theme.

## Limits

- Headline-based heuristics: expect some noise in the phrase list, and check that a discovered company really fits the niche.
- Yahoo Finance data is unofficial and can be delayed or missing for small exchanges.
- Not investment advice.
