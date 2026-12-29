"""Transport context certificates over an immutable query language and schema.

Policy implication is decided exactly over the finite topic vocabulary. A
query's extensional equality is a separate obligation discharged by the
existing relational verifier. A retained approval is never a new consent.
"""
from __future__ import annotations

from copy import deepcopy
from itertools import combinations

from .ambiguity import phrase
from .context import approval_covers, same_query
from .context_graph import dependencies, labels, proof_key
from .model import DBError, MAX


def inclusion(before, after):
    """Exact implication and countermodels for two goal predicates."""
    lost, gained = sorted(set(before) - set(after)), sorted(set(after) - set(before))
    return dict(old_implies_new=not lost, new_implies_old=not gained,
                lost=lost, gained=gained)


def relation(forward, reverse):
    if forward:
        return "equivalent" if reverse else "weakened"
    return "strengthened" if reverse else "incomparable"


def compare_choices(universe, before, after):
    """Check both directions for EVERY subset of the request vocabulary.

    Suppose g is selected only on the left. Restricting the input to {g}
    preserves that selection. On the right g is either forbidden (singleton
    witness), or suppressed by some preferred h (pair witness). Keeping h
    cannot remove g on the left because both were in the original input.
    """
    def choose(scope, q):
        return (q & scope[1]) or (q & scope[0])
    a, b = (tuple(map(set, p)) for p in (before, after))
    lost = gained = None
    for size in (1, 2):
        for subset in combinations(universe, size):
            q = set(subset)
            left, right = choose(a, q), choose(b, q)
            if left == right:
                continue
            witness = dict(input=list(subset), before=sorted(left), after=sorted(right))
            if left - right and lost is None:
                lost = witness
            if right - left and gained is None:
                gained = witness
    return dict(relation=relation(lost is None, gained is None),
                old_implies_new=lost is None, new_implies_old=gained is None,
                lost_witness=lost, gained_witness=gained)


def policies(c, user, topic):
    principal = c.users.get(user)
    return [p for p in c.policies.values() if principal and p["topic"] == topic
            and c._matches(p, principal)]


def segments(start, end, intervals):
    boundaries = sorted({start, end} | {x for span in intervals for x in span if start < x < end})
    return zip(boundaries, boundaries[1:])


def policy_proofs(old, new, roots):
    """Profiles for affected principal/topic/time cells, before any answer.
    Explicit filters and fixed report goals are restrictions of the input.
    """
    rows = []
    for user in sorted(old.users.keys() | new.users.keys()):
        binding = dict(user=user, task="policy", day=1)
        for topic in sorted(set(old.lang.canonical.values())):
            deps = set()
            for c in (old, new):
                if user in c.users:
                    deps.update(dependencies(c.spec, binding, topic, MAX+1))
            touched = sorted(deps & roots.keys())
            if not touched:
                continue
            terms = old.lang.topics[topic][0]
            intervals = [p["valid"] for c in (old, new) for p in policies(c, user, topic)]
            for start, end in segments(1, MAX+1, intervals):
                if not any(not roots[root] or any(a <= start < b for a,b in roots[root])
                           for root in touched):
                    continue
                def profile(c):
                    if user not in c.users:
                        return [], []
                    e = c.narrow(dict(binding,day=start), topic, terms, {}, use_history=False)
                    return e.get("required", []), e["remaining"]
                left, right = profile(old), profile(new)
                rows.append(dict(user=user, topic=topic, window=[start,end],
                                 required=inclusion(left[0],right[0]),
                                 choices=compare_choices(terms,left,right)))
    return rows


def repair_answer(old, new, key):
    """Prove each interval separately, never extending a prior authorization."""
    h = old.history[key]
    ctx, goal = h["context"], h["intent"]["goal"]
    case = dict(goal=goal, windows=[], checks=[])
    principal = old.users[ctx["user"]]
    replacement = new.users.get(ctx["user"])
    if (not replacement or principal["organization"] != replacement["organization"]
            or set(principal["roles"]) != set(replacement["roles"])):
        return dict(case, reason="principal_changed")
    try:
        new.validate(ctx)
    except DBError:
        return dict(case, reason="binding_unavailable")
    goals, slots, _, _, topic = old.lang.parse(phrase(h["text"]), h["month"])
    prior = policies(old,ctx["user"],topic)
    intervals = [p["valid"] for p in prior + policies(new,ctx["user"],topic)]
    intervals.extend(h.get("windows", []))
    if "report" in ctx:
        intervals.extend(c.reports[ctx["report"]]["valid"] for c in (old,new))
    for a,b in segments(ctx["day"],h["expires"],intervals):
        binding = dict(ctx, day=a)
        before, after = (c.narrow(binding,topic,goals,slots,use_history=False) for c in (old,new))
        x, y = before["remaining"], after["remaining"]
        proof = inclusion(x,y)
        if not approval_covers(h,prior,a) or goal not in x or before.get("fallback"):
            reason = "prior_not_supported"
        elif after.get("fallback"):
            reason = "conflicting_defaults"
        elif proof["old_implies_new"]:
            reason = "implication"
        elif goal in y:
            reason = "confirmed_goal_survives"
        else:
            reason = "excluded"
        ok = reason in ("implication","confirmed_goal_survives")
        case["checks"].append(dict(window=[a,b], before=x, after=y, implication=proof,
                                   reason=reason, accepted=ok))
        if ok:
            windows = case["windows"]
            if windows and windows[-1][1] == a:
                windows[-1][1] = b
            else:
                windows.append([a,b])
    return dict(case, reason="transported" if case["windows"] else "revoked")


def cached_obligation(language, info, target):
    """Only pure certificates for exactly this slice survive a context edit."""
    goal = target["goal"]
    source = info["request"]["goal"]
    slots = {k:v for k,v in target.items() if k != "goal"}
    for report, plans in language.cache.values():
        if goal not in plans or not same_query(plans[goal]["intent"], slots):
            continue
        if proof_key(plans[goal]) == proof_key(dict(intent=target,query=info["query"])):
            return "direct", deepcopy(plans[goal]["proof"])
        if source not in plans:
            continue
        for pair in report["comparisons"]:
            if {pair["left"], pair["right"]} == {source, goal} and pair["verdict"] != "unknown":
                return pair["verdict"], deepcopy(pair)
    return None, None


def repair_plan(db, new, label):
    """Return replacement metadata only. Neither the plan nor its rows are mutated."""
    plan = db._plans[label]
    business = deepcopy(plan.business)
    evidence, coverage = business["context"], business["coverage"]
    ctx, info = evidence["binding"], business["intent"]
    req = info["request"]
    slots = {k:v for k,v in req.items() if k != "goal"}
    decision = dict(goal=req["goal"], before=evidence["remaining"], derived=[], reused=[])
    try:
        new.validate(ctx)
    except DBError:
        return None, dict(decision, reason="binding_unavailable")
    if new.users[ctx["user"]]["organization"] != evidence["organization"]:
        return None, dict(decision, reason="organization_changed")
    refreshed = new.narrow(ctx, evidence["topic"], evidence["original"], slots)
    candidates = refreshed["remaining"]
    decision.update(after=candidates, implication=inclusion(decision["before"],candidates))
    if not candidates:
        return None, dict(decision, reason="blocked")
    # An automatic choice has to cover ALL surviving alternatives, even when
    # the old goal is still allowed. A changed nominal goal also needs a direct
    # contract for the new representative before it can be published.
    known = coverage["goals"]
    missing = [g for g in candidates if g not in known]
    decision["coverage"] = dict(known=list(known), new_implies_known=not missing, missing=missing)
    for goal in candidates:
        if goal in known and (goal != candidates[0] or goal in coverage["direct"]):
            decision["reused"].append(goal)
            continue
        target = dict(goal=goal, **slots)
        kind, evidence = cached_obligation(new.lang, info, target)
        if kind == "different":
            return None, dict(decision, reason="counterexample", missing=goal)
        if kind == "direct" or (kind == "equal" and goal != candidates[0]):
            if kind == "direct":
                coverage["direct"][goal] = evidence
            else:
                coverage["equalities"].append(evidence)
            if goal not in known:
                known.append(goal)
            decision["reused"].append(goal)
            continue
        try:
            contract = db._workflow.goals[goal].resolve(db._workflow, target)
            proof = contract.verify(info["query"], plan)
        except DBError as error:
            return None, dict(decision, reason="unproved", missing=goal,
                              error=error.error["code"], condition=error.error.get("condition"))
        if goal not in known:
            known.append(goal)
        coverage["direct"][goal] = proof
        decision["derived"].append(goal)
    info["request"] = dict(goal=candidates[0], **slots)
    info["proof"] = coverage["direct"][candidates[0]]
    business["context"] = deepcopy(refreshed)
    reason = "extended" if decision["derived"] else "covered"
    return business, dict(decision, reason=reason, selected=candidates[0])


def transport(db, old, staged, roots, affected):
    """Move proofs in topological order. Staging is also used for dry runs."""
    report = dict(scopes=policy_proofs(old,staged,roots), answers={}, plans={})
    invalid = set(affected)
    for key in labels(affected, "answer"):
        case = repair_answer(old, staged, key)
        report["answers"][key] = case
        if case["windows"]:
            staged.history[key]["windows"] = case["windows"]
            invalid.remove("answer:"+key)
    # Decisions must see the new, already transported answers. The caller
    # has rebased only current history, never previously revoked evidence.
    for key in labels(invalid, "answer"):
        staged.history[key].update(version="invalidated",reuse=False)
        staged.history[key].pop("windows",None)
    restored = {}
    for label in labels(affected, "plan"):
        business, proof = repair_plan(db, staged, label)
        report["plans"][label] = proof
        if business is not None:
            invalid.difference_update({"decision:"+label,"plan:"+label})
            restored[label] = business
    return invalid, restored, report
