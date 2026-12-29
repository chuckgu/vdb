"""Incremental proofs over named, typed aggregate concepts.

Each immutable rule is an OR of sufficient AND clauses. A conclusion always
denotes its own predicate. Lack of support calls for evaluation, not negation.
"""
from __future__ import annotations

import ast
import heapq
from collections import Counter, defaultdict
from copy import deepcopy
from time import perf_counter_ns as now
from typing import NamedTuple

import z3

from .model import DBError, Term, expression, keys, name, need, solver, strings
from .totals import emit, total_ref


class Evidence(NamedTuple):
    truth: bool
    support: tuple
    method: str
    revision: int


def compile_clause(sources, clause, goal, env):
    """Only predicates of immediate parents enter this proof, never their current data."""
    laws = [expression(sources[p].predicate, env, True).expr for p in clause]
    s = solver(laws)
    need(s.check() == z3.sat, "Inconsistent or undecidable premises", "empty_domain",
         premises=list(clause))
    result = s.check(z3.Not(goal))
    if result == z3.sat:
        witness = {k: s.model().eval(t.expr, model_completion=True).as_long()
                   for k, t in env.items()}
        raise DBError("unproved", "Premises do not imply conclusion",
                      premises=list(clause), counterexample=witness)
    need(result == z3.unsat, "Inconclusive derivation", "unproved", premises=list(clause))
    # A failed premise alone is NOT a refutation. Prove each optional
    # one-negative clause independently and discard inconclusive cases.
    refutations = []
    for i, law in enumerate(laws):
        negated = laws[:i] + [z3.Not(law)] + laws[i+1:]
        check = solver(negated)
        if check.check() == z3.sat and check.check(goal) == z3.unsat:
            refutations.append((clause, clause[i]))
    return refutations


def signatures(node):
    """The live values always belong to the supplying base total."""
    if isinstance(node, Derived):
        return node.refs
    return {alias: node for alias in node.sums}


class Derived:
    def __init__(self, graph, fact, predicate, premises, alternatives, agent, revision):
        start = now()
        self.name, self.predicate = name(fact), predicate
        need(fact not in graph.sources, "Fact names are immutable", "exists")
        need(agent is None or (type(agent) is str and agent.strip() and len(agent) <= 128),
             "Invalid agent label", "input")
        self.agent = agent
        self.rank = len(graph.nodes)
        need(type(alternatives) is list and len(alternatives) < 16, "Expected up to 15 alternatives")
        self.paths, self.bindings = [], {}
        for raw in [premises, *alternatives]:
            path = tuple(strings(raw))
            need(1 <= len(path) <= 32 and len(set(path)) == len(path), "Invalid premise list")
            need(fact not in path, "Self-referential proof", "cycle")
            need(not any(set(other) == set(path) for other in self.paths), "Duplicate proof path")
            for p in path:
                parent = total_ref(graph.sources, p)
                for key, root in signatures(parent).items():
                    existing = graph.concepts.get(key, self.bindings.get(key))
                    need(existing is None or (existing.sums[key] == root.sums[key] and
                         existing.units[key] == root.units[key]), "Conflicting aggregate concept",
                         "concept", concept=key)
                    self.bindings.setdefault(key, root)
            self.paths.append(path)

        # A concept is bound to a physical (table, typed SUM expression).
        # Identical spellings with different meanings must never unify.
        env = {k: Term(z3.Int("concept." + k), root.units[k], "")
               for k, root in self.bindings.items()}
        goal = expression(predicate, env, True).expr
        self.refutations = []
        for path in self.paths:
            self.refutations.extend(compile_clause(graph.sources, path, goal, env))
        used = {n.id for n in ast.walk(ast.parse(predicate, mode="eval")) if isinstance(n, ast.Name)}
        need(used, "Conclusion must reference an aggregate concept")
        self.refs = {k: self.bindings[k] for k in sorted(used)}
        self.sums = {k: r.sums[k] for k, r in self.refs.items()}
        self.units = {k: r.units[k] for k, r in self.refs.items()}
        self.by_table = defaultdict(list)
        for k, spec in self.sums.items():
            self.by_table[spec["table"]].append(k)
        self.test = emit(expression(predicate, self.symbols(), True))
        self.compile_ns = now() - start
        self.initialize(graph, revision)

    def initialize(self, graph, revision):
        self.state = self.choose(graph.sources, {}, revision)
        if self.state is None:
            self.state = Evidence(self.evaluate({}), (), "scalar", revision)
        self.session = Counter()

    def symbols(self):
        return {k: Term(z3.Int("derived." + self.name + "." + k), unit, f"r[{i}]")
                for i, (k, unit) in enumerate(self.units.items())}

    @property
    def truth(self):
        return self.state.truth

    @property
    def values(self):
        return {k: root.values[k] for k, root in self.refs.items()}

    def evaluate(self, staged):
        return self.test(tuple((staged[r.name][0] if r.name in staged else r.values)[k]
                               for k, r in self.refs.items()))

    def choose(self, sources, changed, revision):
        def holds(key):
            return changed[key] if key in changed else sources[key].truth
        for path in self.paths:
            if all(map(holds, path)):
                return Evidence(True, path, "implication", revision)
        for path, negative in self.refutations:
            if all(holds(k) == (k != negative) for k in path):
                support = tuple("!" + k if k == negative else k for k in path)
                return Evidence(False, support, "refutation", revision)
        return None

    def current(self, tables, mode):
        need(mode in ("verified", "checked"), "Invalid proof mode")
        if mode == "verified":
            return self.values, self.truth, 0
        values, reads = {}, 0
        for k, root in self.refs.items():
            rows = tables[self.sums[k]["table"]]
            values[k] = sum(map(root.functions[k], rows.values()))
            reads += len(rows)
        truth = self.test(tuple(values.values()))
        need(values == self.values and truth is self.truth, "Derived evidence mismatch",
             "invariant", fact=self.name)
        return values, truth, reads

    def spec(self):
        return dict(fact=self.name, predicate=self.predicate, agent=self.agent,
                    premises=list(self.paths[0]), alternatives=[list(p) for p in self.paths[1:]])

    def explain(self):
        return self.spec() | dict(value=self.truth, support=list(self.state.support),
                   refutations=[["!" + k if k == neg else k for k in path]
                                for path, neg in self.refutations],
                   method=self.state.method, evidence_revision=self.state.revision,
                   values=self.values, units=dict(self.units), rank=self.rank,
                   compile_ns=self.compile_ns, session=dict(self.session))


class Graph:
    def __init__(self, db, saved):
        self.sources = dict(db._totals.items)
        self.nodes, self.concepts = {}, {}
        # A declared measure remains a queryable concept even when its only
        # consumer is a required base assertion with no derived children.
        ontology = getattr(db, "_ontology", None)
        if ontology:
            for k in ontology.roots:
                if k in self.sources:
                    root = self.sources[k]
                    for alias in root.sums:
                        self.concepts.setdefault(alias, root)
        self.children, self.fallback = defaultdict(set), defaultdict(set)
        self.last, self.session = {}, Counter()
        need(type(saved) is list, "Invalid proof graph", "storage")
        for spec in saved:
            keys(spec, ["fact", "predicate", "premises", "alternatives", "agent", "value"])
            args = dict(spec)
            expected = args.pop("value")
            node = self.build(db, **args)
            need(node.truth is expected, "Stored derivation disagrees with data", "storage")
            self.install(node)

    def build(self, db, fact, predicate, premises, alternatives, agent):
        need(name(fact) not in db._catalog.items, "Fact names are immutable", "exists")
        return Derived(self, fact, predicate, premises, alternatives, agent, db._rev)

    def install(self, node):
        self.nodes[node.name] = self.sources[node.name] = node
        for key, root in node.bindings.items():
            self.concepts.setdefault(key, root)
        for path in node.paths:
            for p in path:
                self.children[p].add(node.name)
        if not node.state.support:
            for k, root in node.refs.items():
                self.fallback[root.name, k].add(node.name)

    def archive(self, change, added):
        staged = change[0] if change else {}
        records = [n.spec() | {"value": staged.get(k, n.state).truth} for k, n in self.nodes.items()]
        if added:
            records.append(added.spec() | {"value": added.truth})
        return records

    def stage(self, totals, revision):
        if not self.nodes:
            return None
        start = now()
        queue, queued, changed_inputs, changed, states = [], set(), set(), {}, {}
        counts = dict(visited=0, scalar=0, inferred=0, refuted=0, carried=0, flips=0,
                         switched=0, lost=0, restored=0, root_flips=0, publications=1)

        def schedule(targets):
            for child in targets:
                if child not in queued:
                    heapq.heappush(queue, (self.nodes[child].rank, child))
                    queued.add(child)

        for key, (values, truth, *_) in totals.items():
            root = self.sources[key]
            if truth != root.truth:
                counts["root_flips"] += 1
                changed[key] = truth
                schedule(self.children.get(key, ()))
            if values is not root.values:
                for alias, value in values.items():
                    if value != root.values[alias]:
                        changed_inputs.add((key, alias))
                        schedule(self.fallback.get((key, alias), ()))

        # Ranks are append-only topological order. Every diamond is settled
        # after both branches, exactly once, against the same proposed image.
        while queue:
            _, key = heapq.heappop(queue)
            node = self.nodes[key]
            counts["visited"] += 1
            old = node.state
            state = node.choose(self.sources, changed, revision)
            if state is not None:
                if old.support == state.support:
                    continue
                counts["switched" if old.support else "restored"] += 1
                counts["inferred" if state.truth else "refuted"] += 1
            else:
                if old.support:
                    counts["lost"] += 1
                if any((r.name, k) in changed_inputs for k, r in node.refs.items()):
                    counts["scalar"] += 1
                    state = Evidence(node.evaluate(totals), (), "scalar", revision)
                else:
                    counts["carried"] += 1
                    state = Evidence(old.truth, (), "unchanged_inputs", revision)
            states[key] = state
            if state.truth != old.truth:
                counts["flips"] += 1
                changed[key] = state.truth
                schedule(self.children.get(key, ()))
        counts["untouched"] = len(self.nodes) - counts["visited"]
        return states, counts, revision, now()-start

    def publish(self, change):
        if change is None:
            return
        start = now()
        states, counts, revision, stage_ns = change
        for key, state in states.items():
            node = self.nodes[key]
            if bool(node.state.support) != bool(state.support):
                for k, r in node.refs.items():
                    ids = self.fallback[r.name, k]
                    if state.support:
                        ids.discard(key)
                    else:
                        ids.add(key)
            node.state = state
            node.session[state.method] += 1
        self.session.update(counts)
        self.last = dict(counts, revision=revision, affected=list(states))
        self.last["maintenance_ns"] = stage_ns + now()-start

    def explain(self, db):
        bases = {p for node in self.nodes.values() for path in node.paths for p in path
                 if p not in self.nodes}
        if db._ontology:
            bases.update(db._ontology.roots)
        context = db._workflow.context if db._workflow else None
        return dict(revision=db._rev, last=deepcopy(self.last), session=dict(self.session),
                    **({"context":context.graph.explain(context)} if context else {}),
                    concepts={k: dict(r.sums[k], unit=r.units[k], value=r.values[k])
                              for k, r in self.concepts.items()},
                    roots={p: dict(predicate=self.sources[p].predicate, value=self.sources[p].truth,
                                   concepts=list(self.sources[p].sums)) for p in sorted(bases)},
                    nodes={k: n.explain() for k, n in self.nodes.items()})

    def read(self, db, facts, mode):
        labels = strings(facts)
        need(labels and len(set(labels)) == len(labels), "Expected distinct proof names")
        need(mode in ("verified", "cached", "checked"), "Invalid proof mode")
        values, results, reads = {}, {}, 0
        for label in labels:
            node = total_ref(self.sources, label)
            if mode == "verified":
                results[label] = node.truth
                continue
            terms = []
            for k, r in signatures(node).items():
                if mode == "cached":
                    terms.append(r.values[k])
                else:
                    # Deduplicate identical SUMs even for the full-scan control.
                    spec = r.sums[k]
                    identity = (spec["table"], spec["expr"])
                    if identity not in values:
                        rows = db._data[spec["table"]]
                        values[identity] = sum(map(r.functions[k], rows.values()))
                        reads += len(rows)
                    terms.append(values[identity])
                    need(terms[-1] == r.values[k], "Aggregate mismatch", "invariant")
            results[label] = node.test(tuple(terms))
            need(results[label] is node.truth, "Conclusion mismatch", "invariant", fact=label)
        return dict(revision=db._rev, values=results, reads=reads,
                    evaluations=0 if mode == "verified" else len(labels))


def as_jsonld(view):
    """Export a self-contained RDF snapshot. Blank IDs are local to this DB image."""
    def ref(kind, key):
        return {"@id": "_:" + kind + "_" + key}

    doc = {"@context": {"@vocab": "urn:vdb:proof:"}, "@graph": []}
    entries = doc["@graph"]
    claims = view["roots"] | view["nodes"]
    entries.append({"@type": "Snapshot", "revision": view["revision"],
                    "assertion": [ref("fact", k) for k in claims]})
    for key, term in view["concepts"].items():
        entries.append(ref("concept", key) | {
            "@type": "SumConcept", "name": key, "table": term["table"],
            "expression": term["expr"], "unit": term["unit"],
            "amount": {"@type": "http://www.w3.org/2001/XMLSchema#integer",
                       "@value": str(term["value"])}})
    for key, claim in claims.items():
        base = key in view["roots"]
        concepts = claim["concepts"] if base else claim["values"]
        item = ref("fact", key) | {
            "@type": "BaseFact" if base else "DerivedFact", "name": key,
            "predicate": claim["predicate"], "truth": claim["value"],
            "uses": [ref("concept", alias) for alias in concepts]}
        entries.append(item)
        if base:
            continue
        if claim["agent"]:
            item["agentLabel"] = claim["agent"]
        item.update(method=claim["method"], evidenceRevision=claim["evidence_revision"])
        positive = [claim["premises"], *claim["alternatives"]]
        for i, path in enumerate(positive + claim["refutations"]):
            rule = ref("rule", f"{key}_{i}")
            entries.append(rule | {
                "@type": "Implication", "conclusion": ref("fact", key),
                "conclusionValue": i < len(positive),
                "requiresTrue": [ref("fact", p) for p in path if not p.startswith("!")],
                "requiresFalse": [ref("fact", p[1:]) for p in path if p.startswith("!")]})
            if path == claim["support"]:
                item["supportedBy"] = rule
    if "context" in view:
        context = view["context"]
        ids = {k: ref("context", str(i)) for i,k in
               enumerate([*context["roots"], *context["nodes"]])}
        entries.append({"@type":"ContextSnapshot", "revision":context["revision"],
                        "assertion":[ids[k] for k in context["nodes"]]})
        for k in context["roots"]:
            entries.append(ids[k] | {"@type":"ContextSource", "name":k})
        for k,v in context["nodes"].items():
            entries.append(ids[k] | {"@type":"ContextProof", "name":k,
                                     "dependsOn":[ids[p] for p in v["premises"]]})
    return doc
