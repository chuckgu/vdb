"""Ontology contracts for atomic keyed CRUD. No application names in this module."""
from __future__ import annotations

import ast
from collections import Counter
from copy import deepcopy
from time import perf_counter_ns

import z3

from .ledger import serialized
from .model import (DBError, Term, expression, keys, mapping, name, need, row_laws,
                    solver, strings)


def prove(s, goal, env, label, code="unsafe_action"):
    status=s.check(z3.Not(goal))
    if status==z3.sat:
        m=s.model()
        raise DBError(code,"Counterexample to the declared contract",condition=label,
                      counterexample={k:m.eval(t.expr,model_completion=True).as_long()
                                      for k,t in env.items()})
    need(status==z3.unsat,"No proof within solver budget","unproved",condition=label)


def kernel(term):
    # Term.code is generated only by the closed expression IR. Never evaluate
    # agent text, table names or field names as Python.
    return eval("lambda v: "+term.code,{"__builtins__":{}})


class GroupLaw:
    """Equality of two keyed sums, optionally filtered by a finite state set."""
    def __init__(self,schema,sides):
        need(type(sides) is list and len(sides)==2,"Expected two grouped measures","schema")
        self.parts=[]
        units=[]
        for part in sides:
            keys(part,["table","by","sum"],["when"])
            table,key,value=map(name,(part["table"],part["by"],part["sum"]))
            t=schema.tables.get(table)
            need(t and key in t.fields and value in t.fields,"Unknown grouped field","schema")
            units.append((t.domains[key].unit,t.domains[value].unit))
            indexes={k:i for i,k in enumerate(t.fields)}
            states=mapping(part.get("when",{}))
            for field,values in states.items():
                need(field in t.fields and type(values) is list and values and
                     all(t.domains[field].accepts(v) for v in values),"Invalid state filter","schema")
            self.parts.append((table,key,value,states,indexes))
        need(units[0]==units[1],"Incompatible key or measure types","unit")

    def delta(self,changes):
        # A free group key makes the counterexample search cover every group,
        # including updates moving a contribution from one key to another.
        group=z3.FreshInt("group")
        def contribution(row,key,value,states):
            if row is None:
                return 0
            predicates=[row[key].expr==group]
            for field,values in states.items():
                predicates.append(z3.Or([row[field].expr==v for v in values]))
            return z3.If(z3.And(predicates),row[value].expr,0)
        diffs=[]
        for table,key,value,states,_ in self.parts:
            old,new=changes.get(table,(None,None))
            diffs.append(contribution(new,key,value,states)-contribution(old,key,value,states))
        return diffs[0]==diffs[1]

    def audit(self,data,label):
        sums=Counter()
        for sign,(table,key,value,states,ix) in zip((1,-1),self.parts):
            for row in data[table].values():
                if all(row[ix[k]] in vs for k,vs in states.items()):
                    sums[row[ix[key]]]+=sign*row[ix[value]]
        for key,diff in sums.items():
            need(diff==0,"Unbalanced group","group_invariant",condition=label,key=key,delta=diff)
        return len(sums)


class Action:
    """Compare the candidate's simultaneous writes to the policy's post-state."""
    def __init__(self,schema,label,contract,candidate,laws):
        start=perf_counter_ns()
        keys(contract,["params","rows","requires","effects"])
        keys(candidate,["where","effects"])
        self.label=label
        self.params={}
        self.reads=[]
        self.writes={}
        self.schema=schema
        env,facts={},[]
        def bind(field,d):
            need(name(field) not in env,"Ambiguous action name","schema",field=field)
            term=Term(z3.Int(field),d.unit,f"v[{len(env)}]")
            env[field]=term
            facts.append(d.test(term).expr)
            return term
        for field,typ in mapping(contract["params"]).items():
            need(name(typ) in schema.domains,"Unknown parameter type","schema",field=field)
            self.params[field]=schema.domains[typ]
            bind(field,self.params[field])
        self.rows=mapping(contract["rows"])
        before={}
        for table,key in self.rows.items():
            need(table in schema.tables and name(key) in self.params,"Invalid keyed read","schema")
            t=schema.tables[table]
            need(t.fields[t.key]==contract["params"][key],"Wrong key type","unit",table=table)
        expected=mapping(contract["effects"])
        proposed=mapping(candidate["effects"])
        need(expected and expected.keys()<=self.rows.keys(),"Undeclared write target","schema")
        need(proposed.keys()==expected.keys(),"Write set does not match contract","write_set",
             required=sorted(expected),actual=sorted(proposed))
        for table,key in self.rows.items():
            op="read"
            if table in expected:
                rule,change=expected[table],proposed[table]
                for item in (rule,change):
                    keys(item,["op"],["set"])
                    need(item["op"] in ("create","update","delete"),"Invalid operation","schema")
                    keys(item,["op"] if item["op"]=="delete" else ["op","set"])
                op=rule["op"]
                need(change["op"]==op,"Unexpected operation","write_set",table=table,required=op)
            if op!="create":
                t=schema.tables[table]
                fields={k:bind(table+"_"+k,d) for k,d in t.domains.items()}
                before[table]=fields
                facts.append(fields[t.key].expr==env[key].expr)
                facts.extend(expression(c,fields,True).expr for c in t.checks)
                self.reads.append(table)
        guards=strings(candidate["where"])
        filters=[expression(c,env,True) for c in guards]
        self.filters=[(c,kernel(t)) for c,t in zip(guards,filters)]
        s=solver(facts+[t.expr for t in filters])
        status=s.check()
        need(status==z3.sat,"Unreachable or inconclusive action",
             "empty_domain" if status==z3.unsat else "unproved")
        proved=[]
        for test in strings(contract["requires"]):
            prove(s,expression(test,env,True).expr,env,test)
            proved.append(test)
        changes={}
        for table,rule in expected.items():
            if rule["op"]=="delete":
                self.writes[table]=None
                changes[table]=(before[table],None)
                continue
            t=schema.tables[table]
            def post(item):
                assignments=mapping(item["set"])
                writable=set(t.fields)-{t.key}
                need(assignments.keys()<=writable and
                     (rule["op"]!="create" or assignments.keys()==writable),
                     "Unknown, missing or immutable field","shape",table=table)
                out={}
                for k,d in t.domains.items():
                    value=(env[self.rows[table]] if k==t.key else
                           expression(assignments[k],env) if k in assignments else before[table][k])
                    d.test(value)
                    out[k]=Term(value.expr,d.unit,value.code)
                return out
            target,actual=post(rule),post(proposed[table])
            for k in t.fields:
                if k!=t.key:
                    goal=f"{table}.{k} == "+rule["set"].get(k,table+"_"+k)
                    prove(s,actual[k].expr==target[k].expr,env,goal)
                    proved.append(goal)
            changes[table]=(before.get(table),actual)
            for condition,formula in zip([f"{table}.{k} in {typ}" for k,typ in t.fields.items()]+t.checks,
                                         row_laws(t,actual)):
                prove(s,formula,env,condition)
                proved.append(condition)
            self.writes[table]=tuple(kernel(v) for v in actual.values())
        for key,law in laws.items():
            if any(part[0] in changes for part in law.parts):
                prove(s,law.delta(changes),env,key,"group_invariant")
                proved.append(key)
        self.report=dict(action=label,params=contract["params"],rows=self.rows,
                         operations={k:v["op"] for k,v in proposed.items()},
                         proved=proved,guards=guards,compile_ns=perf_counter_ns()-start,
                         runtime=["parameter types","key presence / absence","guard values",
                                  "references","snapshot validation"])

    def bind(self,args):
        need(type(args) is dict and args.keys()==self.params.keys(),"Argument mismatch","shape")
        for k,d in self.params.items():
            need(d.accepts(args[k]),"Parameter outside declared type","input",field=k)
        return {t:args[k] for t,k in self.rows.items()}

    def evaluate(self,args,snapshot):
        values=[args[k] for k in self.params]
        for table,row in snapshot.items():
            if table in self.reads:
                need(row is not None,"Missing row","missing",table=table)
                values.extend(row)
            else:
                need(row is None,"Key in use","duplicate",table=table)
        for text,test in self.filters:
            need(test(values),"Live precondition failed","precondition",condition=text)
        return {t:None if fns is None else tuple(f(values) for f in fns)
                for t,fns in self.writes.items()}


class Workflow:
    def __init__(self,ontology,source):
        keys(source,["bootstrap","actions"],["metrics","groups","unique","goals","language","context"])
        self.schema=ontology.schema
        self.links=ontology.links
        self.incoming=Counter()
        self.unique=mapping(source.get("unique",{}))
        self.indexes={}
        for table,fields in self.unique.items():
            need(table in self.schema.tables and strings(fields) and
                 len(set(fields))==len(fields) and set(fields)<=set(self.schema.tables[table].fields),
                 "Invalid unique columns","schema")
        self.bootstrap={}
        for table,conditions in mapping(source["bootstrap"]).items():
            need(table in self.schema.tables,"Unknown seed concept","schema")
            t=self.schema.tables[table]
            env={k:Term(z3.Int(k),d.unit,f"v[{i}]") for i,(k,d) in enumerate(t.domains.items())}
            self.bootstrap[table]=[kernel(expression(c,env,True)) for c in strings(conditions)]
        self.metrics=mapping(source.get("metrics",{}))
        for metric,m in self.metrics.items():
            keys(m,["from","field","where"])
            t=self.schema.tables.get(name(m["from"]))
            need(t and name(m["field"]) in t.fields,"Unknown measure","schema",metric=metric)
            env,facts=t.symbolic()
            need(solver(facts+[expression(c,env,True).expr for c in strings(m["where"])]).check()==z3.sat,
                 "Metric domain is empty or inconclusive","schema",metric=metric)
        from .intent import compile_goals
        self.goals=compile_goals(self,source.get("goals",{}))
        self.laws={k:GroupLaw(self.schema,v) for k,v in mapping(source.get("groups",{})).items()}
        self.actions=mapping(source["actions"])
        self.plans={}
        for label,rule in self.actions.items():
            keys(rule,["params","rows","requires","effects"])
            self.plans[label]=Action(self.schema,label,rule,
                                     dict(where=rule["requires"],effects=rule["effects"]),self.laws)
        self.language=None
        if "language" in source:
            from .ambiguity import Language
            self.language=Language(self, source["language"], ontology.source)
        self.context=None
        if "context" in source:
            from .context import Context
            self.context=Context(self, source["context"])

    def index(self,data,seed):
        incoming=Counter()
        indexes={}
        for table,rows in data.items():
            if seed and rows:
                need(table in self.bootstrap,"Only declared bootstrap data allowed","bootstrap",table=table)
                for row in rows.values():
                    need(all(test(row) for test in self.bootstrap[table]),"Invalid opening row","bootstrap")
            for row in rows.values():
                incoming.update(self.references(table,row))
                for entry in self.identities(table,row):
                    need(entry not in indexes,"Duplicate unique value","duplicate",field=entry[1])
                    indexes[entry]=row[self.schema.tables[table].index]
        for k,law in self.laws.items():
            law.audit(data,k)
        self.incoming=incoming
        self.indexes=indexes

    def identities(self,table,row):
        if row is not None:
            for field in self.unique.get(table,()):
                yield table,field,row[list(self.schema.tables[table].fields).index(field)]

    def references(self,table,row):
        if row is not None:
            fields=list(self.schema.tables[table].fields)
            for k,parent in self.links.get(table,{}).items():
                yield parent,row[fields.index(k)]

    def check_query(self,spec,joins,env,facts):
        """Can two distinct matching key tuples repeat one measure's owner?

        Duplicate all row variables, keeping query parameters shared. The
        second match has to satisfy the same joins, filters and row laws.
        """
        sources=[("",spec["from"])]+[(step.info["as"]+"_",step.ref) for step in joins]
        ids,owners,columns=[],{},[]
        for prefix,table in sources:
            t=self.schema.tables[table]
            pk=prefix+t.key
            ids.append(pk)
            columns.append([prefix+k for k in t.fields])
            owners.update({k:pk for k in columns[-1]})
        def check_owner(pk,alias):
            second={k:z3.FreshInt("other") for k in owners}
            replace=[(env[k].expr,v) for k,v in second.items()]
            both=facts+[z3.substitute(f,*replace) for f in facts]
            for key,fields,(prefix,table) in zip(ids,columns,sources):
                for field in self.unique.get(table,()):
                    k=prefix+field
                    both.append(z3.Implies(env[k].expr==second[k],env[key].expr==second[key]))
                both.append(z3.Implies(env[key].expr==second[key],
                            z3.And([env[k].expr==second[k] for k in fields])))
            both.append(env[pk].expr==second[pk])
            different=z3.Or([env[k].expr!=second[k] for k in ids])
            s=solver(both)
            status=s.check(different)
            if status==z3.sat:
                model=s.model()
                pairs={k:[model.eval(env[k].expr).as_long(),model.eval(second[k]).as_long()] for k in ids}
                raise DBError("fanout","Cannot prove one contribution per source key",
                              measure=alias,owner=pk,key_pairs=pairs)
            need(status==z3.unsat,"Inconclusive join multiplicity","unproved")
        measures=mapping(spec.get("sum",{}))
        need(("count" not in spec or name(spec["count"]) not in self.metrics) and
             self.metrics.keys().isdisjoint(strings(spec.get("group_by",[]))),
             "Protected metric requires its own sum","metric")
        for alias,body in mapping(spec.get("select",{})).items():
            need(alias not in self.metrics or (alias in measures and body==alias),
                 "Cannot relabel a value as a protected metric","metric",metric=alias)
        for alias,body in measures.items():
            expression(body,env)
            used={n.id for n in ast.walk(ast.parse(body,mode="eval")) if isinstance(n,ast.Name)}
            if joins:
                for key in sorted({owners[k] for k in used if k in owners}):
                    check_owner(key,alias)
            if alias in self.metrics:
                m=self.metrics[alias]
                need(spec["from"]==m["from"] and body==m["field"] and not joins,
                     "Metric must use its declared base measure","metric",metric=alias)
                s=solver(facts)
                need(s.check()==z3.sat,"Unreachable metric filter","empty_domain")
                for test in m["where"]:
                    prove(s,expression(test,env,True).expr,env,test,"metric")
        return dict(unique_sums=list(measures),metrics=sorted(measures.keys() & self.metrics.keys()))

    def publish(self,db,bound,snapshot,after):
        """With db._mutex held, validate outgoing and reverse FKs on the final image."""
        delta=Counter()
        removed,inserted=[],{}
        for table,row in after.items():
            removed.extend(self.identities(table,snapshot[table]))
            for entry in self.identities(table,row):
                need(self.indexes.get(entry,bound[table])==bound[table],
                     "Duplicate unique value","duplicate",field=entry[1])
                inserted[entry]=bound[table]
            delta.subtract(self.references(table,snapshot[table]))
            for parent,key in self.references(table,row):
                exists=(after[parent] is not None if parent in after and bound[parent]==key
                        else key in db._data[parent])
                need(exists,"Missing parent","reference",table=parent,key=key)
                delta[parent,key]+=1
        for table,row in after.items():
            if row is None:
                ref=(table,bound[table])
                need(self.incoming[ref]+delta[ref]==0,"Entity is still referenced","referenced",
                     table=table,key=bound[table])
        image=db._data.copy()
        rev=db._rev+1
        for table,row in after.items():
            if db._path:
                image[table]=image[table].copy()
            if row is None:
                del image[table][bound[table]]
            else:
                image[table][bound[table]]=row
        if db._path:
            db._persist(image,rev)
        db._data,db._rev=image,rev
        for entry in removed:
            del self.indexes[entry]
        self.indexes.update(inserted)
        self.incoming.update(delta)
        for key in delta:
            if not self.incoming[key]:
                del self.incoming[key]
        return dict(status="committed",revision=rev,written=list(after))


class Workflows:
    @serialized
    def audit_workflow(self):
        self._live()
        w=self._workflow
        need(w,"No workflow","source")
        refs=Counter()
        indexes={}
        for table,rows in self._data.items():
            t=self._schema.tables[table]
            for k,row in rows.items():
                t.validate(dict(zip(t.fields,row)))
                need(k==row[t.index],"Key mismatch","invariant")
                for entry in w.identities(table,row):
                    need(entry not in indexes,"Nonunique field","invariant")
                    indexes[entry]=k
                for parent,key in w.references(table,row):
                    need(key in self._data[parent],"Missing reference","invariant")
                    refs[parent,key]+=1
        need(refs==w.incoming,"Reverse index mismatch","invariant")
        need(indexes==w.indexes,"Unique index mismatch","invariant")
        return dict(revision=self._rev,rows=sum(map(len,self._data.values())),
                    groups={k:law.audit(self._data,k) for k,law in w.laws.items()})

    @serialized
    def prepare_action(self,plan,action,candidate):
        self._live(allow_empty=True)
        w=self._workflow
        need(w and name(action) in w.actions,"Unknown business action","source")
        need(name(plan) not in w.plans and plan not in self._plans,"Plan exists","exists")
        compiled=Action(self._schema,action,w.actions[action],deepcopy(candidate),w.laws)
        w.plans[plan]=compiled
        return deepcopy(compiled.report)

    def run_action(self,plan,args,expected_revision=None):
        with self._mutex:
            self._live()
            w=self._workflow
            need(w and name(plan) in w.plans,"Unknown action plan","source")
            op=w.plans[plan]
            args=deepcopy(args)
            bound=op.bind(args)
            if expected_revision is not None:
                need(type(expected_revision) is int and expected_revision==self._rev,
                     "Stale revision","stale")
            snapshot={t:self._data[t].get(k) for t,k in bound.items()}
        # No solver, mutable storage references or publication lock during evaluation.
        after=op.evaluate(args,snapshot)
        with self._mutex:
            self._live()
            need((expected_revision is None or expected_revision==self._rev) and
                 all(self._data[t].get(k) is snapshot[t] for t,k in bound.items()),
                 "Concurrent write, re-read before retrying","conflict")
            return w.publish(self,bound,snapshot,after)
