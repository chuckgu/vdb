"""Matched cutovers plus an end-to-end experiment on unannounced drift."""
import argparse
import json
import platform
from collections import Counter
from pathlib import Path
from statistics import median

from bench_cutover import P, CHUNK, prepare, run
from bench_adaptive import history, traffic, trial
from bench_commits import ROOT, SCHEMA, PAY, Database, library, verify

MODES = ("global","staged","parallel","auto")
CASES = {"quiet":(1024,896,"quiet"), "dense":(1024,896,"dense"), "single":(65536,2048,"single"),
         "pairs":(65536,8192,"pairs"), "large":(262144,8192,"pairs"),
         "wide":(131072,32768,"wide")}


def compare(fn, trials, offset):
    runs = {k:[] for k in MODES}
    orders = []
    for i in range(trials):
        start = (i+offset)%len(MODES)
        order = MODES[start:]+MODES[:start]
        if (i//len(MODES))%2:
            order = order[::-1]
        orders.append(order)
        for k in order:
            runs[k].append(fn(k))
        print(i+1, *[(k,round(r[-1]["commit_wait_ns"]), round(r[-1]["migration_ns"]/1e3),
                      round(r[-1]["apply_s"])) for k,r in runs.items()], flush=True)
    summary = {}
    for mode,rows in runs.items():
        summary[mode] = {k:median(r[k] for r in rows) for k,v in rows[0].items()
                         if isinstance(v,(int,float))}
        summary[mode]["selected"] = dict(Counter(p["selected"] for r in rows for p in r["phases"]))
    return dict(runs=runs,summary=summary,orders=orders)


def matched(lib, tx, case, args):
    n, moving, pattern = CASES[case]
    prepared = prepare(tx,n,args.rounds,args.periods,moving,pattern=pattern,step_rows=args.step_rows)
    def execute(mode, data=prepared):
        return run(lib,mode,n,args.rounds,data,matched=True,workers=args.workers)
    for mode in MODES:
        execute(mode,(prepared[0],prepared[1][:1]))
    return dict(accounts=n, moving=moving, pattern=pattern,
                **compare(execute,args.trials,list(CASES).index(case)))


def live(args):
    inputs = traffic("reshuffle",args.rounds)
    access = history("communities",512)
    expected = []
    def execute(mode):
        r = trial(inputs, True, access, migration=mode,step_rows=args.step_rows,
                  migration_workers=args.workers)
        if not expected:
            expected.extend(r["final"])
        verify(expected == r["final"],"final ledger mismatch")
        events = r["monitor"]["events"]
        moves = [dict(selected=e["strategy"],peak=e.get("peak",1),overlap_ns=e.get("overlap_ns",0),
                      decision=e.get("decision"), revision=e["revision"],moved=e["moved"],
                      total_ns=e["total_ns"], publication_ns=e["publication_ns"])
                 for e in events if "generation" in e]
        return dict(phases=moves,audit=r["audit"],migration_ns=sum(e["publication_ns"] for e in moves),
                    planning_and_move_ns=sum(e["total_ns"] for e in events),**r["stages"]["post"])
    for k in MODES:
        trial(traffic("reshuffle",64),True,access,migration=k)
    return compare(execute,args.trials,0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=4096)
    ap.add_argument("--trials", type=int, default=7)
    ap.add_argument("--periods", type=int, default=4)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--step-rows", type=int, default=256)
    ap.add_argument("--cases", nargs="+", choices=[*CASES,"live"], default=[*CASES,"live"])
    ap.add_argument("--output",type=Path,default=Path("results/migration.json"))
    args = ap.parse_args()
    if (args.rounds%CHUNK or args.rounds < 2*CHUNK or min(args.periods,args.trials)<1 or
        not 1 <= args.workers <= 8 or not 1 <= args.step_rows <= 4096):
        ap.error("use positive counts, rounds >= 1024 in multiples of 512, 1–8 workers and 1–4096 step rows")
    lib = library()
    path = ROOT/args.output
    path.parent.mkdir(exist_ok=True,parents=True)
    with Database(SCHEMA) as db:
        proof = db.prepare_transaction("pay",PAY)["parallel"]["migration"]
        verify(proof["status"]=="proved","missing certificate")
        data = dict(agents=P,python=platform.python_version(),proof=proof,cases={},
                    **{k:v for k,v in vars(args).items() if k not in ("cases","output")})
        for case in args.cases:
            print(case,flush=True)
            if case == "live":
                data["live"] = live(args)
            else:
                data["cases"][case] = matched(lib,db._transactions["pay"],case,args)
            path.write_text(json.dumps(data,indent=2)+"\n")

if __name__=="__main__":
    main()
