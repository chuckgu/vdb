"""Inner equijoins and grouped integer sums. No sampling or row statistics in proofs."""
from __future__ import annotations

from dataclasses import dataclass

import z3

from .model import Term, expression, keys, mapping, name, need, strings
from .totals import total_ref


@dataclass
class Relation:
    env: dict
    facts: list
    capacity: int
    # A tuple of (possibly hidden) expressions uniquely identifying each row.
    identity: tuple
    depth: int
    primary: str | None = None


def source(schema, plans, ref, totals=None):
    need(type(ref) is str, "Expected source name")
    if ref.startswith("#"):
        f = total_ref(totals or {}, ref[1:])
        env = f.symbols()
        # _input refuses false certificates before a single row reaches a kernel.
        return Relation(env, [expression(f.predicate, env, True).expr], 1, (), 0)
    if ref.startswith("@"):
        parent = plans.get(name(ref[1:]))
        need(parent is not None, "Unknown upstream plan", "source")
        env = {k: Term(t.expr, t.unit, f"r[{i}]")
               for i, (k, t) in enumerate(parent.output.items())}
        return Relation(env, list(parent.facts), parent.capacity, parent.identity, parent.depth + 1)
    need(name(ref) in schema.tables, "Unknown table", "source")
    t = schema.tables[ref]
    env, facts = t.symbolic()
    key = t.domains[t.key]
    return Relation(env, facts, key.hi - key.lo + 1, (env[t.key].expr,), 0, t.key)


def freshener(rel):
    """Rename even hidden variables, so self-joins and reused parameter names are safe."""
    seen, changes = set(), []
    pending = rel.facts + list(rel.identity) + [x.expr for x in rel.env.values()]
    while pending:
        term = pending.pop()
        if term.get_id() in seen:
            continue
        seen.add(term.get_id())
        if z3.is_const(term) and term.decl().kind() == z3.Z3_OP_UNINTERPRETED:
            changes.append((term, z3.FreshInt("rhs")))
        else:
            pending.extend(term.children())
    return lambda expr: z3.substitute(expr, *changes)


@dataclass
class Join:
    ref: str
    left: int
    right: int
    lookup: bool
    info: dict


def join_inputs(schema, plans, spec, totals=None):
    rel = source(schema, plans, spec["from"], totals)
    joins = spec.get("join", [])
    need(type(joins) is list and len(joins) <= 12, "Expected an array of up to 12 joins")
    steps = []
    for join in joins:
        keys(join, ["from", "as", "left", "right"], ["at_most_one"])
        need(type(join.get("at_most_one", False)) is bool, "at_most_one must be a boolean")
        rhs = source(schema, plans, join["from"], totals)
        prefix = name(join["as"]) + "_"
        a, b = name(join["left"]), name(join["right"])
        need(a in rel.env and b in rhs.env, "Unknown join key", "field")
        left, right = rel.env[a], rhs.env[b]
        need(left.unit == right.unit, "Join key units differ", "unit",
             left=left.unit, right=right.unit)
        i, j = list(rel.env).index(a), list(rhs.env).index(b)
        rename = freshener(rhs)
        right_key = rename(right.expr)
        rel.facts.extend(rename(f) for f in rhs.facts)
        rel.facts.append(left.expr == right_key)
        for k, v in rhs.env.items():
            qualified = name(prefix + k)
            need(qualified not in rel.env, "Join alias collision", "field", field=qualified)
            rel.env[qualified] = Term(rename(v.expr), v.unit, f"r[{len(rel.env)}]")
        left_one = rel.capacity == 1 or (len(rel.identity) == 1 and left.expr.eq(rel.identity[0]))
        right_one = rhs.capacity == 1 or (len(rhs.identity) == 1 and right.expr.eq(rhs.identity[0]))
        if join.get("at_most_one"):
            need(right_one, "Right-hand key is not proven unique. Group it or join a primary key.",
                 "join_cardinality_unproved", source=join["from"], field=b)
        if right_one:
            # Each left row matches at most one right row.
            if left_one:
                rel.capacity = min(rel.capacity, rhs.capacity)
        elif left_one:
            rel.identity = tuple(map(rename, rhs.identity))
            rel.capacity = rhs.capacity
        else:
            rel.identity += tuple(map(rename, rhs.identity))
            rel.capacity *= rhs.capacity
        rel.depth = max(rel.depth, rhs.depth)
        lookup = rhs.primary == b
        info = {**join, "left_unique": left_one, "right_unique": right_one,
                "max_rows": rel.capacity, "method": "primary" if lookup else "hash"}
        steps.append(Join(join["from"], i, j, lookup, info))
    need(rel.depth <= 24, "Maximum plan depth exceeded")
    return rel, steps


def run_join(left_rows, right_rows, index, step, counters):
    """Preserve bag semantics, including repeated matches on non-key columns."""
    if not step.lookup:
        index = {}
        for row in right_rows:
            index.setdefault(row[step.right], []).append(row)
    for left in left_rows:
        counters["probes"] += 1
        matched = index.get(left[step.left])
        if matched is None:
            continue
        if step.lookup:
            counters["matches"] += 1
            yield left + matched
        else:
            for right in matched:
                counters["matches"] += 1
                yield left + right


class SumLift:
    """Map an affine expression over one row to its sum over N rows.

    SUM(a*x + b) = a*SUM(x) + N*b. Each variable has one shared sum.
    Only additive consequences are lifted. For integer x < y, every row
    contributes at least one to SUM(y) - SUM(x). Disequality cannot be summed.
    """
    def __init__(self, n):
        self.n = n
        self.memo = {}

    def total(self, e):
        if e in self.memo:
            return self.memo[e]
        tag = e.decl().kind()
        if z3.is_int_value(e):
            value = self.n * e.as_long()
        elif tag == z3.Z3_OP_UNINTERPRETED and z3.is_const(e):
            value = z3.FreshInt("total")
        elif tag == z3.Z3_OP_ADD:
            value = z3.Sum([self.total(x) for x in e.children()])
        elif tag == z3.Z3_OP_SUB:
            value = self.total(e.arg(0)) - self.total(e.arg(1))
        elif tag == z3.Z3_OP_UMINUS:
            value = -self.total(e.arg(0))
        elif tag == z3.Z3_OP_MUL and z3.is_int_value(e.arg(1)):
            # Coefficient introduced by a previous grouped stage.
            value = self.total(e.arg(0)) * e.arg(1).as_long()
        else:
            raise ValueError("Not an affine expression")
        self.memo[e] = value
        return value

    def facts(self, facts):
        for f in facts:
            if z3.is_and(f):
                yield from self.facts(f.children())
                continue
            tag = f.decl().kind()
            if tag not in (z3.Z3_OP_EQ, z3.Z3_OP_LT, z3.Z3_OP_GT, z3.Z3_OP_LE, z3.Z3_OP_GE):
                continue
            a, b = self.total(f.arg(0)), self.total(f.arg(1))
            if tag == z3.Z3_OP_EQ:
                yield a == b
            elif tag == z3.Z3_OP_LT:
                yield a + self.n <= b
            elif tag == z3.Z3_OP_GT:
                yield a >= b + self.n
            elif tag == z3.Z3_OP_LE:
                yield a <= b
            else:
                yield a >= b


class Group:
    def __init__(self, spec, env, facts, identity, capacity, filters):
        by = strings(spec.get("group_by", []))
        sums = mapping(spec.get("sum", {}))
        count = name(spec["count"]) if "count" in spec else None
        need(sums or count, "GROUP BY needs sum or count")
        need(all(name(k) in env for k in by), "Unknown grouping column", "field")
        names = by + list(sums) + ([count] if count else [])
        need(len(names) == len(set(names)), "Duplicate aggregate output", "field")
        self.keys = len(by)
        self.width = len(sums)
        self.count = count
        keys_env = [env[k] for k in by]
        measures = [expression(e, env) for e in sums.values()]
        self.identity = tuple(t.expr for t in keys_env)
        singleton = all(any(x.eq(y) for y in self.identity) for x in identity)
        self.limit = 1 if singleton else capacity
        self.capacity = capacity if by else 1
        n = z3.FreshInt("group_size")
        lift = SumLift(n)
        # An emitted group always has a representative satisfying the input facts.
        # Retain that context for key values, plus a separate summed context.
        self.facts = list(facts) + [n >= 1, n <= self.limit] + list(lift.facts(facts))
        need(len(self.facts) <= 4096, "Aggregate proof exceeds the formula budget")
        output = [(v.expr, v.unit) for v in keys_env]
        output += [(lift.total(v.expr), v.unit or "Scalar") for v in measures]
        if count:
            output.append((n, "Rows"))
        self.env = {k: Term(x, u, f"r[{i}]") for i, (k, (x, u)) in enumerate(zip(names, output))}
        self.info = {"group_by": by, "sum": sums, "count": count,
                     "max_group_size": self.limit, "input_filters": len(filters),
                     "having": len(strings(spec.get("having", [])))}
        # Use the very same expression IR for filtering and accumulating.
        code = ["def contribution(r, p):"]
        code.extend(f"    if not {term.code}: return None" for term in filters)
        columns = [v.code for v in keys_env + measures]
        code.append("    return (" + ", ".join(columns) + ",)" if columns else "    return ()")
        self.code = "\n".join(code)
        ns = {}
        exec(compile(self.code, "<vdb-group>", "exec"), {"__builtins__": {}}, ns)
        self.contribution = ns["contribution"]

    def run(self, rows, params, stats):
        buckets = {}
        for r in rows:
            stats["input_rows"] += 1
            item = self.contribution(r, params)
            if item is None:
                continue
            stats["members"] += 1
            key = item[:self.keys]
            acc = buckets.get(key)
            if acc is None:
                acc = buckets[key] = [0] * (self.width + 1)
            for i in range(self.width):
                acc[i] += item[self.keys+i]  # exact integers, no wraparound
            acc[-1] += 1
        stats["groups"] = len(buckets)
        stats["largest_group"] = max((a[-1] for a in buckets.values()), default=0)
        return (k + tuple(a if self.count else a[:-1]) for k, a in buckets.items())
