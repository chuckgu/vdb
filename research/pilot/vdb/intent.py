"""Structured business goals -> VDB aggregates and independent row-wise proofs.

One contribution per declared source key. Joins may follow total foreign keys
to parents. No row statistics, example values or snapshot access in the proof.
"""
from __future__ import annotations

import ast
from copy import deepcopy

import z3

from .compiler import Plan
from .ledger import serialized
from .model import DBError, Term, expression, keys, mapping, name, need, row_laws, solver, strings


def require_sat(facts, label):
    status = solver(facts).check()
    need(status == z3.sat, "Inconclusive or empty goal",
         "unproved" if status == z3.unknown else "empty_domain", condition=label)


def establish(facts, violation, label, symbols):
    s = solver(facts)
    verdict = s.check(violation)
    if verdict == z3.sat:
        m = s.model()
        raise DBError("intent_mismatch", "The query does not establish the requested goal",
                      condition=label, counterexample={
                          k:m.eval(v.expr, model_completion=True).as_long() for k,v in symbols.items()})
    need(verdict == z3.unsat, "Inconclusive proof", "unproved", condition=label)


def active(fields, part):
    return z3.And([z3.Or([fields[k].expr==v for v in allowed])
                   for k,allowed in part[3].items()])


class Universe:
    """A path names a unique, existing ancestor of an arbitrary root row."""
    def __init__(self, workflow, root):
        self.w = workflow
        self.tables = {(): root}
        self.rows = {}
        self.symbols = {}
        self.facts = []
        self.reused = []
        self.row(())

    def row(self, path):
        if path in self.rows:
            return self.rows[path]
        forward = path and not path[-1].startswith("^")
        if forward:
            parent = self.row(path[:-1])
            table = self.tables[path[:-1]]
            target = self.w.links.get(table, {}).get(path[-1])
            need(target, "Expected a mandatory reference", "intent_path", path=list(path))
            self.tables[path] = target
        t = self.w.schema.tables[self.tables[path]]
        prefix = ".".join((self.tables[()], *path)) + "."
        fields = {k:Term(z3.FreshInt("field"), d.unit, "") for k,d in t.domains.items()}
        self.rows[path] = fields
        self.symbols.update({prefix+k:v for k,v in fields.items()})
        self.facts.extend(row_laws(t, fields))
        if forward:
            self.facts.append(parent[path[-1]].expr == fields[t.key].expr)
        return fields

    def child(self, path, table, link, predicate):
        """A unique child with a positive contribution exists iff its sum is positive."""
        current = self.row(path)
        if link in self.w.unique.get(table, ()):
            for label,law in self.w.laws.items():
                for parent,child in (law.parts, reversed(law.parts)):
                    if parent[:2] != (self.tables[path],"id") or child[:2] != (table,link):
                        continue
                    if child[3] or self.w.schema.tables[table].domains[child[2]].lo <= 0:
                        continue
                    amount = z3.If(active(current,parent),current[parent[2]].expr,0)
                    # Check coverage BEFORE assuming the existence of that child.
                    establish(self.facts,z3.And(predicate,amount<=0),"missing_join",self.symbols)
                    child_path = path+("^"+table+"."+link,)
                    self.tables[child_path] = table
                    fields = self.row(child_path)
                    self.facts.extend([fields[link].expr == current["id"].expr,
                                       fields[child[2]].expr == amount])
                    self.reused.append(label)
                    return child_path
        raise DBError("unproved","No exactly-one proof for inverse join",condition="join_coverage",
                      table=table,link=link)

    def field(self, path):
        fields = self.row(path[:-1])
        need(path[-1] in fields, "Unknown business property", "intent_path", path=list(path))
        return fields[path[-1]]


class Goal:
    def __init__(self, w, spec):
        keys(spec, ["from", "terms", "where", "dimensions"], ["sum", "count", "time"])
        self.root = name(spec["from"])
        need(self.root in w.schema.tables, "Unknown fact source", "intent")
        self.paths = {}
        for key, text in mapping(spec["terms"]).items():
            need(type(text) is str and len(text.split(".")) <= 13, "Invalid property path", "intent")
            self.paths[key] = tuple(name(k) for k in text.split("."))
        self.dims = strings(spec["dimensions"])
        need(len(set(self.dims)) == len(self.dims) and set(self.dims) <= self.paths.keys()
             and "value" not in self.dims, "Invalid dimensions", "intent")
        self.time = name(spec["time"]) if "time" in spec else None
        need(not self.time or self.time in self.paths, "Unknown date basis", "intent")
        need(("sum" in spec) != ("count" in spec) and spec.get("count",True) is True,
             "Choose SUM or COUNT", "intent")
        self.measure = spec.get("sum")
        self.where = strings(spec["where"])
        u = Universe(w, self.root)
        env = {k:u.field(path) for k,path in self.paths.items()}
        self.targets = dict(u.tables)
        if "sum" in spec:
            expression(self.measure, env)
        require_sat(u.facts + [expression(c,env,True).expr for c in self.where], "goal")

    def resolve(self, w, request):
        keys(request, ["goal"], ["by", "period", "scope"])
        by = strings(request.get("by", []))
        scope = mapping(request.get("scope", {}))
        need(len(set(by)) == len(by) and (set(by) | scope.keys()) <= set(self.dims),
             "Unsupported dimension or scope", "intent", allowed=self.dims)
        u = Universe(w, self.root)
        env = {k:u.field(path) for k,path in self.paths.items()}
        conditions = list(self.where)
        if "period" in request:
            period = request["period"]
            need(self.time and type(period) is list and len(period)==2 and
                 all(type(x) is int and 0 <= x <= 1<<63 for x in period) and period[0]<period[1],
                 "Expected a supported half-open interval [start,end)", "intent")
            conditions.extend([f"{self.time} >= {period[0]}", f"{self.time} < {period[1]}"])
        for k,value in scope.items():
            path = self.paths[k]
            column = w.schema.tables[u.tables[path[:-1]]].domains[path[-1]]
            need(column.accepts(value), "Invalid dimension value", "intent", dimension=k)
            conditions.append(f"{k} == {value}")
        predicate = z3.And([expression(c,env,True).expr for c in conditions])
        require_sat(u.facts + [predicate], "scope")
        amount = expression(self.measure,env) if self.measure is not None else None
        return Contract(u, predicate, [env[k] for k in by], amount, self.generate(conditions,by))

    def generate(self, conditions, by):
        """Find the shared FK prefix of all requested business properties."""
        joins, prefixes = [], {(): ""}
        def column(key):
            path = self.paths[key]
            for i,link in enumerate(path[:-1]):
                parent,child = path[:i],path[:i+1]
                if child not in prefixes:
                    alias = "rel"+str(len(joins)+1)
                    joins.append({"from":self.targets[child], "as":alias,
                                  "left":prefixes[parent]+link, "right":"id"})
                    prefixes[child] = alias+"_"
            return prefixes[path[:-1]]+path[-1]
        class Expand(ast.NodeTransformer):
            def visit_Name(self, node):
                return ast.Name(id=column(node.id), ctx=ast.Load())
        def lower(text):
            return ast.unparse(Expand().visit(ast.parse(text,mode="eval")))
        where = [lower(c) for c in conditions]
        group = [column(k) for k in by]
        need(len(set(group))==len(group), "Duplicate physical grouping key", "intent")
        query = {"from":self.root, "where":where, "group_by":group}
        if self.measure is None:
            query["count"]="value"
        else:
            query["sum"]={"value":lower(self.measure)}
        if joins:
            query["join"]=joins
        if by:
            query["select"]=dict(zip(by,group)) | {"value":"value"}
        return query


def compile_goals(w, declarations):
    # Existing protected metrics are also first-class goals. Unlike legacy
    # metric checks, goal matching requires completeness as well as soundness.
    goals = {}
    for label,m in w.metrics.items():
        fields = w.schema.tables[m["from"]].fields
        goals[label] = Goal(w, {"from":m["from"],"terms":{k:k for k in fields},
                                "sum":m["field"],"where":m["where"],"dimensions":[]})
    for label,spec in mapping(declarations).items():
        need(label not in goals, "Duplicate business goal", "intent", goal=label)
        goals[label]=Goal(w,spec)
    return goals


def align(u, query, predicate):
    """Orient the join tree by FK direction, even when FROM is a parent.

    Every relation must be reached from the requested grain. A reverse join
    could remove roots with no child, even if the child's FK is UNIQUE.
    """
    w=u.w
    tables = [query["from"]]
    owners = {k:(0,k) for k in w.schema.tables[tables[0]].fields}
    edges=[]
    for j in query.get("join",[]):
        a,field = owners[j["left"]]
        b,target = len(tables),j["from"]
        tables.append(target)
        right = j["right"]
        if w.links.get(tables[a],{}).get(field)==target and right=="id":
            edges.append((a,b,field))
        elif w.links.get(target,{}).get(right)==tables[a] and field=="id":
            edges.append((b,a,right))
        else:
            raise DBError("unproved","Join is not a declared mandatory FK path",condition="join_path")
        owners.update({j["as"]+"_"+k:(b,k) for k in w.schema.tables[target].fields})
    anchors = [i for i,t in enumerate(tables) if t==u.tables[()]]
    need(len(anchors)==1,"Missing or ambiguous fact source","unproved",condition="grain",
         required=u.tables[()],actual=tables)
    paths={anchors[0]:()}
    for _ in edges:
        for a,b,link in edges:
            if a in paths and b not in paths:
                paths[b]=paths[a]+(link,)
            elif b in paths and a not in paths:
                paths[a]=u.child(paths[b],tables[a],link,predicate)
    need(len(paths)==len(tables),"Unreachable join node","unproved")
    return {key:u.row(paths[i])[field] for key,(i,field) in owners.items()}


class Contract:
    def __init__(self, universe, predicate, dimensions, amount, generated):
        self.u,self.predicate=universe,predicate
        self.dimensions,self.amount,self.generated=dimensions,amount,generated

    def alternate(self, target):
        """Sum an existing group equality over all keys.

        Both contributions must be strictly positive when present: VDB emits
        no global group on empty input, which differs from one zero-valued row.
        No such rewrite across a customer/period slice without its own proof.
        """
        if self.dimensions or self.amount is None:
            return None
        w=self.u.w
        for label,law in w.laws.items():
            for left,right in (law.parts, reversed(law.parts)):
                if left[0]!=self.u.tables[()] or right[0]!=target:
                    continue
                if any(w.schema.tables[p[0]].domains[p[2]].lo<=0 for p in (left,right)):
                    continue
                source=self.u.row(())
                if self.amount.unit!=source[left[2]].unit:
                    continue
                changed=z3.Or(self.predicate!=active(source,left),
                              z3.And(self.predicate,self.amount.expr!=source[left[2]].expr))
                if solver(self.u.facts).check(changed)!=z3.unsat:
                    continue
                other=Universe(w,target)
                other.reused.append(label)
                fields=other.row(())
                return Contract(other,active(fields,right),[],fields[right[2]],self.generated)
        return None

    def verify(self, query, plan):
        allowed={"from","join","where","group_by","sum","count","having","select"}
        need(query.keys()<=allowed and plan.group,"Expected a closed aggregate query",
             "unproved",condition="fragment")
        if query["from"]!=self.u.tables[()] and not plan.joins:
            equivalent=self.alternate(query["from"])
            if equivalent:
                return dict(equivalent.verify(query,plan), requested_grain=self.u.tables[()]+".id")
        env=align(self.u,query,self.predicate)
        facts=self.u.facts
        symbols=self.u.symbols
        actual=z3.And([expression(c,env,True).expr for c in query.get("where",[])])
        require_sat(facts+[self.predicate], "aligned domain")
        establish(facts,z3.And(actual,z3.Not(self.predicate)), "extra_rows",symbols)
        establish(facts,z3.And(self.predicate,z3.Not(actual)), "missing_rows",symbols)
        selected=facts+[self.predicate]
        by=query.get("group_by",[])
        need(len(by)==len(self.dimensions),"Grouping arity differs","intent_mismatch",condition="grain")
        for key,expected in zip(by,self.dimensions):
            need(env[key].unit==expected.unit,"Grouping unit differs","intent_mismatch",condition="dimension")
            establish(selected,env[key].expr!=expected.expr,"dimension",symbols)
        sums=query.get("sum",{})
        need(bool(sums)==(self.amount is not None) and
             ("count" in query)==(self.amount is None),
             "Aggregate kind differs","intent_mismatch",condition="aggregate")
        combined = len(sums)>1
        if self.amount is not None:
            amounts={key:expression(body,env) for key,body in sums.items()}
            candidate=next(iter(amounts.values()))
            if combined:
                # A homogeneous linear projection commutes with summation.
                # Verify it per row, not by trying possible group sizes.
                select=query.get("select",{})
                need(select and len(select)==len(by)+1,"Expected one result measure",
                     "unproved",condition="aggregate")
                body=list(select.values())[-1]
                names={n.id for n in ast.walk(ast.parse(body,mode="eval")) if isinstance(n,ast.Name)}
                need(names<=amounts.keys(),"Non-measure in SUM projection","unproved",condition="projection")
                zero={k:Term(z3.IntVal(0),t.unit,"") for k,t in amounts.items()}
                need(z3.is_true(z3.simplify(expression(body,zero).expr==0)),
                     "Affine offset outside SUM","unproved",condition="projection")
                candidate=expression(body,amounts)
            need(candidate.unit==self.amount.unit,"Unit of contribution differs","intent_mismatch",
                 condition="unit",expected=self.amount.unit,actual=candidate.unit)
            establish(selected,candidate.expr!=self.amount.expr,"contribution",symbols)
        # Group.facts is the pre-HAVING context. Never assume a candidate's
        # own HAVING or SELECT is correct in order to prove it.
        group=plan.group
        establish(group.facts,z3.Not(z3.And([t.expr for t in plan.where])),
                  "having",group.env)
        need(len(plan.output)==len(by)+1,"Output columns differ","intent_mismatch",
             condition="projection")
        expected_outputs=list(group.env.values())[:len(by) if combined else len(by)+1]
        for out,original in zip(plan.output.values(),expected_outputs):
            need(out.unit==original.unit,"Projected unit differs","intent_mismatch",condition="projection")
            establish(group.facts,out.expr!=original.expr,"projection",group.env)
        return dict(grain=self.u.tables[()]+".id", joins=len(plan.joins), reused=list(self.u.reused),
                    checks=["one_per_key","no_extra_rows","no_missing_rows","dimensions",
                            "contribution","having","projection"],
                    columns=dict(zip(self.generated.get("select",{"value":"value"}),plan.output)))


class Intents:
    def _intent_plan(self,intent,candidate):
        self._live(allow_empty=True)
        w=self._workflow
        need(w and type(intent) is dict and name(intent.get("goal")) in w.goals,
             "Unknown business goal","intent")
        request=deepcopy(intent)
        goal=w.goals[request["goal"]]
        contract=goal.resolve(w,request)
        def compile_one(query):
            plan=Plan(self._schema,{},query,strict=True,workflow=w)
            proof=contract.verify(query,plan)
            # Plans expose business field names regardless of user aliases.
            # Projection order was verified above and kernels return tuples.
            plan.output={k:plan.output[v] for k,v in proof["columns"].items()}
            plan.inferred={k:plan.inferred[v] for k,v in proof["columns"].items()}
            plan.business["intent"]=dict(request=request,query=query,proof=proof)
            return plan,dict(status="proved",intent=request,query=query,proof=proof)
        safe,report=compile_one(contract.generated)
        if candidate is None:
            return safe,report
        try:
            plan,verified=compile_one(deepcopy(candidate))
            return plan,dict(verified,generated=report["query"])
        except DBError as e:
            return None,dict(status="unproved" if e.error["code"]=="unproved" else "rejected",
                             intent=request,error=e.error,generated=report["query"],
                             generated_proof=report["proof"])

    @serialized
    def plan_intent(self,intent,candidate=None):
        """Preview on the ontology alone. Never registers or runs a plan."""
        _,report=self._intent_plan(intent,candidate)
        return deepcopy(report)

    @serialized
    def prepare_intent(self,plan,intent,candidate=None):
        need(name(plan) not in self._plans and plan not in self._transactions and
             (not self._workflow or plan not in self._workflow.plans),"Plan exists","exists")
        compiled,report=self._intent_plan(intent,candidate)
        if compiled is None:
            raise DBError("intent_rejected","Candidate was not installed",**report)
        self._plans[plan]=compiled
        return deepcopy(report)
