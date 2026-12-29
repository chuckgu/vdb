"""Paired, seeded salary shocks and delayed receipts on three native ledgers."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import os
import platform
import random
import threading
from unittest.mock import patch

import z3

from bench_commits import overlap
from bench_ontology import audit_native, seed
from bench_resolution import START, GAP
from bench_schedule import capacity, ordinary
from bench_totals import AGENTS, PARTS, ROOT, SEED
from bench_transactions import verify
from vdb import Database, DBError
from vdb.schedule import Program

OUTPUT=ROOT/"results/robust.json"
MODES=("forecast","robust_gross","robust")
CYCLES=4
MODEL=deepcopy(START)
MODEL["invariants"]["available"]["assert"]="balance - held >= 40"


def workload(cfg):
    rng=random.Random(cfg["seed"])
    g,b,n=cfg["groups"],cfg["batch"],cfg["accounts"]
    size=CYCLES*(g*6+AGENTS+4*b*AGENTS)
    verify(g>=8 and not g%8 and 4*g//AGENTS<=b<=4096 and n>=max(1000,size),"size")
    ids=iter(rng.sample(range(1,n+1),size))
    for cycle in range(CYCLES):
        teams=[]
        streams=[[[] for _ in range(AGENTS)] for _ in range(4)]
        sinks=[next(ids) for _ in range(AGENTS)]
        def spend(phase,j,k,amount):
            line=streams[phase][j]
            line.append(dict(source=k,destination=sinks[j],amount=amount,
                       request_id=f"normal.{cycle}.{phase}.{j}.{len(line)}"))
        cases=[(False,1),(False,2)]*2+[(True,d) for d in (1,2,3,0)]
        cases*=g//8
        rng.shuffle(cases)
        for index,(optional,day) in enumerate(cases):
            j=index%AGENTS
            f,p,r,a,h,z=(next(ids) for _ in range(6))
            wage,bonus=rng.randint(260,460),rng.randint(70,140)
            teams.append((f,p,r,a,h,z,optional,day,wage,bonus))
            # Even if all ordinary requests are accepted, their total per
            # source fits the opening balance. No normal outflow after payroll.
            spend(0,j,p,rng.randint(10,80))
            spend(1,j,f,rng.randint(1,900))
            spend(1,j,r,rng.randint(30,480))
            total=rng.randint(30,500)
            first=rng.randint(1,total-1)
            spend(1,j,p,first)
            spend(1,j,p,total-first)
            spend(2,j,p,rng.randint(1,180))
            spend(2,j,r,rng.randint(1,240))
            spend(3,j,p,rng.randint(1,160))
            spend(3,j,r,rng.randint(1,180))
        for phase,wave in enumerate(streams):
            for j,line in enumerate(wave):
                while len(line)<b:
                    spend(phase,j,next(ids),rng.randint(1,900))
        yield cycle,teams,streams


def transfer(kind,s,d,a,**kw):
    return dict(kind=kind,source=s,destination=d,amount=a,**kw)


def declarations(cycle,teams):
    slots=[dict(due=i,payments=[]) for i in (1,2,3)]
    slots[2].update(reserves=[],requires=[GAP+" >= 250"])
    additions=[dict(due=2,payments=[])]
    early,final={},{}
    for k,(f,p,r,a,h,z,opt,day,wage,bonus) in enumerate(teams):
        ref=f"cash{k}"
        slots[0]["payments"].append(transfer("funding",f,p,240,ref=ref,
              arrival=dict(latest=3 if opt else 2,cancelable=opt)))
        slots[1]["payments"].append(transfer("payroll",p,a,dict(min=260,max=460),ref=f"wage{k}"))
        additions[0]["payments"].append(transfer("payroll",p,h,dict(min=70,max=140),ref=f"bonus{k}"))
        slots[2]["payments"].extend((transfer("payroll",p,z,100),transfer("reserve",p,r,120)))
        slots[2]["reserves"].append(dict(account=r,minimum=620))
        early[ref]=1 if day==1 else {"earliest":2}
        if day!=1 and opt:
            final[ref]=day or "cancelled"
        final[f"wage{k}"],final[f"bonus{k}"]=wage,bonus
    return dict(id=f"cycle{cycle}",plan="pay",stages=slots),additions,early,final


def point(cycle,teams,phase):
    """Existing deterministic compiler. Only phase 3 has all realized inputs."""
    slots=[dict(due=i,payments=[]) for i in (1,2,3)]
    slots[2].update(reserves=[],requires=[GAP+" >= 250"])
    for f,p,r,a,h,z,opt,day,wage,bonus in teams:
        date=1 if phase<2 else (day if phase==3 or day==1 else 2)
        if date:
            slots[date-1]["payments"].append(transfer("funding",f,p,240))
    for f,p,r,a,h,z,opt,day,wage,bonus in teams:
        slots[1]["payments"].append(transfer("payroll",p,a,wage if phase==3 else 360))
        slots[2]["payments"].extend((transfer("payroll",p,z,100),transfer("reserve",p,r,120)))
        slots[2]["reserves"].append(dict(account=r,minimum=620))
    if phase:
        for f,p,r,a,h,z,opt,day,wage,bonus in teams:
            slots[1]["payments"].append(transfer("payroll",p,h,bonus if phase==3 else 105))
    return dict(id=f"cycle{cycle}",plan="pay",stages=slots[int(phase>=2):])


def forecast(db,cycle,teams,phase,previous):
    # Benchmark-only temporary admission bounds. Exact mode itself cannot
    # replace a promise when a prediction turns out to have been wrong.
    program=Program(db,point(cycle,teams,phase),"exact")
    tx=db._transactions["pay"]
    limits={k:min(v,tx.available(db._data["Account"][k])) for k,v in program.floors.items()}
    db._native.set_schedule(db,db._rev,previous,limits)
    return limits


def cut(db,pool,streams,amend):
    """Stop at the native ABI only long enough to observe all admitted writers."""
    store=db._native
    barrier=threading.Barrier(AGENTS+1,timeout=60)
    release=threading.Event()
    apply=store.lib.vdb_apply
    def enter(*args):
        barrier.wait()
        verify(release.wait(60),"release")
        return apply(*args)
    with patch.object(store.lib,"vdb_apply",enter):
        jobs=[pool.submit(db.transact_many,"pay",line,trace=True,agent=f"sender-{j}")
              for j,line in enumerate(streams)]
        try:
            barrier.wait()
            with db._mutex:
                active=store.active
                release.set()
                amend()
        finally:
            release.set()
        batches=[j.result(timeout=60) for j in jobs]
    peak,_=overlap(s for batch in batches for s in batch["profile"]["spans"])
    verify(active==AGENTS and all(r["status"]=="committed" for b in batches for r in b["results"]),
           "concurrent admission")
    return "1"*sum(map(len,streams)),active,peak


def posted(db,mode,cycle,stage):
    due,ops=stage["due"],stage["payments"]
    if mode=="forecast":
        # Pay every actual obligation separately in declaration order; failed
        # predictions cannot create a credit or undo unrelated transfers.
        tasks=[dict(request_id=f"job.{cycle}.{due}.{i}",**{k:t[k] for k in
               ("source","destination","amount")}) for i,t in enumerate(ops)]
        replies=db.transact_many("pay",tasks)["results"]
        db.describe()
        verify(all(x["status"] in ("committed","rejected") for x in replies),"settlement")
        return "".join("1" if x["status"]=="committed" else "0" for x in replies)
    result=db.settle_schedule(f"cycle{cycle}",due)
    verify(result["payments"]==len(ops),"partial settlement")
    for j,t in enumerate(ops):
        entry=db._receipts[f"@due/cycle{cycle}/{due}/{j}"]
        verify(all(entry[k]==t[k] for k in ("source","destination","amount")),"receipt mismatch")
    return "1"*len(ops)


def run(db,pool,mode,cycle,teams,streams):
    spec,adds,early,final=declarations(cycle,teams)
    sid=spec["id"]
    protected=mode!="forecast"
    timings=[]
    def record(output):
        timings.append(output["compile_ns"])
        return db._schedule.floors
    limits=record(db.install_schedule(spec,1,mode)) if protected else forecast(db,cycle,teams,0,{})
    result=dict(holds=[sum(limits.values())],normal=[],payments=[],peaks=[],compile_ns=timings)
    def amend():
        nonlocal limits
        if protected:
            limits=record(db.add_obligations(sid,adds,0,1))
        else:
            db._native.sync(db)
            limits=forecast(db,cycle,teams,1,limits)
    bits,active,peak=cut(db,pool,streams[0],amend)
    result["active"]=active
    result["normal"].append(bits)
    result["peaks"].append(peak)
    if protected:
        # Separate fail-closed probe, never counted as a scheduled payment.
        before=db._rev
        payer,destination=teams[0][1],teams[0][3]
        try:
            db.add_obligations(sid,[dict(due=2,payments=[transfer("payroll",payer,destination,2000)])],1,1)
        except DBError as e:
            verify(e.error["code"]=="schedule_conflict" and db._rev==before,"unexpected rejection")
            result["blocked"]=e.error
        else:
            raise AssertionError("unfunded amendment installed")
    realized=point(cycle,teams,3)["stages"]
    first=dict(due=1,payments=[transfer("funding",f,p,240)
                    for f,p,r,a,h,z,opt,day,wage,bonus in teams if day==1])
    for phase in (1,2,3):
        result["holds"].append(sum(limits.values()))
        bits,peak=ordinary(db,pool,streams[phase])
        result["normal"].append(bits)
        result["peaks"].append(peak)
        if phase==1:
            if protected:
                record(db.observe_schedule(sid,early,1,1))
            else:
                db._native.set_schedule(db,db._rev,limits,{})
            result["payments"].append(posted(db,mode,cycle,first))
            limits=db._schedule.floors if protected else forecast(db,cycle,teams,2,{})
        elif phase==2:
            limits=(record(db.observe_schedule(sid,final,3,1)) if protected
                    else forecast(db,cycle,teams,3,limits))
        else:
            if not protected:
                db._native.set_schedule(db,db._rev,limits,{})
            for stage in realized:
                result["payments"].append(posted(db,mode,cycle,stage))
    tx=db._transactions["pay"]
    result["reserve"]="".join("1" if tx.available(db._data["Account"][t[2]])>=620 else "0" for t in teams)
    policy=db.ontology_plan()
    full=db.proof_values(list(policy["roots"])+list(policy["derived"]),mode="checked")
    verify(all(full["values"][k] for k in policy["required"]),"hard rule")
    result.update(revision=db._rev,reads=full["reads"],
                  totals={k:v["value"] for k,v in db.proof_graph()["concepts"].items()})
    return result


def experiment(cfg):
    data=dict(config=cfg,arms={})
    cpus=sorted(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else []
    cfg.update(worker_cpus=cpus,merge_limit=1)
    def pin():
        if cpus:
            os.sched_setaffinity(0,{next(cores)})
    n=cfg["accounts"]
    for mode in MODES:
        cores=iter(cpus*AGENTS)
        with Database(ontology=MODEL) as db,ThreadPoolExecutor(AGENTS,initializer=pin) as pool:
            seed(db,n)
            verify(db.enable_commits("pay",partitions=PARTS,merge_limit=1)["engine"]=="native","native required")
            arm=data["arms"][mode]=dict(rounds=[])
            for cycle,teams,streams in workload(cfg):
                row=run(db,pool,mode,cycle,teams,streams)
                arm["rounds"].append(row)
                print(mode,cycle,row["revision"],row["peaks"],sum(x.count("0") for x in row["payments"]),flush=True)
            arm.update(replay=db.audit("Account"),native=audit_native(db,n))
    return data


def limits(team,phase,mode):
    """Independent, closed-form oracle for these three dates."""
    f,p,r,_,_,_,opt,day,wage,bonus=team
    gross=mode=="robust_gross"
    if phase==3:
        need=wage+bonus+220
        if not gross:
            need-={1:0,2:240,3:220,0:0}[day]
    else:
        need=(580 if not phase else 685) if mode=="forecast" else (680 if not phase else 820)
        if not gross and (not opt or mode=="forecast") and (phase<2 or day!=1):
            need-=240
    funding=240 if phase<2 or (day!=1 and (phase<3 or day)) else 0
    return {p:need,r:620 if gross else 500,f:funding}


def offline(teams,streams):
    """Tiny exhaustive subset optimum for each independent source (at most 5
    requests). Keeps wave zero fixed, uses the same information-time bounds."""
    requests={}
    for phase,wave in enumerate(streams):
        for line in wave:
            for t in line:
                requests.setdefault(t["source"],[]).append((phase,t["amount"]))
    denied=0
    for team in teams:
        for k in team[:3]:
            budgets=[capacity(k)-limits(team,i,"robust")[k]+
                     (240 if team[7]==1 and i>=2 and k==team[1] else 0)-
                     (240 if team[7]==1 and i>=2 and k==team[0] else 0) for i in range(4)]
            tasks=requests[k]
            best=0
            for mask in range(1<<len(tasks)):
                spent=[0]*4
                for j,(phase,value) in enumerate(tasks):
                    if mask>>j&1:
                        for i in range(phase,4):
                            spent[i]+=value
                    elif not phase:
                        break
                else:
                    if all(x<=b for x,b in zip(spent,budgets)):
                        best=max(best,mask.bit_count())
            denied+=len(tasks)-best
    return denied


def analyze(data):
    cfg=data["config"]
    n=cfg["accounts"]
    verify(set(data["arms"])==set(MODES) and cfg["agents"]==AGENTS and cfg["partitions"]==PARTS,"configuration")
    output={"offline_floor":0}
    for mode in MODES:
        arm=data["arms"][mode]
        verify(len(arm["rounds"])==CYCLES,"cycles")
        counts=Counter()
        failures=Counter()
        rev=1
        for c,teams,streams in workload(cfg):
            row=arm["rounds"][c]
            if mode=="robust":
                output["offline_floor"]+=offline(teams,streams)
            verify(row["active"]==AGENTS and len(row["peaks"])==4 and all(
                   1<=p<=AGENTS for p in row["peaks"]),"concurrency")
            counts.update(overlap_waves=sum(p>1 for p in row["peaks"]),waves=4,
                          additions=len(teams),on_time=sum(t[7]==1 for t in teams),
                          delayed=sum(t[7] in (2,3) for t in teams),cancelled=sum(t[7]==0 for t in teams),
                          salary_higher=sum(t[8]+t[9]>465 for t in teams))
            wallets={k:capacity(k) for team in teams for k in team[:6]}
            if mode!="forecast":
                verify(row["blocked"]["code"]=="schedule_conflict" and
                       row["blocked"]["required"]>row["blocked"]["available"] and
                       len(row["compile_ns"])==4 and min(row["compile_ns"])>0,"amendment")
                counts["negative_probes"]+=1
                rev+=4 # initial, addition and two observations
            holds=[]
            for phase,wave in enumerate(streams):
                floors={k:v for t in teams for k,v in limits(t,phase,mode).items()}
                if mode=="forecast":
                    floors={k:min(wallets[k],v) for k,v in floors.items()}
                holds.append(sum(floors.values()))
                decisions=[]
                for line in wave:
                    for t in line:
                        s,a=t["source"],t["amount"]
                        left=wallets.get(s,capacity(s))-a
                        verify(left>=0,"non-eligible request")
                        accepted=left>=floors.get(s,0)
                        if accepted:
                            wallets[s]=left
                            rev+=1
                        decisions.append("1" if accepted else "0")
                        counts.update(normal=1,denied=int(not accepted),affected=int(s in floors),
                                      approved_amount=a*int(accepted))
                verify("".join(decisions)==row["normal"][phase],("normal admission",mode,c,phase))
                if phase==1:
                    for f,p,r,a,h,z,opt,day,wage,bonus in teams:
                        if day==1:
                            wallets[f]-=240
                            wallets[p]+=240
            verify(holds==row["holds"],("holds",holds,row["holds"]))
            funding=[[],[],[]]
            wages,bonuses,tail=[],[],[]
            reserve=[]
            for f,p,r,a,h,z,opt,day,wage,bonus in teams:
                if day:
                    if day!=1:
                        wallets[f]-=240
                        if day==2:
                            wallets[p]+=240
                    verify(wallets[f]>=0,"funding")
                    funding[day-1].append("1")
                    counts["funding"]+=1
                outcomes=[]
                for label,amount in (("wage",wage),("bonus",bonus),("fixed",100),("reserve",120)):
                    if label=="fixed" and day==3:
                        wallets[p]+=240
                    ok=wallets[p]>=amount
                    if ok:
                        wallets[p]-=amount
                    outcomes.append("1" if ok else "0")
                    counts[label+"_failed"]+=int(not ok)
                target=wallets[r]+(120 if ok else 0)>=620
                reserve.append("1" if target else "0")
                counts["target_failed"]+=int(not target)
                counts["reserve_jobs_failed"]+=int(not ok or not target)
                failures[("cancelled","on_time","due2","due3")[day]]+=outcomes[:3].count("0")+int(not ok or not target)
                wages.append(outcomes[0])
                bonuses.append(outcomes[1])
                tail.extend(outcomes[2:])
            actual=row["payments"]
            verify(["".join(x) for x in (funding[0],funding[1]+wages+bonuses,funding[2]+tail)]
                   ==actual and "".join(reserve)==row["reserve"],("settlement",mode,c))
            rev+=sum(x.count("1") for x in actual)
            totals=row["totals"]
            verify(row["revision"]==rev and row["reads"]>=n and
                   totals["Account_balance"]==totals["Claim_amount"]==n*1000 and
                   totals["Reserve_amount"]==n*1000+300,"independent audit")
            counts.update(commits=sum(x.count("1") for x in actual)+sum(x.count("1") for x in row["normal"]))
        failed=counts["wage_failed"]+counts["bonus_failed"]+counts["fixed_failed"]+counts["reserve_jobs_failed"]
        a,b=arm["replay"],arm["native"]
        verify(a["replay_ok"] and b["match"] and a["accounts"]==b["rows"]==n and
               a["revision"]==b["revision"]==rev and a["commits"]==counts["commits"] and
               a["opening_total"]==a["current_total"]==b["total"]==n*1000 and
               a["minimum_balance_ever"]>=40,"ledger replay")
        if mode!="forecast":
            verify(failed==0,"guarantee breached")
        output[mode]=dict(counts,mandatory=4*counts["additions"],failed=failed,
                          failures_by_arrival=dict(failures),peak=max(max(t["peaks"]) for t in arm["rounds"]))
    verify(output["robust"]["denied"]>=output["offline_floor"],"offline bound")
    return output


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--accounts",type=int,default=1_000_000)
    p.add_argument("--groups",type=int,default=1024)
    p.add_argument("--batch",type=int,default=512)
    p.add_argument("--seed",type=int,default=SEED)
    p.add_argument("--output",type=Path,default=OUTPUT)
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    if args.check:
        data=json.loads(args.output.read_text())
        verify(data["summary"]==analyze(data),"summary mismatch")
    else:
        data=experiment(dict(accounts=args.accounts,groups=args.groups,batch=args.batch,seed=args.seed,
                 agents=AGENTS,partitions=PARTS,python=platform.python_version(),z3=z3.get_version_string()))
        data["summary"]=analyze(data)
        args.output.write_text(json.dumps(data,indent=2)+"\n")
    print(json.dumps(data["summary"],indent=2))
