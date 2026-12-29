"""Paired policy runs. No held-out request participates in synthesis."""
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
import z3

from bench_commits import overlap
from bench_merge import send
from bench_ontology import audit_native, seed
from bench_resolution import START, MARGINS, edits, author
from bench_totals import AGENTS, PARTS, ROOT, SEED
from bench_transactions import verify
from examples.freedom import PLANS, proposals
from vdb import Database, DBError
from vdb.freedom import certify, operations
from vdb.ontology import Ontology
from vdb.resolution import verify_history

DEFAULT = ROOT/"results/freedom.json"
LEVELS = [300, *MARGINS]
MODES = ("preference","preserve")
# Independent business oracle: cumulative mandatory goals and fixed predicates,
# never a policy's selected soft thresholds. Only Reserve row 1 is edited.
HARD = [(100,None),(240,None),(270,970),(360,970),(360,970),(360,480),(380,480),(380,480)]
RESERVE = range(701)


def changes(i, n):
    if i:
        return edits(i-1,n)
    return [dict(agent=q["agent"],label="available",rule=q["ontology"]["invariants"]["available"],
                 objective=q["objectives"]["available"]) for q in proposals()[:2]]


def streams(n,batch,rngseed):
    # Unique endpoints isolate decisions from differences in earlier acceptances.
    gen = random.Random(rngseed)
    width = 2*AGENTS*(1+len(LEVELS)*batch)
    verify(n>=max(width,1000) and 2<=batch<=4096,"increase accounts or reduce batch size")
    ids = iter(gen.sample(range(1,n+1),width))
    pairs = [(next(ids),next(ids)) for _ in range(AGENTS)]
    for i in range(len(LEVELS)):
        busy, samples = [], []
        for j,(u,v) in enumerate(pairs):
            # The same background streams run while each policy is submitted.
            busy.append([dict(request_id=f"cut.{i}.{j}.{k}", source=v if k%2 else u,
                       destination=u if k%2 else v, amount=1) for k in range(128)])
            samples.append([dict(request_id=f"pay.{i}.{j}.{k}",source=next(ids),
                            destination=next(ids),amount=gen.randint(1,1000)) for k in range(batch)])
        yield busy,samples


def sample_transfers(db,pool,requests):
    store = db._native
    gate = threading.Barrier(AGENTS, timeout=60)
    def worker(stream):
        packet = store.pack(stream)
        gate.wait()
        return store.unpack(packet,store.apply(db,packet,trace=True))
    batches = list(pool.map(worker,requests))
    peak, share = overlap(s for b in batches for s in b["profile"]["spans"])
    bits = []
    for stream, batch in zip(requests,batches):
        for tx,r in zip(stream,batch["results"]):
            ok = r["status"]=="committed"
            verify(ok or r["status"]=="rejected","unexpected receipt")
            if ok:
                receipt = r["receipt"]
                verify(receipt["source_after"]==1000-tx["amount"] and
                       receipt["destination_after"]==1000+tx["amount"],"endpoint not fresh")
            bits.append("1" if ok else "0")
    db.describe()  # drain native commits before checking other operations
    return dict(accepted="".join(bits),peak=peak,overlap=share)


def reserve(db,n,level):
    return db.run("edit_Reserve_amount",dict(targetId=1,newValue=n+level))


def sample_reserve(db,n,anchor):
    bits=[]
    for target in RESERVE:
        rev = db._rev
        try:
            result=reserve(db,n,target)
        except DBError as e:
            verify(e.error["code"] in ("invariant","violation") and db._rev==rev,
                   ("unexpected rejection",e.error))
            bits.append("0")
        else:
            verify(result["count"]==1 and db._rev==rev+1 and
                   result["rows"][0]["amount"]==n+target,"missing edit")
            bits.append("1")
            reserve(db,n,anchor)
        verify(db._data["Reserve"][1][1]==n+anchor,"failed to restore anchor")
    return dict(accepted="".join(bits))


def count(bits, legal):
    verify(len(bits)==len(legal) and set(bits)<=set("01"),"acceptance vector")
    bad=sum(x=="1" and not ok for x,ok in zip(bits,legal))
    verify(not bad,"mandatory violation accepted")
    return dict(requests=len(bits),normal=sum(legal),blocked=sum(legal)-bits.count("1"),
                invalid=len(bits)-sum(legal),unsafe=bad,committed=bits.count("1"))


def classify(i,samples,run):
    # Opening balance is 1,000. Held amount is source id modulo 20.
    normal=[1000-tx["source"]%20-tx["amount"]>=120 for stream in samples for tx in stream]
    lo,hi=HARD[i]
    edits_ok=[x>=lo and (hi is None or x<=hi) for x in RESERVE]
    return dict(pay=count(run["pay"]["accepted"],normal),
                reserve=count(run["reserve"]["accepted"],edits_ok))


def initial_eligibility(data):
    """Sensitivity analysis using only v1 constraints before any new goals."""
    cfg=data["config"]
    groups=list(streams(cfg["accounts"],cfg["batch"],cfg["seed"]))
    pay=[1000-tx["source"]%20>=tx["amount"] for _,samples in groups
         for stream in samples for tx in stream]
    reserve_ok=[x>=100 for x in RESERVE]*len(groups)
    return {mode:{op:count("".join(r[mode][op]["accepted"] for r in data["rounds"]),legal)
                  for op,legal in (("pay",pay),("reserve",reserve_ok))} for mode in MODES}


def summary(rows):
    result={}
    for mode in MODES:
        c=Counter()
        for row in rows:
            r=row[mode]
            for name,counts in r["outcomes"].items():
                for k,v in counts.items():
                    c[name+"_"+k] += v
            c.update(selected=len(r["selected"]),withheld=len(r["withheld"]),
                     background=r["commits"],elapsed_ns=r["elapsed_ns"],
                     workers_overlapped=int(r["peak"]>1), samples_overlapped=int(r["pay"]["peak"]>1),
                     sum_rows=r["work"]["sum_rows"],validated_rows=r["work"]["validated_rows"],
                     preservation_ns=r.get("preservation_ns",0))
        result[mode]=dict(c,ledger_commits=c["background"]+c["pay_committed"])
    return result


def experiment(n,batch,rngseed):
    rows=[]
    with Database(ontology=START) as ref, Database(ontology=START) as expanded, \
            ThreadPoolExecutor(AGENTS) as pool:
        engines=list(zip(MODES,(ref,expanded)))
        for _,db in engines:
            seed(db,n)
            verify(db.enable_commits("pay",partitions=PARTS)["engine"]=="native","native required")
        for i,(background,requests) in enumerate(streams(n,batch,rngseed)):
            specs=changes(i,n)
            row=dict(step=i+1,proposals=specs,anchor=LEVELS[i])
            for mode,db in (engines[::-1] if i%2 else engines):
                reserve(db,n,LEVELS[i])
                source=db.ontology_plan()["source"]
                group=list(pool.map(lambda x:author(source,i,x,"resolve"),specs))
                run=send(db,pool,background,group,"resolve",
                         preserve=PLANS if mode=="preserve" else None)
                run["pay"]=sample_transfers(db,pool,requests)
                run["reserve"]=sample_reserve(db,n,LEVELS[i])
                run["outcomes"]=classify(i,requests,run)
                policy=db.ontology_plan()
                facts=list(policy["roots"])+list(policy["derived"])
                run["audit"]=db.proof_values(facts,mode="checked")
                verify(all(run["audit"]["values"][k] for k in policy["required"]),"lost guarantee")
                run["totals"]={k:v["value"] for k,v in db.proof_graph()["concepts"].items()}
                row[mode]=run
                print(i+1,mode,run["selected"],
                      {k:v["chosen"] for k,v in run["resolution"]["settings"].items()},
                      [v["blocked"] for v in run["outcomes"].values()],flush=True)
            rows.append(row)
        audits={k:dict(replay=db.audit("Account"),native=audit_native(db,n)) for k,db in engines}
        return dict(config=dict(accounts=n,agents=AGENTS,batch=batch,seed=rngseed,partitions=PARTS,
                                python=platform.python_version(),z3=z3.get_version_string()),
                    rounds=rows,summary=summary(rows),audits=audits,
                    histories={k:db.ontology_history() for k,db in engines})


def check(data):
    cfg, rows=data["config"],data["rounds"]
    n=cfg["accounts"]
    verify(len(rows)==len(LEVELS) and summary(rows)==data["summary"],"summary mismatch")
    verify(cfg["agents"]==AGENTS and cfg["partitions"]==PARTS,"configuration")
    verify(set(data["audits"])==set(MODES),"audit missing")
    positions={mode:1 for mode in MODES}
    paired_base=Ontology(START)
    paired_ops=operations(paired_base,PLANS)
    for i,(_,requests) in enumerate(streams(n,cfg["batch"],cfg["seed"])):
        row=rows[i]
        specs=changes(i,n)
        verify(row["proposals"]==specs and row["step"]==i+1 and row["anchor"]==LEVELS[i],"input")
        selected=sorted(s["agent"] for s in specs if s["agent"] not in ("low","high"))
        for mode in MODES:
            run=row[mode]
            h=data["histories"][mode]
            verify(len(h)==len(LEVELS)+1 and h[0]["ontology"]==START,"initial policy")
            verify(run["outcomes"]==classify(i,requests,run),"classification")
            verify(run["selected"]==selected==h[i+1]["merged_by"] and
                   run["withheld"]==sorted(s["agent"] for s in specs if s["agent"] not in selected),
                   "membership")
            verify(run["commits"]==AGENTS*128 and run["rejected"]==0 and run["active"]==AGENTS,
                   "background activity")
            totals=run["totals"]
            verify(totals["Account_balance"]==totals["Claim_amount"]==1000*n and
                   totals["Reserve_amount"]==1000*n+LEVELS[i],"book totals")
            positions[mode]+=1+run["commits"]
            verify(positions[mode]==h[i]["through"] and run["version"]==i+2,"version boundary")
            positions[mode]+=1+run["pay"]["accepted"].count("1")+2*run["reserve"]["accepted"].count("1")
            verify(positions[mode]==run["audit"]["revision"],"missing transition")
            obj={}
            model=deepcopy(h[i]["ontology"])
            for s in specs:
                if s["agent"] not in selected:
                    continue
                label,rule=s["label"],s["rule"]
                if "objective" in s:
                    obj.setdefault(label,{})[s["agent"]]=dict(requested=rule,**s["objective"])
                    val=run["resolution"]["settings"][label]["chosen"]
                    rule=dict(rule,**{"assert":rule["assert"].rsplit(" ",1)[0]+" "+str(val)})
                model["invariants"][label]=rule
            verify(obj==h[i+1]["objectives"] and model==h[i+1]["ontology"],"contract mismatch")
            inv=model["invariants"]
            def threshold(k):
                return int(inv[k]["assert"].rsplit(" ",1)[1])
            floor=threshold("available")
            minimum=max(threshold(k) for k in ("minimum","coverage","funded","reserveTarget",
                        "capitalFloor","floorGoal") if k in inv)
            maximum=min([threshold(k)-n for k in ("lotLimit","lotGuard") if k in inv]+
                        ([threshold("ceilingGoal")] if "ceilingGoal" in inv else [max(RESERVE)]))
            verify(run["pay"]["accepted"]=="".join(
                "1" if 1000-tx["source"]%20-tx["amount"]>=floor else "0"
                for stream in requests for tx in stream),"transfer outcome differs from published rule")
            verify(run["reserve"]["accepted"]=="".join(
                "1" if minimum<=x<=maximum else "0" for x in RESERVE),"reserve window mismatch")
            verify_history(dict(ontology=h[i]["ontology"],next_resolution=obj,next_merge_agents=selected),model)
            verify(all(run["audit"]["values"][k] for k in Ontology(model).hard),"hard invariant")
            if mode=="preserve":
                info=run["resolution"]["preservation"]
                if obj:
                    verify(info["strategy"]=="widen" and all(
                        info["operations"][key]["preserved"] for key in PLANS), "missing containment")
                    before=deepcopy(model)
                    for k,v in info["reference"].items():
                        inv=before["invariants"][k]
                        inv["assert"]=inv["assert"].rsplit(" ",1)[0]+" "+str(v)
                    base=Ontology(h[i]["ontology"])
                    certify(base,before,model,operations(base,PLANS))
        # Also check the two *actual* histories. The optimizer's local
        # reference is built on its own prior version, which may differ.
        left,right=[data["histories"][mode][i+1]["ontology"] for mode in MODES]
        certify(paired_base,left,right,paired_ops)
        for op in ("pay","reserve"):
            a,b=[row[m][op]["accepted"] for m in MODES]
            verify(all(x<=y for x,y in zip(a,b)),"lost an accepted operation")
    for mode, audit in data["audits"].items():
        a,b=audit["replay"],audit["native"]
        verify(a["replay_ok"] and b["match"] and a["commits"]==data["summary"][mode]["ledger_commits"]
               and a["opening_total"]==a["current_total"]==b["total"]==n*1000 and
               a["minimum_balance_ever"]>=0 and a["revision"]==b["revision"]==positions[mode],"audit")
    return dict(data["summary"],initial_only=initial_eligibility(data))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--accounts",type=int,default=1_000_000)
    p.add_argument("--batch",type=int,default=1024)
    p.add_argument("--seed",type=int,default=SEED)
    p.add_argument("--output",type=Path,default=DEFAULT)
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    if args.check:
        data=json.loads(args.output.read_text())
    else:
        data=experiment(args.accounts,args.batch,args.seed)
    print(json.dumps(check(data),indent=2))
    if not args.check:
        args.output.write_text(json.dumps(data,indent=2)+"\n")
