"""Local snapshot store, checked ingestion, prepared plans and immutable typed results."""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
from copy import deepcopy
from pathlib import Path

from .compiler import Plan
from .facts import Catalog
from .ledger import Ledgers, serialized
from .model import DBError, Schema, keys, name, need
from .relational import run_join
from .totals import Totals, total_ref
from .proofs import Graph, as_jsonld
from .ontology import Ontology
from .evolution import evolve as evolve_model, load_epochs
from .merge import merge
from .freedom import resolver
from .schedule import Schedules, Program
from .workflow import Workflows
from .intent import Intents
from .ambiguity import Requests
from .context import RequestHistory
from .context_graph import ContextUpdates


def decode(data):
    def unique(pairs):
        d = dict(pairs)
        need(len(d) == len(pairs), "Duplicate object key")
        return d
    return json.loads(data, object_pairs_hook=unique)


def fact_filter(rows, filters, checked, stats):
    for r in rows:
        for f in filters:
            if checked:
                stats["filter_checks"] += 1
                passes = f.test(r)
            else:
                stats["lookups"] += 1
                passes = f.entries[r[f.key_index]].value
            if not passes:
                break
        else:
            stats["matched"] += 1
            yield r


class Database(ContextUpdates, RequestHistory, Requests, Intents, Workflows, Schedules, Ledgers):
    """One file owner, shared by threads. Optional partitioned in-memory ledger."""

    def __init__(self, schema=None, path=None, *, ontology=None):
        self._mutex = threading.RLock()
        self._native = None
        self._started = False
        self._path = Path(path).resolve() if path else None
        self._lock = None
        self._closed = False
        self._plans, self._results = {}, {}
        self._rev = 0
        self._ontology = None
        self._workflow = None
        self._epochs = []
        self._schedule = None
        self._ready = True
        self._last_policy = {}
        try:
            need(schema is None or ontology is None, "Specify either schema or ontology")
            image = None
            if self._path:
                self._lock = open(str(self._path) + ".lock", "ab")
                try:
                    fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise DBError("busy", "Database file is already open") from None
                if self._path.exists():
                    image = decode(self._path.read_text("utf-8"))
                    need(type(image) is dict, "Invalid file", "storage")
                    if image.get("format") in ("vdb/3", "vdb/4"):
                        history = ["epochs"] if image["format"] == "vdb/4" else []
                        keys(image, ["format", "schema", "revision", "rows", "ontology", "initialized", *history],
                             ["ledger", "facts", "totals", "proofs", "schedule"])
                        need(schema is None and type(image["ontology"]) is dict
                             and type(image["initialized"]) is bool
                             and (ontology is None or ontology == image["ontology"]),
                             "Stored ontology mismatch", "storage")
                        ontology = image["ontology"]
                        self._ready = image["initialized"]
                        image = dict(image, format="vdb/2" if "ledger" in image else "vdb/1")
                    else:
                        keys(image, ["format", "schema", "revision", "rows"],
                             ["ledger", "facts", "totals", "proofs"])
                        need(ontology is None, "Existing database has no ontology", "storage")
                    need(image["format"] in ("vdb/1", "vdb/2"), "Unknown database format")
                    need(schema is None or schema == image["schema"], "Stored schema mismatch")
                    schema = image["schema"]
                    self._rev = image["revision"]
                    need(type(self._rev) is int and self._rev >= 0, "Invalid revision")
            if ontology is not None:
                self._ontology = Ontology(ontology)
                self._workflow = self._ontology.workflow
                if self._workflow and image:
                    need(not {"facts","totals","proofs","epochs","ledger","schedule"} & image.keys(),
                         "Incompatible workflow metadata","storage")
                if image is None:
                    self._ready = False
                else:
                    need(schema == self._ontology.spec, "Compiled schema mismatch", "storage")
                schema = self._ontology.spec
            need(schema is not None, "A schema or ontology is needed to create a database")
            self._spec = deepcopy(schema)
            self._schema = self._ontology.schema if self._ontology else Schema(self._spec)
            self._data = {k: {} for k in self._schema.tables}
            if image is not None:
                need(type(image["rows"]) is dict and self._data.keys() == image["rows"].keys(),
                     "Stored table list mismatch")
                for table, rows in image["rows"].items():
                    self._ingest(table, rows, load=True)
                need(self._ready or (self._rev == 0 and not any(self._data.values())),
                     "Uninitialized database contains data", "storage")
                if "epochs" in image:
                    load_epochs(self, image["epochs"])
            self._load_ledgers(image)
            self._catalog = Catalog(self, image.get("facts", {}) if image else {})
            self._totals = Totals(self, image.get("totals", {}) if image else {})
            self._proofs = Graph(self, image.get("proofs", []) if image else [])
            if self._ontology:
                self._ontology.install(self, restore=image is not None)
                if self._ready:
                    self._validate_initial()
                    if image and "schedule" in image:
                        self._schedule = Program.restore(self, image["schedule"])
            if image is None and self._path:
                self._persist(self._data, 0, self._ledger_archive(self._opening))
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()

    @serialized
    def close(self):
        self._closed = True
        if self._native:
            self._native.close()
        if self._lock:
            self._lock.close()

    def _live(self, allow_empty=False):
        need(not self._closed, "Database closed", "closed")
        need(allow_empty or self._ready, "Seed the ontology in one atomic batch first", "uninitialized")

    def _validate_initial(self,seed=False):
        refs = sum(self._ontology.references(self._data, table, rows, rows.keys())
                   for table, rows in self._data.items())
        self._ontology.require(self)
        if self._workflow:
            self._workflow.index(self._data,seed)
        return refs

    @serialized
    def ontology_plan(self):
        self._live(allow_empty=True)
        need(self._ontology is not None, "This database has no ontology", "source")
        return self._ontology.explain(self) | {"last_write": deepcopy(self._last_policy),
                                               "version": len(self._epochs)+1}

    @serialized
    def ontology_history(self):
        self._live()
        need(self._ontology is not None, "This database has no ontology", "source")
        versions = [dict(version=i, through=r["through"], ontology=r["ontology"])
                    for i, (r, _) in enumerate(self._epochs, 1)]
        versions.append(dict(version=len(versions)+1, through=self._rev,
                             ontology=self._ontology.source))
        for i, (record, _) in enumerate(self._epochs, 1):
            if "next_merge_agents" in record:
                versions[i]["merged_by"] = record["next_merge_agents"]
            if "next_resolution" in record:
                versions[i]["objectives"] = record["next_resolution"]
        return deepcopy(versions)

    @serialized
    def plan_merge(self, proposals, expected_version):
        """Check a set of proposals statically against their common base."""
        return merge(self, proposals, expected_version, planning=True)

    @serialized
    def merge_ontology(self, proposals, expected_version, dry_run=False):
        """Publish the jointly verified subset once, reporting all withheld proposals."""
        return merge(self, proposals, expected_version, dry_run=dry_run)

    @serialized
    def plan_resolution(self, proposals, expected_version, preserve=None):
        """Synthesize from policy alone. No live evidence enters this preview."""
        return merge(self, proposals, expected_version, planning=True, batch_type=resolver(preserve))

    @serialized
    def resolve_ontology(self, proposals, expected_version, dry_run=False, preserve=None):
        """Solve declared objectives, prove preservation and validate the current snapshot."""
        return merge(self, proposals, expected_version, dry_run=dry_run, batch_type=resolver(preserve))

    @serialized
    def plan_ontology(self, ontology):
        """Static implication analysis. A plan never authorizes a later write."""
        return evolve_model(self, ontology, len(self._epochs)+1, None, True, "incremental", True)

    @serialized
    def evolve(self, ontology, expected_version, data=None, dry_run=False, mode="incremental"):
        """Recheck the latest snapshot and atomically publish a new ontology version."""
        return evolve_model(self, ontology, expected_version, data, dry_run, mode)

    @serialized
    def seed(self, data):
        """Bootstrap related tables under the publication lock, with no partial visibility."""
        self._live(allow_empty=True)
        need(self._ontology and not self._ready, "Expected a new ontology database", "exists")
        keys(data, list(self._data))
        previous = (self._data, self._opening, self._totals, self._proofs,
                    self._transactions, self._plans, self._rev, self._ready)
        try:
            self._data = {k: {} for k in self._schema.tables}
            counts = {k: self._ingest(k, rows, load=True)["counts"] for k, rows in data.items()}
            self._opening = {}
            for table in self._ledgers:
                if self._data[table]:
                    self._opening = self._opening_for(table, self._data[table])
            self._rev = 1
            self._ontology.initialize(self)
            refs = self._validate_initial(seed=True)
            self._ready = True
            self._persist(self._data, self._rev, self._ledger_archive(self._opening))
        except BaseException:
            (self._data, self._opening, self._totals, self._proofs,
             self._transactions, self._plans, self._rev, self._ready) = previous
            raise
        self._last_policy = dict(revision=self._rev, references=refs, required=len(self._ontology.hard))
        return dict(self._last_policy, counts=counts,
                    aggregate_reads=sum(t.initial_reads for t in self._totals.items.values()))

    def _persist(self, tables, revision, archive=None, *, changes=None, added=None,
                 total_changes=None, new_total=None, proof_changes=None, new_proof=None,
                 schedule=None):
        if not self._path:
            return
        rows = {k: [dict(zip(self._schema.tables[k].fields, r)) for r in t.values()]
                for k, t in tables.items()}
        image = {"format": "vdb/1", "revision": revision, "schema": self._spec, "rows": rows}
        if archive is not None:
            image.update(format="vdb/2", ledger=archive)
        if self._ontology:
            image.update(format="vdb/3", ontology=self._ontology.source, initialized=self._ready)
            if schedule is not None or self._schedule is not None:
                image["schedule"] = schedule if schedule is not None else self._schedule.archive()
            if self._epochs:
                image.update(format="vdb/4", epochs=[r for r, _ in self._epochs])
        if self._catalog.items or added:
            image["facts"] = self._catalog.archive(changes or {}, added)
        if self._totals.items or new_total:
            image["totals"] = self._totals.archive(total_changes or {}, new_total)
        if self._proofs.nodes or new_proof:
            image["proofs"] = self._proofs.archive(proof_changes, new_proof)
        tmp = tempfile.NamedTemporaryFile(mode="w", dir=self._path.parent,
                                          encoding="utf-8", delete=False)
        try:
            with tmp:
                json.dump(image, tmp, separators=(",", ":"), allow_nan=False)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, self._path)
            try:
                fd = os.open(self._path.parent, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                self.close()   # Outcome unknown after rename. Reopen before another write.
                raise
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def _commit(self, table, staged, *, touched, initial=False, receipt=None, plan=None):
        need(not self._workflow,"Use a verified workflow action","sealed")
        opening = self._opening
        if table in self._ledgers:
            if initial:
                opening = self._opening_for(table, staged)
            else:
                need(receipt is not None, "Use a verified transfer", "sealed")
        image = self._data | {table: staged}
        refs = 0
        if self._ontology and receipt is None:
            refs = self._ontology.references(image, table, staged, touched)
        changes = self._catalog.stage(table, self._data[table], staged, touched, self._rev + 1, plan)
        sums = self._totals.stage(table, self._data[table], staged, touched, self._rev + 1,
                                  transfers=int(receipt is not None))
        proofs = self._proofs.stage(sums, self._rev + 1)
        if self._ontology:
            self._ontology.require(self, sums, proofs)
        if self._schedule:
            self._schedule.check_sums(sums)
        self._persist(image, self._rev + 1, self._ledger_archive(opening, receipt),
                      changes=changes, total_changes=sums, proof_changes=proofs)
        self._data, self._rev, self._opening = image, self._rev + 1, opening
        self._catalog.publish(changes)
        self._totals.publish(sums)
        self._proofs.publish(proofs)
        if self._ontology:
            self._last_policy = dict(revision=self._rev, references=refs,
                                     required=len(self._ontology.hard), table=table)
        if self._native:
            self._native.lib.vdb_revision(self._native.handle, self._rev)
        if receipt is not None:
            self._receipts[receipt["request_id"]] = receipt
            for key in (receipt["source"], receipt["destination"]):
                self._versions[table, key] = self._rev

    def _table(self, table):
        need(name(table) in self._data, "Unknown table", "source")
        return self._schema.tables[table]

    @serialized
    def describe(self):
        self._live(allow_empty=True)
        return {"schema": deepcopy(self._spec), "revision": self._rev,
                **({"initialized": self._ready, "ontology_version": len(self._epochs)+1}
                   if self._ontology else {}),
                "counts": {k: len(t) for k, t in self._data.items()},
                **({"actions":list(self._workflow.plans),"goals":list(self._workflow.goals)}
                   if self._workflow else {}),
                "plans": list(self._plans), "transactions": list(self._transactions),
                "facts": list(self._catalog.items), "totals": list(self._totals.items),
                "proofs": list(self._proofs.nodes)}

    @serialized
    def derive(self, fact, predicate, premises, alternatives=None, agent=None):
        self._live()
        need(not self._workflow,"Operation unavailable on workflow tables","sealed")
        node = self._proofs.build(self, fact, predicate, premises,
                                  [] if alternatives is None else alternatives, agent)
        self._persist(self._data, self._rev, self._ledger_archive(self._opening), new_proof=node)
        self._proofs.install(node)
        return node.explain()

    @serialized
    def proof_graph(self, format="json"):
        self._live(allow_empty=bool(self._workflow and self._workflow.context))
        need(format in ("json", "jsonld"), "Expected json or jsonld")
        view = self._proofs.explain(self)
        return as_jsonld(view) if format == "jsonld" else view

    @serialized
    def proof_values(self, facts, mode="verified"):
        self._live()
        return self._proofs.read(self, facts, mode)

    @serialized
    def certify_total(self, fact, sums, predicate):
        self._live()
        need(not self._workflow,"Operation unavailable on workflow tables","sealed")
        need(name(fact) not in self._proofs.nodes, "Fact names are immutable", "exists")
        total = self._totals.build(self, fact, sums, predicate)
        self._persist(self._data, self._rev, self._ledger_archive(self._opening), new_total=total)
        self._totals.items[fact] = total
        self._proofs.sources[fact] = total
        return total.explain(self)

    @serialized
    def check_total(self, fact, mode="verified"):
        self._live()
        return total_ref(self._totals.items, fact).explain(self, mode)

    @serialized
    def certify(self, fact, table, predicate):
        """Build an immutable definition and index both truth values, without filtering writes."""
        self._live()
        need(not self._workflow,"Operation unavailable on workflow tables","sealed")
        need(name(fact) not in self._proofs.sources, "Fact names are immutable", "exists")
        f = self._catalog.build(self, fact, table, predicate)
        self._persist(self._data, self._rev, self._ledger_archive(self._opening), added=f)
        self._catalog.items[fact] = f
        return f.explain(self._rev)

    @serialized
    def explain_fact(self, fact, key=None):
        self._live()
        f = self._catalog.items.get(name(fact))
        need(f is not None, "Unknown fact", "source")
        return f.explain(self._rev, key)

    def _ingest(self, table, rows, load=False):
        t = self._table(table)
        need(type(rows) is list, "Rows must be an array")
        staged = self._data[table].copy()
        touched = []
        for i, raw in enumerate(rows):
            try:
                row = t.validate(raw)
                key = row[t.index]
                need(key not in staged, "Duplicate key", "duplicate", key=key)
            except DBError as e:
                e.error["row"] = i
                raise
            staged[key] = row
            touched.append(key)
        if load:
            self._data[table] = staged
        elif rows:
            self._commit(table, staged, initial=True, touched=touched)
        counts = {"type": len(rows)*len(t.fields), "row_rule": len(rows)*len(t.checks),
                  "unique": len(rows)}
        return {"revision": self._rev, "rows": len(rows), "counts": counts,
                "checks": sum(counts.values())}

    @serialized
    def ingest(self, table, rows):
        self._live()
        need(not self._workflow,"Operation unavailable on workflow tables","sealed")
        need(name(table) not in self._opening, "Ledger is sealed", "sealed")
        return self._ingest(table, rows)

    @serialized
    def prepare(self, plan, query, strict=False):
        self._live()
        need(name(plan) not in self._plans and plan not in self._transactions,
             "Plan names are immutable", "exists")
        need(type(strict) is bool, "Expected boolean strict")
        need(not self._workflow or plan not in self._workflow.plans,"Action name in use","exists")
        compiled = Plan(self._schema, self._plans, deepcopy(query), strict, self._catalog.items,
                        self._proofs.sources,self._workflow)
        need(compiled.target not in self._ledgers, "Use a verified transfer", "sealed")
        self._plans[plan] = compiled
        return deepcopy(compiled.explain())

    def _plan(self, plan):
        need(name(plan) in self._plans, "Unknown plan", "source")
        return self._plans[plan]

    @serialized
    def explain(self, plan):
        self._live(allow_empty=True)
        if self._workflow and name(plan) in self._workflow.plans:
            return deepcopy(self._workflow.plans[plan].report)
        if name(plan) in self._transactions:
            report = self._transactions[plan].explain(code=True)
            if self._native and self._native.plan == plan:
                report["placement"] = deepcopy(self._native.layout)
                if self._native.monitor:
                    report["adaptive"] = deepcopy(self._native.monitor.report())
                    report["adaptive"]["migration"] = self._native.migration
                    if self._native.model is not None:
                        report["adaptive"]["calibration"] = self._native.model.report()
                    if self._native.migration != "global":
                        report["adaptive"]["migration_workers"] = self._native.migration_workers
                        report["adaptive"]["step_rows"] = self._native.step_rows
                        report["placement"]["slots"] = self._native.physical_slots()
                        report["placement"]["packed"] = False
            return report
        return deepcopy(self._plan(plan).explain(code=True))

    def _input(self, ref, mode="verified"):
        if ref.startswith("#"):
            f = total_ref(self._proofs.sources, ref[1:])
            values, truth, _ = f.current(self._data, mode)
            need(truth, "Required aggregate predicate is false", "fact_false", fact=f.name)
            return self._rev, [tuple(values[k] for k in f.sums)]
        if ref.startswith("@"):
            need(ref[1:] in self._results, "Run the upstream plan first", "missing_result",
                 source=ref)
            return self._results[ref[1:]]
        return self._rev, self._data[ref].values()

    @serialized
    def run(self, plan, args=None, mode="verified", profile=False, limit=20):
        self._live()
        q = self._plan(plan)
        need(mode in ("checked", "verified") and type(profile) is bool, "Invalid execution mode")
        need(type(limit) is int and limit >= 0, "Non-negative limit required")
        args = {} if args is None else args
        need(type(args) is dict and args.keys() == q.params.keys(), "Argument mismatch",
             "shape", expected=list(q.params))
        for k, d in q.domains.items():
            need(d.accepts(args[k]), "Parameter outside declared type", "input",
                 field=k, expected=q.params[k])
        p = tuple(args[k] for k in q.params)
        revision, rows = self._input(q.source, mode)
        scanned = len(rows)
        reused = [0] * len(q.sites)
        fact_stats = {"filter_checks": 0, "lookups": 0, "matched": scanned, "reused": reused}
        if q.filters:
            fact_stats["matched"] = 0
            rows = fact_filter(rows, q.filters, mode == "checked", fact_stats)
        join_stats = []
        for step in q.joins:
            right_rev, right = self._input(step.ref, mode)
            need(revision == right_rev, "Join inputs must use the same snapshot", "stale",
                 left=revision, right=right_rev)
            counts = {"probes": 0, "matches": 0, "right_rows": len(right)}
            join_stats.append(counts)
            rows = run_join(rows, right, self._data.get(step.ref), step, counts)
        if q.target:
            need(revision == self._rev, "Re-run the snapshot before writing", "stale",
                 snapshot=revision, current=self._rev)
        if q.group:
            group_stats = {"input_rows": 0, "members": 0}
            if q.sum_refs and mode == "verified":
                count = len(rows)
                values = tuple(f.values[k] for f, k in q.sum_refs)
                if q.group.count:
                    values += (count,)
                # The existing GROUP implementation emits no row on empty input.
                rows = [values] if count else []
                group_stats.update(groups=int(bool(count)), members=count, largest_group=count,
                                   reused_sums=len(q.sum_refs))
                scanned = 0
            else:
                rows = q.group.run(rows, p, group_stats)
        if q.target:
            staged = self._data[q.target].copy()
            index = self._table(q.target).index
        _, kernel = q.kernels[mode, profile]
        hit = [0]*len(q.sites)
        output = []

        def fail(i):
            raise DBError("violation", "Stage aborted before commit", plan=plan, row=pos,
                          condition=q.sites[i][0]["condition"])

        for pos, r in enumerate(rows):
            if q.hints and mode == "verified":
                evidence = tuple(f.entries[r[f.key_index]].value for f in q.hints)
                fact_stats["lookups"] += len(evidence)
                out = kernel(r, p, hit, fail, evidence, reused)
            else:
                out = kernel(r, p, hit, fail)
            if out is None:
                continue
            if q.target:
                key = out[index]
                if not q.update:
                    need(key not in staged, "Duplicate key", "duplicate", row=pos, key=key)
                staged[key] = out
            output.append(out)
        if q.target and output:
            self._commit(q.target, staged, touched=[r[index] for r in output], plan=q)
            revision = self._rev
        self._results[plan] = (revision, tuple(output))
        result = {"snapshot": revision, "scanned": scanned, "count": len(output),
                  "rows": [dict(zip(q.output, row)) for row in output[:limit]]}
        if profile:
            pk = len(output) if q.target and not q.update else 0
            joined = join_stats[-1]["matches"] if join_stats else fact_stats["matched"]
            result["profile"] = {"hits": hit, "params": len(p), "unique": pk,
                                 "checks": sum(hit) + len(p) + pk + fact_stats["filter_checks"],
                                 "filter_rows": joined if q.where else 0}
            if q.filters or q.hints:
                result["profile"]["facts"] = fact_stats
            if q.joins:
                result["profile"]["joins"] = join_stats
            if q.group:
                result["profile"].update(aggregate=group_stats,
                                         filter_rows=joined if q.group.info["input_filters"] else 0,
                                         having_groups=group_stats["groups"] if q.where else 0)
        return result

    @serialized
    def records(self, table):
        self._live()
        t = self._table(table)
        return [dict(zip(t.fields, r)) for r in self._data[table].values()]
