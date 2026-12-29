"""Merge same-version business models without order-dependent winners."""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import json
from time import perf_counter_ns as now

import z3

from .evolution import check_data, compatible, plan, publish
from .model import DBError, expression, keys, need, solver
from .ontology import Declarations

DELETE = object()
MAX_PROBES = 96


def edits(old, new):
    """Rules and relationships are atomic. Existing scalar bounds are separate slots."""
    def changed(path, a, b):
        for k in sorted(a.keys() | b.keys()):
            if a.get(k, DELETE) != b.get(k, DELETE):
                yield (*path, k), b.get(k, DELETE)

    for section in ("relations", "invariants"):
        yield from changed((section,), old[section], new[section])
    for table, fields in new["concepts"].items():
        if table not in old["concepts"]:
            yield ("concepts", table), fields
        else:
            for field, domain in fields.items():
                yield from changed(("concepts", table, field), old["concepts"][table][field], domain)


def sum_laws(t, table):
    """Necessary conditions on a row count and column sums, including empty tables."""
    count = z3.Int("count."+table)
    env, _ = t.symbolic()
    terms = {k: z3.Int("sum."+table+"."+k) for k in env}
    yield count >= 0
    for k, d in t.domains.items():
        yield terms[k] >= d.lo*count
        yield terms[k] <= d.hi*count
    if t.total_limit is not None:
        yield terms[t.balance] <= t.total_limit
    zeros = [(v.expr, z3.IntVal(0)) for v in env.values()]
    sums = [(v.expr, terms[k]) for k,v in env.items()]
    for check in t.checks:
        law = expression(check, env, True).expr
        diff = law.arg(0)-law.arg(1)
        # sum(a*x + b) = a*sum(x) + b*count for any linear row expression.
        const = z3.simplify(z3.substitute(diff, *zeros))
        total = z3.substitute(diff, *sums) + (count-1)*const
        if z3.is_eq(law):
            yield total == 0
        elif z3.is_le(law):
            yield total <= 0
        elif z3.is_ge(law):
            yield total >= 0
        elif z3.is_lt(law):
            yield total <= -count
        elif z3.is_gt(law):
            yield total >= count
        # A disequality need not survive summation.


class Laws:
    """Compile types and logic with no row access and no executable plan generation."""
    def __init__(self, base, source):
        model = Declarations(source)
        compatible(base, model)
        self.model = model
        self.scopes, self.named, self.rules = {}, {}, {}
        for table, t in model.schema.tables.items():
            env, self.scopes[table] = t.symbolic()
            for k, d in t.domains.items():
                path = ("concepts", table, k)
                self.named[path+("min",)] = table, env[k].expr >= d.lo
                self.named[path+("max",)] = table, env[k].expr <= d.hi
        for label, spec in model.rows.items():
            table = spec["each"]
            env = model.schema.tables[table].symbolic()[0]
            self.rules[label] = table, "assert", expression(spec["assert"], env, True).expr
        _, refs, formulas = model.aggregate_terms()
        for label, formula in formulas.items():
            physical = [(z3.Int(k), z3.Int("sum."+v["table"]+"."+v["expr"]))
                        for k,v in refs[label].items()]
            mode = "assert" if label in model.hard else "observe"
            self.rules[label] = None, mode, z3.substitute(formula, *physical)
        self.scopes[None] = [self.rules[k][2] for k in model.hard]
        for label, (scope, kind, term) in self.rules.items():
            if kind == "assert":
                self.named["invariants", label] = scope, term
        if model.hard:
            combined = list(self.scopes[None])
            for table in {v["table"] for k in model.hard for v in refs[k].values()}:
                combined.extend(sum_laws(model.schema.tables[table], table))
            status = solver(combined).check()
            need(status == z3.sat, "Row and aggregate conditions cannot be certified",
                 "row_sum_conflict" if status == z3.unsat else "unknown")

    def counterexample(self, scope, term):
        # All scopes were independently checked for satisfiability.
        s = solver(self.scopes[scope])
        result = s.check(z3.Not(term))
        need(result != z3.unknown, "Implication was inconclusive", "unknown")
        if result == z3.sat:
            m = s.model()
            return {str(k): m[k].as_long() for k in m.decls()}
        return None

    def equivalent(self, other, label):
        a, b = self.rules[label], other.rules[label]
        # Preserve the public columns of #fact as well as its truth. Do not
        # rely on today's rows or on any other mutable rule.
        return (a[:2] == b[:2] and set(z3.z3util.get_vars(a[2])) == set(z3.z3util.get_vars(b[2]))
                and solver([]).check(a[2] != b[2]) == z3.unsat)


def diagnose(members, probe):
    """Shrink a failing candidate, then search branches missing each culprit.

    All participants of overlapping conflicts are withheld. An exhausted
    search budget never authorizes an unexamined candidate.
    """
    cache, seen, failures = {}, set(), {}
    pending = [members]

    def error(group):
        if not group:
            return None
        if group not in cache:
            if len(cache) >= MAX_PROBES:
                raise DBError("analysis_limit", "Conflict search budget exhausted")
            try:
                probe(group)
                cache[group] = None
            except DBError as exc:
                cache[group] = exc.error
        return cache[group]

    try:
        while pending:
            group = pending.pop()
            if group in seen:
                continue
            seen.add(group)
            if not error(group):
                continue
            core = group
            while True:
                for agent in core:
                    subset = tuple(a for a in core if a != agent)
                    if error(subset):
                        core = subset
                        break
                else:
                    break
            failures[core] = error(core)
            pending.extend(tuple(a for a in group if a != skip) for skip in core)
    except DBError as exc:
        return [(members, exc.error)]
    return list(failures.items())


def seed_key(data, table):
    # Strict JSON identity prevents True == 1 from smuggling an invalid row.
    try:
        return json.dumps(data.get(table, []), sort_keys=True, allow_nan=False, separators=(",", ":"))
    except (ValueError, TypeError, RecursionError):
        raise DBError("migration_data", "Expected JSON seed rows") from None


class Batch:
    optional = ("data",)

    def declaration(self, agent, proposal):
        laws = Laws(self.base, proposal["ontology"])
        return laws, dict(edits(self.source, laws.model.source))

    def adjustable(self, path, agents):
        return False

    def retry(self, group, nxt, failure):
        return False

    def result(self, group):
        return {}

    def archive(self, group):
        return None

    def __init__(self, db, proposals, version):
        self.db, self.base = db, db._ontology
        self.source = self.base.source
        self.changes, self.laws, self.data = {}, {}, {}
        self.conflicts, self.duplicates, self.unchanged = [], [], []
        self.blocked = set()
        self.original = Laws(self.base, self.source)
        by_agent = {}
        for p in proposals:
            keys(p, ["agent", "base_version", "ontology"], self.optional)
            a = p["agent"]
            need(type(a) is str and a.strip() and len(a) <= 128 and a not in by_agent,
                 "Expected one proposal per distinct agent", "agent")
            by_agent[a] = p
        for a, p in sorted(by_agent.items()):
            try:
                need(type(p["base_version"]) is int and p["base_version"] == version,
                     "Proposal has a different base version", "stale_ontology")
                laws, diff = self.declaration(a, p)
                data = p.get("data", {})
                need(type(data) is dict and all(("concepts", k) in diff for k in data),
                     "Only a new concept may have seed data", "migration_data")
                if not diff:
                    self.unchanged.append(a)
                    continue
                self.laws[a], self.changes[a], self.data[a] = laws, diff, data
            except DBError as exc:
                self.hold([a], exc.error)
        self.check_paths()

    def hold(self, agents, detail, phase="compile"):
        self.blocked.update(agents)
        self.conflicts.append(dict(phase=phase, agents=sorted(agents), detail=detail))

    def active(self):
        return tuple(sorted(self.changes.keys()-self.blocked))

    def check_paths(self):
        writers = defaultdict(list)
        for a, changes in self.changes.items():
            for path in changes:
                writers[path].append(a)
        for path, agents in sorted(writers.items()):
            if len(agents) < 2 or self.adjustable(path, agents):
                continue
            first, *rest = agents
            value = self.changes[first][path]
            reason, method = None, "identical"
            for a in rest:
                other = self.changes[a][path]
                if value != other:
                    if (path[0] == "invariants" and value is not DELETE and other is not DELETE
                            and self.laws[first].equivalent(self.laws[a], path[1])):
                        method = "equivalent"
                    else:
                        reason = "write_conflict"
                        break
                if path[0] == "concepts" and len(path) == 2:
                    try:
                        if seed_key(self.data[first], path[1]) != seed_key(self.data[a], path[1]):
                            reason = "seed_conflict"
                            break
                    except DBError:
                        reason = "seed_conflict"
                        break
            if reason:
                self.hold(agents, dict(code=reason, path=".".join(path)))
            else:
                self.duplicates.append(dict(agents=agents, path=".".join(path), method=method))

    def combine(self, group):
        model, data, seen = deepcopy(self.source), {}, set()
        for a in group:
            data.update(self.data[a])
            for path, value in self.changes[a].items():
                if path in seen:
                    continue
                seen.add(path)
                obj = model
                for k in path[:-1]:
                    obj = obj[k]
                if value is DELETE:
                    del obj[path[-1]]
                else:
                    obj[path[-1]] = value
        return model, data

    def logical(self, group):
        if len(group) == 1:
            return  # the individual declaration was already checked
        merged = Laws(self.base, self.combine(group)[0])
        touched = set().union(*(self.changes[a] for a in group))
        # Two individually harmless removals may jointly lose a guarantee
        # (for example deleting both sides of a redundant coverage rule).
        for path in sorted(touched & self.original.named.keys()):
            scope, goal = self.original.named[path]
            witness = merged.counterexample(scope, goal)
            if witness is not None and all(
                    self.laws[a].counterexample(scope, goal) is None for a in group):
                raise DBError("lost_guarantee", "Only the combined edit drops an existing guarantee",
                              path=".".join(path), witness=witness)

    def compile(self, group):
        from .engine import Database
        model, data = self.combine(group)
        nxt = Database(ontology=model)
        try:
            return nxt, plan(self.db, nxt), data
        except BaseException:
            nxt.close()
            raise

    def probe(self, group):
        nxt, _, _ = self.compile(group)
        nxt.close()

    def prepare(self):
        while group := self.active():
            issues = diagnose(group, self.logical)
            if not issues:
                try:
                    return group, *self.compile(group)
                except DBError as exc:
                    issues = diagnose(group, self.probe) or [(group, exc.error)]
            for agents, issue in issues:
                self.hold(agents, issue)
        return (), None, None, None

    def data_owners(self, group, error):
        table, issue = error.get("table"), error.get("violation", {})
        labels = set(error.get("violations", []))
        owners = set()
        for agent in group:
            for path, value in self.changes[agent].items():
                if path[0] == "invariants" and value is not DELETE:
                    if path[1] in labels or (table and value.get("each") == table
                            and value["assert"] == issue.get("condition")):
                        owners.add(agent)
                if path[0] == "concepts" and path[1] == table:
                    if len(path) == 2 or path[2] == issue.get("field"):
                        owners.add(agent)
        # If attribution is uncertain, never pick an arbitrary winner.
        return owners or group


def merge(db, proposals, expected_version, *, planning=False, dry_run=False, batch_type=Batch):
    need(not db._workflow,"Workflow contracts are fixed","sealed")
    db._live()
    need(db._ontology is not None, "Expected an ontology database", "source")
    version = len(db._epochs)+1
    need(type(expected_version) is int and expected_version == version,
         "Ontology version changed", "stale_ontology", actual=version)
    need(type(proposals) is list and proposals and type(dry_run) is bool,
         "Expected a nonempty proposal list and boolean dry_run")
    start = now()
    batch = batch_type(db, deepcopy(proposals), version)
    batch.planning = planning
    attempts, work = [], Counter()
    validation_ns, applied, candidate = 0, False, None
    while True:
        group, nxt, report, data = batch.prepare()
        if not group:
            break
        with nxt:
            if not planning:
                failure = None
                try:
                    check_data(db, nxt, report, data, "incremental")
                except DBError as exc:
                    failure = {k:v for k,v in exc.error.items() if k != "report"}
                work.update(report["work"])
                validation_ns += report["validation_ns"]
                attempts.append(dict(agents=list(group), work=report["work"],
                                     validation_ns=report["validation_ns"], error=failure))
                if failure:
                    if not batch.retry(group, nxt, failure):
                        batch.hold(batch.data_owners(group, failure), failure, "data")
                    continue
            candidate = deepcopy(nxt._ontology.source)
            if not planning and not dry_run:
                publish(db, nxt, report, agents=group, resolution=batch.archive(group))
                applied = True
                report.update(applied=True, version=version+1, revision=db._rev)
            break
    coalesced = []
    for item in batch.duplicates:
        active = sorted(set(item["agents"]) & set(group))
        if len(active) > 1:
            coalesced.append(dict(item, agents=active))
    return dict(base_version=version, version=len(db._epochs)+1, revision=db._rev,
                planning=planning, applied=applied, selected=list(group),
                withheld=sorted(batch.blocked), unchanged=batch.unchanged,
                conflicts=batch.conflicts, coalesced=coalesced,
                changes={a:sorted(".".join(p) for p in c) for a,c in batch.changes.items()},
                candidate=candidate, report=report, attempts=attempts, work=dict(work),
                validation_ns=validation_ns, elapsed_ns=now()-start, **batch.result(group))
