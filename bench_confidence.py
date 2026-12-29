"""Balanced, paired timing comparison and causal replay of confidence decisions."""
import argparse
import json
import platform
from collections import deque
from pathlib import Path
from statistics import median

from bench_payback import (AGENTS, PROFILES, ROOT, WINDOW, compare, library, summarize,
                           validate, verify)

MODES = ("eager","payback","confidence")
# A fourth run changes regimes without resetting any controller. Both burst
# sequences have the same lengths and fresh groups. The long regime starts
# with a new group and the final bursts return to its last incumbent.
REGIMES = dict(PROFILES)
REGIMES["switch"] = (PROFILES["bursts"] +
                     [(4+k,n) for k,n in PROFILES["lasting"][1:]] +
                     [(8+k,n) for k,n in PROFILES["bursts"][1:]])


def validate_confidence(r, mode, n):
    validate(r,mode,n)
    if mode!="confidence":
        return
    p = r["policy"]
    c = p["confidence"]
    es = r["events"]
    ds = p["decisions"]
    labels = c["outcomes"]
    verify(len(labels)==c["settled"] and len(ds)==p["evaluations"],"truncated confidence log")
    verify(len(ds)==r["plans"]+r["deferred"] and
           r["plans"]==p["plan_samples"] and r["moves"]==p["move_samples"],"plan accounting")
    verify(c["fallbacks"]==sum(d["fallback"] for d in ds) and
           c["overrides"]==sum(d["fallback"] and d["proposal"]!="plan" for d in ds)
           and c["quote_fallbacks"]==sum(d.get("quote_rule")=="uncertain" for d in ds),
           "wrong fallback counts")
    events = {e["detected_after"]:e for e in es}
    indexed = {d["at"]:d for d in ds}
    verify(len(indexed)==len(ds) and len({o["at"] for o in labels})==len(labels)
           and len(labels)+c["pending"]==sum(d["cross_rate"]>=.25 for d in ds),"lost evidence")
    for o in labels:
        d = indexed[o["at"]]
        verify(o["context"]==d["context"] and o["at"]<o["first"]<o["resolved"] and
               o["sample"]>0 and o["rebound"]==(4*o["cross"]<o["sample"]) and
               o["correct"]==((d["proposal"]!="plan")==o["rebound"]),"invalid label")
    verify(c["threshold"]==2/3 and c["memory"]==6 and
           all(a["resolved"]<=b["resolved"] for a,b in zip(labels,labels[1:])), "invalid settings")
    history = {k:deque(maxlen=c["memory"]) for k in ("local","other")}
    errors = {k:deque(maxlen=9) for k in ("global","staged","parallel")}
    cursor = plans = moves = 0
    for d in ds:
        while cursor<len(labels) and labels[cursor]["resolved"]<=d["at"]:
            o = labels[cursor]
            history[o["context"]].append(o["rebound"])
            cursor += 1
        h = history[d["context"]]
        proposal = ("confirm_pattern" if d["age"]<3*WINDOW else
                    "wait_for_savings" if d["savings_ns"]<=d["plan_ns"]+d["move_ns"] else "plan")
        hits = sum(y==(proposal!="plan") for y in h)
        score = (1+hits)/(2+len(h))
        fallback = d["cross_rate"]<.25 or score<c["threshold"]
        verify((cursor,len(h),sum(h),plans,moves)==(d["evidence"],d["support"],d["rebounds"],
               d["plan_samples"],d["move_samples"]),"noncausal training")
        verify(d["confidence"]==score and d["proposal"]==proposal and d["fallback"]==fallback
               and d["action"]==("plan" if fallback else proposal),"gate replay")
        verify((d["at"] in events)==(d["action"]=="plan"),"missing plan")
        if d["action"]!="plan":
            continue
        e = events[d["at"]]
        plans += 1
        verify(d==e["forecast"],"different forecast logged")
        if fallback:
            verify(e["reason"]!="deferred" and "candidate_ns" not in d, "eager veto")
        elif "candidate_ns" in d:
            gap = d["candidate_ns"]-d["candidate_savings_ns"]
            if "generation" in e:
                prior = sorted(errors[e["strategy"]])
                bound = prior[(3*len(prior)-1)//4] if prior else None
                verify(d["quote_samples"]==len(prior) and bound==d["error_bound_ns"],"quote leakage")
            uncertain = gap>=0 and (d["quote_samples"]<2 or gap<=d["error_bound_ns"])
            verify(d["proposed_publish"]==(gap<0) and (d["quote_rule"]=="uncertain")==uncertain
                   and d["publish"]==("generation" in e)==(gap<0 or uncertain),"quote mismatch")
        if "generation" in e:
            moves += 1
            errors[e["strategy"]].append(e["feedback"]["abs_error_ns"])
    for label in labels[cursor:]:
        history[label["context"]].append(label["rebound"])
    verify({k:list(v) for k,v in history.items()}==c["history"],"incorrect final evidence")
    verify({k:list(v) for k,v in errors.items()}==c["cost_errors_ns"],"incorrect error history")


def check(data):
    for group in data["cases"].values():
        n = sum(x for _,x in group["profile"])*data["window"]
        verify(group["summary"]==summarize(group["runs"]),"wrong summary")
        verify(len(group["orders"])==data["trials"] and all(sorted(order)==sorted(MODES)
               for order in group["orders"]), "incorrect pairing")
        for mode in MODES:
            verify(len(group["runs"][mode])==data["trials"],"incomplete trials")
            for r in group["runs"][mode]:
                validate_confidence(r,mode,n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,default=Path("results/confidence.json"))
    ap.add_argument("--trials",type=int,default=12)
    ap.add_argument("--cases",nargs="+",choices=list(REGIMES),default=list(REGIMES))
    ap.add_argument("--check",action="store_true")
    args = ap.parse_args()
    path = ROOT/args.output
    if args.check:
        check(json.loads(path.read_text()))
        print("Verified audit records, metrics and chronological confidence replay.")
        return
    if args.trials<1:
        ap.error("positive trials required")
    path.parent.mkdir(parents=True,exist_ok=True)
    library()
    data = dict(agents=AGENTS,accounts=128,window=WINDOW,python=platform.python_version(),
                trials=args.trials,cases={})
    for k in args.cases:
        data["cases"][k] = compare(k,args.trials,list(REGIMES).index(k),modes=MODES,
                                   validator=validate_confidence,profiles=REGIMES[k])
        path.write_text(json.dumps(data,separators=(",",":"))+"\n")
    check(data)


if __name__=="__main__":
    main()
