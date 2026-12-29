"""Compile a relational stage without looking at a single stored value."""
from __future__ import annotations

import ast
from time import perf_counter_ns

import z3

from .facts import constant, implications, render_guard, resolve
from .model import DBError, Term, expression, keys, mapping, name, need, solver, strings
from .relational import Group, join_inputs
from .totals import sum_sources


def interval(facts, term, domain=None):
    """Report inferred extrema. Downstream proofs keep the full formula, including correlations."""
    bounds = []
    endpoints = (domain.lo, domain.hi) if domain else (None, None)
    for direction, endpoint in zip(("minimize", "maximize"), endpoints):
        # The return contract already bounds this expression. A witness at
        # that endpoint is sufficient; no integer optimization is needed.
        if endpoint is not None and solver(facts).check(term.expr == endpoint) == z3.sat:
            bounds.append(endpoint)
            continue
        opt = z3.Optimize()
        opt.set(timeout=1000)
        opt.add(*facts)
        handle = getattr(opt, direction)(term.expr)
        if opt.check() != z3.sat:
            return None
        v = handle.value()
        if not z3.is_int_value(v):
            return None
        bounds.append(v.as_long())
    return bounds


def make_kernel(where, projection, sites, mode, profile):
    # No user text, identifiers, or arbitrary Python nodes reach this renderer.
    lines = ["def run(r, p, hit, fail, evidence=(), reused=None):"]
    for w in where:
        lines.append(f"    if not {w.code}: return None")

    def guards(phase):
        for i, (site, test) in enumerate(sites):
            if site["phase"] != phase or (mode == "verified" and site["status"] == "proved"):
                continue
            render_guard(lines, i, site, f"if not {test.code}: fail({i})",
                         mode == "checked", profile)

    guards("pre")
    lines.append("    o = (" + ", ".join(t.code for t in projection.values()) + ",)")
    guards("post")
    lines.append("    return o")
    source = "\n".join(lines)
    compiled = {}
    exec(compile(source, "<vdb-kernel>", "exec"), {"__builtins__": {}}, compiled)
    return source, compiled["run"]


class Plan:
    def __init__(self, schema, previous, spec, strict=False, catalog=None, totals=None, workflow=None):
        start = perf_counter_ns()
        keys(spec, ["from"], ["params", "where", "requires", "select", "returns",
                              "ensures", "into", "set", "join", "group_by", "sum",
                              "count", "having", "where_facts", "using_facts"])
        rel, self.joins = join_inputs(schema, previous, spec, totals)
        self.source = spec["from"]
        self.parent = self.source.startswith("@")
        self.sum_refs = []
        base_source = self.source in schema.tables
        env, self.facts, self.depth = rel.env, rel.facts, rel.depth
        self.capacity, self.identity = rel.capacity, rel.identity
        self.group = None
        self.relational = bool(self.joins or (self.parent and previous[self.source[1:]].relational))
        grouped = bool({"group_by", "count", "sum"} & spec.keys())
        need(grouped or "having" not in spec, "HAVING needs an aggregate")
        catalog = catalog or {}
        self.filters = resolve(catalog, self.source, spec.get("where_facts", []))
        self.hints = resolve(catalog, self.source, spec.get("using_facts", []))
        need(not (self.hints and grouped), "A group has no single base row for using_facts")
        # Only explicit filters restrict the relation. A hint is never added
        # to self.facts, so it cannot escape to a downstream @result.
        self.facts.extend(expression(f.predicate, env, True).expr for f in self.filters)
        bindings = [(f, "row", expression(f.predicate, env, True).expr) for f in self.hints]

        self.update = "set" in spec
        if self.update:
            need(base_source and not self.joins and not grouped
                 and not ({"select", "into", "returns"} & spec.keys()),
                 "Update must operate on a current base table")
            self.target = self.source
        else:
            need("select" in spec or grouped, "A projection, aggregate or update is required")
            self.target = name(spec["into"]) if "into" in spec else None
        target = None
        if self.target is not None:
            need(self.target in schema.tables and "returns" not in spec,
                 "Target table supplies the return contract")
            target = schema.tables[self.target]

        self.params = mapping(spec.get("params", {}))
        self.domains = {}
        for i, (k, v) in enumerate(self.params.items()):
            need(k not in env and name(v) in schema.domains, "Invalid parameter", field=k)
            d = self.domains[k] = schema.domains[v]
            env[k] = Term(z3.Int(f"param.{self.depth}.{k}"), d.unit, f"p[{i}]")
            self.facts.append(d.test(env[k]).expr)
        self.where = [expression(s, env, True) for s in strings(spec.get("where", []))]
        self.facts.extend(w.expr for w in self.where)
        self.business=None
        if workflow:
            need(not self.target and base_source and all(j.ref in schema.tables for j in self.joins),
                 "Use base tables for workflow reads and actions for writes","sealed")
            self.business=workflow.check_query(spec,self.joins,env,self.facts)
        if grouped:
            self.relational = True
            self.group = Group(spec, env, self.facts, self.identity, self.capacity, self.where)
            # Keep the pre-HAVING premises separate for independent intent checks.
            self.facts, self.identity = list(self.group.facts), self.group.identity
            self.capacity = self.group.capacity
            # A subset of nonnegative balances cannot exceed the opening cap.
            # Never carry this bound across joins that could repeat accounts.
            if base_source and not self.joins:
                base = schema.tables[self.source]
                if not (self.where or self.filters or self.group.keys):
                    self.sum_refs = sum_sources(totals or {}, self.source, spec.get("sum", {}))
                if base.total_limit is not None:
                    for alias, body in spec.get("sum", {}).items():
                        if body == base.balance:
                            self.facts.append(self.group.env[alias].expr <= base.total_limit)
            need(not self.params.keys() & self.group.env.keys(), "Parameter shadows aggregate")
            env = self.group.env | {k: env[k] for k in self.params}
            self.where = [expression(c, env, True) for c in strings(spec.get("having", []))]
            self.facts.extend(w.expr for w in self.where)
        s = solver(self.facts)
        need(s.check() == z3.sat, "Empty or undecidable source domain", "empty_domain")
        self.sites = []

        def obligation(label, term, phase):
            # A SAT model for context AND NOT(condition) is a concrete counterexample.
            result = s.check(z3.Not(term.expr))
            site = {"condition": label, "phase": phase,
                    "status": "proved" if result == z3.unsat else "runtime"}
            if result == z3.sat:
                model = s.model()
                site["counterexample"] = {
                    k: model.eval(v.expr, model_completion=True).as_long() for k, v in env.items()}
                if self.relational:
                    site["witness_scope"] = "abstract_constraints"
                if s.check(term.expr) == z3.unsat:
                    raise DBError("impossible", "Contract always fails on this domain", **site)
            elif result == z3.unknown:
                site["reason"] = s.reason_unknown()
            if strict and result != z3.unsat:
                raise DBError("unproved", "A runtime refinement check is necessary", **site)
            if bindings and result != z3.unsat:
                site["sufficient"] = implications(s, term.expr, bindings)
            self.sites.append((site, term))
            # Valid for downstream code in either case: failure aborts the whole stage.
            self.facts.append(term.expr)
            s.add(term.expr)

        for c in strings(spec.get("requires", [])):
            obligation(c, expression(c, env, True), "pre")

        if self.update:
            changed = mapping(spec["set"])
            need(changed and set(changed) <= set(target.fields) - {target.key},
                 "Unknown or immutable update field", "immutable")
            assignments = {k: changed.get(k, k) for k in target.fields}
            contract = {k: target.fields[k] for k in changed}
        else:
            assignments = (mapping(spec["select"]) if "select" in spec
                           else {k: k for k in self.group.env})
            need(assignments, "Empty projection")
            if target:
                need(assignments.keys() == target.fields.keys(), "Target shape mismatch", "shape")
                assignments = {k: assignments[k] for k in target.fields}
                contract = target.fields
            else:
                contract = mapping(spec.get("returns", {}))
                need(contract.keys() <= assignments.keys(), "Unknown return field")

        self.output = {}
        for k, expr in assignments.items():
            val = expression(expr, env)
            if k in contract:
                typ = name(contract[k])
                need(typ in schema.domains, "Unknown return type", field=k)
                d = schema.domains[typ]
                t = Term(val.expr, val.unit, f"o[{len(self.output)}]")
                obligation(f"{k} : {typ}", d.test(t), "post")
                val = Term(val.expr, d.unit, val.code)
            self.output[k] = Term(val.expr, val.unit or "Scalar", val.code)
        post = {k: Term(t.expr, t.unit, f"o[{i}]")
                for i, (k, t) in enumerate(self.output.items())}
        if target:
            for c in target.checks:
                if self.update:
                    used = {n.id for n in ast.walk(ast.parse(c, mode="eval")) if isinstance(n, ast.Name)}
                    if not used.intersection(changed):
                        continue
                obligation(c, expression(c, post, True), "post")
        if "ensures" in spec:
            new = {"new_" + k: v for k, v in post.items()}
            need(not new.keys() & env.keys(), "Ambiguous postcondition names")
            for c in strings(spec["ensures"]):
                obligation(c, expression(c, env | new, True), "post")

        # A successful write can itself establish facts for the target index.
        # Later registrations use normal incremental maintenance instead.
        self.output_proofs, self.transition_proofs = {}, {}
        for label, f in catalog.items():
            if f.table == self.target and f.universal is None:
                after = expression(f.predicate, self.output, True).expr
                truth = constant(s, after)
                if truth is not None:
                    self.output_proofs[label] = truth
                elif self.update and changed.keys() & f.deps.keys():
                    # A simultaneous update can preserve a relation even if
                    # one assignment alone could reverse it.
                    before = expression(f.predicate, env, True).expr
                    if s.check(before != after) == z3.unsat:
                        self.transition_proofs[label] = "equivalent"
        self.kernels = {}
        for mode in ("verified", "checked"):
            for profile in (False, True):
                self.kernels[mode, profile] = make_kernel(
                    self.where, self.output, self.sites, mode, profile)
        self.inferred = {k: {"unit": t.unit, "range": interval(
                              self.facts, t, schema.domains.get(contract.get(k)))}
                         for k, t in self.output.items()}
        self.boundaries = [f"parameter {k} : {v}" for k, v in self.params.items()]
        if self.target and not self.update:
            self.boundaries.append("key absent in " + self.target)
        self.compile_ns = perf_counter_ns() - start

    def explain(self, code=False):
        report = {"source": self.source, "target": self.target, "types": self.inferred,
                  "sites": [site for site, _ in self.sites], "boundary": self.boundaries,
                  "filters": self.group.info["input_filters"] if self.group else len(self.where),
                  "compile_ns": self.compile_ns,
                  "max_rows": self.capacity, "joins": [step.info for step in self.joins]}
        if self.business is not None:
            report["business"]=self.business
        if self.filters or self.hints or self.output_proofs or self.transition_proofs:
            report.update(where_facts={f.name: f.predicate for f in self.filters},
                          using_facts={f.name: f.predicate for f in self.hints},
                          output_proofs=dict(self.output_proofs),
                          transition_proofs=dict(self.transition_proofs))
        if self.group:
            report["aggregate"] = self.group.info
            if self.sum_refs:
                report["sum_sources"] = [{"fact": f.name, "alias": k} for f, k in self.sum_refs]
            if code:
                report["contribution"] = self.group.code
        if code:
            report["kernels"] = {m: self.kernels[m, False][0] for m in ("checked", "verified")}
        return report
