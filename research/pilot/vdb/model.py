"""Trusted boundary: schema, integer refinements and a small expression IR."""
from __future__ import annotations

import ast
import keyword
import re
from dataclasses import dataclass

import z3

MIN, MAX = -(1 << 63), (1 << 63) - 1


class DBError(Exception):
    def __init__(self, code, message, **info):
        super().__init__(message)
        self.error = {"code": code, "message": message, **info}


def need(ok, message, code="invalid", **info):
    if not ok:
        raise DBError(code, message, **info)


def name(s):
    need(type(s) is str and re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,47}", s)
         and not keyword.iskeyword(s), "Invalid identifier")
    return s


def mapping(x):
    need(type(x) is dict, "Expected an object")
    for k in x:
        name(k)
    return x


def strings(x):
    need(type(x) is list and all(type(i) is str for i in x), "Expected string list")
    return x


def keys(obj, required, optional=()):
    need(type(obj) is dict, "Expected an object")
    need(set(required) <= set(obj) <= set(required) | set(optional),
         "Unexpected or missing fields", required=list(required), actual=list(obj))


@dataclass(frozen=True)
class Term:
    """One typed operation has both a solver expression and a safe kernel spelling."""
    expr: object
    unit: str | None    # None for an integer literal, '?' for a proposition
    code: str


def expression(source, env, predicate=False):
    need(type(source) is str and source.isascii() and 0 < len(source) <= 512,
         "Expected an ASCII expression up to 512 characters", "expression")
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        raise DBError("expression", "Invalid expression", expression=source) from None
    need(sum(1 for _ in ast.walk(tree)) <= 96, "Expression too complex")

    def visit(node):
        if isinstance(node, ast.Name):
            need(node.id in env, "Unknown field", "field", field=node.id)
            return env[node.id]
        if isinstance(node, ast.Constant) and type(node.value) is int:
            need(0 <= node.value <= 1 << 63, "Literal out of range")
            return Term(z3.IntVal(node.value), None, str(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            x = visit(node.operand)
            need(x.unit != "?", "Number required")
            return Term(-x.expr, x.unit, f"(-{x.code})")
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            a, b = visit(node.left), visit(node.right)
            op = "+" if isinstance(node.op, ast.Add) else "-"
        elif isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = visit(node.left), visit(node.comparators[0])
            op = {ast.Lt: "<", ast.Gt: ">", ast.LtE: "<=", ast.GtE: ">=",
                  ast.Eq: "==", ast.NotEq: "!="}.get(type(node.ops[0]))
            need(op is not None, "Unsupported comparison", "expression")
        else:
            raise DBError("expression", "Only field, integer, +, -, comparison are allowed",
                          expression=source)
        need("?" not in (a.unit, b.unit) and
             (a.unit is None or b.unit is None or a.unit == b.unit),
             "Incompatible units", "unit", expression=source, left=a.unit, right=b.unit)
        x, y = a.expr, b.expr
        value = {"+": lambda: x+y, "-": lambda: x-y, "<": lambda: x<y, ">": lambda: x>y,
                 "<=": lambda: x<=y, ">=": lambda: x>=y, "==": lambda: x==y,
                 "!=": lambda: x!=y}[op]()
        unit = (a.unit or b.unit) if op in ("+", "-") else "?"
        return Term(value, unit, f"({a.code} {op} {b.code})")

    result = visit(tree.body)
    need((result.unit == "?") == predicate, "Expected " + ("comparison" if predicate else "number"),
         "expression", expression=source)
    return result


@dataclass(frozen=True)
class Domain:
    unit: str
    lo: int
    hi: int

    def test(self, term):
        need(term.unit in (None, self.unit), "Incompatible result type", "unit",
             actual=term.unit, expected=self.unit)
        return Term(z3.And(term.expr >= self.lo, term.expr <= self.hi), "?",
                    f"({self.lo} <= {term.code} <= {self.hi})")

    def accepts(self, x):
        return type(x) is int and self.lo <= x <= self.hi


def row(table, label, code):
    return {k: Term(z3.Int(label + "." + k), d.unit, f"{code}[{i}]")
            for i, (k, d) in enumerate(table.domains.items())}


def row_laws(table, fields):
    return ([d.test(fields[k]).expr for k, d in table.domains.items()] +
            [expression(c, fields, True).expr for c in table.checks])


def solver(facts):
    s = z3.SolverFor("QF_LIA")
    s.set(timeout=2000)
    s.add(*facts)
    return s


class Table:
    def __init__(self, spec, domains):
        keys(spec, ["fields", "key"], ["checks", "ledger"])
        self.fields = mapping(spec["fields"])
        self.key = name(spec["key"])
        need(self.key in self.fields, "Key must name a field")
        self.index = list(self.fields).index(self.key)
        self.domains = {k: domains[name(v)] if name(v) in domains else None
                        for k, v in self.fields.items()}
        need(all(self.domains.values()), "Unknown field type")
        self.checks = strings(spec.get("checks", []))
        self.balance = None
        self.total_limit = None
        if "ledger" in spec:
            policy = spec["ledger"]
            keys(policy, ["balance"], ["total_limit"])
            field = name(policy["balance"])
            need(field in self.fields and field != self.key and self.domains[field].lo >= 0,
                 "Ledger requires a nonnegative balance field distinct from the key", "schema")
            self.balance = field
            self.balance_index = list(self.fields).index(field)
            if "total_limit" in policy:
                limit = policy["total_limit"]
                need(type(limit) is int and limit >= 0, "Invalid total limit", "schema")
                self.total_limit = limit
        env, facts = self.symbolic()
        state = solver(facts).check()
        need(state == z3.sat, "Table schema unsatisfiable or inconclusive",
             "schema", solver_status=str(state))
        # The generated expressions contain only positional reads, numbers and operators.
        self.predicates = [compile(expression(c, env, True).code, "<check>", "eval")
                           for c in self.checks]

    def symbolic(self):
        env = {k: Term(z3.Int("row." + k), d.unit, f"r[{i}]")
               for i, (k, d) in enumerate(self.domains.items())}
        facts = [self.domains[k].test(t).expr for k, t in env.items()]
        facts += [expression(c, env, True).expr for c in self.checks]
        return env, facts

    def validate(self, raw):
        need(type(raw) is dict and raw.keys() == self.fields.keys(),
             "Input fields must match table", "shape", expected=list(self.fields))
        r = tuple(raw[k] for k in self.fields)
        for (k, d), x in zip(self.domains.items(), r):
            need(d.accepts(x), "Input outside declared type", "input", field=k,
                 expected=self.fields[k])
        for c, compiled in zip(self.checks, self.predicates):
            need(eval(compiled, {"__builtins__": {}}, {"r": r}),
                 "Input violates a row constraint", "input", condition=c)
        return r


class Schema:
    def __init__(self, spec):
        keys(spec, ["types", "tables"])
        self.domains = {}
        for k, v in mapping(spec["types"]).items():
            keys(v, ["unit"], ["min", "max"])
            lo, hi = v.get("min", MIN), v.get("max", MAX)
            need(type(lo) is type(hi) is int and MIN <= lo <= hi <= MAX, "Invalid interval")
            self.domains[k] = Domain(name(v["unit"]), lo, hi)
        self.tables = {k: Table(v, self.domains) for k, v in mapping(spec["tables"]).items()}
        need(self.tables, "No tables defined")
