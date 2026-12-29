"""Preserve operations of the reference policy, then widen movable thresholds.

The old resolver decides the group and supplies a certified fallback. The
second search is monotone in every threshold and may never drop a proposal.
"""
from __future__ import annotations

from functools import partial
from time import perf_counter_ns as now

import z3

from .evolution import plan
from .merge import Laws, sum_laws
from .model import DBError, MAX, need, solver, strings
from .resolution import ResolutionBatch, obligation_check, synthesize


def operations(base, names):
    names = strings(names)
    need(names and len(set(names)) == len(names), "Select distinct generated operations", "operation")
    result = {}
    for label in sorted(names):
        if label in base.moves:
            table, field = base.moves[label]
            result[label] = ("transfer", table, field)
        else:
            need(label in base.edits, "Unknown generated operation", "operation", plan=label)
            spec = base.edits[label]
            field = next(iter(spec["set"]))
            need(field not in base.links.get(spec["from"], {}),
                 "Cannot optimize reference assignments", "operation")
            result[label] = ("edit", spec["from"], field)
    return result


def coefficient(req, op):
    """One unit of change. A transfer has zero net effect on every column sum."""
    kind, table, field = op
    if req.scope is None:
        if kind == "transfer":
            return 0
        symbol = z3.Int("sum."+table+"."+field)
    elif req.scope == table:
        symbol = z3.Int("row."+field)
    else:
        return 0
    x = req.value.expr
    slope = z3.simplify(z3.substitute(x, (symbol, symbol+1))-x)
    need(z3.is_int_value(slope), "Expected a linear transition", "operation")
    return slope.as_long()


class Widening:
    def __init__(self, ops, requests, reference):
        self.reference = {k:v["chosen"] for k,v in reference["settings"].items()}
        self.affected = {label:{} for label in ops}
        self.signs = {}
        for k, authors in requests.items():
            req = next(iter(authors.values()))
            for label, op in ops.items():
                slope = coefficient(req, op)
                if slope:
                    self.affected[label][k] = slope
                    self.signs[k] = -1 if req.lower else 1

    def constraints(self, variables):
        hard, gains = [], []
        for k, v in variables.items():
            if k not in self.signs:
                hard.append(v == self.reference[k])
            else:
                gain = self.signs[k]*(v-self.reference[k])
                hard.append(gain >= 0)
                gains.append(gain)
        return hard, [-z3.Sum(gains)]

    def certificate(self, hard, variables, chosen):
        # Stronger than an optimal sum: can *any* feasible policy, even one
        # that trades off other bounds, relax an affected threshold further?
        # Every CEGIS cut is necessary for every safe solution.
        better = [direction*(variables[k]-chosen[k]) > 0 for k,direction in self.signs.items()]
        result = solver(hard).check(z3.Or(*better))
        return dict(reference=self.reference, affected=self.affected,
                    gain=sum(d*(chosen[k]-self.reference[k]) for k,d in self.signs.items()),
                    simultaneous_maximum=result == z3.unsat,
                    bound_check=str(result), strategy="widen")


def transition(before, after, operation):
    """Prove containment over symbolic pre/post rows and physical SUM updates.

    Key existence, identity and unchanged foreign-key expressions are shared.
    The abstract state over-approximates concrete histories, so a SAT example
    of additional freedom is diagnostic only. Safety requires UNSAT.
    """
    kind, table, field = operation
    schema = before.model.schema.tables
    t = schema[table]
    old = t.symbolic()[0]
    args = {}
    amount = z3.Int("operation.amount")
    total = z3.Int("sum."+table+"."+field)
    facts = [*before.scopes[None]]
    for name, obj in schema.items():
        facts.extend(sum_laws(obj, name))

    def state(laws, values):
        subst = [(term.expr, values[k]) for k,term in old.items()]
        return z3.substitute(z3.And(*laws.scopes[table]), *subst)

    def record(prefix):
        values = {k:z3.Int(prefix+"."+k) for k in old}
        facts.append(state(before, values))
        args[prefix] = values[field]
        return values

    if kind == "transfer":
        source, dest = record("source"), record("destination")
        facts.extend([source[t.key] != dest[t.key], amount >= 1, amount <= MAX,
                      total >= source[field]+dest[field]])
        args["amount"] = amount
        post = [source | {field:source[field]-amount}, dest | {field:dest[field]+amount}]
        sums = []
    else:
        target = record("old")
        value = z3.Int("operation.new")
        args["new"] = value
        post = [target | {field:value}]
        sums = [(total, total-target[field]+value)]
        if t.domains[field].lo >= 0:
            facts.append(total >= target[field])

    def accepted(laws):
        return z3.And(*(state(laws, values) for values in post),
                      z3.substitute(z3.And(*laws.scopes[None]), *sums))

    ref, expanded = accepted(before), accepted(after)
    s = solver(facts)
    need(s.check(ref, z3.Not(expanded)) == z3.unsat,
         "Could not prove operation preservation", "unproved")
    status = s.check(expanded, z3.Not(ref))
    result = dict(kind=kind, table=table, field=field, preserved=True, extra_state=str(status))
    if status == z3.sat:
        result["symbolic_example"] = {k:s.model().eval(v, model_completion=True).as_long()
                                      for k,v in args.items()}
    return result


def certify(base, reference, target, ops):
    before, after = Laws(base, reference), Laws(base, target)
    # In particular, every untouched row and the original pre-state remain legal.
    obligation_check(after, before, {})
    return {name:transition(before, after, op) for name,op in ops.items()}


class FreedomBatch(ResolutionBatch):
    def __init__(self, db, proposals, version, *, preserve):
        self.operations = operations(db._ontology, preserve)
        self.extra_ns = 0
        super().__init__(db, proposals, version)

    def prepare(self):
        group, reference, report, data = super().prepare()
        if not group:
            return group, reference, report, data
        started = now()
        nxt = None
        try:
            model, _, requests, _, _ = self.static(group)
            widen = Widening(self.operations, requests, self.final)
            if not widen.signs:
                self.final = dict(self.final, preservation=dict(
                    strategy="unchanged", reference=widen.reference, affected=widen.affected, gain=0))
                return group, reference, report, data
            limits = self.final.get("evidence", {})
            target, proof = synthesize(self.base, self.original, model, requests, limits, widen)
            proof["preservation"]["operations"] = certify(
                self.base, reference._ontology.source, target, self.operations)
            from .engine import Database
            nxt = Database(ontology=target)
            report2 = plan(self.db, nxt)
            self.final = dict(proof, evidence=limits)
            reference.close()
            return group, nxt, report2, data
        except DBError as e:
            # Never trade the author's participation for a speculative gain.
            if nxt is not None:
                nxt.close()
            self.final = dict(self.final, preservation=dict(
                strategy="fallback", gain=0, reason=e.error))
            return group, reference, report, data
        finally:
            self.extra_ns += now()-started

    def result(self, group):
        return dict(super().result(group), preservation_ns=self.extra_ns)


def resolver(preserve):
    return ResolutionBatch if preserve is None else partial(FreedomBatch, preserve=preserve)
