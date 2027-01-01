#!/usr/bin/env python3
"""
Portfolio replay of the niche DCA strategy on past data, vs a global ETF (ACWI).

Every niche whose filing signal fired (niche_select.py data, members known 6
months after the signal, supplier industries only): invest EUR 100 a month for
12 months from signal+6 months, split equally over the members; sell 36 months
after the first buy (cash is kept). The benchmark gets exactly the same cash
flows, bought and sold on the same dates, in ACWI (MSCI All Country World ETF).

Output: reports/portfolio_backtest.html (chart + table) and .json.
Usage: python backtest_portfolio.py   (run niche_select.py first)
"""
import json
import os
import warnings

warnings.filterwarnings("ignore")
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402

import basket  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROWS = os.path.join(HERE, ".cache", "niche_rows.csv.gz")
PRICES = os.path.join(HERE, ".cache", "niche_prices.pkl")
AMT, LAG, DCA_M, HOLD = 100.0, 6, 12, 36


def irr(flows):
    """Monthly cash flows (negative = invest, last = value) -> annual rate."""
    lo, hi = -0.99, 1.0
    for _ in range(200):
        r = (lo + hi) / 2
        v = sum(f / (1 + r) ** i for i, f in enumerate(flows))
        lo, hi = (r, hi) if v > 0 else (lo, r)
    return (1 + r) ** 12 - 1


def run(members="suppliers, else telecom/software", save=True):
    import expand
    df = pd.read_csv(ROWS, keep_default_na=False, na_values=[""], parse_dates=["t"])
    px = pd.read_pickle(PRICES)
    px.index = px.index.to_period("M").to_timestamp("M")
    a = yf.download("ACWI", start="2019-01-01", interval="1mo", progress=False, auto_adjust=True)["Close"]
    acwi = a.iloc[:, 0] if hasattr(a, "columns") else a
    acwi.index = acwi.index.to_period("M").to_timestamp("M")
    acwi = acwi.groupby(level=0).last()
    d = df[(df.lag == LAG) & df.ticker.isin(px.columns)].copy()
    d["sic"] = d.cik.map({c: expand.sic_of(str(int(c))) for c in d.cik.unique()})
    if members == "suppliers, else telecom/software":
        # per niche: manufacturers if it has any, otherwise widen (satellite, quantum, AI software niches)
        sup = d.sic.map(lambda s: basket.member_ok(s, "suppliers"))
        wide = d.sic.map(lambda s: basket.member_ok(s, "suppliers+telecom+software"))
        has_sup = sup.groupby([d.need, d.signal]).transform("any")
        d = d[(has_sup & sup) | (~has_sup & wide)]
    else:
        d = d[d.sic.map(lambda s: basket.member_ok(s, members))]
    d["base"] = d.need.str.replace(r" \+driver$", "", regex=True).str.replace(", co-mention with.*", "", regex=True)
    niches, seen = [], set()
    for (base, sig), g in sorted(d.groupby(["base", "signal"]), key=lambda x: x[1].t.iloc[0]):
        mem = tuple(sorted(set(g.ticker)))
        key = (g.t.iloc[0], mem)
        if key in seen:  # same niche listed twice (e.g. backtest case + needs.json)
            continue
        seen.add(key)
        niches.append({"need": base, "signal": sig, "start": g.t.iloc[0], "members": list(mem)})

    months = pd.period_range(min(n["start"] for n in niches).to_period("M"), px.index[-1].to_period("M"),
                             freq="M").to_timestamp("M")
    units, aunits = {}, {}
    cash_s = cash_a = invested = 0.0
    series, flows_s = [], []
    for m in months:
        flow = 0.0
        for i, n in enumerate(niches):
            k = (m.to_period("M") - n["start"].to_period("M")).n
            if 0 <= k < DCA_M:
                avail = [t for t in n["members"] if not pd.isna(px[t].get(m, np.nan))]
                if avail:
                    for t in avail:
                        units[(i, t)] = units.get((i, t), 0) + AMT / len(avail) / px[t][m]
                    aunits[i] = aunits.get(i, 0) + AMT / acwi[m]
                    invested += AMT
                    flow -= AMT
                    n["inv"] = n.get("inv", 0) + AMT
                    n.setdefault("buys", []).append(str(m.date())[:7])
            if k == HOLD and n.get("inv"):
                v = sum(u * px[t][m] for (j, t), u in units.items() if j == i and u and not pd.isna(px[t][m]))
                va = aunits.get(i, 0) * acwi[m]
                n.update(final=v, final_a=va, sold=str(m.date())[:7])
                cash_s += v
                cash_a += va
                for key in [x for x in units if x[0] == i]:
                    units[key] = 0
                aunits[i] = 0
        vs = cash_s + sum(u * px[t][m] for (j, t), u in units.items() if u and not pd.isna(px[t].get(m, np.nan)))
        va = cash_a + sum(u * acwi[m] for u in aunits.values())
        series.append({"m": str(m.date())[:7], "inv": round(invested), "s": round(vs), "a": round(va),
                       "active": sum(1 for n in niches if 0 <= (m.to_period("M") - n["start"].to_period("M")).n < DCA_M)})
        flows_s.append(flow)
    last = months[-1]
    for i, n in enumerate(niches):
        if n.get("inv") and "final" not in n:
            n["final"] = sum(u * px[t][last] for (j, t), u in units.items() if j == i and u and not pd.isna(px[t][last]))
            n["final_a"] = aunits.get(i, 0) * acwi[last]
            n["sold"] = "still held"
    fs = flows_s[:-1] + [flows_s[-1] + series[-1]["s"]]
    fa = flows_s[:-1] + [flows_s[-1] + series[-1]["a"]]
    out = {"series": series, "irr_s": irr(fs), "irr_a": irr(fa),
           "niches": [{"need": n["need"], "signal": n["signal"], "start": str(n["start"].date())[:7],
                       "buys": f"{n['buys'][0]} → {n['buys'][-1]}", "members": n["members"], "inv": n["inv"],
                       "value": n["final"], "value_a": n["final_a"], "ret": n["final"] / n["inv"] - 1,
                       "ret_a": n["final_a"] / n["inv"] - 1, "sold": n["sold"]}
                      for n in niches if n.get("inv")]}
    out["members_filter"] = members
    if not save:
        return out
    os.makedirs(os.path.join(HERE, "reports"), exist_ok=True)
    with open(os.path.join(HERE, "reports", "portfolio_backtest.json"), "w") as f:
        json.dump(out, f, indent=1, default=str)
    return out


if __name__ == "__main__":
    o = run()
    s = o["series"][-1]
    print(f"invested {s['inv']}  strategy {s['s']} ({s['s']/s['inv']-1:+.0%}, IRR {o['irr_s']:.1%}/yr)  "
          f"ACWI {s['a']} ({s['a']/s['inv']-1:+.0%}, IRR {o['irr_a']:.1%}/yr)  niches {len(o['niches'])}")
    for n in o["niches"]:
        print(f"  {n['start']} {n['need'][:40]:<40} {len(n['members']):>2} stocks {n['ret']*100:+5.0f}% vs ACWI {n['ret_a']*100:+4.0f}%  {n['sold']}")


HTML = r"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content="noindex,nofollow"><title>Notes — replay</title>
<style>
.viz-root{color-scheme:light;--surface-1:#fff;--page:#fbfbfa;--text-primary:#191919;--text-secondary:#666;--grid:#ececec;--axis:#c9c9c9;
--series-1:#257de0;--series-2:#f47230;--neutral:#8a8a8a;--hold:#a9cdf5;--pos:#11703f;--neg:#b3261e}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;--surface-1:#191919;--page:#111;--text-primary:#efefef;
--text-secondary:#9c9c9c;--grid:#2a2a2a;--axis:#444;--series-1:#338ced;--series-2:#e76624;--neutral:#8d8d8d;--hold:#1f4775;--pos:#5fd08f;--neg:#ff8a80}}
*{box-sizing:border-box}body{margin:0}.viz-root{background:var(--page);color:var(--text-primary);font:14px/1.45 -apple-system,BlinkMacSystemFont,Inter,Segoe UI,sans-serif;min-height:100vh}
main{max-width:1100px;margin:0 auto;padding:22px 16px 60px}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 6px}
.sub{color:var(--text-secondary);font-size:13px}.card{background:var(--surface-1);border:1px solid var(--grid);border-radius:10px;padding:14px;margin:10px 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:14px 0}
.tile{background:var(--surface-1);border:1px solid var(--grid);border-radius:10px;padding:12px 14px}.tile .k{color:var(--text-secondary);font-size:12px}
.tile .v{font-size:24px;font-weight:650;font-variant-numeric:tabular-nums;margin-top:2px}.tile .d{font-size:12px;color:var(--text-secondary)}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--text-secondary);margin:2px 0 6px}
svg text{fill:var(--text-secondary);font-size:11px}.tip{position:fixed;pointer-events:none;background:var(--surface-1);border:1px solid var(--axis);border-radius:8px;
padding:8px 10px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.15);display:none;z-index:9;min-width:170px}.tip b{font-variant-numeric:tabular-nums}
table{border-collapse:collapse;width:100%;font-size:12.5px}th,td{padding:5px 6px;border-bottom:1px solid var(--grid);text-align:left;vertical-align:top}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.pos{color:var(--pos)}.neg{color:var(--neg)}
.note{font-size:12px;color:var(--text-secondary);margin-top:8px}@media (max-width:700px){.hm{display:none}}
</style></head><body class=viz-root><main>
<h1>Niche DCA strategy — replay on past data</h1>
<div class=sub>Every niche where the tool's SEC-filing signal fired (2020–2025): €100 a month for 12 months, starting 6 months after the signal,
split equally over the supplier companies mentioning the need; each niche sold 36 months after its first buy. The global ETF (ACWI) gets the
exact same euros on the same dates. Prices to __LAST__.</div>
<div class=tiles id=tiles></div>
<h2>Portfolio value over time</h2>
<div class=legend><span><span class=sw style="background:var(--series-1)"></span>Niche baskets</span><span><span class=sw style="background:var(--series-2)"></span>Global ETF (ACWI), same cash flows</span><span><span class=sw style="background:var(--neutral)"></span>Money put in</span></div>
<div class=card><svg id=line width=100% height=340></svg></div>
<h2>How the DCA happened — € invested per month</h2>
<div class=sub>Each niche adds €100/month during its 12-month buying window, so the monthly amount rises when several niches fire at once.</div>
<div class=card><svg id=bars width=100% height=150></svg></div>
<h2>Each niche: buying window, holding period, result</h2>
<div class=legend><span><span class=sw style="background:var(--series-1)"></span>Buying (12 months)</span><span><span class=sw style="background:var(--hold)"></span>Holding until sold (month 36)</span></div>
<div class=card><svg id=gantt width=100%></svg></div>
<h2>Table</h2>
<div class=card style="overflow-x:auto"><table id=tbl></table></div>
<div class=note>Honest limits: the needs list was written in 2026 knowing which bottlenecks became big (biggest bias); companies that delisted drop out
of the free data; members are US-listed SEC filers only; no taxes or fees. Not investment advice.</div>
</main><div class=tip id=tip></div>
<script>
const D=__DATA__;const S=D.series;const tip=document.getElementById('tip');
const eur=v=>'€'+Math.round(v).toLocaleString('en-US');const pct=v=>(v>=0?'+':'')+Math.round(v*100)+'%';
const last=S[S.length-1];
document.getElementById('tiles').innerHTML=[
 ['Money put in',eur(last.inv),D.niches.length+' niches'],
 ['Niche baskets now',eur(last.s),pct(last.s/last.inv-1)+' · '+(D.irr_s*100).toFixed(1)+'%/yr'],
 ['Global ETF now',eur(last.a),pct(last.a/last.inv-1)+' · '+(D.irr_a*100).toFixed(1)+'%/yr'],
 ['Extra profit vs ETF',eur(last.s-last.a),'']
].map(t=>`<div class=tile><div class=k>${t[0]}</div><div class=v>${t[1]}</div><div class=d>${t[2]}</div></div>`).join('');
function css(n){return getComputedStyle(document.body).getPropertyValue(n).trim()}
function ns(t,a){const e=document.createElementNS('http://www.w3.org/2000/svg',t);for(const k in a)e.setAttribute(k,a[k]);return e}
function showTip(ev,html){tip.innerHTML=html;tip.style.display='block';const x=Math.min(ev.clientX+14,innerWidth-200);tip.style.left=x+'px';tip.style.top=(ev.clientY+14)+'px'}
function hide(){tip.style.display='none'}
function line(){const svg=document.getElementById('line');svg.innerHTML='';const W=svg.clientWidth,H=340,L=58,R=110,T=12,B=26;
 const n=S.length,mx=Math.max(...S.map(s=>Math.max(s.s,s.a,s.inv)))*1.05;const x=i=>L+(W-L-R)*i/(n-1),y=v=>T+(H-T-B)*(1-v/mx);
 const step=mx>80000?20000:10000;for(let v=0;v<=mx;v+=step){svg.append(ns('line',{x1:L,x2:W-R,y1:y(v),y2:y(v),stroke:css('--grid')}));const t=ns('text',{x:L-6,y:y(v)+4,'text-anchor':'end'});t.textContent=v?'€'+v/1000+'k':'0';svg.append(t)}
 S.forEach((s,i)=>{if(s.m.endsWith('-01')){const t=ns('text',{x:x(i),y:H-8,'text-anchor':'middle'});t.textContent=s.m.slice(0,4);svg.append(t)}});
 const path=(k,c,dash)=>{svg.append(ns('path',{d:S.map((s,i)=>(i?'L':'M')+x(i).toFixed(1)+','+y(s[k]).toFixed(1)).join(''),fill:'none',stroke:c,'stroke-width':2,'stroke-dasharray':dash||'','stroke-linejoin':'round'}))};
 path('inv',css('--neutral'),'4 4');path('a',css('--series-2'));path('s',css('--series-1'));
 const lab=(k,txt)=>{const t=ns('text',{x:W-R+8,y:y(last[k])+4});t.textContent=txt+' '+eur(last[k]);t.style.fill=css('--text-primary');svg.append(t)};
 const ys=[['s','Baskets'],['a','ETF'],['inv','Put in']].map(([k,t])=>({k,t,y:y(last[k])})).sort((a,b)=>a.y-b.y);
 for(let i=1;i<ys.length;i++)if(ys[i].y-ys[i-1].y<14)ys[i].y=ys[i-1].y+14;
 ys.forEach(o=>{const t=ns('text',{x:W-R+8,y:o.y+4});t.textContent=o.t+' '+eur(last[o.k]);t.style.fill=css('--text-primary');svg.append(t)});
 const cross=ns('line',{y1:T,y2:H-B,stroke:css('--axis'),visibility:'hidden'});svg.append(cross);
 const dots=['s','a'].map(k=>{const c=ns('circle',{r:4.5,fill:css(k=='s'?'--series-1':'--series-2'),stroke:css('--surface-1'),'stroke-width':2,visibility:'hidden'});svg.append(c);return [k,c]});
 const hit=ns('rect',{x:L,y:T,width:W-L-R,height:H-T-B,fill:'transparent'});svg.append(hit);
 hit.addEventListener('mousemove',ev=>{const r=svg.getBoundingClientRect();const i=Math.max(0,Math.min(n-1,Math.round((ev.clientX-r.left-L)/(W-L-R)*(n-1))));const s=S[i];
  cross.setAttribute('x1',x(i));cross.setAttribute('x2',x(i));cross.setAttribute('visibility','visible');dots.forEach(([k,c])=>{c.setAttribute('cx',x(i));c.setAttribute('cy',y(s[k]));c.setAttribute('visibility','visible')});
  showTip(ev,`<div style="color:var(--text-secondary)">${s.m} · ${s.active} niche(s) buying</div><div><span class=sw style="background:var(--series-1)"></span>Baskets <b>${eur(s.s)}</b></div><div><span class=sw style="background:var(--series-2)"></span>ETF <b>${eur(s.a)}</b></div><div><span class=sw style="background:var(--neutral)"></span>Put in <b>${eur(s.inv)}</b></div>`)});
 hit.addEventListener('mouseleave',()=>{hide();cross.setAttribute('visibility','hidden');dots.forEach(([k,c])=>c.setAttribute('visibility','hidden'))})}
function bars(){const svg=document.getElementById('bars');svg.innerHTML='';const W=svg.clientWidth,H=150,L=58,R=110,T=8,B=22;const n=S.length;
 const amt=S.map((s,i)=>i?s.inv-S[i-1].inv:s.inv);const mx=Math.max(...amt)*1.1;const bw=(W-L-R)/n;const y=v=>T+(H-T-B)*(1-v/mx);
 [0,Math.round(mx/2/100)*100].forEach(v=>{svg.append(ns('line',{x1:L,x2:W-R,y1:y(v),y2:y(v),stroke:css('--grid')}));const t=ns('text',{x:L-6,y:y(v)+4,'text-anchor':'end'});t.textContent='€'+v;svg.append(t)});
 S.forEach((s,i)=>{if(s.m.endsWith('-01')){const t=ns('text',{x:L+bw*(i+.5),y:H-6,'text-anchor':'middle'});t.textContent=s.m.slice(0,4);svg.append(t)}
  if(amt[i]>0){const h=(H-T-B)*amt[i]/mx;const r=ns('rect',{x:L+bw*i+1,y:y(amt[i]),width:Math.max(1,bw-2),height:h,rx:Math.min(2,bw/3),fill:css('--series-1')});svg.append(r)}
  const hr=ns('rect',{x:L+bw*i,y:T,width:bw,height:H-T-B,fill:'transparent'});hr.addEventListener('mousemove',ev=>showTip(ev,`${s.m}<br>invested <b>${eur(amt[i])}</b> · ${s.active} niche(s) buying`));hr.addEventListener('mouseleave',hide);svg.append(hr)})}
function gantt(){const svg=document.getElementById('gantt');svg.innerHTML='';const N=D.niches,rowH=22,W=svg.clientWidth,L=Math.min(250,W*0.36),R=92,T=18;const H=T+N.length*rowH+20;svg.setAttribute('height',H);
 const m0=S[0].m,mi=m=>{const [a,b]=m.split('-').map(Number),[c,d]=m0.split('-').map(Number);return (a-c)*12+(b-d)};const n=S.length;const x=i=>L+(W-L-R)*i/(n-1);
 S.forEach((s,i)=>{if(s.m.endsWith('-01')){svg.append(ns('line',{x1:x(i),x2:x(i),y1:T-4,y2:H-18,stroke:css('--grid')}));const t=ns('text',{x:x(i),y:12,'text-anchor':'middle'});t.textContent=s.m.slice(0,4);svg.append(t)}});
 N.forEach((d,k)=>{const yy=T+k*rowH;const s=mi(d.start),e=s+12,sold=d.sold=='still held'?n-1:mi(d.sold);
  const t=ns('text',{x:L-8,y:yy+14,'text-anchor':'end'});t.textContent=(d.need.length>34?d.need.slice(0,33)+'…':d.need);t.style.fill=css('--text-primary');svg.append(t);
  svg.append(ns('rect',{x:x(Math.min(e,n-1)),y:yy+6,width:Math.max(0,x(sold)-x(Math.min(e,n-1))),height:10,rx:3,fill:css('--hold')}));
  svg.append(ns('rect',{x:x(s),y:yy+5,width:Math.max(2,x(Math.min(e,n-1))-x(s)-2),height:12,rx:3,fill:css('--series-1')}));
  const r=ns('text',{x:W-R+8,y:yy+14});r.textContent=pct(d.ret)+(d.sold=='still held'?' (open)':'');r.style.fill=css(d.ret>=d.ret_a?'--pos':'--neg');r.style.fontWeight=600;svg.append(r);
  const hr=ns('rect',{x:0,y:yy+1,width:W,height:rowH-2,fill:'transparent'});hr.addEventListener('mousemove',ev=>showTip(ev,`<b>${d.need}</b><br>signal ${d.signal} · bought ${d.buys} · sold ${d.sold}<br>${d.members.length} stocks: ${d.members.slice(0,10).join(', ')}${d.members.length>10?'…':''}<br>€${d.inv} → <b>${eur(d.value)}</b> (${pct(d.ret)}) · ETF ${eur(d.value_a)} (${pct(d.ret_a)})`));hr.addEventListener('mouseleave',hide);svg.append(hr)})}
function table(){const rows=D.niches.map(d=>`<tr><td>${d.need}<div class=sub>${d.members.slice(0,8).join(', ')}${d.members.length>8?'…':''}</div></td><td class=hm>${d.signal}</td><td class=hm>${d.buys}</td><td>${d.sold}</td><td class=n>€${d.inv}</td><td class=n><b>${eur(d.value)}</b></td><td class="n ${d.ret>=0?'pos':'neg'}">${pct(d.ret)}</td><td class=n>${pct(d.ret_a)}</td></tr>`).join('');
 document.getElementById('tbl').innerHTML=`<tr><th>Niche (members)</th><th class=hm>Signal</th><th class=hm>Bought</th><th>Sold</th><th>In</th><th>Value</th><th>Return</th><th>ETF same €</th></tr>`+rows}
function all(){line();bars();gantt()}table();all();addEventListener('resize',all);matchMedia('(prefers-color-scheme: dark)').addEventListener('change',all);
</script></body></html>"""


def write_html(o):
    path = os.path.join(HERE, "reports", "portfolio_backtest.html")
    with open(path, "w") as f:
        f.write(HTML.replace("__DATA__", json.dumps(o, default=str)).replace("__LAST__", o["series"][-1]["m"]))
    return path


if __name__ == "__main__":
    print(write_html(json.load(open(os.path.join(HERE, "reports", "portfolio_backtest.json")))))
