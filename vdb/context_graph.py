"""Reverse dependencies for compiled context decisions, answers and reports.

A lookup, including a lookup with no matches, is a premise. Policy indexes
are keyed by organization, topic and role. A policy move touches both indexes.
"""
from __future__ import annotations

from collections import defaultdict
from copy import copy, deepcopy
import json

from .ambiguity import digest, phrase
from .ledger import serialized
from .model import keys, mapping, need


def policy_roots(p):
    for role in p.get("roles") or ["*"]:
        yield f'lookup:{p["organization"]}:{role}:{p["topic"]}'


def dependencies(spec, ctx, topic, until=None):
    user = spec["users"][ctx["user"]]
    yield "user:" + ctx["user"]
    for role in user["roles"]:
        yield f"role:{role}:{topic}"
    for role in ["*", *user["roles"]]:
        yield f'lookup:{user["organization"]}:{role}:{topic}'
    for key, p in spec["policies"].items():
        start, stop = p["valid"]
        if (p["organization"] == user["organization"] and p["topic"] == topic
                and (not p.get("roles") or set(p["roles"]) & set(user["roles"]))
                and ctx["day"] < stop and start < (until or ctx["day"] + 1)):
            yield "policy:" + key
    if "report" in ctx:
        yield "report:" + ctx["report"]
        yield "certificate:" + ctx["report"]


def memory_key(ctx, topic, goals, slots):
    return "memory:" + digest([ctx["user"], ctx["task"], ctx.get("report"), topic, goals, slots])


def proof_key(report):
    # JSON distinguishes booleans from integer literals, unlike Python ==.
    # Projection order is observable in the plan's output tuple.
    return json.dumps([report["intent"], report["query"]], ensure_ascii=False)


def delta(before, after):
    """Return positive and negative lookup roots plus applicable time intervals."""
    roots = defaultdict(list)
    for section, prefix in (("users","user"), ("roles","role"),
                            ("policies","policy"), ("reports","report")):
        a, b = before[section], after[section]
        for key in sorted(a.keys() | b.keys()):
            old, new = a.get(key), b.get(key)
            if old == new and section != "reports":
                continue
            if section == "reports" and old == new and proof_key(old) == proof_key(new):
                continue
            if section == "roles":
                left, right = (r["defaults"] if r else {} for r in (old, new))
                for topic in left.keys() | right.keys():
                    if left.get(topic) != right.get(topic):
                        roots[f"role:{key}:{topic}"] = []
            elif section == "policies":
                for rule in (old, new):
                    if rule:
                        roots["policy:" + key].append(rule["valid"])
                        for lookup in policy_roots(rule):
                            roots[lookup].append(rule["valid"])
            else:
                roots[prefix + ":" + key] = []
                if section == "reports" and (not old or not new or proof_key(old) != proof_key(new)):
                    roots["definition:" + key] = []
    return dict(roots)


class ContextGraph:
    def __init__(self):
        self.parents, self.windows = {}, {}
        self.children = defaultdict(set)
        self.last = {}

    def link(self, node, parents, window=None):
        self.drop(node)
        self.parents[node] = set(parents)
        for parent in self.parents[node]:
            self.children[parent].add(node)
        if window:
            self.windows[node] = window

    def drop(self, node):
        for parent in self.parents.pop(node, ()):
            self.children[parent].discard(node)
            if not self.children[parent]:
                del self.children[parent]
        self.windows.pop(node, None)

    def connect(self, c):
        for key in c.reports:
            self.link("certificate:" + key, ["definition:" + key])
        for key, item in c.history.items():
            if item["version"] == c.lang.version:
                self.answer(c, key, item)

    def answer(self, c, key, item):
        ctx = item["context"]
        goals, slots, _, _, topic = c.lang.parse(phrase(item["text"]), item["month"])
        if not item["reuse"]:
            # Observations never justify a decision. They still depend on a
            # valid principal and a report that principal is allowed to use.
            deps = ["user:" + ctx["user"]]
            if "report" in ctx:
                deps.append("report:" + ctx["report"])
            self.link("observation:" + key, deps)
            return {}
        span = [ctx["day"], item["expires"]]
        self.link("answer:" + key, dependencies(c.spec, ctx, topic, item["expires"]), span)
        return {memory_key(ctx, topic, goals, slots): [span]}

    def install(self, c, label, evidence, intent):
        ctx, topic = evidence["binding"], evidence["topic"]
        slots = {k:v for k,v in intent.items() if k != "goal"}
        deps = list(dependencies(c.spec, ctx, topic))
        deps.append(memory_key(ctx, topic, evidence["original"], slots))
        deps.extend("answer:" + fact["id"] for fact in evidence["evidence"]
                    if fact["kind"] == "history" and fact["state"] in ("applied", "conflict"))
        self.link("decision:" + label, deps, [ctx["day"], ctx["day"]+1])
        self.link("plan:" + label, ["decision:" + label, "intent:" + digest(intent)])

    def affected(self, roots):
        # A recorded approval can be relevant throughout its validity window.
        # An installed decision has a single, immutable evaluation day.
        pending = []
        for root, periods in roots.items():
            if root in self.parents:
                pending.append(root)
            for child in self.children.get(root, ()):
                if periods:
                    a, b = self.windows[child]
                    if not any(lo < b and a < hi for lo, hi in periods):
                        continue
                pending.append(child)
        seen = set()
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                pending.extend(self.children.get(node, ()))
        return seen

    def remove(self, affected):
        for node in affected:
            self.drop(node)

    def explain(self, c):
        return dict(revision=c.revision, last=deepcopy(self.last),
                    roots=sorted(self.children.keys() - self.parents.keys()),
                    nodes={k:dict(premises=sorted(v), window=self.windows.get(k))
                           for k,v in sorted(self.parents.items())})


def remove_plans(db, labels):
    for label in labels:
        db._plans.pop(label, None)
        db._results.pop(label, None)


def labels(nodes, kind):
    return sorted(n.split(":",1)[1] for n in nodes if n.startswith(kind+":"))


class ContextUpdates:
    @serialized
    def update_context(self, changes, expected_version, mode="incremental", dry_run=False):
        """Replace or delete named context records in one version-checked publication."""
        from .context import Context
        self._live(allow_empty=True)
        w = self._workflow
        need(w and w.context, "No business context", "context")
        old = w.context
        need(type(expected_version) is int and expected_version == old.revision,
             "Context revision changed", "stale", actual=old.revision)
        need(mode in ("full","incremental","repair") and type(dry_run) is bool, "Invalid update options")
        keys(changes, [], ["roles","users","policies","reports"])
        spec = deepcopy(old.spec)
        for section, entries in deepcopy(changes).items():
            for key, value in mapping(entries).items():
                if value is None:
                    need(key in spec[section], "Unknown context record", "context")
                    del spec[section][key]
                else:
                    need(type(value) is dict, "Expected a complete record", "context")
                    spec[section][key] = value
        if json.dumps(spec) == json.dumps(old.spec):
            return dict(status="unchanged", revision=old.revision)
        rev = old.revision + 1
        spec["revision"] = rev
        # Validate the complete namespace and prove changed reports before
        # changing any active object. The base workflow and all goals are fixed.
        full = mode == "full"
        staged = Context(w, spec, updating=True, previous=None if full else old)
        roots = delta(old.spec, spec)
        graph = old.graph
        affected = set(graph.parents) if full else graph.affected(roots)
        rechecked = sorted(staged.checked)
        # Issued questions bind to the versions of their premises, including
        # missing policy lookups. Returning to a previous rule cannot revive them.
        stamps = spec.setdefault("stamps", {})
        for key in roots:
            stamps[key] = rev
        source = self._ontology.source
        workflow = dict(source["workflow"], context=spec)
        staged.lang = copy(old.lang)
        staged.lang.version = staged.lang.fingerprint(dict(source, workflow=workflow))
        for item in staged.history.values():
            if item["version"] == old.lang.version:
                item["version"] = staged.lang.version
        invalid, restored, repairs = affected, {}, None
        if mode == "repair":
            from .repair import transport
            invalid, restored, repairs = transport(self, old, staged, roots, affected)
        plans = labels(invalid, "plan")
        answers = labels(invalid, "answer")
        for key in answers + labels(invalid, "observation"):
            item = staged.history[key]
            item.update(version="invalidated", reuse=False)
            item.pop("windows", None)
        result = dict(mode=mode, revision=rev, roots=sorted(roots), invalidated=sorted(invalid),
                      plans=plans, answers=answers, rechecked_reports=rechecked,
                      retained_plans=len(labels(graph.parents,"plan"))-len(plans),
                      retained_answers=len(labels(graph.parents,"answer"))-len(answers),
                      retained_reports=len(staged.reports)-len(rechecked))
        if repairs is not None:
            result["repair"] = repairs
        if dry_run:
            return dict(result, status="preview")
        updated = deepcopy(graph)
        # Rebuild the incoming edges even when the executable is unchanged.
        updated.remove(affected)
        for key in rechecked:
            updated.link("certificate:"+key, ["definition:"+key])
        for key in labels(affected - invalid, "answer"):
            updated.answer(staged,key,staged.history[key])
        for label, business in restored.items():
            updated.install(staged,label,business["context"],business["intent"]["request"])
        updated.last = result
        staged.graph = updated
        # The same publication lock covers resolution, plan execution and file
        # replacement. No reader can observe new rules with old installed plans.
        original = source["workflow"]
        source["workflow"] = workflow
        try:
            self._persist(self._data, self._rev)
        except BaseException:
            source["workflow"] = original
            raise
        w.context, w.language = staged, staged.lang
        for label, business in restored.items():
            self._plans[label].business = business
        remove_plans(self, plans)
        return deepcopy(dict(result, status="published"))
