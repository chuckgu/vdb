"""Paired throughput analysis. Uses only the saved runs, never DB feedback."""
from collections import Counter
import json
from pathlib import Path
import random
from statistics import mean, median

ROOT = Path(__file__).resolve().parent/"results"
MODES = ("eager","payback","confidence")
RESAMPLES = 10_000


def deltas(a,b,c):
    return dict(payback_pct=100*(b/a-1), confidence_pct=100*(c/a-1),
                vs_payback_pct=100*(c/b-1), shift_pp=100*(c-b)/a)


def paired(runs):
    # One resample draws matched triples (same seed and transaction stream).
    triples = list(zip(*runs,strict=True))
    center = deltas(*(median(v) for v in runs))
    rng = random.Random(41285)
    stats = [deltas(*(median(v) for v in zip(*rng.choices(triples,k=len(triples)))))
             for _ in range(RESAMPLES)]
    intervals = {}
    for key in center:
        v = sorted(r[key] for r in stats)
        intervals[key] = [v[RESAMPLES//40],v[-RESAMPLES//40-1]]
    return dict(**center, intervals=intervals,
                faster_eager=sum(c>a for a,b,c in triples),
                faster_payback=sum(c>b for a,b,c in triples))


def phases(group):
    # Profile labels belong exclusively to post-run analysis.
    result = {}
    for label,first,end in (("initial",0,9),("long",9,13),("return",13,21)):
        rows = []
        for mode in MODES:
            throughputs = []
            for r in group["runs"][mode]:
                segments = [r["segments"][f"block{i}"] for i in range(first,end)]
                throughputs.append(sum(s["requests"] for s in segments)*1e9/sum(s["elapsed_ns"] for s in segments))
            rows.append(throughputs)
        result[label] = dict(zip(MODES,map(median,rows)))|paired(rows)
    return result


def summarize(data):
    total = Counter()
    by_case = {}
    for key,c in data["cases"].items():
        runs = c["runs"]
        ds = [d for r in runs["confidence"] for d in r["policy"]["decisions"]]
        pairs = []
        for r in runs["confidence"]:
            p = r["policy"]
            index = {d["at"]:d for d in p["decisions"]}
            for o in p["confidence"]["outcomes"]:
                pairs.append((index[o["at"]],o))
        groups = {}
        for label,fallback in (("trusted",False),("fallback",True)):
            scored = [(d["confidence"],o["correct"]) for d,o in pairs if d["fallback"]==fallback]
            groups[label] = dict(calls=sum(d["fallback"]==fallback for d in ds),
                                 scored=len(scored), correct=sum(int(v) for _,v in scored),
                                 mean_score=mean(s for s,_ in scored) if scored else None)
        amounts = {m:{field:sum(r[field] for r in runs[m]) for field in
                      ("requests","moves","unnecessary","unobserved","plans")} for m in MODES}
        for a in amounts.values():
            total.update(a)
        total["runs"] += sum(map(len,runs.values()))
        changes = sum(d["fallback"] and d["proposal"]!="plan" for d in ds)
        total.update(decisions=len(ds),settled=len(pairs),fallbacks=groups["fallback"]["calls"],
                     overrides=changes,quote_fallbacks=sum(d.get("quote_rule")=="uncertain" for d in ds))
        rates = [[r["throughput"] for r in runs[m]] for m in MODES]
        by_case[key] = dict(throughput=paired(rates),counts=amounts,groups=groups,
                            changes=changes,reasons=dict(Counter(d["reason"] for d in ds)),
                            quote_rules=dict(Counter(d["quote_rule"] for d in ds if "quote_rule" in d)),
                            minimum=min(r["audit"]["minimum_balance_ever"] for group in runs.values() for r in group))
        if key=="switch":
            by_case[key]["phases"] = phases(c)
    return dict(totals=dict(total),cases=by_case,trials=data["trials"],resamples=RESAMPLES)


if __name__=="__main__":
    summary = summarize(json.loads((ROOT/"confidence.json").read_text()))
    (ROOT/"confidence-analysis.json").write_text(json.dumps(summary,indent=2)+"\n")
