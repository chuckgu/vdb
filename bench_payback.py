"""Unannounced drift under concurrent transfers, with post-run directory replay."""
import argparse
from bisect import bisect_right
import json
from pathlib import Path
import platform
import random
from statistics import median

from bench_adaptive import AGENTS, history, trial
from bench_commits import ROOT, account, request, verify, library

WINDOW = 2048
OPENING = 100_000_000
MODES = ("eager", "extra", "payback")
# Each unit is a window of completed transfers across all eight agents.
PROFILES = {
    "mixed": [(0,5),(1,2),(0,6),(2,14),(3,3),(2,6),(4,2),(2,5),(5,16),(6,2),(5,6)],
    "bursts": [(0,5),(1,2),(0,6),(2,3),(0,6),(3,2),(0,6),(4,3),(0,6)],
    "lasting": [(0,5),(1,16),(2,16),(3,16),(4,16)],
}


def workload(profile, seed):
    # The group labels and boundaries never reach the planner.
    rng = random.Random(seed)
    keys = list(range(1,129))
    rows = [account(k,OPENING,500) for k in keys]
    groups = {}
    for label in sorted({idx for idx,_ in profile}):
        keys = list(range(1,129))
        (random.Random(1301) if label==0 else rng).shuffle(keys)
        groups[label] = [keys[i*16:(i+1)*16] for i in range(AGENTS)]
    streams = [[] for _ in range(AGENTS)]
    for segment,(label,windows) in enumerate(profile):
        buckets = groups[label]
        for agent,stream in enumerate(streams):
            tasks = []
            for i in range(windows*WINDOW//AGENTS):
                a,b = rng.sample(buckets[agent],2)
                if rng.random() < .05:
                    b = rng.choice(buckets[(agent+rng.randrange(1,AGENTS))%AGENTS])
                tasks.append((f"r{segment}-{agent}-{i}",a,b,rng.randint(1,100)))
            stream.append((tasks,list(map(request,tasks))))
    return rows,streams


def review(moves, directories, receipts):
    """Replay the same future transfers on two immutable layouts after timing.

    Exclude mixed routing during any publication. A move with no subsequent
    observations is reported separately, never credited as good or bad.
    """
    revisions = [r["revision"] for r in receipts]
    verify(all(a<b for a,b in zip(revisions,revisions[1:])), "unsorted receipts")
    for i, event in enumerate(moves):
        begin = bisect_right(revisions,event["revision"])
        end = len(receipts)
        if i+1 < len(moves):
            other = moves[i+1]
            stop = min((x["start_rev"] for x in other.get("steps",[])), default=other["revision"])
            end = bisect_right(revisions,stop)
        verify(end>=begin, "overlapping migrations")
        old,new = [dict(v[1]) for v in directories[i:i+2]]
        def count(slots):
            return sum(slots[r["source"]]!=slots[r["destination"]] for r in receipts[begin:end])
        before, after = count(old),count(new)
        event["review"] = dict(requests=end-begin, old_cross=before, new_cross=after,
                               saved=before-after, unnecessary=before<=after if end>begin else None)


def execute(data, names, access, mode):
    timing = "eager" if mode=="extra" else mode
    r = trial(data,True,access,window=WINDOW,migration="auto",calibrate=True,
              timing=timing,stage_names=names,review=review,confirm_windows=3 if mode=="extra" else 2)
    t = r["monitor"]
    a = r["audit"]
    w = r["stages"]["whole"]
    events = t["events"]
    p = t.get("payback",{})
    moves = [e for e in events if "generation" in e]
    verify(len(events)==t["plans"] and len(moves)==t["epoch"]==t["calibration"]["version"],
           "incomplete log")
    verify(not t["failures"] and r["replays_ok"],"failed attempt")
    verify(t["timing"]==timing and a["opening_total"]==a["current_total"]==128*OPENING, "wrong policy or total")
    clean = []
    for e in events:
        clean.append({k:e[k] for k in ("detected_after","finished_after","revision","generation",
                     "reason","strategy","plan_ns","publication_ns","quote_ns","total_ns",
                     "moved","review","forecast","feedback","samples","before_cost","candidate_cost") if k in e})
    controller = p.get("controller_ns",0)
    return dict(requests=w["requests"], throughput=w["requests_s"], apply_s=w["apply_s"],
                commit_wait_ns=w["commit_wait_ns"], cross_rate=w["cross_rate"],
                plans=t["plans"], moves=len(moves), checks=t["checks"],
                moved=sum(e["moved"] for e in moves), controller_ns=controller,
                migration_ns=sum(e["total_ns"] for e in events)+controller,
                plan_ns=sum(e["plan_ns"] for e in events),
                publication_ns=sum(e["publication_ns"] for e in moves),
                unnecessary=sum(e["review"]["unnecessary"] is True for e in moves),
                unobserved=sum(e["review"]["unnecessary"] is None for e in moves),
                deferred=p.get("deferrals",0), vetoes=p.get("vetoes",0),
                policy=p, events=clean, audit=a, segments=r["stages"]), r["final"]


def validate(r, mode, n):
    a, w = r["audit"], r["segments"]["whole"]
    verify(a["opening_total"]==a["current_total"]==128*OPENING and a["minimum_balance_ever"]>=500
           and a["replay_ok"] and n==a["commits"]==r["requests"]==w["requests"],"ledger invariant")
    es = r["events"]
    ms = [e for e in es if "generation" in e]
    verify(len(es)==r["plans"] and [e["generation"] for e in ms]==list(range(1,r["moves"]+1)),"generations")
    verify(r["migration_ns"]==sum(e["total_ns"] for e in es)+r["controller_ns"] and
           r["plan_ns"]==sum(e["plan_ns"] for e in es) and
           r["publication_ns"]==sum(e["publication_ns"] for e in ms),"timings")
    verify(r["throughput"]==n*1e9/w["elapsed_ns"] and
           r["commit_wait_ns"]==(w["wait"]+w["gate_wait"]+w["id_wait"])/n,"commit metrics")
    for e in ms:
        v = e["review"]
        verify(v["saved"]==v["old_cross"]-v["new_cross"] and
               v["unnecessary"] is (v["saved"]<=0 if v["requests"] else None),"bad review")
        verify(e["feedback"]["learned"] and e["plan_ns"]+e["publication_ns"]<=e["total_ns"],"bad publication")
    verify(r["unnecessary"]==sum(e["review"]["unnecessary"] is True for e in ms) and
           r["unobserved"]==sum(e["review"]["unnecessary"] is None for e in ms),"count")
    if mode=="payback":
        p = r["policy"]
        verify(p["plan_samples"]==len(es) and p["move_samples"]==len(ms)
               and p["evaluations"]==p["deferrals"]+len(es) and
               p["vetoes"]==sum(e["reason"]=="deferred" for e in es),"missing observations")
        verify(r["deferred"]==p["deferrals"] and r["controller_ns"]==p["controller_ns"]
               and len(p["decisions"])==p["evaluations"],"incomplete controller log")
        for d in p["decisions"]:
            before = [e for e in es if e["finished_after"]<d["at"]]
            published = [e for e in before if "generation" in e]
            predicted_plan = (round(median(e["plan_ns"] for e in before[-9:])) if before
                              else 500_000 + d["agents"]*450_000)
            predicted_move = (round(median(e["publication_ns"]+e["feedback"]["actual"]["service_loss_ns"]
                                           for e in published[-9:])) if published else 900_000)
            per_request = d["price_ns"]*d["cross_rate"]*d["fraction"]*d["retained"]/max(1,d["agents"])
            verify((len(before),len(published))==(d["plan_samples"],d["move_samples"])
                   and (predicted_plan,predicted_move)==(d["plan_ns"],d["move_ns"])
                   and d["savings_ns"]==round(d["remaining"]*per_request),"noncausal prediction")
            action = ("confirm_pattern" if d["age"]<3*WINDOW else
                      "wait_for_savings" if d["savings_ns"]<=predicted_plan+predicted_move else "plan")
            verify(d["action"]==action,"gate mismatch")
        verify([d for d in p["decisions"] if d["action"]=="plan"]==[e["forecast"] for e in es],
               "inconsistent plan log")
        for i,e in enumerate(es):
            d = e["forecast"]
            verify(d["plan_samples"]==i and d["move_samples"]==sum("generation" in x for x in es[:i])
                   and d["at"]==e["detected_after"] and d["savings_ns"]>d["plan_ns"]+d["move_ns"],
                   "planning without forecast")
            if "publish" in d:
                verify(d["candidate_savings_ns"]==round(d["remaining_at_quote"]*d["candidate_gain"]
                       *d["price_ns"]*d["retained"]/max(1,d["agents"])),"stale savings")
                verify(d["publish"]==("generation" in e)==(d["candidate_savings_ns"]>d["candidate_ns"]),
                       "wrong publication decision")


def compare(case, trials, offset, *, modes=MODES, validator=validate, profiles=None):
    profiles = PROFILES[case] if profiles is None else profiles
    names = [f"block{i}" for i in range(len(profiles))]
    access = history("communities",512)
    runs, orders = {k:[] for k in modes}, []
    seeds = [27137+offset*101+i for i in range(trials)]
    for i,seed in enumerate(seeds):
        inputs = workload(profiles,seed)
        start = (offset+i)%len(modes)
        order = modes[start:]+modes[:start]
        if (i//len(modes))%2:
            order = order[::-1]
        orders.append(order)
        balances = []
        for mode in order:
            result, final = execute(inputs,names,access,mode)
            validator(result,mode,sum(n for _,n in profiles)*WINDOW)
            runs[mode].append(result)
            balances.append(final)
        verify(all(v==balances[0] for v in balances),"different balances")
        del inputs
        print(case,i+1,*[(k,r["plans"],r["moves"],r["unnecessary"],round(r["commit_wait_ns"]),
                         round(r["migration_ns"]/1e6,1),round(r["throughput"]))
                         for k in modes for r in [runs[k][-1]]],flush=True)
    return dict(profile=profiles,seeds=seeds,runs=runs,orders=orders,summary=summarize(runs))


def summarize(runs):
    return {k:{metric:median(r[metric] for r in group) for metric,value in group[0].items()
               if isinstance(value,(float,int))} for k,group in runs.items()}


def check(data):
    for c in data["cases"].values():
        for mode,runs in c["runs"].items():
            verify(len(runs)==data["trials"], "missing runs")
            for r in runs:
                validate(r,mode,sum(n for _,n in c["profile"])*data["window"])
        verify(c["summary"]==summarize(c["runs"]), "incorrect summary")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,default=Path("results/payback.json"))
    ap.add_argument("--trials",type=int,default=7)
    ap.add_argument("--cases",nargs="+",choices=list(PROFILES),default=list(PROFILES))
    ap.add_argument("--check",action="store_true")
    args = ap.parse_args()
    path = ROOT/args.output
    if args.check:
        check(json.loads(path.read_text()))
        print("Verified forecasts, summaries and audit records.")
        return
    if args.trials<1:
        ap.error("positive trials required")
    path.parent.mkdir(parents=True,exist_ok=True)
    library()
    data = dict(agents=AGENTS,accounts=128,window=WINDOW,python=platform.python_version(),
                trials=args.trials,cases={})
    for k in args.cases:
        data["cases"][k] = compare(k,args.trials,list(PROFILES).index(k))
        path.write_text(json.dumps(data,separators=(",",":"))+"\n")
    check(data)


if __name__=="__main__":
    main()
