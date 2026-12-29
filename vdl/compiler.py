"""Inductive verification for transactions touching at most one key per entity."""

from __future__ import annotations

import z3

from vdb.model import DBError, Term, keys, mapping, name, need
from vdb.workflow import kernel

from .schema import feasible, fields, formula, holds, symbols


def witness(model, env):
    return {k: model.eval(v.expr, model_completion=True).as_long() for k, v in env.items()}


def relational_goal(m, rule, old, after):
    """The extra row / group is arbitrary. Never sample the live database."""
    t, u = rule.table, rule.other
    if rule.kind == "sum":
        group = z3.FreshInt("key")
        delta = z3.IntVal(0)
        if t in after:
            delta = rule.contribution(after[t], group) - rule.contribution(old.get(t), group)
        allowance = z3.IntVal(0)
        if after.get(u):
            # With a new parent key there were no children, by referential integrity.
            prev = old[u][rule.limit].expr if u in old else 0
            allowance = z3.If(group == after[u]["id"].expr, after[u][rule.limit].expr - prev, 0)
        goal = delta == allowance if rule.exact else delta <= allowance
        return [], goal, {"group": Term(group, None, "")}

    def test(a, b):
        return rule.check(fields(a, "a.") | fields(b, "b.")).expr

    if rule.kind == "pairs":
        peer = symbols(m.domains[t], "peer")
        row = after.get(t)
        if row is None:
            return [], z3.BoolVal(True), {}
        facts = m.facts(t, peer) + [peer["id"].expr != row["id"].expr]
        if t in old:
            facts += [test(old[t], peer), test(peer, old[t])]
        return facts, z3.And(test(row, peer), test(peer, row)), fields(peer, "peer.")

    # A link invariant may be affected from either direction. Cover the
    # changed pair and arbitrary unchanged neighbours of both endpoints.
    goals, trace = [], {}

    def linked(child, parent):
        return z3.Implies(child[rule.fk].expr == parent["id"].expr, test(child, parent))

    if after.get(t) and after.get(u):
        goals.append(linked(after[t], after[u]))
    for changed, other in ((t, u), (u, t)):
        if not after.get(changed):
            continue
        peer = symbols(m.domains[other], "peer")
        trace.update(fields(peer, other + ".peer."))
        assumptions = m.facts(other, peer)
        if other in after:
            touched = after[other] or old[other]
            assumptions.append(peer["id"].expr != touched["id"].expr)
        elif other in old:
            assumptions.append(
                z3.Implies(
                    peer["id"].expr == old[other]["id"].expr,
                    z3.And([v.expr == old[other][k].expr for k, v in peer.items()]),
                )
            )

        def edge(row, peer=peer, changed=changed):
            return linked(row, peer) if changed == t else linked(peer, row)

        if changed in old:
            assumptions.append(edge(old[changed]))
        elif changed == u:
            # An unchanged child cannot already reference a newly inserted
            # parent key. Include changed children via the joint case above.
            assumptions.append(peer[rule.fk].expr != after[u]["id"].expr)
        goals.append(z3.Implies(z3.And(assumptions), edge(after[changed])))
    return [], z3.And(goals), trace


class Operation:
    def __init__(self, m, label, spec):
        keys(spec, ["params", "rows", "write"], ["require", "ensure"])
        self.params = {k: m.domain(v) for k, v in mapping(spec["params"]).items()}
        self.rows = mapping(spec["rows"])
        writes = mapping(spec["write"])
        need(writes and writes.keys() <= self.rows.keys(), "Undeclared write", "write_set")
        pre = mapping(spec.get("require", {}))
        postconditions = mapping(spec.get("ensure", {}))
        need(
            not (pre.keys() & postconditions.keys())
            and not ((pre.keys() | postconditions.keys()) & m.source["rules"].keys()),
            "Ambiguous condition name",
            "schema",
            action=label,
        )
        need(
            self.params.keys().isdisjoint({"actor", "new"} | set(m.domains)),
            "Reserved parameter",
            "schema",
        )
        self.ops, self.guards, self.residual, self.outputs = {}, [], [], {}
        env = symbols(self.params, "param")
        facts = [d.test(env[k]).expr for k, d in self.params.items()]
        if m.actor:
            env["actor"] = Term(z3.FreshInt("actor"), m.actor.unit, f"v[{len(env)}]")
            facts.append(m.actor.test(env["actor"]).expr)
        old, after, checks = {}, {}, []
        for t, key in self.rows.items():
            m.table(t)
            need(
                name(key) in self.params and spec["params"][key] == "@" + t,
                "Wrong key type",
                "unit",
                table=t,
            )
            mode = "read"
            if t in writes:
                change = writes[t]
                need(type(change) is dict and len(change) == 1, "Expected one edit", "write_set")
                mode = next(iter(change))
                need(mode in ("insert", "update", "delete"), "Invalid edit", "write_set")
                if mode == "delete":
                    need(change[mode] is True, "Expected delete flag", "shape")
            self.ops[t] = mode
            if mode != "insert":
                row = old[t] = symbols(m.domains[t], t, len(env))
                env.update(fields(row, t + "."))
                facts += m.facts(t, row) + [row["id"].expr == env[key].expr]
        feasible(facts, label)
        # Recheck successful implications without any live guard. This
        # distinguishes guard-dependent proofs from type/invariant-only ones.
        base = facts.copy()

        def proof_basis(record, goal, extra=()):
            if len(facts) == len(base) or holds(base + list(extra), goal) is None:
                record["basis"] = "invariants"
            else:
                record["basis"] = "guarded"
                # Keep a sufficient subset. Every removed guard is justified
                # by another successful implication check.
                pending = list(range(len(self.guards)))
                for i in pending.copy():
                    trial = [facts[len(base) + j] for j in pending if j != i]
                    if holds(base + list(extra) + trial, goal) is None:
                        pending.remove(i)
                record["assumptions"] = [self.guards[i][0] for i in pending]

        def decide(key, kind, term, strict=False):
            bad = holds(facts, term.expr)
            record = dict(rule=key, kind=kind, stage="static")
            if bad is not None:
                example = witness(bad, env)
                if strict:
                    raise DBError(
                        "unsafe_action",
                        "Unproved transition",
                        action=label,
                        condition=key,
                        counterexample=example,
                    )
                feasible(facts + [term.expr], key)
                self.guards.append((key, kind, kernel(term)))
                record.update(stage="runtime", counterexample=example)
                facts.append(term.expr)
            else:
                proof_basis(record, term.expr)
            checks.append(record)

        # Context is supplied by the host, outside user-controlled arguments.
        if m.actor:
            for t in old:
                decide(
                    m.scope_label + "." + t + ".read",
                    "scope",
                    formula(f"{t}.{m.scope[t]} == actor", env),
                )
        for key, body in pre.items():
            decide(key, "require", formula(body, env))
        for t in writes:
            mode = self.ops[t]
            if mode == "delete":
                self.outputs[t] = after[t] = None
                continue
            patch = mapping(writes[t][mode])
            cols = m.domains[t]
            writable = cols.keys() - {"id"}
            need(
                patch.keys() <= writable and (mode != "insert" or patch.keys() == writable),
                "Invalid edit fields",
                "shape",
                table=t,
            )
            row = after[t] = {}
            for k, d in cols.items():
                value = (
                    env[self.rows[t]]
                    if k == "id"
                    else formula(patch[k], env, False)
                    if k in patch
                    else old[t][k]
                )
                d.test(value)  # enforce physical unit even if a range is inferred
                row[k] = Term(value.expr, d.unit, value.code)
                if k in patch:
                    decide(t + "." + k, "range", d.test(value))
            self.outputs[t] = tuple(kernel(v) for v in row.values())
        post = env.copy()
        for t, row in after.items():
            if row is None:
                continue
            post.update(fields(row, "new." + t + "."))
            if m.actor:
                decide(
                    m.scope_label + "." + t + ".write",
                    "scope",
                    formula(f"new.{t}.{m.scope[t]} == actor", post),
                    strict=True,
                )
        # A declared transition must follow from the stated guards. A failed
        # proof is never silently converted to a new business precondition.
        for key, body in postconditions.items():
            decide(key, "ensure", formula(body, post), strict=True)
        for key, r in m.rules.items():
            if r.kind == "each" and after.get(r.table):
                decide(key, r.kind, r.check(after[r.table]))
        for key, r in m.rules.items():
            if r.kind == "each" or not {r.table, r.other}.intersection(writes):
                continue
            more, goal, symbolic = relational_goal(m, r, old, after)
            bad = holds(facts + more, goal)
            record = dict(rule=key, kind=r.kind, stage="static")
            if bad is not None:
                self.residual.append(key)
                record.update(stage="runtime", counterexample=witness(bad, env | symbolic))
            else:
                proof_basis(record, goal, more)
            checks.append(record)
        self.report = dict(
            action=label,
            operations=self.ops,
            checks=checks,
            dynamic=["argument types", "key presence", "foreign keys"],
        )

    def execute(self, m, args, actor, data):
        need(type(args) is dict and args.keys() == self.params.keys(), "Wrong parameters", "shape")
        values = []
        for k, d in self.params.items():
            need(d.accepts(args[k]), "Parameter out of range", "input", field=k)
            values.append(args[k])
        if m.actor:
            values.append(actor)
        bound = {t: args[k] for t, k in self.rows.items()}
        snapshot = {t: data[t].get(key) for t, key in bound.items()}
        for t, row in snapshot.items():
            if self.ops[t] == "insert":
                need(row is None, "Key unavailable", "duplicate", table=t)
            else:
                need(row is not None, "Key unavailable", "missing", table=t)
                values.extend(row)
        for key, kind, guard in self.guards:
            need(
                guard(values),
                "Runtime guard failed",
                "scope" if kind == "scope" else "guard",
                condition=key,
            )
        after = {
            t: None if fns is None else tuple(f(values) for f in fns)
            for t, fns in self.outputs.items()
        }
        return bound, snapshot, after
