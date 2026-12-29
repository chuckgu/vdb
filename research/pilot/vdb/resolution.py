"""Integer threshold synthesis with counterexamples and independent implication checks."""
from __future__ import annotations

import ast
from collections import defaultdict
from copy import deepcopy
from time import perf_counter_ns as now

import z3

from .merge import Batch, Laws, diagnose, edits, sum_laws
from .model import DBError, MAX, Term, expression, keys, mapping, need, solver, strings
from .ontology import Declarations, measure
from .totals import emit

MAX_ROUNDS = 24


def terms(model, scope, text):
    if scope is not None:
        need(scope in model.schema.tables, "Unknown row scope", "objective")
        env = model.schema.tables[scope].symbolic()[0]
        return text, env, expression(text, env, True).expr
    body, refs, _ = measure(text, model.schema, model.source["concepts"], {})
    env = {k: Term(z3.Int("sum."+v["table"]+"."+v["expr"]),
                   model.schema.tables[v["table"]].domains[v["expr"]].unit, "")
           for k, v in refs.items()}
    return body, env, expression(body, env, True).expr


def parts(text):
    # Input has already passed the typed expression parser. Only the final
    # integer, never the operator or a column, may be varied.
    tree = ast.parse(text, mode="eval").body
    right = tree.comparators[0]
    offset = isinstance(right, ast.BinOp) and isinstance(right.op, ast.Add)
    literal = right.right if offset else right
    need(isinstance(tree.ops[0], (ast.GtE, ast.LtE)) and isinstance(literal, ast.Constant)
         and type(literal.value) is int and 0 <= literal.value <= MAX,
         "Expected <= or >= and a final non-negative integer threshold", "objective")
    lhs = ast.BinOp(tree.left, ast.Sub(), right.left) if offset else tree.left
    return tree, literal, ast.unparse(lhs)


class Threshold:
    def __init__(self, model, spec, objective=None):
        keys(spec, ["assert"], ["each"])
        self.scope = spec.get("each")
        need("each" not in spec or type(self.scope) is str, "Invalid row scope", "objective")
        self.spec = spec
        text, env, _ = terms(model, self.scope, spec["assert"])
        tree, literal, delta = parts(text)
        self.value = expression(delta, env)
        need(self.value.unit is not None, "A typed quantity is required", "objective")
        self.lower = isinstance(tree.ops[0], ast.GtE)
        self.preferred = literal.value
        if objective is None:  # A non-negotiating co-author fixes the value exactly.
            objective = dict(min=self.preferred, max=self.preferred)
        keys(objective, ["min","max"], ["must"])
        self.lo, self.hi = objective["min"], objective["max"]
        need(type(self.lo) is type(self.hi) is int and
             0 <= self.lo <= self.preferred <= self.hi <= MAX,
             "The preferred number must be inside the declared integer interval", "objective")
        self.must = strings(objective.get("must", []))
        self.goals = [terms(model, self.scope, t)[2] for t in self.must]

    def matches(self, other):
        return (self.scope == other.scope and self.lower == other.lower and
                self.value.unit == other.value.unit and
                set(z3.z3util.get_vars(self.value.expr)) == set(z3.z3util.get_vars(other.value.expr))
                and solver([]).check(self.value.expr != other.value.expr) == z3.unsat)

    def law(self, threshold):
        x = self.value.expr
        return x >= threshold if self.lower else x <= threshold

    def render(self, n):
        tree, literal, _ = parts(self.spec["assert"])
        literal.value = n
        return dict(self.spec, **{"assert": ast.unparse(tree)})

    def record(self):
        return dict(requested=deepcopy(self.spec), min=self.lo, max=self.hi, must=list(self.must))


def optimize(hard, variables, distances, priority=()):
    """Minimize worst displacement, then total, then sorted threshold values."""
    peak = z3.Int("objective.peak")
    constraints = hard+[peak >= d for d in distances]
    costs = [*priority, peak, z3.Sum(distances), *variables.values()]
    opt = z3.Optimize()
    opt.set(timeout=3000)
    opt.add(*constraints)
    for cost in costs:
        opt.minimize(cost)
    status = opt.check()
    need(status == z3.sat, "No certified common setting",
         "no_solution" if status == z3.unsat else "unknown", solver_status=str(status))
    model = opt.model()
    scores = [model.eval(c, model_completion=True).as_long() for c in costs]
    # A timeout or incomplete optimizer must never be reported as an optimum.
    better = z3.BoolVal(False)
    for cost, score in reversed(list(zip(costs, scores))):
        better = z3.Or(cost < score, z3.And(cost == score, better))
    need(solver(constraints).check(better) == z3.unsat,
         "Optimality proof inconclusive", "unknown")
    values = scores[len(priority):]
    return dict(zip(variables, values[2:])), dict(worst=values[0], total=values[1])


def obligation_check(original, final, requests):
    """Reparse the emitted source, independently of the optimizer's witness."""
    count = 0
    for path, (scope, term) in original.named.items():
        # A definition with the very same typed term entails itself.
        other = final.named.get(path)
        if not (other and other[0] == scope and other[1].eq(term)):
            witness = final.counterexample(scope, term)
            need(witness is None, "Existing guarantee would be lost", "lost_guarantee",
                 path=".".join(path), witness=witness)
        count += 1
    goals = 0
    for label, authors in requests.items():
        actual = Threshold(final.model, final.model.source["invariants"][label])
        for agent, req in authors.items():
            need(req.matches(actual) and req.lo <= actual.preferred <= req.hi,
                 "Emitted rule does not match the requested contract", "objective",
                 agent=agent, label=label)
            for goal in req.goals:
                witness = final.counterexample(req.scope, goal)
                need(witness is None, "Mandatory purpose is not implied", "objective",
                     agent=agent, label=label, witness=witness)
                goals += 1
    return dict(preserved=count, proved_goals=goals)


def verify_history(record, following):
    base = Declarations(record["ontology"])
    before, after = Laws(base, base.source), Laws(base, following)
    requests = {}
    for label, authors in mapping(record["next_resolution"]).items():
        need(label in following["invariants"] and type(authors) is dict and authors,
             "Invalid policy resolution record", "storage")
        requests[label] = {}
        for a, obj in authors.items():
            need(a in record.get("next_merge_agents", []), "Invalid objective owner", "storage")
            keys(obj, ["requested","min","max","must"])
            requests[label][a] = Threshold(after.model, obj["requested"],
                                            {k:v for k,v in obj.items() if k!="requested"})
    obligation_check(before, after, requests)


def synthesize(base, original, model, requests, limits, widening=None):
    """Exclude thresholds admitting each counterexample until all obligations follow."""
    if not requests:
        final = Laws(base, model)
        return model, dict(settings={}, **obligation_check(original, final, {}))
    fixed = deepcopy(model)
    for label in requests:
        del fixed["invariants"][label]
    laws = Laws(base, fixed)
    variables = {k:z3.Int("threshold."+k) for k in sorted(requests)}
    hard, distances, goals = [], [], []
    dynamic = defaultdict(list)
    for label, var in variables.items():
        authors = requests[label]
        first = next(iter(authors.values()))
        dynamic[first.scope].append(first.law(var))
        if label in limits:
            hard.append(var <= limits[label] if first.lower else var >= limits[label])
        for agent, req in authors.items():
            need(first.matches(req), "Different threshold expressions", "write_conflict", label=label)
            hard.extend([var >= req.lo, var <= req.hi])
            distances.append(z3.Abs(var-req.preferred))
            goals.extend((req.scope, goal, agent+"."+label) for goal in req.goals)
    for path, (scope, term) in original.named.items():
        other = laws.named.get(path)
        if not (other and other[0] == scope and other[1].eq(term)):
            goals.append((scope, term, ".".join(path)))
    # A witness of consistency per scope is necessary, but does not prove
    # the universal goals. Row symbols with the same field name are local.
    params = set(variables.values())
    for scope, rules in dynamic.items():
        # Every admissible state must satisfy every goal. Requiring this
        # of the consistency witness also sharpens the bound certificate.
        conjunction = z3.And(*laws.scopes[scope], *rules,
                             *(g for target,g,_ in goals if target == scope))
        if scope is None:
            # Don't optimize against impossible sums (e.g. negative balances).
            # Only use fixed row predicates here. The complete emitted policy,
            # including negotiated row predicates, is checked again below.
            tables = {str(x).split(".")[1] for x in z3.z3util.get_vars(conjunction)
                      if str(x).startswith("sum.")}
            conjunction = z3.And(conjunction, *(c for t in sorted(tables)
                for c in sum_laws(laws.model.schema.tables[t], t)))
        free = set(z3.z3util.get_vars(conjunction))-params
        hard.append(z3.substitute(conjunction, *((x,z3.FreshInt("witness")) for x in free)))

    protected, priority = widening.constraints(variables) if widening else ([], [])
    cuts = []
    for _ in range(MAX_ROUNDS):
        try:
            chosen, score = optimize(hard + protected, variables, distances, priority)
        except DBError as e:
            e.error["refinements"] = cuts
            e.error["intervals"] = {
                k:{a:[req.lo, req.hi] for a, req in authors.items()}
                for k, authors in requests.items()}
            if limits:
                e.error["evidence"] = limits
            raise
        bindings = [(v,z3.IntVal(chosen[k])) for k,v in variables.items()]
        for scope, goal, origin in goals:
            rule = z3.And(*dynamic[scope])
            concrete = z3.substitute(rule, *bindings)
            s = solver([*laws.scopes[scope], concrete])
            result = s.check(z3.Not(goal))
            need(result != z3.unknown, "Purpose verification inconclusive", "unknown")
            if result == z3.unsat:
                continue
            example = s.model()
            # Prefer a counterexample as far inside the admissible region
            # as possible. A boundary model can otherwise advance a large
            # monetary threshold by just one unit per iteration.
            margins = []
            for k, authors in requests.items():
                req = next(iter(authors.values()))
                if req.scope == scope:
                    delta = req.value.expr-chosen[k] if req.lower else chosen[k]-req.value.expr
                    margins.append(z3.If(delta > req.hi-req.lo, req.hi-req.lo, delta))
            if margins:
                extreme = z3.Optimize()
                extreme.set(timeout=1000)
                extreme.add(*s.assertions(), z3.Not(goal))
                # With both a lower and an upper bound their slacks can
                # sum to a constant. Cut at the violated goal's boundary.
                if z3.is_ge(goal) or z3.is_gt(goal):
                    extreme.maximize(goal.arg(0)-goal.arg(1))
                elif z3.is_le(goal) or z3.is_lt(goal):
                    extreme.maximize(goal.arg(1)-goal.arg(0))
                extreme.maximize(z3.Sum(margins))
                if extreme.check() == z3.sat:
                    example = extreme.model()
            free = set(z3.z3util.get_vars(z3.And(rule,goal)))-params
            point = [(x,example.eval(x, model_completion=True)) for x in free]
            # All safe future candidates must rule out this very same state.
            hard.append(z3.Not(z3.substitute(rule, *point)))
            cuts.append(dict(goal=origin, rejected=chosen,
                             witness={str(k):v.as_long() for k,v in point}))
            break
        else:
            target = deepcopy(model)
            settings = {}
            for k, n in chosen.items():
                authors = requests[k]
                spec = next(iter(authors.values())).render(n)
                target["invariants"][k] = spec
                settings[k] = dict(chosen=n, emitted=spec, limits=limits.get(k),
                    authors={a:dict(preferred=r.preferred, min=r.lo, max=r.hi, must=r.must,
                                    deviation=abs(n-r.preferred)) for a,r in authors.items()})
            proof = obligation_check(original, Laws(base, target), requests)
            if widening:
                proof["preservation"] = widening.certificate(hard, variables, chosen)
            return target, dict(settings=settings, cost=score, refinements=cuts, **proof)
    raise DBError("analysis_limit", "Counterexample search exhausted", refinements=cuts)


class ResolutionBatch(Batch):
    optional = ("data","objectives")

    def __init__(self, db, proposals, version):
        self.offers, self.cache, self.extrema = {}, {}, {}
        self.extra_rows = self.live_ns = 0
        self.current, self.final = {}, {}
        super().__init__(db, proposals, version)

    def declaration(self, agent, p):
        options = mapping(p.get("objectives", {}))
        if not options:
            return super().declaration(agent, p)
        # Typecheck flexible goals separately. The proposed preferred numbers
        # need not themselves satisfy the entire combined policy.
        source = p["ontology"]
        keys(source, ["concepts","relations","invariants"])
        inv = mapping(source["invariants"])
        relaxed = deepcopy(source)
        for k, obj in options.items():
            need(k in inv and inv[k] != self.source["invariants"].get(k) and type(obj) is dict,
                 "Only a changed assertion can be negotiated", "objective", label=k)
            del relaxed["invariants"][k]
        laws = Laws(self.base, relaxed)
        self.offers[agent] = {k:Threshold(laws.model, inv[k], obj) for k,obj in options.items()}
        return laws, dict(edits(self.source, source))

    def adjustable(self, path, agents):
        return path[0]=="invariants" and any(path[1] in self.offers.get(a,{}) for a in agents)

    def requests(self, group):
        requests = {}
        for label in sorted({k for a in group for k in self.offers.get(a,{})}):
            authors = requests[label] = {}
            for a in group:
                path = "invariants", label
                if path in self.changes[a]:
                    req = self.offers.get(a,{}).get(label)
                    if req is None:
                        spec = self.changes[a][path]
                        need(type(spec) is dict and "assert" in spec,
                             "Cannot negotiate a deletion or observation", "write_conflict", label=label)
                        req = Threshold(self.laws[a].model, spec)
                    authors[a] = req
        return requests

    def static(self, group):
        if group not in self.cache:
            model, data = super().combine(group)
            requests = self.requests(group)
            target, proof = synthesize(self.base, self.original, model, requests, {})
            self.cache[group] = (model, data, requests, target, proof)
        return self.cache[group]

    def snapshot(self):
        for root in self.db._totals.items.values():
            for alias, ref in root.sums.items():
                t, f = ref["table"], ref["expr"]
                if f in self.db._schema.tables[t].fields:
                    self.current["sum."+t+"."+f] = root.values[alias]

    def live(self, group):
        if group in self.live_cache:
            return self.live_cache[group]
        model, data, requests, target, proof = self.static(group)
        limits = {}
        for label, authors in requests.items():
            req = next(iter(authors.values()))
            if req.scope is None:
                symbols = z3.z3util.get_vars(req.value.expr)
                if all(str(s) in self.current for s in symbols):
                    terms = [(s,z3.IntVal(self.current[str(s)])) for s in symbols]
                    limits[label] = z3.simplify(z3.substitute(req.value.expr, *terms)).as_long()
            elif self.bound_key(req) in self.extrema:
                limits[label] = self.extrema[self.bound_key(req)]
            program = self.db._schedule
            if (program and program.pending and program.floors and req.lower
                    and req.scope == program.table):
                # A tighter per-row buffer must leave room for each prefix.
                tx = self.db._transactions[program.plan]
                table = self.db._schema.tables[req.scope]
                env = table.symbolic()[0]
                raw = env[table.balance].expr
                if tx.floor_index is not None:
                    raw = raw - env[list(table.fields)[tx.floor_index]].expr
                if z3.is_true(z3.simplify(req.value.expr == raw)):
                    rows = self.db._data[req.scope]
                    cap = min(tx.available(rows[k])+tx.buffer-v for k,v in program.floors.items())
                    limits[label] = min(cap, limits.get(label, cap))
        if any((proof["settings"][k]["chosen"] > value if next(iter(requests[k].values())).lower
                else proof["settings"][k]["chosen"] < value) for k,value in limits.items()):
            target, proof = synthesize(self.base,self.original,model,requests,limits)
        self.live_cache[group] = target, data, dict(proof, evidence=limits)
        return self.live_cache[group]

    def combine(self, group):
        if self.planning:
            _, data, _, model, proof = self.static(group)
            return model, data
        return self.live(group)[:2]

    def prepare(self):
        while group := self.active():
            issues = diagnose(group,self.static)
            if issues:
                for agents, issue in issues:
                    self.hold(agents,issue)
                continue
            if not self.planning:
                start = now()
                self.live_cache = {}
                self.snapshot()
                issues = diagnose(group,self.live)
                self.live_ns += now()-start
                if issues:
                    for agents, issue in issues:
                        self.hold(agents,issue,"data")
                    continue
            try:
                nxt, report, data = self.compile(group)
                self.final = self.static(group)[4] if self.planning else self.live(group)[2]
                return group, nxt, report, data
            except DBError as exc:
                for agents, issue in diagnose(group,self.probe) or [(group,exc.error)]:
                    self.hold(agents,issue)
        self.final = {}
        return (), None, None, None

    @staticmethod
    def bound_key(req):
        return req.scope, req.value.expr.sexpr(), req.lower

    def retry(self, group, nxt, failure):
        start = now()
        try:
            if failure["code"] == "invariant":
                # Only previously unknown sums over existing, unchanged rows
                # may cross from a rejected candidate into the local search.
                old = len(self.current)
                for root in nxt._totals.items.values():
                    for k, ref in root.sums.items():
                        t, f = ref["table"], ref["expr"]
                        if t in self.db._data and f in self.db._schema.tables[t].fields:
                            self.current["sum."+t+"."+f] = root.values[k]
                return len(self.current) != old and any(
                    k in self.final["settings"] for k in failure["violations"])
            if failure["code"] != "row_invariant":
                return False
            table = failure["table"]
            for label, item in self.final["settings"].items():
                spec = item["emitted"]
                if (spec.get("each")==table and spec["assert"]==failure["violation"].get("condition")):
                    req = next(iter(self.static(group)[2][label].values()))
                    key = self.bound_key(req)
                    if key not in self.extrema:
                        rows = self.db._data[table]
                        self.extrema[key] = (min if req.lower else max)(map(emit(req.value), rows.values()))
                        self.extra_rows += len(rows)
                        return True
            return False
        finally:
            self.live_ns += now()-start

    def archive(self, group):
        return {label:{a:req.record() for a,req in authors.items()}
                for label,authors in self.static(group)[2].items()}

    def result(self, group):
        return dict(resolution=self.final, objective_rows=self.extra_rows, live_solver_ns=self.live_ns)
