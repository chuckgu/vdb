"""Run the same sessions and edits with invalidation and with proof repair."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median

from bench_context_graph import (OUTPUT as PREVIOUS, check, combine, fixture,
                                 measure, scenarios, stable, totals)

OUTPUT = Path(__file__).parent / "results/repair.json"


def summary(runs, mode):
    cases = [run[mode] for run in runs.values()]
    publication = [sum(s["publish_ns"] for s in trial)/1e6
                   for trial in zip(*(case["samples"] for case in cases), strict=True)]
    return dict(totals(runs,mode), publish_ms=round(median(publication),3),
                publish_samples_ms=[round(x,3) for x in publication],
                revoked=sum(len(case["update"]["answers"]) for case in cases))


def experiment(repeats):
    rows, cache = fixture()
    modes = ("incremental","repair")
    edits = scenarios()
    raw = {k:{m:[] for m in modes} for k in edits}
    for j in range(repeats):
        for n,(key,change) in enumerate(edits.items()):
            for mode in (modes if (j+n)%2 == 0 else reversed(modes)):
                result = measure(key,change,mode,rows,cache)
                raw[key][mode].append(result)
                print(j+1,key,mode,len(result["extra"]),result["checks"],
                      round(result["total_ns"]/1e6,2),"ms",flush=True)
    runs = {k:{m:combine(r[m]) for m in modes} for k,r in raw.items()}
    baseline = stable(json.loads(PREVIOUS.read_text()))
    for k,run in runs.items():
        a,b = run["incremental"],run["repair"]
        check({f:v for f,v in a.items() if f != "samples"} == baseline[k]["incremental"],
              (k,"baseline drift"))
        check(a["intents"] == b["intents"], (k,"different goals"))
        proof = b["update"]["repair"]
        for kind in ("plans","answers"):
            check(set(proof[kind]) == set(a["update"][kind]), (k,kind,"trace mismatch"))
    return dict(requests=len(rows), pending=sum(r["pending"] for r in rows), repeats=repeats,
                sessions=[{k:r[k] for k in ("text","month","binding","acceptable")} for r in rows],
                runs=runs, totals={m:summary(runs,m) for m in modes})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats",type=int)
    parser.add_argument("--check",action="store_true")
    args = parser.parse_args()
    count = args.repeats if args.repeats is not None else (1 if args.check else 3)
    check(count > 0, "positive repeats required")
    result = experiment(count)
    print(json.dumps(result["totals"],indent=2))
    if args.check:
        saved = json.loads(OUTPUT.read_text())
        check(stable(saved) == stable(result) and result["sessions"] == saved["sessions"],"results changed")
    else:
        OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
