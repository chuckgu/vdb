"""Compile an ordered, finite payment schedule into inductive debit guards."""
from __future__ import annotations

from copy import copy, deepcopy
from functools import lru_cache
from time import perf_counter_ns

import z3

from .ledger import serialized, replace
from .model import MAX, Term, expression, keys, name, need, solver, strings
from .ontology import measure
from .robust import extend, narrow, number, project, prove_uncertainty
from .totals import emit


@lru_cache(maxsize=2)
def prove(mode):
    """Universal lemmas over available balances, independent of account IDs."""
    x,y,a,p,q,b = z3.Ints("free.src free.dst amount next.src next.dst checkpoint")
    assumptions = [x>=0,y>=0,a>0,p>=0,q>=0,b>=0]
    before = z3.And(x>=p+a, y>=(z3.If(q>a,q-a,0) if mode=="exact" else q))
    safe = z3.And(x>=a,x-a>=p,y+a>=q)
    tests = {
        "mandatory_step":z3.And(before,z3.Not(safe)),
        "ordinary_step":z3.And(y>=q,x-a>=p,z3.Not(safe)),
        "checkpoint":(x>=z3.If(p>b,p,b)) != z3.And(x>=p,x>=b),
        "conservation":(x-a)+(y+a) != x+y,
    }
    if mode=="exact":
        tests["weakest_precondition"]=z3.And(safe,z3.Not(before))
        tests["ordinary_necessity"]=z3.And(y>=q,safe,x-a<p)
    for label,violation in tests.items():
        need(solver(assumptions).check(violation)==z3.unsat,
             "Schedule induction inconclusive","unproved",lemma=label)
    return tuple(tests)


def receipt_id(spec,stage,pos):
    return f"@due/{spec['id']}/{stage['due']}/{pos}"


def linear_requirement(db, text):
    """Compile a predicate on already maintained sums. No row reads here."""
    body, refs, _ = measure(text,db._schema,db._ontology.source["concepts"],{})
    sources = {(r["table"],r["expr"]):(k,alias,root)
               for k,root in db._totals.items.items() for alias,r in root.sums.items()}
    bindings,env=[],{}
    for i,(symbol,ref) in enumerate(refs.items()):
        key=ref["table"],ref["expr"]
        need(key in sources, "Schedule needs a maintained sum", "schedule", measure=key)
        k,alias,root=sources[key]
        bindings.append((k,alias,root))
        env[symbol]=Term(z3.Int(symbol),root.units[alias],f"r[{i}]")
    return emit(expression(body,env,True)),bindings


def forward_check(effects, successor, result):
    """Check the generated exact guards independently using net prefix deficits."""
    from collections import Counter
    delta,required=Counter(),Counter()
    for src,dst,debit,credit in effects:
        delta[src]-=debit
        delta[dst]+=credit
        required[src]=max(required[src],-delta[src])
    for k,v in successor.items():
        required[k]=max(required[k],v-delta[k])
    need({k:v for k,v in required.items() if v}==result,
         "Prefix check disagrees with generated guards","unproved")


class Program:
    def __init__(self, db, schedule, mode, stamps=(), observations=None, updates=0):
        start=perf_counter_ns()
        keys(schedule,["id","plan","stages"])
        self.spec=deepcopy(schedule)
        self.id,self.plan=name(schedule["id"]),name(schedule["plan"])
        robust=mode in ("robust","robust_gross")
        net=mode in ("exact","robust")
        need(robust or mode in ("exact","gross"),"Invalid schedule mode","schedule")
        self.observations=deepcopy({} if observations is None else observations)
        need(type(self.observations) is dict and (robust or not self.observations),
             "Unexpected observations","schedule")
        self.updates=number(updates)
        self.mode=mode
        self.stamps=list(stamps)
        self.stages=self.spec["stages"]
        need(type(self.stages) is list and self.stages and len(stamps)<=len(self.stages),
             "Expected an ordered nonempty schedule","schedule")
        need(db._ontology and self.plan in db._ontology.moves,
             "Use a generated ontology transfer","schedule")
        tx=db._transactions[self.plan]
        self.table=tx.table
        if self.pending:
            need(tx.parallel["native_rule"]["status"]=="proved" and
                 tx.validation["both"]["status"]=="proved",
                 "Transfer must have a certified available-balance guard","unproved")
            t=db._schema.tables[self.table]
            env,facts=t.symbolic()
            floor=env[list(t.fields)[tx.floor_index]].expr if tx.floor_index is not None else z3.IntVal(0)
            need(solver(facts).check(z3.Or(floor<0,env[t.balance].expr<floor+tx.buffer))==z3.unsat,
                 "Available balances must be nonnegative","unproved")
        self.lemmas=prove("exact" if net else "gross")
        self.rules=[None]*len(self.stages)
        self.evaluators={}
        self.accounts=set()
        self.waiting=[[] for _ in self.stages]
        if robust:
            self.lemmas+=prove_uncertainty()
            self.stages,effects,self.waiting,self.accounts=project(self.stages,tx,self.observations)
            need(not any(self.waiting[:len(stamps)]),"Unresolved past event","storage")
        else:
            effects=[[] for _ in self.stages]
        last=0
        for i,stage in enumerate(self.stages):
            keys(stage,["due","payments"],["reserves","requires"])
            need(number(stage["due"],True)>last,"Due slots must increase","schedule")
            last=stage["due"]
            moves,balances=stage["payments"],stage.get("reserves",[])
            predicates=strings(stage.get("requires",[]))
            need(type(moves) is list and type(balances) is list and (robust or moves or balances or predicates),
                 "Empty or malformed stage","schedule")
            for op in moves:
                keys(op,["kind","source","destination","amount"])
                src,dst=number(op["source"],True),number(op["destination"],True)
                need(op["kind"] in ("payroll","funding","reserve") and src!=dst and
                     tx.id_type.accepts(src) and tx.id_type.accepts(dst) and
                     tx.amount.accepts(number(op["amount"],True)),"Invalid payment","schedule")
                self.accounts.update((src,dst))
                if not robust:
                    effects[i].append((src,dst,op["amount"],op["amount"]))
            for target in balances:
                keys(target,["account","minimum"])
                self.accounts.add(number(target["account"],True))
                number(target["minimum"])
            if i>=len(stamps):
                for text in predicates:
                    if text not in self.evaluators:
                        self.evaluators[text]=linear_requirement(db,text)

        future,conditions={},set()
        for i in reversed(range(len(stamps),len(self.stages))):
            stage=self.stages[i]
            checkpoint=future.copy()
            for target in stage.get("reserves",[]):
                k=target["account"]
                checkpoint[k]=max(checkpoint.get(k,0),target["minimum"])
            required=checkpoint.copy()
            for src,dst,debit,credit in reversed(effects[i]):
                required[src]=required.get(src,0)+debit
                if net:
                    required[dst]=max(0,required.get(dst,0)-credit)
            future={k:v for k,v in required.items() if v}
            if net:
                forward_check(effects[i],checkpoint,future)
            need(sum(future.values())<=MAX,"Schedule exceeds ledger capacity","schedule")
            conditions.update(stage.get("requires",[]))
            self.rules[i]=(future,sorted(conditions))
        self.compile_ns=perf_counter_ns()-start

    @property
    def generation(self):
        return self.updates+len(self.stamps)

    @property
    def pending(self):
        return len(self.stamps)<len(self.stages)

    @property
    def floors(self):
        return self.rules[len(self.stamps)][0] if self.pending else {}

    def archive(self):
        return dict(schedule=self.spec,mode=self.mode,stamps=self.stamps,
                    observations=self.observations,updates=self.updates)

    def describe(self):
        # Bounds beyond an unresolved slot can change when its outcomes arrive.
        stop=next((i+1 for i,refs in enumerate(self.waiting) if refs),len(self.rules))
        return dict(id=self.id,mode=self.mode,plan=self.plan,completed=len(self.stamps),
                    generation=self.generation,observations=deepcopy(self.observations),
                    waiting={str(self.stages[i]["due"]):list(refs)
                             for i,refs in enumerate(self.waiting) if refs},
                    next_due=self.stages[len(self.stamps)]["due"] if self.pending else None,
                    compile_ns=self.compile_ns,lemmas=list(self.lemmas),
                    rules=[dict(due=self.stages[i]["due"],
                                minimum_free={str(k):v for k,v in sorted(rule[0].items())},
                                requires=list(rule[1]))
                           for i,rule in enumerate(self.rules) if len(self.stamps)<=i<stop])

    def check_sums(self, changes=None):
        if not self.pending:
            return
        for text in self.rules[len(self.stamps)][1]:
            test,bindings=self.evaluators[text]
            values=tuple((changes[k][0] if changes and k in changes else root.values)[alias]
                         for k,alias,root in bindings)
            need(test(values),"Future aggregate requirement not guaranteed","schedule_conflict",
                 condition=text,values=values)

    def blocks(self,db,table,rows,ids):
        if self.pending and table==self.table:
            tx=db._transactions[self.plan]
            needed=self.floors
            return any(tx.available(rows[k])<needed.get(k,0) for k in ids)
        return False

    def validate(self,db):
        if not self.pending:
            return
        tx,rows=db._transactions[self.plan],db._data[self.table]
        need(self.accounts<=rows.keys(),"A scheduled account is missing","schedule_conflict")
        for k,required in self.floors.items():
            actual=tx.available(rows[k])
            need(actual>=required,"Cannot fund the remaining schedule","schedule_conflict",
                 account=k,required=required,available=actual)
        self.check_sums()

    @classmethod
    def restore(cls,db,record):
        keys(record,["schedule","mode","stamps"],["observations","updates"])
        stamps=record["stamps"]
        need(type(stamps) is list,"Invalid schedule cursor","storage")
        need(type(record.get("observations",{})) is dict,"Bad observations","storage")
        obj=cls(db,record["schedule"],record["mode"],stamps,
                record.get("observations"),record.get("updates",0))
        prior=0
        expected=0
        for i,stage in enumerate(obj.stages):
            if i<len(stamps):
                need(prior<number(stamps[i],True)<=db._rev,"Invalid due revision","storage")
                prior=stamps[i]
            for j,op in enumerate(stage["payments"]):
                receipt=db._receipts.get(receipt_id(obj.spec,stage,j))
                if i<len(stamps):
                    expected+=1
                    need(receipt and receipt["table"]==obj.table and
                         receipt["revision"]==prior-len(stage["payments"])+1+j and
                         all(receipt[k]==op[k] for k in ("source","destination","amount")),
                         "Scheduled receipt mismatch","storage")
                else:
                    need(receipt is None,"Rewound schedule cursor","storage")
        # A false cancellation can erase an entire payment from the projection.
        prefix="@due/"+obj.id+"/"
        need(sum(k.startswith(prefix) for k in db._receipts)==expected,
             "Unaccounted scheduled receipt","storage")
        obj.validate(db)
        return obj


class Schedules:
    @serialized
    def plan_schedule(self,schedule,expected_version,mode="exact"):
        self._live()
        need(type(expected_version) is int and expected_version==len(self._epochs)+1,
             "Stale policy","stale_ontology")
        return Program(self,schedule,mode).describe()

    @serialized
    def install_schedule(self,schedule,expected_version,mode="exact"):
        self._live()
        need(type(expected_version) is int and expected_version==len(self._epochs)+1,
             "Stale policy","stale_ontology")
        need(not self._schedule or not self._schedule.pending,
             "Finish the active schedule first","schedule")
        program=Program(self,schedule,mode)
        need(not self._native or self._native.plan==program.plan,"Wrong native plan","schedule")
        need((not self._schedule or program.id!=self._schedule.id) and
             not any(k.startswith("@due/"+program.id+"/") for k in self._receipts),
             "Schedule identifier in use","schedule")
        program.validate(self)
        rev=self._rev+1
        self._persist(self._data,rev,self._ledger_archive(self._opening),schedule=program.archive())
        if self._native:
            self._native.set_schedule(self,rev,{},program.floors)
        self._schedule,self._rev=program,rev
        return dict(program.describe(),revision=rev)

    @serialized
    def schedule_status(self):
        self._live()
        return self._schedule.describe() if self._schedule else None

    def _amend_schedule(self,schedule_id,generation,version,dry_run,*,observe,payload):
        self._live()
        old=self._schedule
        need(old and old.pending and old.id==schedule_id,"No matching pending schedule","schedule")
        need(type(version) is int and version==len(self._epochs)+1,"Stale policy","stale_ontology")
        need(type(generation) is int and generation==old.generation,"Schedule changed","stale_schedule",
             current=old.generation)
        need(type(dry_run) is bool,"Expected boolean dry_run","schedule")
        spec=old.spec if observe else extend(old,payload)
        observations=narrow(old,payload) if observe else old.observations
        program=Program(self,spec,old.mode,old.stamps,observations,old.updates+1)
        if observe:
            need(all(v<=old.floors.get(k,0) for k,v in program.floors.items()),
                 "Observation increased a bound","unproved")
        program.validate(self)
        rev=self._rev
        if not dry_run:
            rev+=1
            self._persist(self._data,rev,self._ledger_archive(self._opening),schedule=program.archive())
            if self._native:
                self._native.set_schedule(self,rev,old.floors,program.floors)
            self._schedule,self._rev=program,rev
        return dict(program.describe(),revision=rev,applied=not dry_run,
                    hold_delta=sum(program.floors.values())-sum(old.floors.values()))

    @serialized
    def observe_schedule(self,schedule_id,observations,expected_generation,expected_version,dry_run=False):
        return self._amend_schedule(schedule_id,expected_generation,expected_version,dry_run,
                                    observe=True,payload=observations)

    @serialized
    def add_obligations(self,schedule_id,additions,expected_generation,expected_version,dry_run=False):
        return self._amend_schedule(schedule_id,expected_generation,expected_version,dry_run,
                                    observe=False,payload=additions)

    @serialized
    def settle_schedule(self,schedule_id,due,expected_generation=None):
        """A logical clock tick. Execute one complete ordered stage or none."""
        self._live()
        program=self._schedule
        need(program and program.id==schedule_id,"Unknown schedule","schedule")
        number(due,True)
        for i,rev in enumerate(program.stamps):
            if program.stages[i]["due"]==due:
                return dict(status="replayed",due=due,revision=rev)
        i=len(program.stamps)
        need(program.pending and program.stages[i]["due"]==due,"Out of order","schedule")
        if expected_generation is not None:
            need(number(expected_generation)==program.generation,"Schedule changed","stale_schedule")
        need(not program.waiting[i],"Resolve due events first","unresolved",refs=list(program.waiting[i]))
        stage=program.stages[i]
        program.validate(self)
        table,tx=program.table,self._transactions[program.plan]
        rows=self._data[table]
        changes,receipts={},[]
        for j,op in enumerate(stage["payments"]):
            src,dst,a=op["source"],op["destination"],op["amount"]
            s,d=changes.get(src,rows[src]),changes.get(dst,rows[dst])
            # Independent checked kernel. The schedule never bypasses hard laws.
            pair=tx.code["checked"][1](s,d,a,[0]*len(tx.sites))
            need(not isinstance(pair,int),"Scheduled transfer failed its guard","invariant")
            x,y=pair
            need(x+y==s[tx.index]+d[tx.index],"Scheduled balance mismatch","invariant")
            changes[src],changes[dst]=replace(s,tx.index,x),replace(d,tx.index,y)
            rid=receipt_id(program.spec,stage,j)
            need(rid not in self._receipts,"Duplicate scheduled payment","schedule")
            receipts.append(dict(request_id=rid,table=table,source=src,destination=dst,amount=a,
                                 source_after=x,destination_after=y,revision=self._rev+j+1))
        for item in stage.get("reserves",[]):
            key=item["account"]
            need(tx.available(changes.get(key,rows[key]))>=item["minimum"],
                 "Reserve checkpoint failed","invariant")
        rev=self._rev+max(1,len(receipts))
        successor=copy(program)
        successor.stamps=program.stamps+[rev]
        for k,floor in successor.floors.items():
            need(tx.available(changes.get(k,rows[k]))>=floor,"Suffix underfunded","invariant")
        facts=self._catalog.stage(table,rows,changes,changes.keys(),rev)
        sums=self._totals.stage(table,rows,changes,changes.keys(),rev,transfers=len(receipts))
        proofs=self._proofs.stage(sums,rev)
        self._ontology.require(self,sums,proofs)
        if self._path:
            archive=self._ledger_archive(self._opening)
            archive["receipts"].extend(receipts)
            self._persist(self._data|{table:rows|changes},rev,archive,changes=facts,
                          total_changes=sums,proof_changes=proofs,schedule=successor.archive())
        if self._native:
            self._native.set_schedule(self,rev,program.floors,successor.floors,changes)
        rows.update(changes)
        self._catalog.publish(facts)
        self._totals.publish(sums)
        self._proofs.publish(proofs)
        for r in receipts:
            self._receipts[r["request_id"]]=r
            for k in (r["source"],r["destination"]):
                self._versions[table,k]=r["revision"]
        self._schedule,self._rev=successor,rev
        return dict(status="settled",due=due,revision=rev,payments=len(receipts),
                    reserve_checks=len(stage.get("reserves",[])),requirements=len(stage.get("requires",[])),
                    next_due=successor.stages[i+1]["due"] if successor.pending else None)
