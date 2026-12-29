"""Total, revision-consistent row predicates and conditional proof compilation.

Only the DB builds evidence. Solver objects never enter the committed index.
"""
from __future__ import annotations

import ast
from collections import Counter
from typing import NamedTuple

import z3

from .model import expression, keys, name, need, solver, strings


class Evidence(NamedTuple):
    value: bool
    revision: int
    reason: str


def constant(s, predicate):
    """True/False when proved, None when variable or inconclusive."""
    if s.check(z3.Not(predicate)) == z3.unsat:
        return True
    if s.check(predicate) == z3.unsat:
        return False
    return None


def directions(predicate, variable):
    """Permitted directions for preserving a true predicate.

    No row laws here. This lets the per-coordinate proofs compose even when
    an intermediate tuple would violate a correlated constraint. The reverse
    implication by contraposition preserves a negative result.
    """
    other = z3.FreshInt("changed")
    after = z3.substitute(predicate, (variable, other))
    bad = solver([predicate, z3.Not(after)])
    return tuple(sign for sign, step in ((1, other > variable), (-1, other < variable))
                 if bad.check(step) == z3.unsat)


class Fact:
    def __init__(self, schema, fact, table, predicate):
        self.name, self.table = name(fact), name(table)
        need(table in schema.tables, "Unknown fact table", "source")
        t = schema.tables[table]
        self.key_index = t.index
        self.predicate = predicate
        env, laws = t.symbolic()
        term = expression(predicate, env, True)
        self.universal = constant(solver(laws), term.expr)
        used = {node.id for node in ast.walk(ast.parse(predicate, mode="eval"))
                if isinstance(node, ast.Name)}
        self.deps = {k: i for i, k in enumerate(t.fields) if k in used}
        self.rules = {i: directions(term.expr, env[k].expr) for k, i in self.deps.items()}
        # Only the typed positional expression is emitted, never the input string.
        self.test = eval(compile("lambda r: " + term.code, "<vdb-fact>", "eval"),
                         {"__builtins__": {}})
        self.entries = {}
        self.positive = 0
        self.last, self.totals = {}, Counter()

    def decide(self, before, after, prior, revision, output_truth, equivalent):
        if self.universal is not None:
            return Evidence(self.universal, revision, "schema")
        if output_truth is not None:
            return Evidence(output_truth, revision, "output")
        if prior is not None:
            if equivalent:
                return Evidence(prior.value, revision, "equivalent")
            changed = False
            for i, allowed in self.rules.items():
                if before[i] == after[i]:
                    continue
                changed = True
                direction = 1 if after[i] > before[i] else -1
                if (direction if prior.value else -direction) not in allowed:
                    break
            else:
                if not changed:
                    return prior
                return Evidence(prior.value, revision, "preserved")
        return Evidence(self.test(after), revision, "checked")

    def stage(self, old, new, touched, revision, output_truth=None, equivalent=False):
        delta = {}
        counts = Counter(touched=len(touched), unchanged=0, schema=0, output=0, equivalent=0,
                         preserved=0, checked=0,
                         inserted=0, gained=0, lost=0)
        for key in touched:
            prior = self.entries[key] if key in old else None
            entry = self.decide(old.get(key), new[key], prior, revision, output_truth, equivalent)
            if entry is prior:
                counts["unchanged"] += 1
                continue
            delta[key] = entry
            counts[entry.reason] += 1
            if prior is None:
                counts["inserted"] += 1
            elif entry.value != prior.value:
                counts["gained" if entry.value else "lost"] += 1
        counts["untouched"] = len(old) - len(touched) + counts["inserted"]
        return delta, counts, revision

    def publish(self, change):
        delta, counts, revision = change
        for key, entry in delta.items():
            old = self.entries.get(key)
            self.positive += int(entry.value) - (int(old.value) if old else 0)
        self.entries.update(delta)
        self.last = dict(counts, revision=revision)
        self.totals.update(counts)

    def explain(self, revision, key=None):
        report = {"fact": self.name, "table": self.table, "predicate": self.predicate,
                  "revision": revision, "dependencies": list(self.deps),
                  "schema_truth": self.universal,
                  "preserves_true": {k: ["increase" if v == 1 else "decrease"
                                        for v in self.rules[i]] for k, i in self.deps.items()},
                  "positive": self.positive, "negative": len(self.entries) - self.positive,
                  "last": dict(self.last), "session": dict(self.totals)}
        if key is not None:
            need(type(key) is int and key in self.entries, "Unknown fact key", "not_found")
            report["evidence"] = dict(self.entries[key]._asdict(), key=key)
        return report

    def archive(self, change=None):
        entries = self.entries if change is None else self.entries | change[0]
        return {"table": self.table, "predicate": self.predicate,
                "entries": [[k, e.value] for k, e in entries.items()]}

    def verify_archive(self, saved):
        # The JSON image is untrusted. Compare with freshly reconstructed evidence.
        need(type(saved) is list and len(saved) == len(self.entries), "Fact count mismatch", "storage")
        seen = set()
        for pair in saved:
            need(type(pair) is list and len(pair) == 2 and type(pair[0]) is int
                 and pair[0] not in seen and pair[0] in self.entries
                 and self.entries[pair[0]].value is pair[1], "Invalid stored evidence", "storage")
            seen.add(pair[0])


class Catalog:
    def __init__(self, db, saved):
        self.items = {}
        need(type(saved) is dict, "Invalid fact catalog", "storage")
        for label, item in saved.items():
            keys(item, ["table", "predicate", "entries"])
            f = self.build(db, label, item["table"], item["predicate"])
            f.verify_archive(item["entries"])
            self.items[label] = f

    def build(self, db, fact, table, predicate):
        need(name(fact) not in self.items, "Fact names are immutable", "exists")
        f = Fact(db._schema, fact, table, predicate)
        rows = db._data[table]
        f.publish(f.stage({}, rows, rows.keys(), db._rev))
        return f

    def stage(self, table, old, new, touched, revision, plan=None):
        return {k: f.stage(old, new, touched, revision,
                           plan.output_proofs.get(k) if plan else None,
                           plan is not None and k in plan.transition_proofs)
                for k, f in self.items.items() if f.table == table}

    def publish(self, changes):
        for k, change in changes.items():
            self.items[k].publish(change)

    def archive(self, changes, added):
        out = {k: f.archive(changes.get(k)) for k, f in self.items.items()}
        if added:
            out[added.name] = added.archive()
        return out


def resolve(catalog, table, labels):
    labels = strings(labels)
    need(len(set(labels)) == len(labels), "Duplicate fact reference")
    result = []
    for label in labels:
        f = catalog.get(name(label))
        need(f is not None and f.table == table, "Unknown fact for this base table",
             "source", fact=label, table=table)
        result.append(f)
    return result


def implications(s, test, bindings):
    """Sufficient alternatives under the obligations already discharged at this site."""
    alternatives = []
    for i, (fact, role, predicate) in enumerate(bindings):
        for value, premise in ((True, predicate), (False, z3.Not(predicate))):
            if s.check(premise, z3.Not(test)) == z3.unsat:
                alternatives.append({"fact": fact.name, "role": role, "slot": i, "value": value})
    return alternatives


def render_guard(lines, i, site, body, checked, profile):
    """A missing proof always falls through to the original executable guard."""
    rules = site.get("sufficient")
    indent = "    "
    if rules and not checked:
        guard = " or ".join(f"evidence[{r['slot']}] is {r['value']}" for r in rules)
        if profile:
            lines.extend([f"    if evidence and ({guard}):", f"        reused[{i}] += 1", "    else:"])
        else:
            lines.append(f"    if not evidence or not ({guard}):")
        indent *= 2
    if profile:
        lines.append(f"{indent}hit[{i}] += 1")
    lines.append(indent + body)
