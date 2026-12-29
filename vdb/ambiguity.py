"""Controlled Korean requests -> typed readings -> provable result classes."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
import re

from .ledger import serialized
from .model import DBError, keys, mapping, name, need, strings
from .witness import prefixes


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def phrase(text):
    need(type(text) is str and 0 < len(text) <= 256 and text.strip(),
         "Expected a nonempty phrase", "language")
    return " ".join(text.split())


def select(terms, text, suffix=False):
    for word in terms:
        if text == word or (text.endswith(" " + word) if suffix else text.startswith(word + " ")):
            return word
    return None


class Language:
    """The grammar consumes the whole request. Unknown modifiers never disappear."""
    @staticmethod
    def fingerprint(source):
        # Only the applicable user's evidence belongs in a question token.
        definitions = deepcopy(source)
        config = definitions["workflow"].get("context")
        if type(config) is dict:
            config.pop("history", None)
        return digest(definitions)

    def __init__(self, w, spec, source):
        keys(spec, ["labels", "topics", "qualifiers", "groups", "scopes"], ["paths"])
        self.version = self.fingerprint(source)
        core = dict(source["workflow"])
        core.pop("context", None)
        self.core = digest(dict(source, workflow=core))
        self.labels = {k: phrase(v) for k, v in mapping(spec["labels"]).items()}
        need(self.labels.keys() <= w.goals.keys() and
             len(set(self.labels.values())) == len(self.labels), "Unknown or duplicate reading", "language")
        self.topics, self.modifiers, self.canonical = {}, {}, {}
        def readings(items):
            need(0 < len(strings(items)) <= 12 and len(set(items)) == len(items)
                 and set(items) <= self.labels.keys(), "Invalid readings", "language")
            return items
        def register(words, key, value):
            term = phrase(key)
            need(term not in words, "Duplicate phrase", "language", phrase=term)
            words[term] = value
        need(type(spec["topics"]) is list and spec["topics"], "Expected topics", "language")
        for topic in spec["topics"]:
            keys(topic, ["terms", "goals", "question"])
            need(strings(topic["terms"]), "Missing topic", "language")
            for word in topic["terms"]:
                register(self.topics, word, (readings(topic["goals"]), phrase(topic["question"])))
                self.canonical[phrase(word)] = phrase(topic["terms"][0])
        dims = {k for g in w.goals.values() for k in g.dims}
        for kind in ("qualifiers", "groups", "scopes"):
            need(type(spec[kind]) is dict, "Expected a phrase map", "language")
            for word, value in spec[kind].items():
                if kind == "qualifiers":
                    readings(value)
                else:
                    need(name(value) in dims, "Unknown dimension", "language")
                register(self.modifiers, word, (kind, value))
        self.nouns = sorted(self.topics, key=len, reverse=True)
        self.cues = sorted(self.modifiers, key=len, reverse=True)
        self.paths = prefixes(w, spec.get("paths", []))
        self.cache = OrderedDict()

    def parse(self, text, month):
        text = re.sub(r"(?:(?:을|를)?\s*(?:보여\s*줘|알려\s*줘|보여\s*주세요|알려\s*주세요|조회해\s*줘))?[?.!]*$", "", text).strip()
        noun = select(self.nouns, text, suffix=True)
        need(noun, "Unknown business topic or unconsumed ending", "unsupported")
        goals, question = self.topics[noun]
        rest = text[:-len(noun)].strip()
        by, scope, period, time_seen, relative = [], {}, None, False, False
        while rest:
            window = re.match(r"([0-9]+)일부터\s*([0-9]+)일까지(?= |$)", rest)
            when = select(["이번 달", "이번달", "전체 기간"], rest)
            if window or when:
                need(not time_seen, "Conflicting periods", "conflict")
                time_seen = True
                if window:
                    period = [int(window[1]), int(window[2]) + 1]
                    rest = rest[window.end():].strip()
                else:
                    if when != "전체 기간":
                        relative, period = True, month
                    rest = rest[len(when):].strip()
                continue
            cue = select(self.cues, rest)
            need(cue, "Unrecognized modifier", "unsupported", remaining=rest)
            kind, value = self.modifiers[cue]
            rest = rest[len(cue):].strip()
            if kind == "qualifiers":
                goals = [k for k in goals if k in value]
                need(goals, "Incompatible business criteria", "conflict", phrase=cue)
            elif kind == "groups":
                need(value not in by, "Repeated grouping", "conflict")
                by.append(value)
            else:
                raw, _, rest = rest.partition(" ")
                need(re.fullmatch("[0-9]+", raw) and value not in scope,
                     "Expected one numeric identifier per scope", "input", dimension=value)
                scope[value] = int(raw)
        need(month is None or relative, "Unused month context", "conflict")
        if period is not None:
            need(type(period) is list and len(period) == 2 and
                 all(type(x) is int for x in period) and 1 <= period[0] < period[1] <= 1 << 63,
                 "Expected positive logical days [start,end)", "input")
        slots = {}
        if period is not None:
            slots["period"] = period
        if by:
            slots["by"] = by
        if scope:
            slots["scope"] = scope
        return goals, slots, question, relative and period is None, self.canonical[noun]


def equality(w, candidates, plans, a, b):
    # Try both orientations. A unique reverse FK proof can be directional.
    # Always build a fresh universe because join alignment adds local facts.
    for target, query in ((a, b), (b, a)):
        try:
            contract = w.goals[target].resolve(w, candidates[target])
            plan, report = plans[query]
            proof = contract.verify(report["query"], plan)
            return dict(left=target, right=query, verdict="equal", proof=proof)
        except DBError:
            # A mismatch over the abstract row domain is NOT a reachable DB.
            pass
    return None


def analyze(db, lang, goals, slots):
    w = db._workflow
    candidates = {k: dict(goal=k, **slots) for k in goals}
    plans = {k: db._intent_plan(v, None) for k, v in candidates.items()}
    types = {tuple((k, v.unit) for k, v in plan.output.items()) for plan, _ in plans.values()}
    need(len(types) == 1, "Incompatible output units or dimensions", "language")
    comparisons = []
    classes = {k: k for k in goals}
    for a, b in combinations(goals, 2):
        if classes[a] == classes[b]:
            continue
        proof = equality(w, candidates, plans, a, b)
        if proof:
            comparisons.append(proof)
            keep, drop = classes[a], classes[b]
            classes = {k: keep if v == drop else v for k, v in classes.items()}
    groups = [[k for k in goals if classes[k] == rep] for rep in dict.fromkeys(classes.values())]
    if len(groups) > 1:
        contracts = {g[0]: w.goals[g[0]].resolve(w, candidates[g[0]]) for g in groups}
        for a, b in combinations(contracts, 2):
            for prefix in lang.paths:
                trace = prefix.distinguish(contracts[a], contracts[b], [*slots.get("by", []), "value"])
                if trace:
                    comparisons.append(dict(left=a, right=b, verdict="different", witness=trace))
                    break
            else:
                comparisons.append(dict(left=a, right=b, verdict="unknown"))
    return dict(candidates=[dict(intent=v, label=lang.labels[k]) for k, v in candidates.items()],
                classes=groups, comparisons=comparisons), {k: r for k, (_, r) in plans.items()}


class Requests:
    @serialized
    def resolve_request(self, text, month=None, answer=None, context=None):
        """Preview the ambiguity decision without reading data or installing plans."""
        self._live(allow_empty=True)
        w = self._workflow
        need(w and w.language, "No request vocabulary", "language")
        lang = w.language
        text = phrase(text)
        goals, slots, question, missing, topic = lang.parse(text, deepcopy(month))
        context = deepcopy(context)
        if w.context:
            w.context.validate(context)
        else:
            need(context is None, "Context is not configured", "context")
        evidence = None
        if w.context and not missing:
            evidence = w.context.narrow(context, topic, goals, slots)
            goals = evidence["remaining"]
            if not goals:
                need(answer is None, "No permissible answer", "answer")
                return deepcopy(dict(status="blocked", context=evidence))
        for k in goals:
            goal = w.goals[k]
            dims = set(slots.get("by", ())) | slots.get("scope", {}).keys()
            need(dims <= set(goal.dims) and (goal.time or not (missing or "period" in slots)),
                 "Unsupported dimension or time basis", "intent", goal=k)
        if missing:
            need(answer is None, "Resolve the period first", "answer")
            return dict(status="needs_context", field="month",
                        question="이번 달에 해당하는 시작일과 다음 달 시작일은 언제인가요?")
        cache_key = digest([goals, slots])
        if cache_key not in lang.cache:
            lang.cache[cache_key] = analyze(self, lang, goals, slots)
            if len(lang.cache) > 128:
                lang.cache.popitem(last=False)
        lang.cache.move_to_end(cache_key)
        report, plans = lang.cache[cache_key]
        if evidence:
            report = dict(report, context=evidence)
        groups = report["classes"]
        if any(c["verdict"] == "unknown" for c in report["comparisons"]):
            need(answer is None, "Comparison remains unproved", "answer")
            return deepcopy(dict(report, status="unproved"))
        if len(groups) == 1:
            need(answer is None, "No clarification pending", "answer")
            chosen = goals[0]
            reason = "unique" if len(goals) == 1 else "equivalent"
            if evidence and goals != evidence["original"]:
                reason = "context"
        else:
            binding = [lang.core, text, slots, groups]
            if evidence:
                binding.append(w.context.question_basis(evidence))
            token = digest(binding)
            if answer is None:
                choices = [dict(label=" / ".join(lang.labels[k] for k in group),
                                answer=dict(question_id=token, goal=group[0])) for group in groups]
                return deepcopy(dict(report, status="clarify", question=question, choices=choices))
            keys(answer, ["question_id", "goal"])
            chosen = answer["goal"]
            need(answer["question_id"] == token and chosen in [g[0] for g in groups],
                 "Answer does not match the current question", "answer")
            reason = "confirmed"
        return deepcopy({**report, **plans[chosen], "reason": reason, "status": "resolved"})

    @serialized
    def prepare_request(self, plan, text, month=None, answer=None, context=None):
        report = self.resolve_request(text, month, answer, context)
        need(report["status"] == "resolved", "Request is not resolved", "unresolved", report=report)
        self.prepare_intent(plan, report["intent"])
        if "context" in report:
            business = self._plans[plan].business
            business["context"] = deepcopy(report["context"])
            # Only the chosen equivalence class is covered. The user's other
            # choices, and one-off replies as preferences, are not premises.
            goal = report["intent"]["goal"]
            covered = next(group for group in report["classes"] if goal in group)
            business["coverage"] = deepcopy(dict(
                goals=covered, direct={goal:business["intent"]["proof"]},
                equalities=[c for c in report["comparisons"]
                            if c["verdict"] == "equal" and c["left"] in covered]))
            c = self._workflow.context
            c.graph.install(c, plan, report["context"], report["intent"])
        return report
