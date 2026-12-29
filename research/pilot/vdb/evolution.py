"""Check a proposed ontology against a single, locked revision before publishing it."""
from __future__ import annotations

from time import perf_counter_ns as now

import z3

from .facts import Fact
from .model import DBError, Term, expression, keys, need, solver
from .ontology import Ontology
from .proofs import Evidence, Graph
from .scheduler import Window


def compatible(old, new):
    """Stable tuple positions, physical meanings and transfer identities are the frame."""
    for name, t in old.schema.tables.items():
        u = new.schema.tables.get(name)
        need(u and list(t.fields.items()) == list(u.fields.items()) and
             old.links.get(name) == new.links.get(name) and t.balance == u.balance and
             all(t.domains[f].unit == u.domains[f].unit for f in t.fields),
             "Existing columns, units, keys, references and ledger kind must be preserved",
             "incompatible", table=name)
    need(old.moves.items() <= new.moves.items(), "Existing transfer identities must be preserved",
         "incompatible")


def implication(premises, goals, env):
    """Abstract counterexamples are not assertions about stored rows."""
    if not goals:
        return {"status": "proved"}
    s = solver(premises)
    if s.check() != z3.sat:
        return {"status": "unknown"}
    result = s.check(z3.Not(z3.And(*goals)))
    if result == z3.unsat:
        return {"status": "proved"}
    if result == z3.unknown:
        return {"status": "unknown"}
    m = s.model()
    return {"status": "counterexample", "witness": {
        k: m.eval(t.expr, model_completion=True).as_long() for k, t in env.items()}}


def compare(before, after, env):
    a = implication(before, after, env)
    b = implication(after, before, env)
    kind = {("proved", "proved"): "equivalent", ("proved", "counterexample"): "weaker",
            ("counterexample", "proved"): "stronger",
            ("counterexample", "counterexample"): "incomparable"}.get((a["status"], b["status"]), "unknown")
    return dict(relation=kind, old_implies_new=a, new_implies_old=b)


def aggregate_laws(db):
    env, laws = {}, {}
    for label in db._ontology.hard:
        node = db._proofs.sources[label]
        # Bind by physical identity, never by a possibly reused fact label.
        inputs = {}
        for alias, ref in node.sums.items():
            key = ref["table"]+"."+ref["expr"]
            inputs[alias] = env[key] = Term(z3.Int("measure."+key), node.units[alias], "")
        laws[label] = expression(node.predicate, inputs, True).expr
    return env, laws


def binding(root, alias):
    ref = root.sums[alias]
    return ref["table"], ref["expr"], root.units[alias]


def signature(node):
    return node.predicate, tuple(sorted((k, binding(node, k)) for k in node.sums))


def extensions(db, nxt):
    """Recompile registered agent definitions against the candidate, still on empty tables."""
    for label, f in db._catalog.items.items():
        need(label not in nxt._proofs.sources, "Conflicting row fact", "exists", fact=label)
        new = Fact(nxt._schema, label, f.table, f.predicate)
        # Physical inputs and the predicate are unchanged. Future optimizations
        # must use the new schema's universal truth and direction proofs.
        new.entries, new.positive = f.entries, f.positive
        nxt._catalog.items[label] = new
    for k, root in db._totals.items.items():
        if k not in db._ontology.roots:
            need(k not in nxt._proofs.sources, "Conflicting total", "exists", fact=k)
            new = nxt._totals.build(nxt, k, root.sums, root.predicate)
            nxt._totals.items[k] = nxt._proofs.sources[k] = new
    for k, node in db._proofs.nodes.items():
        if k not in db._ontology.derived:
            fresh = nxt._proofs.build(nxt, **node.spec())
            need(signature(fresh) == signature(node), "External conclusion changed meaning",
                 "incompatible", fact=k)
            nxt._proofs.install(fresh)


def plan(db, nxt):
    need(not db._workflow and not nxt._workflow,"Workflow contracts are fixed","sealed")
    old, new = db._ontology, nxt._ontology
    compatible(old, new)
    extensions(db, nxt)
    if db._schedule:
        from .schedule import Program
        active=db._schedule
        nxt._schedule=Program(nxt,active.spec,active.mode,active.stamps,active.observations,active.updates)
    if db._native:
        store = db._native
        tx = nxt._transactions.get(store.plan)
        need(tx and store.plan in old.transfers and tx.table == store.tx.table and
             tx.parallel["native_rule"]["status"] == "proved" and
             tx.floor_index == store.tx.floor_index and tx.permissions == store.tx.permissions,
             "Active native store requires a certified guard, same layout and permissions",
             "incompatible_native")
    tables = {}
    added = sorted(new.schema.tables.keys() - old.schema.tables.keys())
    for name, t in old.schema.tables.items():
        u = new.schema.tables[name]
        if t.domains == u.domains and t.checks == u.checks:
            tables[name] = dict(relation="identical", action="reuse")
            continue
        env, before = t.symbolic()
        _, after = u.symbolic()
        row = compare(before, after, env)
        row["action"] = "reuse" if row["old_implies_new"]["status"] == "proved" else "validate"
        tables[name] = row
    env1, first = aggregate_laws(db)
    env2, second = aggregate_laws(nxt)
    before, after = list(first.values()), list(second.values())
    agg = compare(before, after, env1 | env2)
    agg["entailed"] = [k for k, goal in second.items()
                       if implication(before, [goal], env1 | env2)["status"] == "proved"]
    sums = {binding(r, k) for r in db._totals.items.values() for k in r.sums}
    measures = [dict(table=t, expr=f, unit=u, action="reuse" if (t,f,u) in sums else "sum")
                for t,f,u in sorted({binding(r, k) for r in nxt._totals.items.values() for k in r.sums})]
    prev, next_ = db._proofs.sources, nxt._proofs.sources
    return dict(version=len(db._epochs)+1, revision=db._rev, added=added, tables=tables,
                **({"schedule":nxt._schedule.describe()} if nxt._schedule else {}),
                aggregate=agg, measures=measures, added_facts=sorted(next_.keys()-prev.keys()),
                removed_facts=sorted(prev.keys()-next_.keys()),
                changed_facts=sorted(k for k in prev.keys() & next_.keys()
                                     if signature(prev[k]) != signature(next_[k])),
                invalidate_plans=sorted((db._plans.keys()-old.edits.keys()) |
                                        (db._transactions.keys()-old.transfers.keys())),
                invalidate_results=sorted(db._results))


def bind_proofs(db, nxt, report, full):
    """Transport evidence by meaning. Rebuild edges and fallback subscriptions in all cases."""
    counts, graph = report["work"], report["proofs"]
    cache, prior = {}, {}
    if not full:
        for root in db._totals.items.values():
            for k in root.sums:
                cache[binding(root, k)] = root.values[k]
        prior = {signature(v): v for v in db._proofs.sources.values()}
    for step in report["measures"]:
        key = (step["table"], step["expr"], step["unit"])
        step["reads"] = 0 if key in cache else len(nxt._data[step["table"]])
        counts["sum_rows"] += step["reads"]
        counts["reused_sums"] += int(key in cache)
    for label, root in nxt._totals.items.items():
        start = now()
        root.initial_reads = 0
        for k, ref in root.sums.items():
            key = binding(root, k)
            if key not in cache:
                rows = nxt._data[ref["table"]]
                cache[key] = sum(map(root.functions[k], rows.values()))
                root.initial_reads += len(rows)
            root.values[k] = cache[key]
        old = prior.get(signature(root))
        if old is not None:
            root.truth, method = old.truth, "reuse"
        elif not full and label in report["aggregate"]["entailed"]:
            root.truth, method = True, "entailed"
        else:
            root.truth, method = root.evaluate(root.values), "scalar"
        root.base_revision = nxt._rev
        root.last = dict(method=method, revision=nxt._rev)
        root.build_ns = now()-start
        graph[label] = dict(kind="root", method=method, value=root.truth)
    nodes = nxt._proofs.nodes
    nxt._proofs = Graph(nxt, [])
    for label, node in nodes.items():
        old = prior.get(signature(node))
        state = node.choose(nxt._proofs.sources, {}, nxt._rev)
        if state is None:
            if old is None:
                state = Evidence(node.evaluate({}), (), "scalar", nxt._rev)
            else:
                state = Evidence(old.truth, (), "unchanged_inputs", nxt._rev)
        # Reuse the old evidence revision only if the complete justification
        # still denotes the same premises and the candidate actually chose it.
        previous = db._proofs.nodes.get(label)
        if not full and previous and signature(previous) == signature(node) and (
                previous.spec() == node.spec() and previous.state.support == state.support and
                previous.truth == state.truth and all(
                    signature(db._proofs.sources[p]) == signature(nxt._proofs.sources[p])
                    for path in node.paths for p in path)):
            node.state, method = previous.state, "reuse"
        else:
            node.state, method = state, state.method
        nxt._proofs.install(node)
        graph[label] = dict(kind="derived", method=method, value=node.truth,
                            support=list(node.state.support))
    counts["retained"] = sum(v["method"] in ("reuse", "unchanged_inputs") for v in graph.values())
    counts["scalar"] = sum(v["method"] == "scalar" for v in graph.values())
    nxt._ontology.require(nxt)


def validate(db, nxt, report, data, full):
    counts = report["work"]
    need(type(data) is dict and data.keys() <= set(report["added"]),
         "Initial data is accepted only for new concepts", "migration_data")
    nxt._rev = db._rev+1
    nxt._opening = db._opening.copy()
    nxt._receipts = db._receipts
    nxt._data.update(db._data)
    for table in report["added"]:
        rows = data.get(table, [])
        try:
            result = nxt._ingest(table, rows, load=True)
            counts["new_rows"] += result["rows"]
            if rows and table in nxt._ledgers:
                nxt._opening = nxt._opening_for(table, nxt._data[table])
        except DBError as e:
            e.error["table"] = table
            raise
    for table, rule in report["tables"].items():
        rows = nxt._data[table]
        if not full and rule["action"] == "reuse":
            counts["reused_rows"] += len(rows)
            continue
        t = nxt._schema.tables[table]
        for key, row in rows.items():
            counts["validated_rows"] += 1
            try:
                t.validate(dict(zip(t.fields, row)))
            except DBError as e:
                raise DBError("row_invariant", "Existing row violates proposed ontology",
                              table=table, key=key, violation=e.error) from None
    for table, rows in nxt._data.items():
        if full or table in report["added"]:
            counts["references"] += nxt._ontology.references(nxt._data, table, rows, rows.keys())
    bind_proofs(db, nxt, report, full)
    if nxt._schedule:
        nxt._schedule.validate(nxt)


def publish(db, nxt, report, agents=None, resolution=None):
    # All material that might fail validation is private. The only shared
    # dictionaries are read-only until the single publication below.
    record = dict(through=db._rev, opened=sorted(db._opening), ontology=db._ontology.source)
    if agents:
        record["next_merge_agents"] = sorted(agents)
    if resolution is not None:
        record["next_resolution"] = resolution
    nxt._epochs = db._epochs+[(record, db._ontology.schema)]
    nxt._ready = True
    nxt._windows = db._windows | {t: Window(db._mutex) for t in nxt._ledgers-db._ledgers}
    nxt._last_policy = dict(revision=nxt._rev, required=len(nxt._ontology.hard),
                            references=report["work"]["references"], operation="evolve")
    if db._path:
        nxt._path = db._path
        try:
            nxt._persist(nxt._data, nxt._rev, nxt._ledger_archive(nxt._opening))
        except BaseException:
            if nxt._closed:  # Directory fsync failed following rename.
                db.close()
            raise
    for attr in ("_ontology", "_epochs", "_spec", "_schema", "_data", "_rev", "_opening",
                 "_ledgers", "_windows", "_catalog", "_totals", "_proofs", "_plans",
                 "_transactions", "_results", "_last_policy", "_schedule"):
        setattr(db, attr, getattr(nxt, attr))
    if db._native:
        store = db._native
        store.tx = db._transactions[store.plan]
        store.guard = store.tx.sites[store.tx.parallel["native_rule"]["rejection_site"]]["condition"]
        store.lib.vdb_buffer(store.handle, store.tx.buffer)
        store.lib.vdb_revision(store.handle, db._rev)


def check_data(db, nxt, report, data, mode):
    report.update(mode=mode, applied=False, proofs={}, work=dict(
        validated_rows=0, reused_rows=0, new_rows=0, references=0, sum_rows=0, reused_sums=0))
    start = now()
    try:
        validate(db, nxt, report, data, mode == "full")
    except DBError as e:
        e.error["report"] = report
        raise
    finally:
        report["validation_ns"] = now()-start


def evolve(db, source, expected_version, data, dry_run, mode, planning=False):
    db._live()
    need(db._ontology is not None, "This database has no ontology", "source")
    version = len(db._epochs)+1
    need(type(expected_version) is int and expected_version == version,
         "Ontology version changed", "stale_ontology", actual=version)
    need(type(dry_run) is bool and mode in ("incremental", "full"), "Invalid evolution mode")
    need(type(source) is dict, "Expected an ontology")
    start = now()
    # A fresh in-memory Database compiles on empty tables. Deliberately avoid
    # reading the existing image before physical compatibility is established.
    from .engine import Database
    with Database(ontology=source) as nxt:
        report = plan(db, nxt)
        report["compile_ns"] = now()-start
        if planning:
            return report
        check_data(db, nxt, report, {} if data is None else data, mode)
        if not dry_run:
            publish(db, nxt, report)
            report.update(applied=True, version=version+1, revision=db._rev)
        return report


def load_epochs(db, records):
    need(type(records) is list and records and db._ready, "Invalid ontology history", "storage")
    last, opened, previous = 0, set(), None
    for record in records:
        keys(record, ["through", "opened", "ontology"], ["next_merge_agents", "next_resolution"])
        if "next_merge_agents" in record:
            agents = record["next_merge_agents"]
            need(type(agents) is list and agents and all(
                type(a) is str and a.strip() and len(a) <= 128 for a in agents)
                and agents == sorted(set(agents)), "Invalid merge attribution", "storage")
        end, names = record["through"], record["opened"]
        old = Ontology(record["ontology"])
        need(type(end) is int and last < end < db._rev and type(names) is list and
             all(type(k) is str for k in names) and names == sorted(set(names)) and
             opened <= set(names) <= {k for k,t in old.schema.tables.items() if t.balance}
             and all(db._data.get(k) for k in names), "Invalid ontology boundary", "storage")
        if previous:
            compatible(previous, old)
        db._epochs.append((record, old.schema))
        previous, opened, last = old, set(names), end
    compatible(previous, db._ontology)
    from .resolution import verify_history
    for index, record in enumerate(records):
        if "next_resolution" in record:
            following = (records[index+1]["ontology"] if index+1 < len(records)
                         else db._ontology.source)
            verify_history(record, following)
