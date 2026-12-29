"""Two-account transfers. Prove the induction step before emitting executable kernels."""
from __future__ import annotations

from copy import deepcopy
from time import perf_counter_ns

import z3

from .commutativity import compile_parallel
from .facts import implications, render_guard, resolve
from .totals import guards
from .model import DBError, Term, expression, keys, name, need, row, row_laws, solver, strings


def model_values(s, env):
    model = s.model()
    return {key: model.eval(term.expr, model_completion=True).as_long()
            for key, term in env.items()}


def cap(table, src, dst, rest):
    facts = [rest >= 0]
    if table.total_limit is not None:
        facts.append(src + dst + rest <= table.total_limit)
    return facts


def kernel(checks, effects, checked):
    # Expressions are rendered exclusively by the integer IR in model.py.
    lines = ["def transfer(s, d, a, hit, evidence=(), reused=None):"]
    for phase in ("requires", "ensures"):
        if phase == "ensures":
            lines.append(f"    x, y = {effects[0].code}, {effects[1].code}")
        for i, (site, test) in enumerate(checks):
            if site["phase"] != phase or (not checked and site["status"] == "proved"):
                continue
            render_guard(lines, i, site, f"if not {test.code}: return {i}", checked, True)
    lines.append("    return x, y")
    text = "\n".join(lines)
    space = {}
    exec(compile(text, "<vdb-transfer>", "exec"), {"__builtins__": {}}, space)
    return text, space["transfer"]


def interference(table, facts, env, old, effects):
    """An arbitrary intervening history may change both balances and the rest.

    Test the total at publication under each possible validation set. The live
    pre-state must satisfy the invariant and have the same sum as the snapshot.
    All non-balance fields are immutable after opening. Only the full validation
    set can authorize stale absolute writes. The parallel compiler separately
    checks when a delta may instead be applied to the live state.
    """
    sa, da, other = old
    u, v, rest = z3.Ints("live.src live.dst live.rest")
    before = sa + da + other
    out = effects[0].expr + effects[1].expr + rest
    live = facts + cap(table, u, v, rest) + [u + v + rest == before]
    for tag, val in (("src", u), ("dst", v)):
        current = {k: env[f"{tag}_{k}"] for k in table.fields}
        current[table.balance] = Term(val, table.domains[table.balance].unit, "")
        live += row_laws(table, current)
    report = {}
    for label, matches in [("both", [u == sa, v == da]), ("source_only", [u == sa]),
                           ("destination_only", [v == da]), ("neither", [])]:
        s = solver(live + matches)
        result = s.check(out != before)
        if result == z3.sat:
            terms = [sa, da, other, u, v, rest, env["amount"].expr, before, out]
            names = ["read_src", "read_dst", "read_rest", "live_src", "live_dst",
                     "live_rest", "amount", "total_before", "total_after"]
            report[label] = {"status": "counterexample",
                             "values": {k: s.model().eval(t, model_completion=True).as_long()
                                        for k, t in zip(names, terms)}}
        else:
            report[label] = {"status": "proved" if result == z3.unsat else "unknown"}
    need(report["both"]["status"] == "proved", "Commit step could not be proved", "unproved")
    return report


class Transfer:
    """Closed frame: this IR has exactly two simultaneous balance assignments."""

    def __init__(self, schema, spec, catalog=None, totals=None):
        start = perf_counter_ns()
        keys(spec, ["table", "amount_type", "requires", "set"],
             ["ensures", "using_facts", "requires_totals"])
        self.totals = guards(totals or {}, spec.get("requires_totals", []))
        self.table = name(spec["table"])
        table = schema.tables.get(self.table)
        need(table is not None and table.balance, "Transfer needs a ledger table", "schema")
        field = table.balance
        self.amount = schema.domains.get(name(spec["amount_type"]))
        d = table.domains[field]
        need(self.amount and self.amount.lo > 0 and self.amount.unit == d.unit,
             "Amount must be a positive value in the balance unit", "unit")
        self.id_type = table.domains[table.key]
        self.index = table.balance_index
        self.spec = deepcopy(spec)
        src, dst = row(table, "src", "s"), row(table, "dst", "d")
        hints = spec.get("using_facts", {})
        keys(hints, [], ["src", "dst"])
        bindings = [(f, role, expression(f.predicate, fields, True).expr)
                    for role, fields in (("src", src), ("dst", dst))
                    for f in resolve(catalog or {}, self.table, hints.get(role, []))]
        self.hints = [(f, role) for f, role, _ in bindings]
        a = Term(z3.Int("amount"), d.unit, "a")
        env = {"amount": a}
        for label, fields in (("src", src), ("dst", dst)):
            env.update({label + "_" + k: t for k, t in fields.items()})
        sa, da, rest = src[field].expr, dst[field].expr, z3.Int("rest")
        facts = (row_laws(table, src) + row_laws(table, dst) + cap(table, sa, da, rest) +
                 [self.amount.test(a).expr, src[table.key].expr != dst[table.key].expr])
        s = solver(facts)
        need(s.check() == z3.sat, "No legal pair of distinct accounts", "empty_domain")
        checks = []
        for c in strings(spec["requires"]):
            t = expression(c, env, True)
            result = s.check(z3.Not(t.expr))
            site = {"phase": "requires", "condition": c,
                    "status": "proved" if result == z3.unsat else "runtime"}
            if result == z3.sat:
                site["counterexample"] = model_values(s, env)
            if bindings and result != z3.unsat:
                site["sufficient"] = implications(s, t.expr, bindings)
            checks.append((site, t))
            s.add(t.expr)
            facts.append(t.expr)
        need(s.check() == z3.sat, "Preconditions impossible or inconclusive", "empty_domain")

        writes = ["src_" + field, "dst_" + field]
        keys(spec["set"], writes)
        effects = [expression(spec["set"][k], env) for k in writes]
        for val in effects:
            need(val.unit in (None, d.unit), "Wrong assignment unit", "unit")
        x, y = [Term(val.expr, d.unit, code) for val, code in zip(effects, ("x", "y"))]
        after_env = env | {"new_" + writes[0]: x, "new_" + writes[1]: y}
        goals = [("source_range", d.test(x)), ("destination_range", d.test(y))]
        for label, fields, value in [("src", src, x), ("dst", dst, y)]:
            for c in table.checks:
                goals.append((f"{label}: {c}", expression(c, fields | {field: value}, True)))
        total = Term(x.expr + y.expr + rest == sa + da + rest, "?",
                     f"(x + y == {src[field].code} + {dst[field].code})")
        goals.append(("total_conserved", total))
        for k, op in zip(writes, ("-", "+")):
            eq = f"new_{k} == {k} {op} amount"
            goals.append((eq, expression(eq, after_env, True)))
        for c in strings(spec.get("ensures", [])):
            goals.append((c, expression(c, after_env, True)))

        failures = []
        for label, t in goals:
            # Do not assume earlier postconditions: every result follows from
            # the pre-state, guards and actual simultaneous assignments alone.
            result = s.check(z3.Not(t.expr))
            if result != z3.unsat:
                detail = {"condition": label, "status": str(result)}
                if result == z3.sat:
                    detail["counterexample"] = model_values(s, after_env)
                failures.append(detail)
            checks.append(({"phase": "ensures", "condition": label, "status": "proved"}, t))
        if failures:
            raise DBError("unproved", "Transfer rejected before registration", failures=failures)
        self.validation = interference(table, facts, env, (sa, da, rest), effects)
        self.parallel = compile_parallel(table, self.amount, env,
                                         [t for site, t in checks if site["phase"] == "requires"],
                                         effects)
        self.permissions = self.parallel["permissions"]
        floor = self.parallel["floor"]
        self.floor_index = list(table.fields).index(floor) if floor else None
        self.buffer = self.parallel["native_rule"]["buffer"]
        self.sites = [site for site, _ in checks]
        self.code = {k: kernel(checks, effects, k == "checked") for k in ("verified", "checked")}
        self.compile_ns = perf_counter_ns() - start

    def available(self, row):
        return row[self.index] - (row[self.floor_index] if self.floor_index is not None else 0) - self.buffer

    def explain(self, code=False):
        report = {"kind": "transfer", "transaction": self.spec, "sites": self.sites,
                  "compile_ns": self.compile_ns, "validation": self.validation,
                  "parallel": self.parallel,
                  "frame": ["source balance", "destination balance"],
                  "runtime": ["typed inputs", "distinct existing accounts", "request identity",
                              "strategy selection, reservations and atomic version validation"]}
        if self.totals:
            report["aggregate_guards"] = [
                {"fact": f.name, "predicate": f.predicate,
                 "transfer": "proved_zero_delta" if self.table in f.by_table else "disjoint"}
                for f in self.totals]
        if code:
            report["kernels"] = {k: v[0] for k, v in self.code.items()}
        return deepcopy(report)
