"""Optional C++17 commit store. Only the certified transfer IR may enter it."""
from __future__ import annotations

import ctypes as c
import subprocess
import tempfile
import threading
from pathlib import Path
from time import perf_counter_ns as now

from .adaptive import Adaptive
from .calibration import CostModel, feedback
from .model import DBError, keys, need
from .totals import require_truth
from .placement import compile_placement
from .migration import choose, overlap, pressure, schedule

U, I, P = c.c_uint64, c.c_int64, c.c_void_p


class Input(c.Structure):
    _fields_ = [("id", c.c_char_p), ("length", U), ("src", U), ("dst", U), ("amount", I)]


class Output(c.Structure):
    _fields_ = [("status", U), ("revision", U), ("x", I), ("y", I)]


class Stats(c.Structure):
    _fields_ = [(k, U) for k in ("start", "end", "groups", "acquisitions", "blocked",
                                  "wait", "holds", "multi", "merged", "writes",
                                  "committed", "fallback", "id_wait",
                                  "cross_requests", "cross_committed", "first_epoch",
                                  "last_epoch", "gate_wait", "gate_blocks", "route_retries")]


class Move(c.Structure):
    _fields_ = [(k, U) for k in ("generation", "revision", "active", "moved", "drain_ns",
                                  "pause_ns", "before_lo", "before_hi", "after_lo", "after_hi", "client_wait_ns")]


class Stage(c.Structure):
    _fields_ = [(k, U) for k in ("wave", "src", "dst", "count", "start_rev", "revision", "wait_ns",
                                  "held_ns", "before_lo", "before_hi", "after_lo", "after_hi",
                                  "pin_ns", "finish_ns", "worker", "published", "client_wait_ns")]


class Span(c.Structure):
    _fields_ = [("begin", U), ("end", U)]


_build_lock = threading.Lock()
_library = None


def library():
    global _library
    with _build_lock:
        if _library is not None:
            return _library
        with tempfile.TemporaryDirectory(prefix="vdb-") as folder:
            target = Path(folder) / "commit.so"
            try:
                subprocess.run(["c++", "-std=c++17", "-O3", "-fPIC", "-shared", "-pthread",
                                str(Path(__file__).with_name("commit.cpp")), "-o", str(target)],
                               check=True, capture_output=True)
                lib = c.CDLL(str(target))  # CDLL releases the GIL during vdb_apply.
            except (OSError, subprocess.CalledProcessError) as exc:
                raise DBError("build", "A C++17 compiler and POSIX threads are required") from exc
        lib.vdb_new.argtypes = (U, U, c.c_uint, U, c.POINTER(I))
        lib.vdb_new.restype = P
        lib.vdb_layout.argtypes = (P, c.POINTER(U))
        lib.vdb_layout.restype = None
        lib.vdb_relocate.argtypes = (P, U, c.POINTER(U), c.POINTER(U), U, c.POINTER(Move))
        lib.vdb_relocate.restype = c.c_int
        lib.vdb_free.argtypes = (P,)
        lib.vdb_free.restype = None
        lib.vdb_apply.argtypes = (P, c.POINTER(Input), c.POINTER(Output), U,
                                  c.POINTER(Stats), c.POINTER(Span))
        lib.vdb_apply.restype = c.c_int
        lib.vdb_enable_stages.argtypes = (P,)
        lib.vdb_enable_stages.restype = c.c_int
        lib.vdb_stages.argtypes = (P, U, c.POINTER(U), U, c.POINTER(Stage), U, c.POINTER(U))
        lib.vdb_stages.restype = c.c_int
        lib.vdb_parallel.argtypes = (*lib.vdb_stages.argtypes, c.c_uint)
        lib.vdb_parallel.restype = c.c_int
        lib.vdb_enable_auto.argtypes = (P,)
        lib.vdb_enable_auto.restype = c.c_int
        lib.vdb_positions.argtypes = (P, c.POINTER(U))
        lib.vdb_positions.restype = None
        lib.vdb_snapshot.argtypes = (P, c.POINTER(I))
        lib.vdb_snapshot.restype = U
        lib.vdb_read_keys.argtypes = (P, c.POINTER(U), U, c.POINTER(I))
        lib.vdb_read_keys.restype = U
        lib.vdb_revision.argtypes = (P, U)
        lib.vdb_revision.restype = None
        lib.vdb_buffer.argtypes = (P, I)
        lib.vdb_buffer.restype = None
        lib.vdb_schedule.argtypes = (P, U, U, U, c.POINTER(U), c.POINTER(I), c.POINTER(I), c.POINTER(I))
        lib.vdb_schedule.restype = c.c_int
        _library = lib
        return lib


def transfer_args(item):
    keys(item, ["request_id", "source", "destination", "amount"])
    return item["request_id"], item["source"], item["destination"], item["amount"]


def receipt(table, task, out):
    rid, src, dst, amount = task
    return {"request_id": rid, "table": table, "source": src, "destination": dst,
            "amount": amount, "revision": out.revision,
            "source_after": out.x, "destination_after": out.y}


class CommitStore:
    def __init__(self, db, plan, tx, partitions, limit, access=None, adaptive=False, window=4096,
                 migration="global", step_rows=256, migration_workers=4, calibrate=False, timing="eager"):
        self.lib = library()
        self.plan, self.tx = plan, tx
        self.partitions, self.limit = partitions, limit
        self.guard = tx.sites[tx.parallel["native_rule"]["rejection_site"]]["condition"]
        accounts = db._data[tx.table]
        self.layout = compile_placement(tx, accounts, partitions, [] if access is None else access, limit)
        slots = self.layout["slots"]
        self.index = {key: i for i, (key, _) in enumerate(slots)}
        init = (I * (3*len(accounts)))()
        for k, i in self.index.items():
            row = accounts[k]
            init[3*i] = row[tx.index]
            init[3*i+1] = row[tx.floor_index] if tx.floor_index is not None else 0
            init[3*i+2] = slots[i][1]
        self.handle = self.lib.vdb_new(len(accounts), partitions, limit, db._rev, init)
        need(self.handle, "Could not allocate commit store", "storage")
        self.lib.vdb_buffer(self.handle, tx.buffer)
        self.migration, self.step_rows = migration, step_rows
        self.migration_workers = migration_workers
        self.model = CostModel() if calibrate else None
        if migration != "global":
            enable = self.lib.vdb_enable_auto if migration == "auto" else self.lib.vdb_enable_stages
            need(enable(self.handle) == 0, "Could not reserve partition space", "storage")
        physical = (U * len(accounts))()
        self.lib.vdb_layout(self.handle, physical)
        need(self.index.keys() == accounts.keys() and
             all(physical[self.index[k]] == owner for k, owner in slots),
             "Native partition directory mismatch", "invariant")
        self.condition = threading.Condition(db._mutex)
        self.active = self.readers = 0
        self.pending = []
        self.last_sync = {}
        self.monitor = Adaptive(window, timing) if adaptive else None

    def set_schedule(self, db, revision, before, after, changed=None):
        """Publish a prevalidated due batch and the next debit floors."""
        changed = changed or {}
        keys = sorted(set(before) | set(after) | set(changed), key=self.index.__getitem__)
        n, rows, ix = len(keys), db._data[self.tx.table], self.tx.index
        status = self.lib.vdb_schedule(self.handle, db._rev, revision, n,
            (U*n)(*(self.index[k] for k in keys)), (I*n)(*(rows[k][ix] for k in keys)),
            (I*n)(*(changed.get(k, rows[k])[ix] for k in keys)),
            (I*n)(*(after.get(k, 0) for k in keys)))
        need(status == 0, "Scheduled publication rejected", "schedule", status=status)

    def physical_slots(self):
        """Called under the existing quiescent snapshot guard."""
        n = len(self.index)
        positions, owners = (U*n)(), (U*n)()
        self.lib.vdb_positions(self.handle, positions)
        self.lib.vdb_layout(self.handle, owners)
        expected = dict(self.layout["slots"])
        need(len(set(positions)) == n and all(owners[i] == expected[k] for k, i in self.index.items()),
             "Native staged directory mismatch", "invariant")
        return [[k, owners[i]] for k, i in sorted(self.index.items(), key=lambda kv: positions[kv[1]])]

    def relocate(self, plan, epoch, *, approve=None):
        """Select a physical publication rule for this transition only."""
        if self.migration == "global":
            return self._global(plan, epoch)
        current = dict(self.layout["slots"])
        steps = schedule(self.tx, current, plan["slots"], self.partitions, self.step_rows)
        need(steps, "Migration has no changes", "migration")
        mode = self.migration
        workers = self.migration_workers
        decision = None
        if mode == "auto":
            load = plan.pop("_load", None)
            if load is None:
                load = pressure(current, [], 0, 0, 0, self.active)
            decision = choose(len(current), steps, workers, load)
            if self.model is not None:
                decision = self.model.predict(decision)
            if approve is not None and not approve(decision):
                return dict(reason="deferred", decision=decision)
            mode, workers = decision["selected"], decision["workers"]
            started = now()
        if mode == "global":
            result = self._global(plan, epoch)
        else:
            result = self._local(plan, epoch, current, steps, mode, workers)
        if decision:
            elapsed_ns = now() - started
            result["decision"] = decision
            if "costs" in decision and result.get("reason") != "partial":
                # A telemetry failure must not invalidate an already published directory.
                try:
                    result["feedback"] = feedback(decision, elapsed_ns, result["client_wait_ns"], self.model)
                except (ArithmeticError, MemoryError):
                    result["feedback"] = None
        return result

    def _local(self, plan, epoch, current, steps, mode, workers):
        ids = [self.index[k] for _, _, _, keys in steps for k in keys]
        commands = (Stage*len(steps))(*(Stage(w, a, b, len(keys)) for w, a, b, keys in steps))
        done = U()
        args = (self.handle, epoch, (U*len(ids))(*ids), len(ids), commands, len(steps), c.byref(done))
        if mode == "parallel":
            rc = self.lib.vdb_parallel(*args, workers)
        else:
            rc = self.lib.vdb_stages(*args)
        need(done.value, "Local migration rejected before publication", "migration", status=rc)
        if rc:
            # Parallel publication may have holes. A successful peer can
            # already have served transfers even if an earlier step failed.
            for m, (_, _, dst, keys) in zip(commands, steps):
                if m.published:
                    for key in keys:
                        current[key] = dst
            plan.clear()
            plan.update(algorithm="partial", reason="partial", slots=[[k, v] for k, v in current.items()],
                        row_counts=[sum(v == i for v in current.values()) for i in range(self.partitions)])
        log = [dict(wave=m.wave, source=m.src, destination=m.dst, count=m.count, worker=m.worker,
                    start_rev=m.start_rev, revision=m.revision, wait_ns=m.wait_ns, held_ns=m.held_ns,
                    client_wait_ns=m.client_wait_ns,
                    pin_ns=m.pin_ns, finish_ns=m.finish_ns,
                    before=(m.before_hi << 64) | m.before_lo, after=(m.after_hi << 64) | m.after_lo)
               for m in commands if m.published]
        peak, parallel, _ = overlap((m["pin_ns"],m["finish_ns"]) for m in log)
        # Two overlapping steps can observe the same revision. Count it once.
        independent = overlap((m["start_rev"],m["revision"]) for m in log)[2]
        return dict(generation=epoch+1, revision=max(m["revision"] for m in log), strategy=mode,
                    moved=sum(m["count"] for m in log), rows=len(self.index), steps=log,
                    independent_commits=independent, peak=peak, overlap_ns=parallel,
                    client_wait_ns=sum(m["client_wait_ns"] for m in log),
                    pause_ns=0, **({"reason":"partial", "status":rc} if rc else {}))

    def _global(self, plan, epoch):
        slots = plan["slots"]
        n = len(self.index)
        need(len(slots) == n, "Incomplete migration", "invariant")
        logical = (U*n)(*(self.index[k] for k, _ in slots))
        owners = (U*n)(*(p for _, p in slots))
        info = Move()
        rc = self.lib.vdb_relocate(self.handle, epoch, logical, owners, n, c.byref(info))
        need(rc == 0, "Migration rejected before publication", "migration", status=rc)
        return dict(generation=info.generation, revision=info.revision, strategy="global",
                    active_at_gate=info.active, moved=info.moved, rows=n,
                    drain_ns=info.drain_ns, pause_ns=info.pause_ns, client_wait_ns=info.client_wait_ns,
                    before=(info.before_hi << 64) | info.before_lo,
                    after=(info.after_hi << 64) | info.after_lo)

    def close(self):
        handle = getattr(self, "handle", None)
        if handle:
            self.lib.vdb_free(handle)
            self.handle = None

    def __del__(self):
        self.close()

    def pack(self, requests):
        from .ledger import validate_request
        tasks = [transfer_args(r) for r in requests]
        inputs = (Input * len(tasks))()
        for i, task in enumerate(tasks):
            validate_request(self.tx, *task)
            rid, src, dst, amount = task
            need(src in self.index and dst in self.index, "Both accounts must exist", "not_found")
            raw = rid.encode("utf-8", "surrogatepass")
            inputs[i] = (raw, len(raw), self.index[src], self.index[dst], amount)
        return tasks, inputs

    def apply(self, db, packet, trace=False, agent=None):
        tasks, inputs = packet
        n = len(tasks)
        outputs, stats = (Output*n)(), Stats()
        spans = (Span*n)() if trace else None
        # Protect lifetime and full-reader snapshots once per submission.
        # No Python lock or callback inside the commit loop.
        with self.condition:
            while self.readers:
                self.condition.wait()
            db._live()
            # All native streams use the same certified transfer. Ordinary
            # table writes drain active streams before publication.
            require_truth(self.tx.totals)
            # Unpack can race the next policy publication after active drops.
            stats.guard = self.guard
            self.pending.append((tasks, outputs))
            self.active += 1
        try:
            monitor = self.monitor
            if not monitor or not n:
                rc = self.lib.vdb_apply(self.handle, inputs, outputs, n, c.byref(stats), spans)
            else:
                worker = threading.get_ident() if agent is None else agent
                for begin in range(0, n, monitor.chunk):
                    end = min(n, begin + monitor.chunk)
                    a = c.cast(c.byref(inputs, begin*c.sizeof(Input)), c.POINTER(Input))
                    b = c.cast(c.byref(outputs, begin*c.sizeof(Output)), c.POINTER(Output))
                    cross, blocked, locks = stats.cross_requests, stats.blocked, stats.acquisitions
                    waited = stats.wait
                    rc = self.lib.vdb_apply(self.handle, a, b, end-begin, c.byref(stats), spans)
                    if rc:
                        break
                    monitor.observe(self, worker, tasks, begin, end, stats.last_epoch,
                                    stats.cross_requests-cross, stats.blocked-blocked,
                                    stats.acquisitions-locks, stats.wait-waited)
        finally:
            with self.condition:
                self.active -= 1
                if not self.active:
                    self.condition.notify_all()
        need(rc == 0, "Native stream interrupted, inspect history before retry", "storage")
        return outputs, stats, spans

    def unpack(self, packet, raw):
        tasks, _ = packet
        outputs, stats, spans = raw
        profile = {k: getattr(stats, k) for k, _ in Stats._fields_}
        profile.update(partitions=self.partitions, merge_limit=self.limit, engine="native")
        if spans is not None:
            profile["spans"] = [(s.begin, s.end) for s in spans[:stats.groups]]
        replies = []
        for task, out in zip(tasks, outputs):
            if out.status == 2:
                replies.append({"status": "rejected", "condition": stats.guard, "revision": out.revision})
            elif out.status == 5:
                replies.append({"status": "rejected", "condition": "scheduled", "revision": out.revision})
            elif out.status == 4:
                replies.append({"status": "request_conflict", "request_id": task[0]})
            else:
                replies.append({"status": "committed" if out.status == 1 else "replayed",
                                "receipt": receipt(self.tx.table, task, out)})
        return {"results": replies, "profile": profile}

    def sync(self, db):
        """With db._mutex held, drain active calls and refresh the query mirror."""
        from .ledger import replace
        if not self.pending:
            return
        self.readers += 1
        try:
            while self.active:
                self.condition.wait()
            if not self.pending:
                return
            table = self.tx.table
            records = [receipt(table, task, out) for tasks, outs in self.pending
                       for task, out in zip(tasks, outs) if out.status == 1]
            records.sort(key=lambda e: e["revision"])
            # The frame of every approved operation is its two account keys.
            # Check the last receipt per key against the actual native store.
            final = {}
            for i, r in enumerate(records, db._rev + 1):
                need(r["revision"] == i, "Commit sequence gap", "storage")
                final[r["source"]] = r["source_after"]
                final[r["destination"]] = r["destination_after"]
            count = len(final)
            indices = (U*count)(*(self.index[k] for k in final))
            balances = (I*count)()
            revision = self.lib.vdb_read_keys(self.handle, indices, count, balances)
            need(revision == db._rev + len(records), "Commit sequence gap", "storage")
            need(all(actual == expected for actual, expected in zip(balances, final.values())),
                 "Published balance does not match its receipt", "invariant")
            rows = db._data[table]
            new = {k: replace(rows[k], self.tx.index, value) for k, value in final.items()}
            changes = db._catalog.stage(table, rows, new, final, revision) if records else {}
            start = now()
            totals = db._totals.stage(table, rows, new, final, revision,
                                      transfers=len(records)) if records else {}
            proofs = db._proofs.stage(totals, revision) if records else None
            db._totals.publish(totals)
            db._proofs.publish(proofs)
            self.last_sync = dict(commits=len(records), read_keys=count, proof_ns=now()-start)
            for r in records:
                db._receipts[r["request_id"]] = r
                db._versions[table, r["source"]] = db._versions[table, r["destination"]] = r["revision"]
            rows.update(new)
            db._catalog.publish(changes)
            db._rev = revision
            if db._ontology and records:
                db._last_policy = dict(revision=revision, references=0, table=table,
                                       required=len(db._ontology.hard), preserved=len(records))
            self.pending.clear()
        finally:
            self.readers -= 1
            self.condition.notify_all()
