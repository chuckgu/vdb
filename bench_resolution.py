"""Paired live runs: literal proposal merge vs goal-constrained synthesis."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import platform
import random

import z3

from bench_merge import send
from bench_ontology import MODEL, audit_native, seed
from bench_totals import AGENTS, PARTS, ROOT, SEED, make_tasks
from bench_transactions import verify
from vdb import Database, DBError
from vdb.resolution import verify_history

DEFAULT = ROOT/"results/resolution.json"
GAP = "sum(Reserve.amount) - sum(Claim.amount)"
START = deepcopy(MODEL)
START["invariants"]["minimum"] = {"assert":GAP+" >= 100"}
MARGINS = [300, 300, 380, 380, 400, 400, 400]
MODES = ("merge","resolve")


def edits(i, n):
    # The literal comparison uses exactly the same preferred edits. Only
    # the resolver is allowed to use an explicitly supplied acceptable range.
    values = []

    def exact(agent, label, spec):
        values.append(dict(agent=agent, label=label, rule=spec))

    def threshold(agent, label, preferred, lo, hi, must, upper=False, table=None):
        lhs = "amount" if table else GAP
        op = " <= " if upper else " >= "
        rule = {"assert":lhs+op+str(preferred)}
        if table:
            rule["each"] = table
        values.append(dict(agent=agent, label=label, rule=rule,
                           objective=dict(min=lo,max=hi,must=[lhs+op+str(must)])))

    if i == 0:
        threshold("risk", "coverage", 240, 220, 300, 230)
        threshold("treasury","coverage",280,240,320,240)
        exact("audit","watch",{"observe":GAP+" >= 310"})
    elif i == 1:
        threshold("funding","funded",500,270,520,270)
        exact("account","upper99",{"each":"Account","assert":"held <= 99"})
        exact("lots","lotGuard",{"each":"Reserve","assert":f"amount <= {n+970}"})
    elif i == 2:
        threshold("cash","reserveTarget",300,280,400,280)
        threshold("safety","reserveTarget",380,280,400,360)
        exact("operations","watch",{"observe":GAP+" >= 375"})
    elif i == 3:
        threshold("low","budget",390,360,410,360)
        threshold("high","budget",600,550,650,550)
        exact("report","watch",{"observe":GAP+" >= 395"})
    elif i == 4:
        threshold("smallLot","lotLimit",n+250,n+200,n+500,n+500,True,"Reserve")
        threshold("largeLot","lotLimit",n+310,n+230,n+500,n+480,True,"Reserve")
        exact("monitor","watch",{"observe":GAP+" >= 410"})
    elif i == 5:
        threshold("capital","capitalFloor",600,370,650,380)
        exact("controls","upper40",{"each":"Account","assert":"held <= 40"})
        exact("minimumLot","positiveLot",{"each":"Reserve","assert":"amount >= 1"})
    else:
        threshold("floor","floorGoal",480,320,500,320)
        threshold("ceiling","ceilingGoal",320,300,500,500,True)
        exact("final","watch",{"observe":GAP+" >= 400"})
    return values


def author(model, i, change, mode):
    copy = deepcopy(model)
    label = change["label"]
    copy["invariants"][label] = change["rule"]
    packet = dict(agent=change["agent"], ontology=copy, base_version=i+1)
    if mode == "resolve" and "objective" in change:
        packet["objectives"] = {label:change["objective"]}
    return packet


def expected(i,n):
    return [dict(coverage=260), dict(funded=300), dict(reserveTarget=360), {},
            dict(lotLimit=n+400),dict(capitalFloor=400),dict(floorGoal=400,ceilingGoal=400)][i]


def summarize(rows):
    out = {}
    for mode in MODES:
        runs = [r[mode] for r in rows]
        metrics = Counter()
        for x in runs:
            for k in ("commits","rejected","elapsed_ns","validation_ns","live_solver_ns",
                      "sync_ns","objective_rows"):
                metrics[k] += x.get(k,0)
            metrics["selected"] += len(x["selected"])
            metrics["withheld"] += len(x["withheld"])
            metrics["attempts"] += len(x["attempts"])
            metrics["overlapped"] += int(x["peak"]>1)
            for k in ("validated_rows","references","sum_rows"):
                metrics[k] += x["work"][k]
            if mode == "resolve":
                metrics["proved_goals"] += x["resolution"]["proved_goals"]
                metrics["adjusted"] += sum(entry["deviation"]>0
                    for x1 in x["resolution"]["settings"].values() for entry in x1["authors"].values())
        metrics["recheck_ns"] = metrics["validation_ns"] + metrics["live_solver_ns"]
        metrics["row_visits"] = metrics["validated_rows"] + metrics["objective_rows"]
        metrics["peak"] = max(x["peak"] for x in runs)
        out[mode] = dict(metrics)
    return out


def experiment(n, batch, trial=1):
    verify(n>=1000 and 2<=batch<=1024, "invalid size")
    rows, rng, debits = [], random.Random(SEED), Counter()
    with Database(ontology=START) as old, Database(ontology=START) as new, \
            ThreadPoolExecutor(AGENTS) as pool:
        engines = [("merge",old),("resolve",new)]
        for _, db in engines:
            seed(db,n)
            verify(db.enable_commits("pay",partitions=PARTS)["engine"]=="native","native expected")
        for i, margin in enumerate(MARGINS):
            tasks = make_tasks(rng,i,n,batch)
            for stream in tasks:
                for tx in stream:
                    if tx["amount"]<=80:
                        tx["amount"] = 1+tx["amount"]%3
                        debits[tx["source"]] += tx["amount"]
            verify(max(debits.values())<=980,"insufficient funding")
            changes = edits(i,n)
            row = dict(step=i+1,margin=margin,proposals=changes)
            for mode,db in (engines[::-1] if (i+trial-1)%2 else engines):
                db.run("edit_Reserve_amount",dict(targetId=1,newValue=n+margin))
                source = db.ontology_plan()["source"]
                group = list(pool.map(lambda c:author(source,i,c,mode),changes))
                run = send(db,pool,tasks,group,mode)
                p = db.ontology_plan()
                labels = list(p["roots"])+list(p["derived"])
                independent = db.proof_values(labels,mode="checked")
                verify(all(independent["values"][k] for k in p["required"]),"false hard predicate")
                sums = {k:v["value"] for k,v in db.proof_graph()["concepts"].items()}
                run.update(snapshot=independent,totals=sums, required=p["required"])
                row[mode] = run
                # Every successful transition must still reject a violation of
                # the initial minimum. Also probe the strongest new floor.
                floor = [260,300,360,360,360,400,400][i] if mode=="resolve" else 100
                for invalid in sorted({99, floor-1}):
                    try:
                        db.run("edit_Reserve_amount",dict(targetId=1,newValue=n+invalid))
                        raise AssertionError("lost guard")
                    except DBError as e:
                        verify(e.error["code"]=="invariant" and db.describe()["revision"]==
                               independent["revision"],"guard not enforced")
            verify(old._data==new._data and row["merge"]["totals"]==row["resolve"]["totals"],
                   "paired data differs")
            row["same_rows"] = True
            rows.append(row)
            print(i+1, row["merge"]["selected"], row["resolve"]["selected"],
                  {k:v["chosen"] for k,v in row["resolve"]["resolution"]["settings"].items()},
                  flush=True)
        audit = {k:dict(replay=db.audit("Account"),native=audit_native(db,n)) for k,db in engines}
        return dict(config=dict(accounts=n,batch=batch,agents=AGENTS,seed=SEED,partitions=PARTS,trial=trial,
                                python=platform.python_version(),z3=z3.get_version_string()),
                    rounds=rows,summary=summarize(rows),audits=audit,
                    histories={k:db.ontology_history() for k,db in engines})


def check_trial(data):
    cfg,rows = data["config"], data["rounds"]
    n = cfg["accounts"]
    verify(len(rows)==len(MARGINS) and data["summary"]==summarize(rows),"summary mismatch")
    for mode in MODES:
        revision = 1
        history = data["histories"][mode]
        verify(len(history)==len(rows)+1 and history[0]["ontology"]==START,"initial policy")
        model = deepcopy(START)
        for i,margin in enumerate(MARGINS):
            row = rows[i]
            r, specs = row[mode], edits(i,n)
            verify(row["step"]==i+1 and row["proposals"]==specs and row["same_rows"] and row["margin"]==margin,
                   "proposal or data mismatch")
            selected = sorted(s["agent"] for s in specs if "objective" not in s or
                              (mode=="resolve" and i!=3))
            verify(r["selected"]==selected and sorted(r["withheld"]+selected)==
                   sorted(s["agent"] for s in specs), (mode,i,r["conflicts"]))
            verify(r["commits"]+r["rejected"]==cfg["batch"]*AGENTS and
                   r["rejected"]==AGENTS*((cfg["batch"]+126)//127) and r["active"]==AGENTS,
                   "receipt counts")
            work = Counter()
            for attempt in r["attempts"]:
                work.update(attempt["work"])
            verify(dict(work)==r["work"] and not r["attempts"][-1]["error"] and
                   sum(t["validation_ns"] for t in r["attempts"])==r["validation_ns"] and
                   r["elapsed_ns"]>=r["validation_ns"]+r.get("live_solver_ns",0),
                   "validation accounting")
            revision += r["commits"]+2
            verify(r["version"]==i+2 and r["snapshot"]["revision"]==revision and
                   history[i]["through"]==revision-1 and history[i+1]["merged_by"]==selected,
                   "policy boundary")
            verify(r["totals"]["Account_balance"]==r["totals"]["Claim_amount"]==n*1000 and
                   r["totals"]["Reserve_amount"]==n*1000+margin and
                   all(r["snapshot"]["values"][k] for k in r["required"]),"conservation")
            if mode=="resolve":
                proof = r["resolution"]
                verify({k:v["chosen"] for k,v in proof["settings"].items()}==expected(i,n),
                       ("wrong synthesis",i,proof))
                verify(proof["proved_goals"]==sum("objective" in s and s["agent"] in selected
                       for s in specs), "missing proof")
                objectives = {}
                for s in specs:
                    if s["agent"] in selected and "objective" in s:
                        objectives.setdefault(s["label"],{})[s["agent"]] = dict(
                            requested=s["rule"], **s["objective"])
                verify(objectives==history[i+1]["objectives"],"objective history")
                verify_history(dict(ontology=model,next_resolution=objectives,next_merge_agents=selected),
                               history[i+1]["ontology"])
            for s in specs:
                if s["agent"] not in selected:
                    continue
                rule = s["rule"]
                if "objective" in s:
                    item = proof["settings"][s["label"]]
                    a = item["authors"][s["agent"]]
                    requested = int(rule["assert"].split()[-1])
                    verify(a["preferred"]==requested and
                           a["min"]==s["objective"]["min"] and a["max"]==s["objective"]["max"] and
                           a["min"]<=item["chosen"]<=a["max"] and
                           a["deviation"]==abs(item["chosen"]-a["preferred"]) and
                           a["must"]==s["objective"]["must"] and
                           item["emitted"]==dict(rule,**{"assert":rule["assert"].rsplit(" ",1)[0]
                               +" "+str(item["chosen"])}),"objective")
                    rule = item["emitted"]
                model["invariants"][s["label"]] = rule
            verify(history[i+1]["ontology"]==model,"policy mismatch")
        a,b = data["audits"][mode]["replay"],data["audits"][mode]["native"]
        verify(a["replay_ok"] and b["match"] and a["commits"]==data["summary"][mode]["commits"]
               and a["opening_total"]==a["current_total"]==b["total"]==n*1000 and
               a["minimum_balance_ever"]>=0 and a["revision"]==b["revision"]==revision,"audit")
    return data["summary"]


def savings(data, metric="recheck_ns"):
    s = data["summary"]
    return 100*(1-s["resolve"][metric]/s["merge"][metric])


def check(data):
    trials = [data, *data.get("replicas", [])]
    verify(sorted(t["config"]["trial"] for t in trials)==list(range(1,len(trials)+1)),
           "missing trial")
    for t in trials:
        verify(all(t["config"][k]==v for k,v in data["config"].items() if k!="trial"),
               "setup mismatch")
        check_trial(t)
    verify(savings(data)==sorted(map(savings,trials))[len(trials)//2],"median trial")
    return data["summary"]


def repeated(n,batch,count):
    verify(count>0 and count%2==1,"repeat must be a positive odd number")
    trials=[]
    for trial in range(1,count+1):
        item=experiment(n,batch,trial)
        check_trial(item)
        print("trial",trial,"recheck savings",savings(item),flush=True)
        trials.append(item)
    trials.sort(key=savings)
    data=trials.pop(count//2)
    data["replicas"]=trials
    return data


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--accounts",default=1_000_000,type=int)
    p.add_argument("--batch",default=1024,type=int)
    p.add_argument("--repeat",default=1,type=int)
    p.add_argument("--output",type=Path,default=DEFAULT)
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    data=json.loads(args.output.read_text()) if args.check else repeated(args.accounts,args.batch,args.repeat)
    print(json.dumps(check(data),indent=2))
    if not args.check:
        args.output.write_text(json.dumps(data,indent=2)+"\n")
