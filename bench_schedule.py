"""Four payroll cycles, fixed proposals, identical held-out requests on three live DBs."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import platform
import random
import threading
from time import perf_counter_ns as now
import z3

from bench_commits import overlap
from bench_merge import send
from bench_ontology import audit_native, seed
from bench_resolution import START, GAP
from bench_totals import AGENTS, PARTS, ROOT, SEED
from bench_transactions import verify
from vdb import Database, DBError
from vdb.resolution import verify_history

DEFAULT=ROOT/"results/schedule.json"
MODES=("single","gross","exact")
MARGINS=(380,340,300,260)
STEPS=len(MARGINS)*2
BUFFER=40
PLANS=["pay","edit_Reserve_amount"]


def spec(groups):
    stages=[]
    for cycle,gap in enumerate(MARGINS):
        fund,pay,targets=[],[],[]
        for f,p,r,a,b in groups[cycle]:
            fund.append(dict(kind="funding",source=f,destination=p,amount=240))
            for kind,dst,value in (("payroll",a,300),("payroll",b,260),("reserve",r,120)):
                pay.append(dict(kind=kind,source=p,destination=dst,amount=value))
            targets.append(dict(account=r,minimum=620))
        stages.extend([dict(due=2*cycle+1,payments=fund),
                       dict(due=2*cycle+2,payments=pay,reserves=targets,
                            requires=[GAP+" >= "+str(gap)])])
    return dict(id="quarters",plan="pay",stages=stages)


def workload(cfg):
    n,g,batch=cfg["accounts"],cfg["groups"],cfg["batch"]
    verify(g>0 and 6*((g+AGENTS-1)//AGENTS)<=batch<=4096 and
           n>=max(1000,g*5*len(MARGINS)+AGENTS*3+STEPS*AGENTS*batch),"size")
    rng=random.Random(cfg["seed"])
    ids=iter(rng.sample(range(1,n+1),g*5*len(MARGINS)+AGENTS*3+STEPS*AGENTS*batch))
    groups=[[tuple(next(ids) for _ in range(5)) for _ in range(g)] for _ in MARGINS]
    sinks=[next(ids) for _ in range(AGENTS)]
    busy=[(next(ids),next(ids)) for _ in range(AGENTS)]
    samples=[[[] for _ in range(AGENTS)] for _ in range(STEPS)]
    def spend(i,j,key,value):
        line=samples[i][j]
        line.append(dict(source=key,destination=sinks[j],amount=value,
                         request_id=f"normal.{i}.{j}.{len(line)}"))
    def split(i,j,k,total):
        x=rng.randint(1,total-1)
        spend(i,j,k,x)
        spend(i,j,k,total-x)
    for cycle,teams in enumerate(groups):
        for index,(f,p,r,_,_) in enumerate(teams):
            j=index%AGENTS
            split(2*cycle,j,f,rng.randint(20,900))
            split(2*cycle,j,p,rng.randint(20,765))
            split(2*cycle,j,r,rng.randint(20,900))
            split(2*cycle+1,j,p,rng.randint(20,160))
    rounds=[]
    for i,streams in enumerate(samples):
        background=[]
        for j,(x,y) in enumerate(busy):
            background.append([dict(request_id=f"cut.{i}.{j}.{k}",source=x if k%2 else y,
                                    destination=y if k%2 else x, amount=1) for k in range(128)])
            while len(streams[j])<batch:
                spend(i,j,next(ids),rng.randint(1,900))
        rounds.append((background,streams,[rng.randint(180,550) for _ in range(32)]))
    return groups,spec(groups),rounds


def policies(base,i):
    edits=[]
    for agent,offset in (("risk",30),("treasury",80)):
        m=deepcopy(base)
        label,term,low=("available","balance - held",BUFFER) if not i else (
            "liquidity",GAP,110+10*i)
        rule={"assert":f"{term} >= {low+offset}"}
        if not i:
            rule["each"]="Account"
        m["invariants"][label]=rule
        edits.append(dict(agent=agent,base_version=i+1,ontology=m,
                     objectives={label:dict(min=low-10,max=low+110,must=[f"{term} >= {low}"])}))
    return edits


def ordinary(db,pool,streams):
    gate=threading.Barrier(AGENTS,timeout=60)
    store=db._native
    def worker(line):
        packet=store.pack(line)
        gate.wait()
        return store.unpack(packet,store.apply(db,packet,trace=True))
    out=list(pool.map(worker,streams))
    peak,_=overlap(t for batch in out for t in batch["profile"]["spans"])
    db.describe()
    bits=[]
    for batch in out:
        for result in batch["results"]:
            ok=result["status"]=="committed"
            verify(ok or result.get("condition")=="scheduled",("ordinary request not legal",result))
            bits.append("1" if ok else "0")
    return "".join(bits),peak


def margin_requests(db,n,values):
    bits=[]
    for target in values:
        rev=db._rev
        try:
            db.run(PLANS[1],dict(targetId=1,newValue=n+target))
        except DBError as e:
            verify(e.error["code"]=="schedule_conflict" and rev==db._rev,e.error)
            bits.append("0")
        else:
            bits.append("1")
    return "".join(bits)


def settle(db,mode,program,stage,n):
    due=stage["due"]
    if mode=="single":
        tasks=[dict(request_id=f"job.{due}.{j}",**{k:op[k] for k in ("source","destination","amount")})
               for j,op in enumerate(stage["payments"])]
        replies=db.transact_many("pay",tasks)["results"]
        verify(all(x["status"] in ("committed","rejected") for x in replies),"unexpected payment")
        payments="".join("1" if x["status"]=="committed" else "0" for x in replies)
        db.describe()
    else:
        info=db.settle_schedule(program["id"],due)
        verify(info["status"]=="settled" and info["payments"]==len(stage["payments"]),"partial batch")
        payments="".join("1" if f"@due/quarters/{due}/{j}" in db._receipts else "0"
                         for j in range(len(stage["payments"])))
        verify("0" not in payments,"missing mandatory receipt")
    tx=db._transactions["pay"]
    targets="".join("1" if tx.available(db._data["Account"][r["account"]])>=r["minimum"] else "0"
                    for r in stage.get("reserves",[]))
    margin=db._data["Reserve"][1][1]-n
    return dict(payments=payments,targets=targets,margin=margin)


def experiment(cfg):
    groups,program,rounds=workload(cfg)
    data=dict(config=cfg,arms={})
    for mode in MODES:
        with Database(ontology=START) as db,ThreadPoolExecutor(AGENTS) as pool:
            n=cfg["accounts"]
            seed(db,n)
            verify(db.enable_commits("pay",partitions=PARTS)["engine"]=="native","native required")
            db.run(PLANS[1],dict(targetId=1,newValue=n+420))
            arm=data["arms"][mode]=dict(rounds=[])
            if mode!="single":
                start=now()
                plan=db.install_schedule(program,1,mode=mode)
                arm.update(compile_ns=plan["compile_ns"],install_ns=now()-start,
                           lemmas=plan["lemmas"],initial_hold=sum(plan["rules"][0]["minimum_free"].values()))
            for i,(busy,streams,targets) in enumerate(rounds):
                group=policies(db.ontology_plan()["source"],i)
                run=send(db,pool,busy,group,"resolve",preserve=PLANS)
                verify(run["selected"]==["risk","treasury"],run["conflicts"])
                row={k:run[k] for k in ("version","commits","rejected","active","peak","elapsed_ns",
                                        "sync_ns","selected","work")}
                row["compiled"]={k:v["chosen"] for k,v in run["resolution"]["settings"].items()}
                if mode!="single":
                    rule=db.schedule_status()["rules"][0]
                    verify(rule["due"]==i+1,"cursor")
                    row["hold"]=sum(rule["minimum_free"].values())
                row["ordinary"],row["peak_normal"]=ordinary(db,pool,streams)
                row["edits"]=margin_requests(db,n,targets)
                start=now()
                row.update(settle(db,mode,program,program["stages"][i],n))
                row["settle_ns"]=now()-start
                policy=db.ontology_plan()
                full=db.proof_values(list(policy["roots"])+list(policy["derived"]),mode="checked")
                verify(all(full["values"][k] for k in policy["required"]),"hard rule violated")
                row.update(revision=db._rev,totals={k:v["value"] for k,v in db.proof_graph()["concepts"].items()},
                           audit_reads=full["reads"])
                arm["rounds"].append(row)
                print(mode,i+1,row["ordinary"].count("0"),row["payments"].count("0"),
                      row["targets"].count("0"),row["margin"],flush=True)
            arm.update(replay=db.audit("Account"),native=audit_native(db,n),history=db.ontology_history())
    data["summary"]=analyze(data)
    return data


def capacity(k):
    return 1000-k%20-BUFFER


def offline(groups,rounds):
    # Fixed, known inflows, no discretionary inflow into any payer. For each
    # source, maximizing accepted count reduces to packing the smallest amounts.
    limits={}
    for teams in groups:
        for f,p,r,_,_ in teams:
            limits.update({f:capacity(f)-240,p:capacity(p)-440,r:capacity(r)-500})
    costs={k:[] for k in limits}
    for _,streams,_ in rounds:
        for line in streams:
            for t in line:
                if t["source"] in costs:
                    costs[t["source"]].append(t["amount"])
    rejected=0
    for k,values in costs.items():
        left=limits[k]
        for a in sorted(values):
            if left<a:
                rejected+=1
            else:
                left-=a
    return rejected


def analyze(data):
    """Replay the deterministic per-source streams with an independent budget oracle."""
    cfg=data["config"]
    groups,program,rounds=workload(cfg)
    n=cfg["accounts"]
    verify(set(data["arms"])==set(MODES) and cfg["agents"]==AGENTS and cfg["partitions"]==PARTS,"setup")
    out={"offline_floor":offline(groups,rounds)}
    for mode in MODES:
        arm=data["arms"][mode]
        h=arm["history"]
        verify(len(arm["rounds"])==STEPS and len(h)==STEPS+1 and h[0]["ontology"]==START,"history")
        counts=Counter()
        rev=2+int(mode!="single")
        wallets={}
        margin=420
        for i,((busy,streams,targets),row) in enumerate(zip(rounds,arm["rounds"])):
            c=i//2
            label,value=("available",BUFFER) if not i else ("liquidity",110+10*i)
            expected=deepcopy(h[i]["ontology"])
            expected["invariants"][label]={"assert":f"balance - held >= {value}" if not i else f"{GAP} >= {value}"}
            if not i:
                expected["invariants"][label]["each"]="Account"
            verify(row["compiled"]=={label:value} and h[i+1]["ontology"]==expected and
                   row["version"]==i+2 and row["active"]==AGENTS and row["rejected"]==0 and
                   row["commits"]==sum(map(len,busy)) and row["selected"]==["risk","treasury"],
                   ("cut",mode,i))
            contracts={label:{p["agent"]:dict(requested=p["ontology"]["invariants"][label],
                         **p["objectives"][label]) for p in policies(h[i]["ontology"],i)}}
            verify(h[i+1]["objectives"]==contracts and h[i+1]["merged_by"]==row["selected"],"contracts")
            if mode=="single":
                verify_history(dict(ontology=h[i]["ontology"],next_resolution=contracts,
                                    next_merge_agents=row["selected"]),expected)
            rev+=row["commits"]
            verify(h[i]["through"]==rev,"policy boundary")
            rev+=1
            counts.update(background=row["commits"],policy_ns=row["elapsed_ns"],
                          overlapping=int(row["peak"]>1),overlapping_normal=int(row["peak_normal"]>1),
                          sum_reads=row["work"]["sum_rows"])
            # At the last stage of each cycle the 240 funding transfer is over.
            bounds={}
            for j in range(c,len(groups)):
                for f,p,r,_,_ in groups[j]:
                    funded=j==c and i%2
                    if not funded:
                        bounds[f]=240
                    bounds[p]=680 if funded or mode=="gross" else 440
                    bounds[r]=620 if mode=="gross" else 500
            if mode!="single":
                verify(row["hold"]==sum(bounds.values()),"compiled holds")
                verify(i or arm["initial_hold"]==row["hold"],"initial guard")
            expected_bits=[]
            for line in streams:
                for t in line:
                    k=t["source"]
                    left=wallets.get(k,capacity(k))-t["amount"]
                    verify(left>=0,"normal transfer was not funded")
                    ok=mode=="single" or left>=bounds.get(k,0)
                    expected_bits.append("1" if ok else "0")
                    if ok:
                        wallets[k]=left
            verify("".join(expected_bits)==row["ordinary"],("admission",mode,i))
            edits=[]
            for x in targets:
                ok=mode=="single" or x>=MARGINS[c]
                edits.append("1" if ok else "0")
                if ok:
                    margin=x
            verify("".join(edits)==row["edits"] and row["margin"]==margin,"margin edit")
            rev+=row["ordinary"].count("1")+row["edits"].count("1")
            counts.update(normal=len(expected_bits),denied=row["ordinary"].count("0"),
                          edits=len(targets),edits_denied=row["edits"].count("0"))
            due=program["stages"][i]
            paid=[]
            for op in due["payments"]:
                k,d,a=op["source"],op["destination"],op["amount"]
                ok=wallets.get(k,capacity(k))>=a
                if ok:
                    wallets[k]=wallets.get(k,capacity(k))-a
                    wallets[d]=wallets.get(d,capacity(d))+a
                    rev+=1
                paid.append("1" if ok else "0")
                counts[op["kind"]]+=1
                counts[op["kind"]+"_failed"]+=int(not ok)
            verify("".join(paid)==row["payments"],("payment",mode,i))
            if i%2:
                checks="".join("1" if wallets.get(r,capacity(r))>=620 else "0" for _,_,r,_,_ in groups[c])
                verify(checks==row["targets"],"reserve balance")
                missed=sum(x=="0" or y=="0" for x,y in zip(paid[2::3],checks))
                counts.update(reserve_jobs_failed=missed,margin_checks=1,margin_failed=int(margin<MARGINS[c]))
            totals=row["totals"]
            verify(rev==row["revision"] and totals["Account_balance"]==totals["Claim_amount"]==n*1000
                   and totals["Reserve_amount"]==n*1000+margin and row["audit_reads"]>=n,"audit")
        failed=counts["payroll_failed"]+counts["reserve_jobs_failed"]+counts["margin_failed"]
        commits=counts["background"]+counts["normal"]-counts["denied"]+sum(
            counts[k]-counts[k+"_failed"] for k in ("payroll","reserve","funding"))
        a,b=arm["replay"],arm["native"]
        verify(a["replay_ok"] and b["match"] and a["accounts"]==b["rows"]==n and
               a["revision"]==b["revision"]==rev and
               a["opening_total"]==a["current_total"]==b["total"]==n*1000 and
               a["commits"]==commits and a["minimum_balance_ever"]>=0,"receipt replay")
        if mode!="single":
            verify(failed==counts["funding_failed"]==0 and counts["denied"]>=out["offline_floor"],
                   "obligation breach")
        out[mode]=dict(counts,mandatory=counts["payroll"]+counts["reserve"]+counts["margin_checks"],
                       failed=failed,commits=commits)
    return out


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--accounts",type=int,default=1_000_000)
    p.add_argument("--groups",type=int,default=256)
    p.add_argument("--batch",type=int,default=1024)
    p.add_argument("--seed",type=int,default=SEED)
    p.add_argument("--output",type=Path,default=DEFAULT)
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    if args.check:
        data=json.loads(args.output.read_text())
        verify(data["summary"]==analyze(data),"summary mismatch")
    else:
        data=experiment(dict(accounts=args.accounts,groups=args.groups,batch=args.batch,seed=args.seed,
                 agents=AGENTS,partitions=PARTS,python=platform.python_version(),z3=z3.get_version_string()))
        args.output.write_text(json.dumps(data,indent=2)+"\n")
    print(json.dumps(data["summary"],indent=2))
