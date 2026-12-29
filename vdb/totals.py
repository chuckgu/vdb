"""Current proofs over exact SUMs of typed row expressions.

The base case is checked once. A closed two-account transfer preserves each
ledger sum by induction. Other writes update only affected contributions.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from time import perf_counter_ns

import z3

from .model import Term, expression, keys, mapping, name, need, row, solver, strings


def prove_transfer(table, body):
    """Compose with Transfer's proved frame and simultaneous +/- assignments."""
    a = z3.FreshInt("payment")
    field = table.balance
    differences = []
    for label, change in (("debit", -a), ("credit", a)):
        before = row(table, label, "r")
        old = before[field]
        after = before | {field: Term(old.expr + change, old.unit, "")}
        differences.append(expression(body, after).expr - expression(body, before).expr)
    # No data, guards, balances or amount bounds assumed. The rest of the
    # table cancels by the two-key frame. Only UNSAT permits the shortcut.
    need(solver([]).check(z3.Sum(differences) != 0) == z3.unsat,
         "Transfer cannot preserve the requested sum", "unproved", expression=body)


def emit(term):
    # Only typed, position-based code from model.expression reaches compile.
    return eval(compile("lambda r: " + term.code, "<vdb-total>", "eval"), {"__builtins__": {}})


class Total:
    def __init__(self, db, fact, sums, predicate):
        start = perf_counter_ns()
        self.name = name(fact)
        self.sums = deepcopy(mapping(sums))
        need(1 <= len(self.sums) <= 32, "Expected 1 to 32 named sums")
        self.predicate = predicate
        self.by_table, self.units, self.functions, self.rules = {}, {}, {}, {}
        for alias, spec in self.sums.items():
            keys(spec, ["table", "expr"])
            table, body = name(spec["table"]), spec["expr"]
            t = db._table(table)
            term = expression(body, t.symbolic()[0])
            need(term.unit is not None, "SUM needs a typed expression", "unit")
            self.units[alias] = term.unit
            self.functions[alias] = emit(term)
            self.by_table.setdefault(table, []).append(alias)
            if t.balance:
                prove_transfer(t, body)
                self.rules[alias] = "proved_zero_delta"
            else:
                self.rules[alias] = "changed_keys"
        self.test = emit(expression(predicate, self.symbols(), True))
        self.compile_ns = perf_counter_ns() - start
        start = perf_counter_ns()
        self.values, self.initial_reads = self.scan(db._data)
        self.truth = self.evaluate(self.values)
        self.build_ns = perf_counter_ns() - start
        self.base_revision = db._rev
        self.last = {"method": "base", "revision": db._rev}
        self.session = Counter(transfers=0, delta_keys=0, evaluations=0, predicate_checks=0,
                               flips=0, publications=0)

    def symbols(self):
        return {k: Term(z3.Int("total." + self.name + "." + k), unit, f"r[{i}]")
                for i, (k, unit) in enumerate(self.units.items())}

    def evaluate(self, values):
        return self.test(tuple(values[k] for k in self.sums))

    def scan(self, tables):
        sums, reads = {}, 0
        for k, spec in self.sums.items():
            rows = tables[spec["table"]]
            sums[k] = sum(map(self.functions[k], rows.values()))
            reads += len(rows)
        return sums, reads

    def stage(self, table, old, new, touched, revision, transfers):
        counts = dict(transfers=transfers, delta_keys=0, evaluations=0, predicate_checks=0,
                      flips=0, publications=1)
        if transfers:
            # Only the sealed transfer publication and native drain can enter here.
            # All measures on a ledger have a compile-time zero-delta proof.
            return self.values, self.truth, counts, "induction", revision
        values = dict(self.values)
        counts["delta_keys"] = len(touched)
        for alias in self.by_table[table]:
            contribution = self.functions[alias]
            delta = 0
            for key in touched:
                if key in old:
                    delta -= contribution(old[key])
                    counts["evaluations"] += 1
                delta += contribution(new[key])
                counts["evaluations"] += 1
            values[alias] += delta
        truth = self.truth
        if values != self.values:
            truth = self.evaluate(values)
            counts["predicate_checks"] = 1
            counts["flips"] = int(truth != self.truth)
        return values, truth, counts, "delta", revision

    def publish(self, change):
        self.values, self.truth, counts, method, revision = change
        self.last = dict(counts, method=method, revision=revision)
        self.session.update(counts)

    def current(self, tables, mode):
        need(mode in ("verified", "checked"), "Invalid proof mode")
        if mode == "verified":
            return self.values, self.truth, 0
        values, reads = self.scan(tables)
        truth = self.evaluate(values)
        need(values == self.values and truth is self.truth, "Aggregate evidence mismatch",
             "invariant", fact=self.name)
        return values, truth, reads

    def explain(self, db, mode="verified"):
        values, truth, reads = self.current(db._data, mode)
        return {"fact": self.name, "sums": deepcopy(self.sums), "predicate": self.predicate,
                "units": dict(self.units), "rules": dict(self.rules), "revision": db._rev,
                "values": dict(values), "value": truth, "mode": mode, "reads": reads,
                "base_revision": self.base_revision, "initial_reads": self.initial_reads,
                "compile_ns": self.compile_ns, "build_ns": self.build_ns,
                "last": dict(self.last), "session": dict(self.session)}

    def archive(self, change):
        values, truth = change[:2] if change else (self.values, self.truth)
        return dict(sums=self.sums, predicate=self.predicate, values=values, value=truth)


class Totals:
    def __init__(self, db, saved):
        self.items = {}
        for label, item in mapping(saved).items():
            keys(item, ["sums", "predicate", "values", "value"])
            total = self.build(db, label, item["sums"], item["predicate"])
            values = item["values"]
            need(type(values) is dict and all(type(v) is int for v in values.values())
                 and values == total.values and item["value"] is total.truth,
                 "Stored totals do not match the validated rows", "storage", fact=label)
            self.items[label] = total

    def build(self, db, fact, sums, predicate):
        need(name(fact) not in self.items and fact not in db._catalog.items,
             "Fact names are immutable", "exists")
        return Total(db, fact, sums, predicate)

    def stage(self, table, old, new, touched, revision, transfers=0):
        return {k: f.stage(table, old, new, touched, revision, transfers)
                for k, f in self.items.items() if table in f.by_table}

    def publish(self, changes):
        for k, change in changes.items():
            self.items[k].publish(change)

    def archive(self, changes, added):
        out = {k: f.archive(changes.get(k)) for k, f in self.items.items()}
        if added:
            out[added.name] = added.archive(None)
        return out


def total_ref(totals, label):
    item = totals.get(name(label))
    need(item is not None, "Unknown aggregate fact", "source", fact=label)
    return item


def guards(totals, labels):
    labels = strings(labels)
    need(len(set(labels)) == len(labels), "Duplicate aggregate fact")
    return [total_ref(totals, k) for k in labels]


def require_truth(facts):
    for f in facts:
        need(f.truth, "Required aggregate predicate is false", "fact_false", fact=f.name)


def sum_sources(totals, table, sums):
    """Exact-expression substitution for unfiltered global aggregates."""
    refs = []
    for body in sums.values():
        match = next(((f, k) for f in totals.values() for k in f.by_table.get(table, [])
                      if f.sums[k]["expr"] == body), None)
        if match is None:
            return []
        refs.append(match)
    return refs
