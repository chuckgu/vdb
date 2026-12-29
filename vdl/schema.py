"""VDL 1. Typed, closed expressions and model-wide integrity conditions."""

from __future__ import annotations

import ast
from copy import deepcopy
from dataclasses import dataclass

import z3

from vdb.model import (
    MAX,
    MIN,
    DBError,
    Domain,
    Term,
    expression,
    keys,
    mapping,
    name,
    need,
    solver,
)
from vdb.ontology import Declarations
from vdb.workflow import kernel


def formula(text, env, predicate=True):
    """Dotted names are lexical bindings. Attribute access and calls never execute."""
    need(
        type(text) is str and text.isascii() and 0 < len(text) <= 512 and "#" not in text,
        "Invalid expression",
        "expression",
    )
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        raise DBError("expression", "Invalid syntax", expression=text) from None
    need(sum(1 for _ in ast.walk(tree)) <= 96, "Expression too complex", "expression")
    aliases = {}

    class Lower(ast.NodeTransformer):
        def visit_Attribute(self, node):
            return self.ref(ast.unparse(node))

        def visit_Name(self, node):
            return self.ref(node.id)

        def ref(self, label):
            need(label in env, "Unknown binding", "field", field=label)
            key = f"x{len(aliases)}"
            aliases[key] = env[label]
            return ast.Name(id=key, ctx=ast.Load())

    def walk(node, boolean):
        if isinstance(node, ast.BoolOp) and boolean:
            terms = [walk(n, True) for n in node.values]
            fn, op = (z3.And, " and ") if isinstance(node.op, ast.And) else (z3.Or, " or ")
            return Term(
                fn([t.expr for t in terms]), "?", "(" + op.join(t.code for t in terms) + ")"
            )
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and boolean:
            arg = walk(node.operand, True)
            return Term(z3.Not(arg.expr), "?", "(not " + arg.code + ")")
        body = ast.unparse(Lower().visit(node))
        return expression(body, aliases, boolean)

    return walk(tree.body, predicate)


def fields(row, prefix):
    return {prefix + k: v for k, v in row.items()}


def symbols(domains, prefix, offset=0):
    return {
        k: Term(z3.FreshInt(prefix + k), d.unit, f"v[{i}]")
        for i, (k, d) in enumerate(domains.items(), offset)
    }


def holds(facts, goal):
    """SAT is a countermodel, unknown is never a proof."""
    s = solver(facts)
    status = s.check(z3.Not(goal))
    if status == z3.unknown:
        raise DBError("unproved", "Solver budget exhausted")
    return None if status == z3.unsat else s.model()


def feasible(facts, label):
    status = solver(facts).check()
    need(
        status == z3.sat,
        "Contradictory or inconclusive assumptions",
        "empty_domain" if status == z3.unsat else "unproved",
        condition=label,
    )


@dataclass
class Rule:
    kind: str
    table: str
    check: object
    other: str = ""
    fk: str = ""
    amount: str = ""
    limit: str = ""
    exact: bool = False

    def contribution(self, row, group):
        if row is None:
            return 0
        return z3.If(
            z3.And(row[self.fk].expr == group, self.check(row).expr), row[self.amount].expr, 0
        )


def predicate(body):
    return lambda row: formula(body, row)


class Model:
    def __init__(self, source):
        self.source = deepcopy(source)
        spec = self.source
        keys(spec, ["version", "types", "entities", "rules", "actions"])
        need(type(spec["version"]) is int and spec["version"] == 1, "Expected VDL 1", "version")
        entities = mapping(spec["entities"])
        self.types = {"@" + t: Domain(t + "Id", 1, MAX) for t in entities}
        reserved = {d.unit for d in self.types.values()}
        for k, typ in mapping(spec["types"]).items():
            need(type(typ) is list and len(typ) == 3, "Expected [unit,min,max]", "schema")
            unit, lo, hi = typ
            need(
                name(unit) not in reserved
                and type(lo) is type(hi) is int
                and MIN <= lo <= hi <= MAX,
                "Invalid unit or range",
                "schema",
                field=k,
            )
            self.types[k] = Domain(unit, lo, hi)

        concepts, links = {}, {}
        self.physical, self.refs = {}, {}
        for table, attrs in entities.items():
            columns = self.physical[table] = {"id": "id"}
            props = concepts[table] = {}
            for field, typ in mapping(attrs).items():
                need(field != "id", "Implicit primary key", "schema")
                d = self.domain(typ)
                if typ.startswith("@"):
                    # VDB relation names are global. VDL fields have table scope.
                    physical = f"ref{len(links)}"
                    while physical in attrs:
                        physical += "x"
                    columns[field] = physical
                    self.refs[table, field] = typ[1:]
                    links[physical] = {"kind": "many_to_one", "from": table, "to": typ[1:]}
                else:
                    props[field] = dict(unit=d.unit, min=d.lo, max=d.hi)
                    columns[field] = field
        base = dict(concepts=concepts, relations=links, invariants={})
        self.schema = Declarations(base).schema
        self.storage = dict(base, workflow=dict(bootstrap={t: [] for t in entities}, actions={}))
        self.domains = {}
        for table, t in self.schema.tables.items():
            inverse = {v: k for k, v in self.physical[table].items()}
            self.domains[table] = {inverse[k]: d for k, d in t.domains.items()}
        self.rules, self.tests, self.scope = {}, {}, {}
        self.actor = self.scope_label = None
        for label, spec in mapping(self.source["rules"]).items():
            self.rule(label, spec)
        for table, ds in self.domains.items():
            row = symbols(ds, "row")
            feasible(self.facts(table, row), table)
        from .compiler import Operation

        self.plans = {k: Operation(self, k, s) for k, s in mapping(self.source["actions"]).items()}
        need(self.plans, "Expected at least one operation", "schema")

    def domain(self, ref):
        need(type(ref) is str and ref in self.types, "Unknown type", "schema", field=ref)
        return self.types[ref]

    def table(self, table):
        need(name(table) in self.domains, "Unknown entity", "schema", table=table)
        return table

    def column(self, table, col):
        need(name(col) in self.domains[table], "Unknown field", "field", field=col)
        return self.domains[table][col]

    def facts(self, table, row):
        return [d.test(row[k]).expr for k, d in self.domains[table].items()] + [
            r.check(row).expr for r in self.rules.values() if r.kind == "each" and r.table == table
        ]

    def rule(self, label, spec):
        need(type(spec) is dict, "Invalid rule", "schema")
        if "scope" in spec:
            keys(spec, ["scope"])
            scope = mapping(spec["scope"])
            need(
                not self.scope and scope.keys() == self.domains.keys(),
                "Scope must cover every entity exactly once",
                "scope",
            )
            for table, field in scope.items():
                d = self.column(table, field)
                need(
                    d in [v for k, v in self.types.items() if k.startswith("@")]
                    and (not self.actor or self.actor == d),
                    "Expected one identity type",
                    "scope",
                )
                self.actor = d
            self.scope, self.scope_label = scope, label
            return
        if "sum" in spec:
            keys(spec, ["sum", "by", "limit"], ["when", "compare"])
            op = spec.get("compare", "<=")
            need(op in ("==", "<="), "Unsupported aggregate comparison", "unsupported")
            t, amount = self.path(spec["sum"])
            u, limit = self.path(spec["limit"])
            fk = name(spec["by"])
            need(
                self.refs.get((t, fk)) == u and t != u,
                "Group key must reference limit owner",
                "schema",
            )
            need(
                self.column(t, amount).unit == self.column(u, limit).unit,
                "Sum unit mismatch",
                "unit",
            )
            rule = Rule(
                "sum", t, predicate(spec.get("when", "1 == 1")), u, fk, amount, limit, op == "=="
            )
        elif "link" in spec:
            keys(spec, ["link", "assert"])
            t, fk = self.path(spec["link"])
            u = self.refs.get((t, fk))
            need(u and u != t, "Expected a reference to a different entity", "schema")
            rule = Rule("link", t, predicate(spec["assert"]), u, fk)
        elif "pairs" in spec:
            keys(spec, ["pairs", "assert"])
            t = self.table(spec["pairs"])
            rule = Rule("pairs", t, predicate(spec["assert"]), t)
        elif "each" in spec:
            keys(spec, ["each", "assert"])
            t = self.table(spec["each"])
            rule = Rule("each", t, predicate(spec["assert"]))
        else:
            raise DBError("unsupported", "Unknown constraint operator", rule=label)
        a = symbols(self.domains[t], "a")
        if rule.kind in ("pairs", "link"):
            b = symbols(self.domains[rule.other], "b", len(a))
            a = fields(a, "a.") | fields(b, "b.")
        self.tests[label] = kernel(rule.check(a))
        self.rules[label] = rule

    def path(self, path):
        need(type(path) is str and path.count(".") == 1, "Expected Entity.field", "field")
        t, k = path.split(".")
        self.column(self.table(t), k)
        return t, k

    def explain(self):
        return {k: deepcopy(plan.report) for k, plan in self.plans.items()}
