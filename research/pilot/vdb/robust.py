"""Finite, independent salary intervals and uncertain internal funding dates."""
from copy import deepcopy
from functools import lru_cache

import z3

from .model import MAX, keys, name, need, solver


def number(x, positive=False):
    need(type(x) is int and int(positive)<=x<=MAX, "Invalid schedule integer", "schedule")
    return x


@lru_cache(maxsize=1)
def prove_uncertainty():
    """The extremal prefixes bound *all* intermediate balances, including ties."""
    x,y,a,lo,hi,p,q = z3.Ints("x y a low high p q")
    e,t,l,r = z3.Ints("first cut last arrival")
    cancel,optional=z3.Bools("cancel optional")
    actual=z3.If(z3.And(z3.Not(cancel),r<=t),a,0)
    out=z3.If(e<=t,a,0)
    inc=z3.If(z3.And(z3.Not(optional),l<=t),a,0)
    domain=[lo>=0,lo<=a,a<=hi,p>=0,q>=0,x>=0,y>=0,e<=r,r<=l,
            z3.Implies(cancel,optional)]
    pre=z3.And(x>=p+hi,y>=z3.If(q>=lo,q-lo,0))
    tests={
        "interval_sufficient":z3.And(pre,z3.Or(x-a<p,y+a<q)),
        "interval_endpoints_necessary":z3.And(x-hi>=p,y+lo>=q,z3.Not(pre)),
        "arrival_prefix":z3.Or(actual>out,actual<inc),
        "earliest_debit_attained":z3.And(r==e,z3.Not(cancel),actual!=out),
        "latest_credit_attained":z3.And(r==l,cancel==optional,actual!=inc),
    }
    for label,bad in tests.items():
        need(solver(domain).check(bad)==z3.unsat,"Unproved uncertainty lemma","unproved",lemma=label)
    return tuple(tests)


def project(stages, tx, observations):
    """Lower each uncertain event to debit/credit bounds, never to partial receipts.

    Each slot is ordered by (original slot, original position). A delayed
    receipt therefore precedes payments first declared for the arrival slot.
    """
    slots={}
    result=[]
    for i,s in enumerate(stages):
        keys(s,["due","payments"],["reserves","requires"])
        due=number(s["due"],True)
        need((not i or due>stages[i-1]["due"]) and type(s["payments"]) is list,
             "Invalid slot order or payments","schedule")
        slots[due]=i
        result.append(dict(s,payments=[]))
    effects=[[] for _ in stages]
    waiting=[[] for _ in stages]
    accounts,refs=set(),set()
    for i,s in enumerate(stages):
        for op in s["payments"]:
            keys(op,["kind","source","destination","amount"],["ref","arrival"])
            src,dst=number(op["source"],True),number(op["destination"],True)
            need(src!=dst and tx.id_type.accepts(src) and tx.id_type.accepts(dst),
                 "Invalid payment accounts","schedule")
            accounts.update((src,dst))
            a=op["amount"]
            first=last=i
            optional=False
            if type(a) is dict or "arrival" in op:
                ref=name(op.get("ref"))
                need(ref not in refs,"Duplicate event reference","schedule",ref=ref)
                refs.add(ref)
                value=observations.get(ref)
                if type(a) is dict:
                    keys(a,["min","max"])
                    low,high=number(a["min"],True),number(a["max"],True)
                    need(op["kind"]=="payroll" and "arrival" not in op and
                         low<=high and tx.amount.accepts(low) and tx.amount.accepts(high),
                         "Invalid salary interval","schedule")
                    if ref in observations:
                        need(low<=number(value,True)<=high,"Salary outside interval","schedule",ref=ref)
                        low=high=value
                else:
                    win=op["arrival"]
                    keys(win,["latest","cancelable"])
                    latest=number(win["latest"],True)
                    optional=win["cancelable"]
                    need(op["kind"]=="funding" and tx.amount.accepts(number(a,True)) and
                         latest in slots and slots[latest]>=i and type(optional) is bool,
                         "Invalid funding window","schedule")
                    low=high=a
                    last=slots[latest]
                    if ref in observations:
                        if value=="cancelled":
                            need(optional,"Cannot cancel guaranteed funding","schedule",ref=ref)
                            continue
                        partial=type(value) is dict
                        if partial:
                            keys(value,["earliest"])
                        due=number(value["earliest"] if partial else value,True)
                        need(due in slots and i<=slots[due]<=last,"Arrival outside window","schedule",ref=ref)
                        first=slots[due]
                        if not partial:
                            last=first
                            optional=False
                if low!=high or first!=last or optional:
                    waiting[first].append(ref)
                    if first==last:
                        effects[first].append((src,dst,high,0 if optional else low))
                    else:
                        effects[first].append((src,dst,high,0))
                        if not optional:
                            effects[last].append((src,dst,0,low))
                    continue
                a=low
            else:
                need("ref" not in op,"Only uncertain events use references","schedule")
            result[first]["payments"].append(dict(kind=op["kind"],source=src,destination=dst,amount=a))
            effects[first].append((src,dst,a,a))
    need(observations.keys()<=refs,"Unknown observation","schedule")
    return result,effects,waiting,accounts


def narrow(current, changes):
    need(type(changes) is dict and changes,"Expected observations","schedule")
    open_refs={ref for stage in current.waiting for ref in stage}
    for ref,value in changes.items():
        need(name(ref) in open_refs,"Unknown or resolved event","schedule",ref=ref)
        if ref in current.observations and value!="cancelled":
            previous=current.observations[ref]["earliest"]
            if type(value) is dict:
                need(number(value.get("earliest"),True)>previous,"Delay must advance","schedule")
            else:
                need(number(value,True)>=previous,"Arrival was ruled out","schedule")
    return current.observations|deepcopy(changes)


def extend(current, additions):
    """No deletion, reordering of old payments, or changes to the settled prefix."""
    need(type(additions) is list and additions,"Expected additional obligations","schedule")
    spec=deepcopy(current.spec)
    stages={s["due"]:s for s in spec["stages"]}
    cursor=current.stages[len(current.stamps)-1]["due"] if current.stamps else 0
    for s in additions:
        keys(s,["due","payments"],["reserves","requires"])
        due=number(s["due"],True)
        need(due>cursor,"Already settled slot","schedule")
        stage=stages.setdefault(due,dict(due=due,payments=[]))
        for k in ("payments","reserves","requires"):
            need(type(s.get(k,[])) is list,"Malformed additions","schedule")
            if s.get(k):
                stage.setdefault(k,[]).extend(deepcopy(s[k]))
        need(any(s.get(k) for k in ("payments","reserves","requires")),
             "Empty addition","schedule")
    spec["stages"]=[stages[k] for k in sorted(stages)]
    return spec
