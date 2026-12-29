"""Two executions of a closed transfer program over arbitrary legal ledger rows."""
from __future__ import annotations

import ast
from time import perf_counter_ns

import z3

from .migration import certify
from .model import MAX, Term, expression, row, row_laws, solver


def buffer_candidate(table, field, reserve):
    """Recognize the threshold IR. Equivalence to the real program is proved later."""
    env, _ = table.symbolic()
    available = env[field].expr - (env[reserve].expr if reserve else 0)
    offset = 0
    for text in table.checks:
        cmp = ast.parse(text, mode="eval").body
        if not isinstance(cmp.ops[0], ast.GtE):
            continue
        test = expression(text, env, True).expr
        diff = test.arg(0) - test.arg(1)
        delta = z3.simplify(available - (diff if z3.is_ge(test) else -diff))
        if z3.is_int_value(delta) and offset < delta.as_long() <= MAX:
            offset = delta.as_long()
    return offset


# First transfer always goes from 0 to 1. Indices identify distinct symbolic rows.
PATTERNS = {"disjoint": (2, 3), "same_destination": (2, 1), "same_source": (0, 2),
            "forward": (1, 2), "backward": (2, 0), "same_pair": (0, 1), "opposite": (1, 0)}


def pattern(a, b, c, d):
    if a == c:
        return "same_pair" if b == d else "same_source"
    if b == c:
        return "opposite" if a == d else "forward"
    if b == d:
        return "same_destination"
    return "backward" if a == d else "disjoint"


def prove(facts, violation, witness):
    """Never turn an empty domain, solver timeout or SAT answer into permission."""
    s = solver(facts)
    state = s.check()
    if state != z3.sat:
        return {"status": "unreachable" if state == z3.unsat else "unknown"}
    result = s.check(violation)
    if result == z3.sat:
        m = s.model()
        return {"status": "counterexample",
                "values": {k: m.eval(v, model_completion=True).as_long() for k, v in witness.items()}}
    return {"status": "proved" if result == z3.unsat else "unknown"}


def compile_parallel(table, amount, env, guards, effects):
    # Use exactly the expressions that generated the kernel (including proved guards).
    start = perf_counter_ns()
    field = table.balance
    unit = table.domains[field].unit
    rows = [row(table, f"p{i}", "") for i in range(4)]
    ids = [r[table.key].expr for r in rows]
    initial = [r[field].expr for r in rows]
    a, b = z3.Ints("amtA amtB")
    rest = z3.Int("untouched")
    # Optional candidate for a sufficient spending budget. Its *name* confers no
    # authority: the implication below must hold for this schema and this plan.
    reserve = "held" if ("held" in table.fields and table.domains["held"].unit == unit
                         and field != "held") else None
    for law in table.checks:
        cmp = ast.parse(law, mode="eval").body
        left, right = cmp.left, cmp.comparators[0]
        if isinstance(cmp.ops[0], ast.GtE):
            left, right = right, left
        elif not isinstance(cmp.ops[0], ast.LtE):
            continue
        if (isinstance(left, ast.Name) and isinstance(right, ast.Name) and right.id == field
                and left.id != field and table.domains[left.id].lo >= 0):
            reserve = left.id
            break
    buffer = buffer_candidate(table, field, reserve)
    floor = (rows[0][reserve].expr if reserve else z3.IntVal(0)) + buffer
    outcome = z3.IntVal(-1)  # success, or first failing guard in program order
    for i in reversed(range(len(guards))):
        outcome = z3.If(guards[i].expr, outcome, i)

    def facts(n):
        pre = [z3.Distinct(*ids[:n]), rest >= 0, amount.test(Term(a, unit, "")).expr]
        for r in rows[:n]:
            pre += row_laws(table, r)
        if table.total_limit is not None:
            pre.append(sum(initial[:n]) + rest <= table.total_limit)
        return pre

    def step(state, pair, value):
        i, j = pair
        bindings = [(env["amount"].expr, value)]
        for tag, idx in (("src", i), ("dst", j)):
            for k, v in rows[idx].items():
                bindings.append((env[tag+"_"+k].expr, state[idx] if k == field else v.expr))
        result = z3.substitute(outcome, *bindings)
        after = list(state)
        for idx, effect in zip((i, j), effects):
            after[idx] = z3.If(result == -1, z3.substitute(effect.expr, *bindings), state[idx])
        return result, after

    # Pairwise commutation alone does not authorize reusing a stale absolute
    # assignment. Prove that an arbitrary legal replacement of the destination
    # leaves the first failing guard unchanged, keeping the source fixed.
    first = (0, 1)
    live = z3.Int("liveCredit")
    current = rows[1] | {field: Term(live, unit, "")}
    same_source = facts(2) + row_laws(table, current) + [live <= initial[1] + rest]
    decision, _ = step(initial, first, a)
    new_decision, _ = step([initial[0], live], first, a)
    sample = {"balance": initial[0], "floor": floor, "destination": initial[1], "amount": a}
    stable = prove(same_source, decision != new_decision,
                   sample | {"live_destination": live, "old_result": decision, "new_result": new_decision})
    funded = prove(facts(2) + [initial[0] - floor >= a], decision != -1, sample | {"result": decision})

    # A native executable must also reproduce the precise rejection site.
    # No reliance on the guard text, column spelling or a sampled input.
    insufficient = solver(facts(2) + [initial[0] - floor < a])
    rejection = (insufficient.model().eval(decision).as_long()
                 if insufficient.check() == z3.sat else 0)
    if rejection < 0:
        rejection = 0
    rule = prove(facts(2), decision != z3.If(initial[0] - floor >= a, -1, rejection),
                 sample | {"result": decision})
    rule["rejection_site"] = rejection
    rule["buffer"] = buffer

    cases = {}
    for label, second in PATTERNS.items():
        n = max(second + first) + 1
        pre = facts(n) + [amount.test(Term(b, unit, "")).expr]
        before = initial[:n]
        a1, left = step(before, first, a)
        b2, ab = step(left, second, b)
        b1, right = step(before, second, b)
        a2, ba = step(right, first, a)
        collision = z3.Or(*(ids[i] == ids[j] for i in first for j in second))
        difference = z3.Or(a1 != a2, b1 != b2, *(x != y for x, y in zip(ab, ba)))
        values = {"amount_A": a, "amount_B": b, "AB_A": a1, "AB_B": b2, "BA_A": a2, "BA_B": b1}
        for i in range(n):
            values.update({f"row{i}.{k}": v.expr for k, v in rows[i].items()})
            values.update({f"AB_{i}": ab[i], f"BA_{i}": ba[i]})
        item = {"keys": [list(first), list(second)],
                "independent": prove(pre, collision, {})["status"] == "proved",
                "commutes": prove(pre, difference, values)}
        if label in ("same_source", "same_pair"):
            item["funded"] = prove(pre + [initial[0] - floor >= a+b],
                                   z3.Or(difference, a1 != -1, b1 != -1), values)
        cases[label] = item

    # All permissions are positive certificates. No inference from a failed proof.
    solo = cases["disjoint"]
    permissions = {
        "independent": solo["independent"] and solo["commutes"]["status"] == "proved",
        "credit": (stable["status"] == "proved" and
                   cases["same_destination"]["commutes"]["status"] == "proved"),
        "budget": (funded["status"] == "proved" and
                   cases["same_source"]["funded"]["status"] == "proved"),
        "same_pair": cases["same_pair"]["funded"]["status"] == "proved",
    }
    migration = certify(prove, facts, ids, initial[:2], step, a)
    return {"migration": migration, "cases": cases, "native_rule": rule, "destination_stable": stable, "funded_succeeds": funded,
            "floor": reserve, "permissions": permissions, "compile_ns": perf_counter_ns() - start}
