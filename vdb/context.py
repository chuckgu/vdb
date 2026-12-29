"""Purpose constraints over a finite ontology. This is not authentication.

The host binds the principal, task, logical day and optional active report.
No role or rule is accepted from the natural language request.
"""
from __future__ import annotations

from copy import deepcopy

from .ambiguity import digest, phrase
from .compiler import Plan
from .context_graph import ContextGraph, dependencies, labels, proof_key, remove_plans
from .ledger import serialized
from .model import MAX, keys, mapping, name, need, strings


def day(x):
    need(type(x) is int and 1 <= x <= MAX, "Invalid business day", "context")
    return x


def active(rule, at):
    start, end = rule["valid"]
    return start <= at < end


def same_query(intent, slots):
    return {k: v for k, v in intent.items() if k != "goal"} == slots


def approval_covers(item, policies, at):
    """An explicit transport proof replaces the old same-policy-period test."""
    if "windows" in item:
        return any(lo <= at < hi for lo, hi in item["windows"])
    return all(active(p, item["context"]["day"]) == active(p, at) for p in policies)


class Context:
    def __init__(self, w, spec, *, updating=False, previous=None):
        keys(spec, ["roles", "users", "policies", "reports", "history"], ["revision", "stamps"])
        self.spec = spec
        self.revision = spec.get("revision", 1)
        stamps = spec.get("stamps", {})
        need(type(self.revision) is int and self.revision > 0 and type(stamps) is dict and
             all(type(k) is str and type(v) is int and 1 <= v <= self.revision
                 for k,v in stamps.items()), "Invalid context revision", "context")
        self.checked = set()
        need(w.language, "Context needs request vocabulary", "context")
        self.lang = w.language
        self.roles = mapping(spec["roles"])
        self.users = mapping(spec["users"])
        self.policies = mapping(spec["policies"])
        self.reports = mapping(spec["reports"])
        self.history = mapping(spec["history"])
        self.proofs = {}

        def readings(topic, goals):
            need(type(topic) is str and self.lang.canonical.get(topic) == topic
                 and strings(goals) and len(set(goals)) == len(goals)
                 and set(goals) <= set(self.lang.topics[topic][0]),
                 "Goals outside the declared business topic", "context", topic=topic)

        def check_roles(row):
            org = name(row["organization"])
            roles = strings(row.get("roles", []))
            need(len(set(roles)) == len(roles) and all(
                r in self.roles and self.roles[r]["organization"] == org for r in roles),
                "Unknown or cross-organization role", "context")

        for role in self.roles.values():
            keys(role, ["organization", "defaults"])
            name(role["organization"])
            need(type(role["defaults"]) is dict, "Expected role defaults", "context")
            for topic, goals in role["defaults"].items():
                readings(topic, goals)
        for user in self.users.values():
            keys(user, ["organization", "roles"])
            check_roles(user)
        for kind, rows in (("policy", self.policies), ("report", self.reports)):
            for label, row in rows.items():
                required = ["goals", "mode"] if kind == "policy" else ["intent", "query"]
                keys(row, ["organization", "valid", "topic", *required], ["roles"])
                check_roles(row)
                span = row["valid"]
                need(type(span) is list and len(span) == 2 and day(span[0]) < day(span[1]),
                     "Invalid validity interval", "context")
                if kind == "policy":
                    need(row["mode"] in ("required", "default"), "Invalid policy mode", "context")
                    readings(row["topic"], row["goals"])
                else:
                    intent = mapping(row["intent"])
                    readings(row["topic"], [name(intent.get("goal"))])
                    if previous and label in previous.reports and (
                            proof_key(row) == proof_key(previous.reports[label])):
                        self.proofs[label] = previous.proofs[label]
                        continue
                    self.checked.add(label)
                    contract = w.goals[intent["goal"]].resolve(w, intent)
                    # A report title or an unverified query cannot bind the goal.
                    query = row["query"]
                    plan = Plan(w.schema, {}, query, strict=True, workflow=w)
                    self.proofs[label] = contract.verify(query, plan)
        if updating:
            # The patch API cannot edit history. It carries forward only the
            # already checked entries that survive graph invalidation.
            return
        for item in self.history.values():
            keys(item, ["text", "month", "context", "intent", "expires", "reuse", "version"], ["windows"])
            ctx = item["context"]
            self._shape(ctx)
            need(type(item["reuse"]) is bool and day(ctx["day"]) < day(item["expires"])
                 and type(item["version"]) is str, "Invalid query history", "context")
            if "windows" in item:
                start = ctx["day"]
                need(item["reuse"] and type(item["windows"]) is list and item["windows"],
                     "Invalid approval windows", "context")
                for window in item["windows"]:
                    need(type(window) is list and len(window) == 2 and
                         start <= day(window[0]) < day(window[1]) <= item["expires"],
                         "Overlapping or out-of-range approval", "context")
                    start = window[1]
            if item["version"] == self.lang.version:
                self.validate(ctx)
                goals, slots, _, missing, _ = self.lang.parse(phrase(item["text"]), item["month"])
                intent = mapping(item["intent"])
                need(not missing and intent.get("goal") in goals and same_query(intent, slots),
                     "Stored intent does not match its request", "context")
                w.goals[intent["goal"]].resolve(w, intent)
        self.graph = ContextGraph()
        self.graph.connect(self)

    def question_basis(self, evidence):
        # The global version remains useful for storage validation, but should
        # not reject a pending reply when only another team changes a rule.
        ctx = evidence["binding"]
        stamps = self.spec.get("stamps", {})
        sources = dependencies(self.spec, ctx, evidence["topic"])
        trace = {k:v for k,v in evidence.items() if k != "version"}
        return [trace, {k:stamps.get(k, 0) for k in sources},
                self.reports.get(ctx.get("report"))]

    @staticmethod
    def _shape(ctx):
        keys(ctx, ["user", "task", "day"], ["report"])
        name(ctx["user"])
        name(ctx["task"])
        day(ctx["day"])
        if "report" in ctx:
            name(ctx["report"])

    @staticmethod
    def _matches(rule, user):
        return (user["organization"] == rule["organization"] and
                (not rule.get("roles") or bool(set(rule["roles"]) & set(user["roles"]))))

    def validate(self, ctx):
        need(ctx is not None, "A trusted user context is required", "context")
        self._shape(ctx)
        user = self.users.get(ctx["user"])
        need(user, "Unknown user", "context")
        if "report" in ctx:
            report = self.reports.get(ctx["report"])
            need(report and self._matches(report, user), "Report unavailable", "context")

    def narrow(self, ctx, topic, original, slots, *, use_history=True):
        """Conjoin all hard clauses. Apply soft clauses as a consistent set or
        discard the entire set. Only the subsequent result proof can skip a question.
        """
        user, at = self.users[ctx["user"]], ctx["day"]
        trace = dict(binding=ctx, organization=user["organization"], roles=user["roles"],
                     topic=topic, original=original, version=self.lang.version, evidence=[])
        facts = trace["evidence"]

        def add(kind, label, goals, mode="default", state="applied", **info):
            facts.append(dict(kind=kind, id=label, goals=goals, mode=mode, state=state, **info))

        for role in user["roles"]:
            defaults = self.roles[role]["defaults"]
            if topic in defaults:
                add("role", role, defaults[topic])
        policies = {k: p for k, p in self.policies.items()
                    if p["topic"] == topic and self._matches(p, user)}
        for key, p in policies.items():
            add("policy", key, p["goals"], p["mode"], "applied" if active(p, at) else "inactive",
                valid=p["valid"])
        if "report" in ctx:
            label = ctx["report"]
            report = self.reports[label]
            intent = report["intent"]
            if not active(report, at):
                trace["blocked"] = "expired_report"
            elif report["topic"] != topic or not same_query(intent, slots):
                trace["blocked"] = "report_scope"
            add("report", label, [intent["goal"]], "required", trace.get("blocked", "applied"),
                valid=report["valid"], proof=self.proofs[label])

        for key, h in (self.history.items() if use_history else ()):
            old = h["context"]
            if any(old.get(k) != ctx.get(k) for k in ("user", "task", "report")):
                continue
            if h["version"] == "invalidated":
                continue
            if h["version"] != self.lang.version:
                add("history", key, [], state="changed_definition")
                continue
            prior, _, _, _, noun = self.lang.parse(phrase(h["text"]), h["month"])
            if noun != topic:
                continue
            if not h["reuse"]:
                state = "observation"
            elif not old["day"] <= at < h["expires"]:
                state = "inactive"
            elif prior != original or not same_query(h["intent"], slots):
                state = "other_scope"
            elif not approval_covers(h, policies.values(), at):
                state = "changed_policy"
            else:
                state = "applied"
            add("history", key, [h["intent"]["goal"]], state=state, valid=[old["day"], h["expires"]])

        allowed = set(original)
        for fact in facts:
            if fact["mode"] == "required" and fact["state"] == "applied":
                allowed.intersection_update(fact["goals"])
        if not allowed:
            trace.setdefault("blocked", "incompatible_requirements")
        if "blocked" in trace:
            return dict(trace, remaining=[])
        preferred = allowed.copy()
        defaults = [f for f in facts if f["mode"] == "default" and f["state"] == "applied"]
        for fact in defaults:
            preferred.intersection_update(fact["goals"])
        if not preferred:
            for fact in defaults:
                fact["state"] = "conflict"
            trace["fallback"] = "conflicting_defaults"
            preferred = allowed
        return dict(trace, required=[k for k in original if k in allowed],
                    remaining=[k for k in original if k in preferred])


class RequestHistory:
    """Explicit history changes are serialized and persisted with the ontology.
    They do not alter the revision of queryable business rows.
    """
    def _history(self):
        self._live(allow_empty=True)
        need(self._workflow and self._workflow.context, "No business context", "context")
        return self._workflow.context.history

    def _save_history(self, history, changes):
        c = self._workflow.context
        graph = deepcopy(c.graph)
        roots = {}
        for key in history.keys() - changes.keys():
            roots["answer:" + key] = []
            roots["observation:" + key] = []
        for key in changes.keys() - history.keys():
            roots.update(graph.answer(c, key, changes[key]))
        affected = graph.affected(roots)
        graph.remove(affected)
        previous = history.copy()
        history.clear()
        history.update(changes)
        try:
            self._persist(self._data, self._rev)
        except BaseException:
            history.clear()
            history.update(previous)
            raise
        c.graph = graph
        remove_plans(self, labels(affected, "plan"))

    @serialized
    def record_request(self, key, text, context, expires, month=None, answer=None, reuse=False):
        history = self._history()
        need(name(key) not in history, "Duplicate history entry", "exists")
        context, month, answer = deepcopy((context, month, answer))
        report = self.resolve_request(text, month, answer, context)
        need(report["status"] == "resolved", "Unresolved request", "unresolved")
        need(type(reuse) is bool and (not reuse or report["reason"] == "confirmed"),
             "Reusing a decision requires an explicit answer", "context")
        need(day(expires) > context["day"], "History has already expired", "context")
        item = dict(text=phrase(text), context=context, month=month, intent=report["intent"],
                    expires=expires, reuse=reuse, version=self._workflow.language.version)
        self._save_history(history, {**history, key: item})
        return deepcopy(dict(key=key, **item))

    @serialized
    def forget_request(self, key, user):
        history = self._history()
        need(name(key) in history and history[key]["context"]["user"] == name(user),
             "History entry unavailable", "context")
        self._save_history(history, {k: v for k, v in history.items() if k != key})
        return dict(removed=key)
