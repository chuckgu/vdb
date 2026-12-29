"""Paired, cold-start online calibration trials. No training on previous runs."""
import argparse
import json
import platform
import random
from collections import Counter
from pathlib import Path
from statistics import mean, median

from vdb.calibration import CostModel, feedback
from bench_cutover import P, CHUNK, BALANCE, prepare, run
from bench_adaptive import history, trial
from bench_commits import ROOT, SCHEMA, PAY, Database, account, library, request, verify

MODES = ("fixed", "learned")
CASES = {
    "traffic": (1024, [("quiet",896), ("dense",896)]*2),
    "width": (65536, [("single",2048), ("pairs",8192), ("wide",32768)]*2),
}
WINDOW = 2048


def score(result, learned):
    phases = result["phases"]
    verify(phases and all(p["replay_ok"] and p["total"] == result["total"] for p in phases),
           "incomplete audit")
    replay = CostModel() if learned else None
    for i, p in enumerate(phases):
        d, f = p["decision"], p["feedback"]
        selected = p["selected"]
        verify(d["selected"] == selected == min(d["costs"], key=lambda k: d["costs"][k]["cost_ns"]),
               "wrong strategy")
        verify(d.get("model_version") == (i if learned else None) and f["learned"] == learned,
               "missing or out-of-order observation")
        raw = d.get("base_costs", d["costs"])
        verify(raw.keys() == d["costs"].keys() and all(
            raw[k]["workers"] == d["costs"][k]["workers"] for k in raw), "illegal action")
        verify(f["predicted_ns"] == d["costs"][selected]["cost_ns"] and
               f["base_ns"] == raw[selected]["cost_ns"], "prediction mismatch")
        # Recompute the pre-execution decision with no access to this outcome.
        base = {k:v for k,v in d.items() if k not in ("base_selected","base_costs","model_version")}
        best = min(raw.values(), key=lambda x: x["cost_ns"])
        base.update(costs=raw, selected=best["strategy"], workers=best["workers"])
        verify(d == (replay.predict(base) if learned else base), "noncausal cost prediction")
        a = f["actual"]
        verify(f == feedback(d,a["publication_ns"],f["client_wait_ns"],replay), "feedback replay")
        verify(a["publication_ns"] <= p["migration_ns"] and
               a["service_loss_ns"] == round(f["client_wait_ns"]/max(1,d["active"])) and
               a["cost_ns"] == a["publication_ns"]+a["service_loss_ns"] and
               f["abs_error_ns"] == abs(a["cost_ns"]-f["predicted_ns"]) and
               f["base_abs_error_ns"] == abs(a["cost_ns"]-f["base_ns"]), "feedback mismatch")
    mae = mean(p["feedback"]["abs_error_ns"] for p in phases)
    shadow = mean(p["feedback"]["base_abs_error_ns"] for p in phases)
    cost = mean(p["feedback"]["actual"]["cost_ns"] for p in phases)
    result.update(mae_ns=mae, shadow_mae_ns=shadow, wape=mae/cost, shadow_wape=shadow/cost,
                  moves=len(phases), migration_total_ns=sum(p["migration_ns"] for p in phases),
                  changed=sum(p["selected"] != p["decision"].get("base_selected",p["selected"])
                              for p in phases),
                  warm=sum(p["decision"]["costs"][p["selected"]].get("samples",0)>0 for p in phases))
    return result


def compare(execute, trials, offset):
    runs = {k:[] for k in MODES}
    orders = []
    for i in range(trials):
        order = MODES[::-1] if (offset+i)%2 else MODES
        orders.append(order)
        for k in order:
            runs[k].append(score(execute(k=="learned"), k=="learned"))
        print(i+1, *[(k, r[-1]["moves"], round(r[-1]["mae_ns"]/1000),
                      round(r[-1]["shadow_mae_ns"]/1000), round(r[-1]["commit_wait_ns"]),
                      round(r[-1]["migration_total_ns"]/1e3), round(r[-1]["throughput"]))
                     for k,r in runs.items()], flush=True)
    summary = {}
    for mode, group in runs.items():
        summary[mode] = {key:median(r[key] for r in group) for key,v in group[0].items()
                         if isinstance(v,(int,float))}
        summary[mode]["choices"] = dict(Counter(p["selected"] for r in group for p in r["phases"]))
    return dict(runs=runs,summary=summary,orders=orders)


def controlled(lib, tx, case, args):
    n, regimes = CASES[case]
    plans, labels = [], []
    # Each block is even. Its last target is the next block's initial layout.
    for pattern, moving in regimes:
        values, block = prepare(tx,n,args.rounds,4,moving,pattern=pattern,start_epoch=len(plans))
        plans.extend(block)
        labels.extend([pattern]*len(block))
    def execute(learn):
        r = run(lib,"auto",n,args.rounds,(values,plans),matched=True,calibrate=learn)
        for p, label in zip(r["phases"], labels, strict=True):
            p["pattern"] = label
        verify(r["total"] == n*BALANCE, "bad total")
        return dict(r, throughput=r["apply_s"])
    run(lib,"auto",n,args.rounds,(values,plans[:1]),matched=True)
    return dict(accounts=n, **compare(execute,args.trials,list(CASES).index(case)))


def drifting(rounds, names):
    rng = random.Random(39108)
    keys = list(range(1,129))
    rows = [account(k,100_000_000,500) for k in keys]
    streams = [[] for _ in range(P)]
    for name in names:
        rng.shuffle(keys)
        groups = [keys[16*i:16*(i+1)] for i in range(P)]
        for i, stream in enumerate(streams):
            tasks = []
            for j in range(rounds):
                a,b = rng.sample(groups[i],2)
                if rng.random() < .05:
                    b = rng.choice(groups[(i+rng.randrange(1,P))%P])
                tasks.append((f"{name}-{i}-{j}",a,b,rng.randint(1,100)))
            stream.append((tasks,list(map(request,tasks))))
    return rows,streams


def live(args):
    names = [f"segment-{i}" for i in range(16)]
    data, access = drifting(args.rounds,names), history("communities",512)
    expected = []
    def execute(learn):
        r = trial(data,True,access,window=WINDOW,migration="auto",calibrate=learn,stage_names=names)
        if not expected:
            expected.extend(r["final"])
        verify(expected == r["final"] and sum(expected)==128*100_000_000, "final ledger mismatch")
        m, w = r["monitor"], r["stages"]["whole"]
        events = m["events"]
        verify(len(events)==m["plans"] and not m["failures"],"missing plan")
        phases = [dict(selected=e["strategy"], decision=e["decision"], feedback=e["feedback"],
                       detected_after=e["detected_after"], finished_after=e["finished_after"],
                       moved=e["moved"], revision=e["revision"], plan_ns=e["plan_ns"],
                       publication_ns=e["publication_ns"], migration_ns=e["total_ns"],
                       total=sum(expected), replay_ok=r["replays_ok"])
                  for e in events if "generation" in e]
        verify(len(phases)==m["epoch"] and
               (not learn or m["calibration"]["version"]==len(phases)), "partial training")
        return dict(phases=phases, requests=w["requests"], throughput=w["requests_s"], apply_s=w["apply_s"],
                    commit_wait_ns=w["commit_wait_ns"], total=sum(expected), minimum=min(expected),
                    migration_ns=mean(p["migration_ns"] for p in phases), plans=m["plans"],
                    planner_total_ns=sum(e["total_ns"] for e in events), checks=m["checks"],
                    segments=r["stages"], audit=r["audit"], calibration=m.get("calibration"))
    return dict(accounts=128, window=WINDOW, **compare(execute,args.trials,0))


def check(data):
    verify(data["proof"]["status"]=="proved","missing certificate")
    for key, case in data["cases"].items():
        for mode, runs in case["runs"].items():
            verify(len(runs)==data["trials"], "missing trials")
            for r in runs:
                verify(r == score(dict(r),mode=="learned"), "inconsistent measures")
                if key=="live":
                    a = r["audit"]
                    verify(a["replay_ok"] and a["opening_total"]==a["current_total"]==r["total"]
                           and a["minimum_balance_ever"]>=500 and a["commits"]==r["requests"], "audit")
                else:
                    verify(r["total"]==case["accounts"]*BALANCE and
                           all(p["minimum"]>=100 for p in r["phases"]), "wrong total or floor")
            for name, value in case["summary"][mode].items():
                expected = (dict(Counter(p["selected"] for r in runs for p in r["phases"]))
                            if name=="choices" else median(r[name] for r in runs))
                verify(value==expected, "inconsistent summary")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds",type=int,default=2048)
    parser.add_argument("--trials",type=int,default=7)
    parser.add_argument("--cases",nargs="+",choices=[*CASES,"live"],default=[*CASES,"live"])
    parser.add_argument("--output",type=Path,default=Path("results/calibration.json"))
    parser.add_argument("--check",action="store_true",help="replay saved decisions and check metrics")
    args = parser.parse_args()
    if args.check:
        check(json.loads((ROOT/args.output).read_text()))
        print("Verified cost predictions, feedback, summaries and audit records.")
        return
    if args.rounds%CHUNK or args.rounds<2*CHUNK or args.trials<1:
        parser.error("positive trials and rounds >=1024 in multiples of 512 required")
    path = ROOT/args.output
    path.parent.mkdir(exist_ok=True,parents=True)
    lib = library()
    with Database(SCHEMA) as db:
        proof = db.prepare_transaction("pay",PAY)["parallel"]["migration"]
        verify(proof["status"]=="proved","missing certificate")
        data = dict(agents=P, python=platform.python_version(), proof=proof, trials=args.trials,
                    rounds=args.rounds, step_rows=256, workers=4, cases={})
        for case in args.cases:
            print(case,flush=True)
            data["cases"][case] = (live(args) if case=="live" else
                                   controlled(lib,db._transactions["pay"],case,args))
            path.write_text(json.dumps(data,separators=(",",":"))+"\n")
        check(data)


if __name__ == "__main__":
    main()
