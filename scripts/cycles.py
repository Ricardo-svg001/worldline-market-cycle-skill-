#!/usr/bin/env python3
"""Deterministic daily market cycles, discovery, statistical report, and charts."""
from __future__ import annotations
import argparse
import base64
import csv
import hashlib
import html
import io
import json
import math
import os
import statistics as st
import sys
from dataclasses import dataclass, asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

DEFAULT_THRESHOLDS = (0.15, 0.20, 0.25, 0.30)
DEFAULT_PULLBACK_THRESHOLDS = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30)

@dataclass(frozen=True)
class Point:
    day: date
    close: float

@dataclass(frozen=True)
class Cycle:
    kind: str
    start: Point
    end: Point
    start_confirm: date
    end_confirm: date
    left_censored: bool = False

    def record(self):
        ret = (self.end.close / self.start.close - 1) * 100
        return {
            "kind": self.kind, "start_date": self.start.day.isoformat(),
            "start_price": self.start.close, "end_date": self.end.day.isoformat(),
            "end_price": self.end.close, "return_pct": ret,
            "magnitude_pct": ret if self.kind == "bull" else -ret,
            "calendar_days": (self.end.day - self.start.day).days,
            "start_confirm_date": self.start_confirm.isoformat(),
            "end_confirm_date": self.end_confirm.isoformat(),
            "left_censored": self.left_censored,
        }

def date_value(s):
    s = str(s).strip().replace("/", "-")
    parts = s.split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts) and len(parts[0]) <= 3 and len(parts[2]) <= 2:
        return date(int(parts[0])+1911, int(parts[1]), int(parts[2]))
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        for fmt in ("%m-%d-%Y", "%Y-%m-%d", "%Y%m%d"):
            try: return datetime.strptime(s, fmt).date()
            except ValueError: pass
        raise ValueError(f"Unrecognized date: {s!r}")

def normalize(pairs):
    values = {}; invalid = 0; identical = 0
    for raw_day, raw_close in pairs:
        try:
            d = date_value(raw_day)
            v = float(str(raw_close).replace(",", "").strip())
            if not math.isfinite(v) or v <= 0:
                invalid += 1; continue
        except (ValueError, TypeError):
            invalid += 1; continue
        if d in values:
            if not math.isclose(values[d], v, abs_tol=1e-8, rel_tol=0):
                raise ValueError(f"Conflicting duplicate close on {d}: {values[d]} vs {v}")
            identical += 1
        values[d] = v
    points = [Point(d, v) for d, v in sorted(values.items())]
    if len(points) < 2: raise ValueError("Fewer than two valid positive daily prices")
    return points, {"invalid_or_missing_rows": invalid, "identical_duplicates": identical}

def csv_data(content, date_col, price_col, no_header=False):
    f = io.StringIO(content.lstrip("\ufeff"))
    if no_header:
        if not date_col.isdigit() or not price_col.isdigit():
            raise ValueError("Headerless CSV requires numeric zero-based column indexes")
        i,j = int(date_col),int(price_col)
        return [(r[i],r[j]) for r in csv.reader(f) if len(r)>max(i,j)]
    r=csv.DictReader(f)
    fields={str(k).strip().lower():k for k in r.fieldnames or []}
    # FRED date or conventional close/price columns
    d=fields.get(date_col.lower()); p=fields.get(price_col.lower())
    if not d or not p:
        raise ValueError(f"Column not found. Columns: {list(fields)}; use --date-column / --price-column")
    return [(x.get(d), x.get(p)) for x in r]

def fetch(url):
    with urlopen(Request(url, headers={"User-Agent":"Mozilla/5.0 (historical research)"}), timeout=45) as r:
        return r.read()

def discover_data(args):
    meta={"symbol":args.symbol, "basis":args.basis, "currency":args.currency,
          "provider":args.provider, "retrieved_utc":datetime.now(timezone.utc).isoformat(),
          "frequency":"daily", "source_timezone":args.timezone}
    if args.provider=="csv":
        if not args.input: raise ValueError("CSV provider requires --input")
        raw=Path(args.input).read_bytes()
        pairs=csv_data(raw.decode(args.encoding), args.date_column,args.price_column,args.no_header)
        meta["source"]=args.source_url or str(Path(args.input).name)
    elif args.provider=="cboe-spx":
        if args.symbol.upper() not in ("^GSPC","SPX","S&P 500"): raise ValueError("Cboe SPX provider is only for SPX")
        if args.basis!="price": raise ValueError("Cboe SPX is a price index")
        url="https://cdn.cboe.com/api/global/us_indices/daily_prices/SPX_History.csv"
        raw=fetch(url); pairs=csv_data(raw.decode("utf-8-sig"),"DATE","SPX")
        meta.update(source=url,source_timezone="America/New_York",currency="USD")
    elif args.provider=="fred":
        url="https://fred.stlouisfed.org/graph/fredgraph.csv?"+urlencode({"id":args.symbol})
        raw=fetch(url); decoded=raw.decode("utf-8-sig")
        try: pairs=csv_data(decoded,"observation_date",args.symbol)
        except ValueError: pairs=csv_data(decoded,"DATE",args.symbol)
        meta["source"]=url
    else:
        url="https://query1.finance.yahoo.com/v8/finance/chart/"+quote(args.symbol,safe="")+"?range=max&interval=1d&events=history"
        raw=fetch(url); obj=json.loads(raw)
        if obj["chart"].get("error") or not obj["chart"].get("result"): raise ValueError("Yahoo chart returned no history")
        j=obj["chart"]["result"][0]; jm=j["meta"]
        zone=ZoneInfo(jm["exchangeTimezoneName"])
        if args.basis=="total-return":
            vals=j["indicators"]["adjclose"][0]["adjclose"]
        else: vals=j["indicators"]["quote"][0]["close"]
        pairs=[(datetime.fromtimestamp(t,zone).date().isoformat(), v) for t,v in zip(j["timestamp"],vals)]
        meta.update(source=url,source_timezone=jm["exchangeTimezoneName"],
                    currency=jm.get("currency"), provider_instrument_type=jm.get("instrumentType"))
    points, quality=normalize(pairs)
    today=datetime.now(ZoneInfo(meta.get("source_timezone") or "UTC")).date()
    cutoff=date_value(args.as_of) if args.as_of else today-timedelta(days=1)
    if cutoff>today: raise ValueError("Requested as-of is in the future")
    answer=[x for x in points if x.day<=cutoff]
    if len(answer)<2: raise ValueError("No usable daily series before cutoff")
    meta.update(quality, excluded_after_cutoff=len(points)-len(answer),
                as_of=cutoff.isoformat(),raw_sha256=hashlib.sha256(raw).hexdigest())
    return answer, meta

def check_freq(p):
    gaps=[(b.day-a.day).days for a,b in zip(p,p[1:])]
    if st.median(gaps)>4: raise ValueError("Data do not resemble daily bars (median calendar gap >4); no interpolation")
    warnings=[]
    long=[(a.day.isoformat(),b.day.isoformat(),(b.day-a.day).days) for a,b in zip(p,p[1:]) if (b.day-a.day).days>14]
    if long: warnings.append(f"{len(long)} gaps over 14 calendar days; verify suspensions or missing records")
    return {"median_calendar_gap":st.median(gaps),"long_gaps":long,"warnings":warnings}

def cycles(points, threshold):
    if not 0<threshold<1: raise ValueError("threshold must be in (0,1)")
    if len(points)<2: return [],None
    ratio=1-threshold
    low=high=points[0]; state="unknown"; start_confirm=points[0].day; censored=True
    out=[]
    for p in points[1:]:
        if state=="unknown":
            if p.close<low.close: low=p
            if p.close>high.close: high=p
            if p.close<=high.close*ratio:
                state="bear"; low=p; start_confirm=p.day; censored=True
            elif p.close>=low.close/ratio:
                state="bull"; high=p; start_confirm=p.day; censored=True
        elif state=="bear":
            if p.close<low.close: low=p
            elif p.close>=low.close/ratio:
                out.append(Cycle("bear",high,low,start_confirm,p.day,censored))
                state="bull";high=p;start_confirm=p.day;censored=False
        else:
            if p.close>high.close: high=p
            elif p.close<=high.close*ratio:
                out.append(Cycle("bull",low,high,start_confirm,p.day,censored))
                state="bear";low=p;start_confirm=p.day;censored=False
    current=None
    if state!="unknown":
        start,end=(low,high) if state=="bull" else (high,low)
        current={"kind":state,"start_date":start.day.isoformat(),"start_price":start.close,
                 "extreme_date":end.day.isoformat(),"extreme_price":end.close,
                 "extreme_return_pct":(end.close/start.close-1)*100,
                 "last_date":points[-1].day.isoformat(),"last_price":points[-1].close,
                 "last_return_pct":(points[-1].close/start.close-1)*100,"left_censored":censored,
                 "status":"open_unconfirmed"}
    return out,current

def completed_in(records,start,end):
    return [x for x in records if not x.left_censored and x.start.day>=start and x.end.day<=end and x.end_confirm<=end]

def years(start,end): return round((end-start).days/365.2425,2)

def quantile(values,q):
    a=sorted(values); pos=(len(a)-1)*q; i=int(pos); j=min(i+1,len(a)-1)
    return a[i]+(a[j]-a[i])*(pos-i)

def wilson(count,n,confidence):
    if n==0:return None
    z=st.NormalDist().inv_cdf((1+confidence)/2); p=count/n;den=1+z*z/n
    center=(p+z*z/(2*n))/den; half=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return [max(0,center-half)*100,min(1,center+half)*100]

def summarize(records,kind,confidence):
    from scipy.stats import t
    rows=[x.record() for x in records if x.kind==kind]
    v=[x["magnitude_pct"] for x in rows]; n=len(v)
    res={"count":n,"warning":("fewer than 10 cycles; very thin sample" if n<10 else
          "10–29 cycles; exploratory" if n<30 else "cycles are not necessarily independent"),
         "mean":st.mean(v) if n else None,"median":st.median(v) if n else None,
         "sd":st.stdev(v) if n>1 else None,"min":min(v) if n else None,"max":max(v) if n else None,
         "median_days":st.median(x["calendar_days"] for x in rows) if n else None,
         "empirical_95pct_range":[quantile(v,.025),quantile(v,.975)] if n else None,
         "mean_ci":None,"confidence":confidence,"levels":[]}
    if n<2:return res
    mu,sd=res["mean"],res["sd"]
    half=float(t.ppf((1+confidence)/2,n-1))*sd/math.sqrt(n)
    res["mean_ci"]=[mu-half,mu+half]
    if sd==0: return res # no non-degenerate empirical z-score distribution
    for k in (1,2,3):
        lo,hi=mu-k*sd,mu+k*sd;up=sum(x>=hi for x in v);down=sum(x<=lo for x in v);inside=sum(lo<=x<=hi for x in v)
        res["levels"].append({"k":k,"lower":lo,"upper":hi,"upper_count":up,"lower_count":down,
          "inside_count":inside,"upper_pct":100*up/n,"lower_pct":100*down/n,"inside_pct":100*inside/n,
          "upper_wilson_ci":wilson(up,n,confidence),"lower_wilson_ci":wilson(down,n,confidence),
          "normal_upper_pct":100*(1-st.NormalDist().cdf(k)),
          "normal_inside_pct":100*(2*st.NormalDist().cdf(k)-1)})
    return res

def write_prices(path, points):
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.writer(f);w.writerow(["Date","Close"]);w.writerows((x.day.isoformat(),x.close) for x in points)

def recommend(points,primary=.20):
    first,last=points[0].day,points[-1].day
    records,_=cycles(points,primary)
    starts={first,max(first,date(1990,1,1))}
    for n in (10,20,30):starts.add(max(first,last-timedelta(days=round(n*365.2425))))
    candidates=[]
    for start in sorted(starts):
        rows=completed_in(records,start,last)
        candidates.append({"start":start.isoformat(),"end":last.isoformat(),"years":years(start,last),
             "bulls":sum(x.kind=="bull" for x in rows),"bears":sum(x.kind=="bear" for x in rows)})
    # Prefer recent <=~30-year representative window with >=20 waves; otherwise maximize coverage.
    choices=[c for c in candidates if c["years"]<=30.1 and min(c["bulls"],c["bears"])>=20]
    rec=max(choices,key=lambda c:c["years"]) if choices else candidates[0]
    reason=("Recent window with at least 20 bull and bear samples; verify regime and basis."
            if choices else "Full available history maximizes complete cycles; if still thin, disclose and test fixed 15% threshold.")
    return {"recommended":rec,"reason":reason,"candidates":candidates}

def json_write(path,obj):path.write_text(json.dumps(obj,indent=2,allow_nan=False,ensure_ascii=False),encoding="utf-8")

def discover(args):
    points,meta=discover_data(args);meta.update(check_freq(points))
    meta.update(first=points[0].day.isoformat(),last=points[-1].day.isoformat(),
                observations=len(points),available_years=years(points[0].day,points[-1].day),
                recommendation=recommend(points,args.primary))
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    write_prices(out/"prices.csv",points);meta["normalized_sha256"]=hashlib.sha256((out/"prices.csv").read_bytes()).hexdigest();json_write(out/"coverage.json",meta)
    print(json.dumps(meta,ensure_ascii=False,indent=2))

def figures(points,records,stats,start,end,output,label,threshold):
    os.environ.setdefault("MPLCONFIGDIR",str(output/".mplconfig"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"figure.dpi":140,"font.size":10,"axes.spines.top":False,"axes.spines.right":False})
    pp=[x for x in points if start<=x.day<=end]
    def save(fig,name):
        fig.tight_layout();fig.savefig(output/name,bbox_inches="tight");plt.close(fig)
    fig,ax=plt.subplots(figsize=(12,5));ax.plot([p.day for p in pp],[p.close for p in pp],color="#94a3b8",linewidth=.9,label="Daily close")
    for c in records:
        pts=[p for p in pp if c.start.day<=p.day<=c.end.day]
        color="#087f5b" if c.kind=="bull" else "#c2410c"
        ax.plot([p.day for p in pts],[p.close for p in pts],color=color,linewidth=1.2)
        ax.scatter([c.start.day,c.end.day],[c.start.close,c.end.close],s=16,color=color,zorder=3)
    ax.set_yscale("log");ax.set_ylabel("Index / price (log scale)");ax.set_title(f"{label} | confirmed swings, {threshold:.0%} drawdown");ax.grid(alpha=.2);save(fig,"overview.png")
    fig,axs=plt.subplots(2,1,figsize=(12,8),squeeze=False)
    for ax,kind in zip(axs[:,0],("bull","bear")):
        rr=[r for r in records if r.kind==kind];v=[r.record()["magnitude_pct"] for r in rr];s=stats[kind]
        if not v: ax.text(.5,.5,"No complete cycles",ha="center",transform=ax.transAxes)
        else:
            ax.bar(range(len(v)),v,color="#087f5b" if kind=="bull" else "#c2410c");tick_step=max(1,math.ceil(len(v)/28));ticks=list(range(0,len(v),tick_step));ax.set_xticks(ticks,[rr[i].start.day.strftime("%Y-%m") for i in ticks],rotation=60,fontsize=7)
            ax.axhline(s["mean"],color="#334155",label="Mean")
            for level,color in zip(s["levels"],("#0284c7","#7c3aed","#be123c")):ax.axhline(level["upper"],color=color,ls="--",lw=.8,label=f"+{level['k']} SD")
            ax.legend(fontsize=8,ncol=4)
        ax.set_title(f"{kind.title()} magnitude (n={len(v)})");ax.set_ylabel("%")
    save(fig,"returns.png")
    fig,axs=plt.subplots(1,2,figsize=(12,4))
    for ax,kind in zip(axs,("bull","bear")):
        v=[r.record()["magnitude_pct"] for r in records if r.kind==kind];s=stats[kind]
        if len(v)>=10: ax.hist(v,bins=min(16,max(5,round(math.sqrt(len(v))))),color="#2563eb",alpha=.8)
        elif v: ax.scatter(v,[0]*len(v),color="#2563eb");ax.set_yticks([]);ax.set_ylim(-.5,.5)
        else: ax.text(.5,.5,"No complete cycles",ha="center",transform=ax.transAxes)
        if v: ax.axvline(s["mean"],color="#111827",label="Mean");ax.legend()
        ax.set_xlabel("Magnitude (%)");ax.set_title(f"{kind.title()} distribution (n={len(v)})")
    save(fig,"distribution.png")
    fig,axs=plt.subplots(1,2,figsize=(11,4))
    for ax,kind in zip(axs,("bull","bear")):
        lv=stats[kind]["levels"]
        if lv:
            x=[a["k"] for a in lv];ax.bar([i-.18 for i in x],[a["upper_pct"] for a in lv],width=.36,label="Empirical",color="#2563eb")
            ax.bar([i+.18 for i in x],[a["normal_upper_pct"] for a in lv],width=.36,label="Normal theory",color="#cbd5e1")
            ax.set_xticks(x,["1 SD","2 SD","3 SD"]);ax.legend(fontsize=8)
        else:ax.text(.5,.5,"SD/tail unavailable",ha="center",transform=ax.transAxes)
        ax.set_ylim(0,100);ax.set_title(f"{kind.title()} upper tail (n={stats[kind]['count']})");ax.set_ylabel("%")
    save(fig,"tail-probabilities.png")

def pullback_analysis(points, start, end, thresholds, confidence, models):
    """Independent confirmed peak-to-trough samples for each resolution."""
    output = {}
    for d in thresholds:
        key = str(d)
        if key in models:
            m = models[key]
            rows = [r for r in m["cycles"] if r["kind"] == "bear"]
            stats = m["stats"]["bear"]
            current = m["current"]
        else:
            records, current = cycles(points, d)
            done = completed_in(records, start, end)
            rows = [r.record() for r in done if r.kind == "bear"]
            stats = summarize(done, "bear", confidence)
        output[key] = {"drawdown": d, "recovery": d/(1-d), "stats": stats,
                       "cycles": rows, "current": current}
    return output


def write_pullbacks(out, pullbacks, primary):
    import matplotlib.pyplot as plt
    # Magnitudes are positive; signed returns remain in the detailed rows.
    with (out/"pullback-statistics.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["threshold_pct","inverse_recovery_pct","count","mean_loss_pct","median_loss_pct",
                    "sample_sd_pp","confidence_pct","mean_ci_low_pct","mean_ci_high_pct",
                    "min_loss_pct","max_loss_pct","median_days","warning"])
        for m in pullbacks.values():
            s=m["stats"]; ci=s["mean_ci"] or [None,None]
            w.writerow([m["drawdown"]*100,m["recovery"]*100,s["count"],s["mean"],s["median"],s["sd"],
                        s["confidence"]*100,*ci,s["min"],s["max"],s["median_days"],s["warning"]])
    fields = ["threshold_pct","kind","start_date","start_price","end_date","end_price",
              "return_pct","magnitude_pct","calendar_days","start_confirm_date","end_confirm_date","left_censored"]
    with (out/"pullbacks.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for m in pullbacks.values():
            for r in m["cycles"]: w.writerow({"threshold_pct":m["drawdown"]*100,**r})
    fig, (ax, bx)=plt.subplots(2,1,figsize=(10,8))
    for i,m in enumerate(pullbacks.values()):
        s=m["stats"]
        if s["count"]:
            ax.scatter(i-.10,s["mean"],color="#c2410c",label="Mean" if i==0 else None)
            ax.scatter(i+.10,s["median"],marker="D",color="#334155",label="Median" if i==0 else None)
            if s["mean_ci"] is not None:
                lo,hi=s["mean_ci"]
                ax.errorbar(i-.10,s["mean"],yerr=[[s["mean"]-lo],[hi-s["mean"]]],fmt="none",
                            color="#c2410c",capsize=4)
            if s["sd"] is not None: bx.bar(i,s["sd"],color="#c2410c",alpha=.8)
        else: ax.text(i,0,"N/A",ha="center",fontsize=8)
    labels=[f"{m['drawdown']:.0%}"+(" (primary)" if m["drawdown"]==primary else "")+
            f"\nn={m['stats']['count']}" for m in pullbacks.values()]
    from matplotlib.lines import Line2D
    ax.legend(handles=[Line2D([],[],marker="o",linestyle="none",color="#c2410c",label="Mean + mean CI"),
                       Line2D([],[],marker="D",linestyle="none",color="#334155",label="Median")])
    for a in (ax,bx): a.set_xticks(range(len(labels)),labels); a.grid(axis="y",alpha=.2)
    ax.set_title("Confirmed peak-to-trough pullbacks | separate thresholds"); ax.set_ylabel("Loss magnitude (%)")
    bx.set_ylabel("Sample SD (percentage points)"); bx.set_title("Variation of pullback magnitudes (missing SD = unavailable)")
    fig.tight_layout();fig.savefig(out/"pullback-statistics.png",bbox_inches="tight");plt.close(fig)


def make_report(out,summary,records):
    h=html.escape; label=h(summary["label"])
    def num(v):return "N/A" if v is None else f"{v:.2f}"
    def interval(v):return "N/A" if v is None else " to ".join(num(x) for x in v)
    img=lambda p: '<img alt="'+h(p)+'" src="data:image/png;base64,'+base64.b64encode((out/p).read_bytes()).decode()+'">'
    primary=summary["models"][str(summary["primary"])]
    sections=[]
    for kind in ("bull","bear"):
        s=primary["stats"][kind]; conf=s["confidence"]*100
        rows="".join(f"<tr><td>{a['k']}</td><td>{num(a['lower'])}</td><td>{num(a['upper'])}</td><td>{a['upper_count']}/{s['count']} ({num(a['upper_pct'])}%)</td><td>{interval(a['upper_wilson_ci'])}</td><td>{num(a['inside_pct'])}%</td><td>{num(a['normal_upper_pct'])}%</td></tr>" for a in s["levels"])
        sections.append(f"<h2>{kind.title()} magnitudes</h2><p>n={s['count']} · mean {num(s['mean'])}% · median {num(s['median'])}% · sample SD {num(s['sd'])} pp · range {num(s['min'])}% to {num(s['max'])}% · median duration {num(s['median_days'])} days</p><p>{conf:g}% Student-t mean CI: {interval(s['mean_ci'])}% · descriptive 2.5–97.5 percentile: {interval(s['empirical_95pct_range'])}% · {h(s['warning'])}</p><table><thead><tr><th>k</th><th>Lower %</th><th>Upper %</th><th>Empirical upper</th><th>Wilson interval %</th><th>Inside ±kSD</th><th>Normal upper</th></tr></thead><tbody>{rows}</tbody></table>")
    history="".join(f"<tr><td>{r['kind']}</td><td>{r['start_date']}</td><td>{r['start_price']:,.4f}</td><td>{r['end_date']}</td><td>{r['end_price']:,.4f}</td><td>{r['return_pct']:+.2f}%</td><td>{r['calendar_days']}</td><td>{r['start_confirm_date']}</td><td>{r['end_confirm_date']}</td></tr>" for r in records)
    sensitivity="".join(f"<tr><td>{float(q):.0%}</td><td>{float(q)/(1-float(q)):.2%}</td><td>{m['stats']['bull']['count']}</td><td>{num(m['stats']['bull']['mean'])}</td><td>{num(m['stats']['bull']['sd'])}</td><td>{m['stats']['bear']['count']}</td><td>{num(m['stats']['bear']['mean'])}</td><td>{num(m['stats']['bear']['sd'])}</td></tr>" for q,m in summary["models"].items())
    pullback_rows=""
    for m in summary["pullbacks"].values():
        s=m["stats"]
        pullback_rows+=f"<tr><td>{m['drawdown']:.0%}</td><td>{m['recovery']:.2%}</td><td>{s['count']}</td><td>{num(s['mean'])}</td><td>{num(s['median'])}</td><td>{num(s['sd'])}</td><td>{interval(s['mean_ci'])}</td><td>{h(s['warning'])}</td></tr>"
    pullback_open=h(json.dumps({k:m["current"] for k,m in summary["pullbacks"].items()},ensure_ascii=False,indent=2))
    pullback_table=f"""<h2>Pullback / peak-to-trough loss statistics</h2><p>Loss magnitude = 100 × (1 − trough / peak), a positive percentage; signed return is negative. Each threshold is a separate retrospective sample, not pooled. Only completed, uncensored swings are included; this is not all daily drawdowns or a prediction interval.</p><table><thead><tr><th>Drawdown threshold</th><th>Inverse recovery</th><th>n</th><th>Mean loss %</th><th>Median loss %</th><th>Sample SD pp</th><th>{summary['confidence']:.0%} mean CI %</th><th>Sample warning</th></tr></thead><tbody>{pullback_rows}</tbody></table><details><summary>Open swings by pullback threshold (excluded)</summary><pre>{pullback_open}</pre></details>"""
    current=h(json.dumps(primary["current"],ensure_ascii=False,indent=2))
    meta=h(json.dumps(summary["coverage"],ensure_ascii=False,indent=2))
    report=f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{label} market-cycle report</title><style>body{{font:16px system-ui;background:#f8fafc;color:#172033;max-width:1160px;margin:auto;padding:22px}}h1{{color:#0d5c53}}h2{{margin-top:35px}}table{{border-collapse:collapse;width:100%;display:block;overflow:auto;background:white}}th,td{{padding:8px 12px;text-align:right;white-space:nowrap;border-bottom:1px solid #e2e8f0}}th{{background:#e2e8f0}}img{{max-width:100%;height:auto}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}.warning{{background:#fff1df;padding:15px;border-left:4px solid #c2410c}}</style><h1>{label} | Historical market cycles</h1><p>{summary['start']} to {summary['end']} · drawdown {summary['primary']:.0%} · inverse recovery {summary['primary']/(1-summary['primary']):.2%}</p><p class="warning">Ex-post strength, not executable returns. Price basis and source must be verified. Mean CI assumes representative independent observations; small/dependent/skewed cycle samples make inference fragile. Wilson intervals describe counts at fitted thresholds, not guaranteed future odds. A zero observed frequency is not zero risk.</p>{''.join(sections)}{pullback_table}{img('pullback-statistics.png')}{img('overview.png')}{img('returns.png')}{img('distribution.png')}{img('tail-probabilities.png')}<h2>Completed cycle detail</h2><table><thead><tr><th>Kind</th><th>Start date</th><th>Start close</th><th>End date</th><th>End close</th><th>Return</th><th>Days</th><th>Start confirmed</th><th>End confirmed</th></tr></thead><tbody>{history}</tbody></table><h2>Threshold sensitivity</h2><table><thead><tr><th>Drawdown</th><th>Recovery</th><th>Bull n</th><th>Bull mean %</th><th>Bull SD pp</th><th>Bear n</th><th>Bear mean %</th><th>Bear SD pp</th></tr></thead><tbody>{sensitivity}</tbody></table><h2>Open cycle (excluded)</h2><pre>{current}</pre><h2>Coverage / source metadata</h2><pre>{meta}</pre></html>"""
    (out/"report.html").write_text(report,encoding="utf-8")

def analyze(args):
    if not 0<args.confidence<1:raise ValueError("Confidence must be in (0,1)")
    p=Path(args.input);points,quality=normalize(csv_data(p.read_text(encoding="utf-8-sig"),args.date_column,args.price_column))
    freq=check_freq(points);manifest=p.with_name("coverage.json")
    meta=json.loads(manifest.read_text()) if manifest.exists() else {}
    if meta.get("normalized_sha256") and hashlib.sha256(p.read_bytes()).hexdigest()!=meta["normalized_sha256"]:
        raise ValueError("Normalized input differs from coverage manifest; rerun discovery")
    rec=recommend(points,args.primary)
    start=date_value(args.start or rec["recommended"]["start"]);end=date_value(args.end or points[-1].day.isoformat())
    if start<points[0].day or end>points[-1].day or start>end:raise ValueError("Analysis range outside observed history or reversed")
    p0=[p for p in points if p.day<=end]
    thresholds=sorted(set(float(x) for x in args.thresholds.split(",") if x.strip())|{args.primary})
    if any(not 0<x<1 for x in thresholds):raise ValueError("Thresholds must be fractions within (0,1)")
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    summary={"label":args.label,"start":start.isoformat(),"end":end.isoformat(),"primary":args.primary,
      "coverage":{**meta,**quality,**freq,"first":points[0].day.isoformat(),"last":points[-1].day.isoformat(),
                  "available_years":years(points[0].day,points[-1].day),"observations":len(points),"recommendation":rec},
      "confidence":args.confidence,"models":{}}
    main=[]
    for d in thresholds:
        r,current=cycles(p0,d);done=completed_in(r,start,end)
        item={"drawdown":d,"recovery":d/(1-d),"stats":{k:summarize(done,k,args.confidence) for k in ("bull","bear")},
              "cycles":[x.record() for x in done],"excluded_complete_count":len(r)-len(done),"current":current}
        summary["models"][str(d)]=item
        if d==args.primary:main=done
    cols=["kind","start_date","start_price","end_date","end_price","return_pct","magnitude_pct","calendar_days","start_confirm_date","end_confirm_date","left_censored"]
    with (out/"cycles.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(x.record() for x in main)
    pullback_thresholds=sorted(set(float(x) for x in args.pullback_thresholds.split(",") if x.strip())|{args.primary})
    if any(not 0<x<1 for x in pullback_thresholds):raise ValueError("Pullback thresholds must be fractions within (0,1)")
    summary["pullbacks"]=pullback_analysis(p0,start,end,pullback_thresholds,args.confidence,summary["models"])
    json_write(out/"summary.json",summary)
    figures(p0,main,summary["models"][str(args.primary)]["stats"],start,end,out,args.label,args.primary)
    write_pullbacks(out,summary["pullbacks"],args.primary)
    make_report(out,summary,[r.record() for r in main])
    print(json.dumps({"available_first":points[0].day.isoformat(),"available_last":points[-1].day.isoformat(),
          "used_start":start.isoformat(),"used_end":end.isoformat(),"stats":summary["models"][str(args.primary)]["stats"],
          "pullback_stats":{k:v["stats"] for k,v in summary["pullbacks"].items()},
          "artifacts":[str(out/x) for x in ("report.html","summary.json","cycles.csv","overview.png","returns.png","distribution.png","tail-probabilities.png","pullbacks.csv","pullback-statistics.csv","pullback-statistics.png")]},ensure_ascii=False,allow_nan=False,indent=2))


def compare(args):
    available=[]
    for path in args.inputs:
        p=Path(path)
        if p.is_dir():p=p/"prices.csv"
        points,_=normalize(csv_data(p.read_text(encoding="utf-8-sig"),"Date","Close"))
        check_freq(points)
        meta_file=p.with_name("coverage.json")
        meta=json.loads(meta_file.read_text()) if meta_file.exists() else {}
        if meta.get("normalized_sha256") and hashlib.sha256(p.read_bytes()).hexdigest()!=meta["normalized_sha256"]:
            raise ValueError(f"Coverage manifest mismatch: {p}")
        available.append((meta.get("symbol",p.parent.name),points,meta))
    start=max(p[0].day for _,p,_ in available);end=min(p[-1].day for _,p,_ in available)
    if start>=end:raise ValueError("No common usable historical interval")
    result={"common_start":start.isoformat(),"common_end":end.isoformat(),"common_years":years(start,end),
        "assets":[],"warning":"Shared calendar interval, not necessarily identical trading days; verify basis and currency before comparison."}
    possible={start,max(start,date(1990,1,1))}
    for n in (10,20,30):possible.add(max(start,end-timedelta(days=round(n*365.2425))))
    all_rows=[]
    for name,p,meta in available:
        r,_=cycles([x for x in p if x.day<=end],args.primary);all_rows.append(r)
        row={"symbol":name,"source":meta.get("source"),"basis":meta.get("basis"),"currency":meta.get("currency"),
             "first":p[0].day.isoformat(),"last":p[-1].day.isoformat(),"available_years":years(p[0].day,p[-1].day)}
        result["assets"].append(row)
    candidates=[]
    for candidate in sorted(possible):
        counts=[]
        for (name,_,_),r in zip(available,all_rows):
            done=completed_in(r,candidate,end)
            counts.append({"symbol":name,"bulls":sum(x.kind=="bull" for x in done),"bears":sum(x.kind=="bear" for x in done)})
        candidates.append({"start":candidate.isoformat(),"end":end.isoformat(),"years":years(candidate,end),"counts":counts})
    viable=[c for c in candidates if c["years"]<=30.1 and all(min(a["bulls"],a["bears"])>=20 for a in c["counts"])]
    result["recommended"]=max(viable,key=lambda c:c["years"]) if viable else candidates[0]
    result["reason"]="Recent shared window with adequate sample counts." if viable else "Use full common coverage for sample adequacy; disclose thin samples and evaluate predefined sensitivity."
    result["candidates"]=candidates
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True);json_write(out/"common-coverage.json",result)
    print(json.dumps(result,ensure_ascii=False,indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="command",required=True)
    d=sub.add_parser("discover",help="Inspect longest available daily data, write normalized prices and coverage")
    d.add_argument("--provider",choices=("csv","yahoo","cboe-spx","fred"),default="yahoo")
    d.add_argument("--symbol",required=True);d.add_argument("--basis",choices=("price","total-return","spot","fix","futures","other"),required=True)
    d.add_argument("--input");d.add_argument("--date-column",default="Date");d.add_argument("--price-column",default="Close")
    d.add_argument("--no-header",action="store_true");d.add_argument("--encoding",default="utf-8-sig")
    d.add_argument("--source-url");d.add_argument("--currency");d.add_argument("--timezone",default="UTC")
    d.add_argument("--as-of",help="inclusive last completed date; default previous local calendar day")
    d.add_argument("--primary",type=float,default=.20);d.add_argument("--out",required=True);d.set_defaults(func=discover)
    a=sub.add_parser("analyze",help="Analyze normalized daily close and render reproducible charts")
    a.add_argument("--input",required=True);a.add_argument("--label",required=True);a.add_argument("--date-column",default="Date");a.add_argument("--price-column",default="Close")
    a.add_argument("--start");a.add_argument("--end");a.add_argument("--primary",type=float,default=.20)
    a.add_argument("--pullback-thresholds",default=",".join(str(x) for x in DEFAULT_PULLBACK_THRESHOLDS),help="Independent completed peak-to-trough reversal thresholds (fractions); primary always included")
    a.add_argument("--thresholds",default="0.15,0.20,0.25,0.30");a.add_argument("--confidence",type=float,default=.95);a.add_argument("--out",required=True);a.set_defaults(func=analyze)
    c=sub.add_parser("compare",help="Recommend common historical period from two or more discovered data folders")
    c.add_argument("--inputs",nargs="+",required=True);c.add_argument("--primary",type=float,default=.20);c.add_argument("--out",required=True);c.set_defaults(func=compare)
    args=p.parse_args()
    if args.command=="compare" and len(args.inputs)<2:p.error("compare requires at least two inputs")
    try:args.func(args)
    except (ValueError,OSError,KeyError,IndexError) as exc:
        print(f"ERROR: {exc}",file=sys.stderr);return 2
    return 0
if __name__=="__main__":sys.exit(main())
