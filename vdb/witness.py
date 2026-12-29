"""Construct an existential counterexample in the workflow's transition system.

The search fragment has at most one live row of each concept. It is sufficient
to disprove equivalence. Exhausting this fragment never establishes equality.
"""
from __future__ import annotations

from dataclasses import dataclass

import z3

from .intent import active
from .model import Term, need, row_laws, solver, strings


def fresh(domains):
    return {k: z3.FreshInt(k) for k in domains}


def state_laws(w, state):
    # Singleton tables already satisfy primary keys and UNIQUE constraints.
    facts, fields = [], {}
    for t, row in state.items():
        table = w.schema.tables[t]
        fields[t] = {k: Term(row[k], d.unit, "") for k, d in table.domains.items()}
        facts.extend(row_laws(table, fields[t]))
        for link, parent in w.links.get(t, {}).items():
            need(parent in state, "Witness path lacks a required parent", "language", table=t)
            facts.append(row[link] == state[parent]["id"])
    for law in w.laws.values():
        def side(part):
            t, key, amount, *_ = part
            if t not in state:
                return 0, z3.IntVal(0)
            return state[t][key], z3.If(active(fields[t], part), state[t][amount], 0)
        (k, a), (j, b) = map(side, law.parts)
        facts.extend([a == b, z3.Or(a == 0, k == j)])
    return facts


@dataclass
class Prefix:
    opening: dict
    state: dict
    facts: list
    steps: list

    def extend(self, w, label):
        need(label in w.actions, "Unknown witness action", "language", action=label)
        op = w.plans[label]
        args, facts = fresh(op.params), self.facts.copy()
        facts.extend(d.test(Term(args[k], d.unit, "")).expr for k, d in op.params.items())
        values = list(args.values())
        for t, arg in op.rows.items():
            need((t in self.state) == (t in op.reads),
                 "Witness path requires a different table shape", "language", action=label, table=t)
            if t in op.reads:
                facts.append(self.state[t]["id"] == args[arg])
                values.extend(self.state[t].values())
        # Reuse the *compiled* guard and simultaneous assignment kernels on
        # symbolic integers. Nothing here is obtained from live DB records.
        facts.extend(test(values) for _, test in op.filters)
        state = self.state.copy()
        for t, writes in op.writes.items():
            if writes is None:
                del state[t]
            else:
                row = [fn(values) for fn in writes]
                state[t] = {k: z3.IntVal(v) if type(v) is int else v
                            for k, v in zip(w.schema.tables[t].fields, row)}
        facts.extend(state_laws(w, state))
        return Prefix(self.opening, state, facts, self.steps + [(label, args)])

    def result(self, contract):
        # All the paths of a present root follow mandatory FKs. With one
        # record per type, a nonempty group has exactly one contribution.
        u = contract.u
        if u.tables[()] not in self.state:
            return z3.BoolVal(False), []
        replacements = [(term.expr, self.state[u.tables[path]][k])
                        for path, row in u.rows.items() for k, term in row.items()]
        def bind(expr):
            return z3.substitute(expr, *replacements)
        values = [bind(d.expr) for d in contract.dimensions]
        values.append(bind(contract.amount.expr) if contract.amount else z3.IntVal(1))
        return bind(contract.predicate), values

    def distinguish(self, left, right, columns):
        p, x = self.result(left)
        q, y = self.result(right)
        different = z3.Or(p != q, z3.And(p, q, z3.Or([a != b for a, b in zip(x, y)])))
        if solver(self.facts).check(different) != z3.sat:
            return None
        # Prefer small reproducible concrete values among satisfying traces.
        opt = z3.Optimize()
        opt.set(timeout=2000)
        opt.add(*self.facts, different)
        for fields in [*self.opening.values(), *(v for _, v in self.steps)]:
            for var in fields.values():
                opt.minimize(var)
        if opt.check() != z3.sat:
            return None
        model = opt.model()
        def concrete(fields):
            return {k: model.eval(v, model_completion=True).as_long() for k, v in fields.items()}
        def output(present, values):
            return [concrete(dict(zip(columns, values)))] if z3.is_true(model.eval(present)) else []
        a, b = output(p, x), output(q, y)
        need(a != b, "Inconsistent symbolic result", "unproved")
        return dict(opening={k: [concrete(self.opening[k])] if k in self.opening else []
                             for k in left.u.w.schema.tables},
                    actions=[dict(plan=k, args=concrete(v)) for k, v in self.steps],
                    left=a, right=b)


def prefixes(w, paths):
    need(type(paths) is list and len(paths) <= 16, "Invalid witness paths", "language")
    if not paths:
        return []
    opening = {t: fresh(w.schema.tables[t].domains) for t in w.bootstrap}
    facts = state_laws(w, opening)
    for t, tests in w.bootstrap.items():
        facts.extend(test(list(opening[t].values())) for test in tests)
    nodes = {(): Prefix(opening, opening, facts, [])}
    for path in paths:
        need(len(strings(path)) <= 12, "Witness path too long", "language")
        key = ()
        for label in path:
            child = key + (label,)
            if child not in nodes:
                nodes[child] = nodes[key].extend(w, label)
            key = child
    return sorted(nodes.values(), key=lambda p: len(p.steps))
