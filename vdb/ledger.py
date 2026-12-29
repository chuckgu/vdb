"""Serialized publication, optimistic execution and independent receipt replay."""
from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
from functools import wraps
from time import perf_counter_ns

from .commutativity import pattern
from .migration import certified
from .model import DBError, keys, name, need
from .transactions import Transfer
from .totals import require_truth
from .scheduler import Window


def serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._mutex:
            if self._native is not None:
                self._native.sync(self)
            return method(self, *args, **kwargs)
    return call


def request_key(k):
    need(type(k) is str and k.strip() and len(k) <= 128, "Invalid request id", "input")
    return k


def validate_request(tx, request_id, source, destination, amount):
    request_key(request_id)
    need(not request_id.startswith("@due/"), "Reserved schedule receipt namespace", "input")
    need(tx.id_type.accepts(source) and tx.id_type.accepts(destination)
         and tx.amount.accepts(amount), "Invalid account key or amount", "input")
    need(source != destination, "Accounts must be distinct", "same_account")


def replace(row, index, value):
    return row[:index] + (value,) + row[index+1:]


class Ledgers:
    def _load_ledgers(self, image):
        self._transactions = {}
        self._versions = {}
        self._opening = {}
        self._receipts = {}
        self._ledgers = {name for name, t in self._schema.tables.items() if t.balance}
        self._windows = {name: Window(self._mutex) for name in self._ledgers}
        if image is None:
            return
        if not self._ledgers:
            need(image["format"] == "vdb/1" and "ledger" not in image, "Unexpected ledger", "storage")
            return
        need(image["format"] == "vdb/2" and "ledger" in image, "Missing ledger", "storage")
        archive = image["ledger"]
        keys(archive, ["opening", "receipts"])
        self._opening = archive["opening"]
        need(type(self._opening) is dict and self._opening.keys() ==
             {t for t in self._ledgers if self._data[t]}, "Opening ledger mismatch", "storage")
        need(type(archive["receipts"]) is list, "Invalid receipts", "storage")
        last = 0
        for r in archive["receipts"]:
            keys(r, ["request_id", "table", "revision", "source", "destination", "amount",
                     "source_after", "destination_after"])
            rid = request_key(r["request_id"])
            need(rid not in self._receipts and name(r["table"]) in self._opening and
                 type(r["revision"]) is int and last < r["revision"] <= self._rev,
                 "Invalid receipt sequence", "storage")
            last = r["revision"]
            for record, _ in self._epochs:
                need(last != record["through"]+1, "Receipt on ontology boundary", "storage")
                if last <= record["through"]:
                    need(r["table"] in record["opened"], "Receipt predates ledger", "storage")
                    break
            self._receipts[rid] = r
        # No speculative read survives a restart, so versions can start at zero.
        for table in self._opening:
            self.audit(table)

    def _ledger_archive(self, opening, receipt=None):
        if not self._ledgers or not self._path:
            return None
        entries = list(self._receipts.values())
        if receipt:
            entries.append(receipt)
        return {"opening": opening, "receipts": entries}

    def _opening_for(self, table, staged):
        t = self._schema.tables[table]
        need(table not in self._opening, "Ledger is sealed", "sealed")
        balances = [(k, r[t.balance_index]) for k, r in staged.items()]
        need(t.total_limit is None or sum(b for _, b in balances) <= t.total_limit,
             "Ledger total would exceed the configured limit", "total_limit")
        return self._opening | {table: balances}

    @serialized
    def prepare_transaction(self, plan, transaction):
        self._live()
        need(name(plan) not in self._transactions and plan not in self._plans,
             "Plan names are immutable", "exists")
        need(not self._workflow,"Use prepare_action for workflow transactions","sealed")
        tx = Transfer(self._schema, deepcopy(transaction), self._catalog.items, self._proofs.sources)
        self._transactions[plan] = tx
        return tx.explain()

    @serialized
    def audit(self, table):
        """Replay committed requests from opening balances, independently of the kernel."""
        self._live()
        t = self._table(table)
        need(table in self._opening, "Ledger has not been opened", "uninitialized")
        current = self._data[table]
        opening = self._opening[table]
        need(type(opening) is list, "Invalid opening records", "storage")
        replay = {}
        timeline = [(r["through"], s.tables[table]) for r, s in self._epochs
                    if table in r["opened"]] + [(self._rev, t)]
        epoch, policy = 0, timeline[0][1]

        def check(k, balance):
            need(type(k) is int and k in current and type(balance) is int,
                 "Invalid ledger row", "storage")
            row = replace(current[k], t.balance_index, balance)
            policy.validate(dict(zip(t.fields, row)))

        def advance(revision):
            nonlocal epoch, policy
            while revision > timeline[epoch][0]:
                epoch += 1
                previous, policy = policy, timeline[epoch][1]
                if previous.domains != policy.domains or previous.checks != policy.checks:
                    for key, balance in replay.items():
                        check(key, balance)

        for pair in opening:
            need(type(pair) in (tuple, list) and len(pair) == 2, "Invalid opening record", "storage")
            k, balance = pair
            check(k, balance)
            need(k not in replay, "Duplicate opening account", "storage")
            replay[k] = balance
        need(replay.keys() == current.keys(), "Opening accounts mismatch", "storage")
        total = sum(replay.values())
        need(t.total_limit is None or total <= t.total_limit, "Invalid initial total", "storage")
        minimum = min(replay.values())
        count = 0
        for r in self._receipts.values():
            if r["table"] != table:
                continue
            advance(r["revision"])
            src, dst, amount = r["source"], r["destination"], r["amount"]
            x, y = r["source_after"], r["destination_after"]
            check(src, x)
            check(dst, y)
            need(src != dst and type(amount) is int and amount > 0 and
                 x == replay[src] - amount and y == replay[dst] + amount and
                 x + y == replay[src] + replay[dst], "Receipt replay failed", "storage")
            replay[src], replay[dst] = x, y
            minimum = min(minimum, x, y)
            count += 1
        advance(self._rev)
        final = {k: row[t.balance_index] for k, row in current.items()}
        need(replay == final and sum(final.values()) == total, "Ledger mismatch", "storage")
        return {"table": table, "revision": self._rev, "commits": count, "accounts": len(final),
                "opening_total": total, "current_total": sum(final.values()),
                "minimum_balance_ever": minimum, "replay_ok": True}

    @serialized
    def history(self, table):
        self._live()
        need(name(table) in self._ledgers, "Expected ledger")
        return [dict(r) for r in self._receipts.values() if r["table"] == table]

    @serialized
    def explain_pair(self, plan, first, second):
        """Preview admission on this revision with an empty window, without reserving."""
        self._live()
        tx = self._transactions.get(name(plan))
        need(tx is not None, "Unknown transaction", "source")
        accounts = self._data[tx.table]
        for item in (first, second):
            keys(item, ["request_id", "source", "destination", "amount"])
            validate_request(tx, **item)
            need(item["source"] in accounts and item["destination"] in accounts,
                 "Both accounts must exist", "not_found")
            need(item["request_id"] not in self._receipts,
                 "Preview needs fresh request ids", "request_conflict")
        need(first["request_id"] != second["request_id"],
             "Preview needs distinct request ids", "request_conflict")
        a, b = first["source"], first["destination"]
        c, d = second["source"], second["destination"]
        label = pattern(a, b, c, d)
        proof = tx.parallel["cases"][label]
        preview = Window(self._mutex)
        preview.enter(tx, a, b, first["amount"])
        route = preview.choose(tx, c, d, second["amount"], accounts[c])
        out = {"revision": self._rev, "pattern": label, "independent": proof["independent"],
               "commutes": proof["commutes"]["status"], "admission": route or "wait"}
        if a == c:
            out.update(funded=proof["funded"]["status"], available=tx.available(accounts[c]),
                       requested=first["amount"] + second["amount"])
        return out

    @serialized
    def enable_commits(self, plan, partitions=8, merge_limit=32, access=None, adaptive=False, window=4096,
                       migration="global", step_rows=256, migration_workers=4, calibrate=False, timing="eager"):
        """Opt into an in-memory single-plan store before the first transfer."""
        self._live()
        tx = self._transactions.get(name(plan))
        need(tx is not None, "Unknown transaction", "source")
        need(type(partitions) is int and 1 <= partitions <= 1024 and
             type(merge_limit) is int and 1 <= merge_limit <= 32, "Invalid commit layout")
        need(type(adaptive) is bool and type(window) is int and window >= 32,
             "Expected adaptive boolean and window of at least 32 requests")
        need(migration in ("global", "staged", "parallel", "auto") and type(step_rows) is int
             and 1 <= step_rows <= 4096 and type(migration_workers) is int and 1 <= migration_workers <= 8,
             "Invalid migration strategy or step size")
        need(type(calibrate) is bool and (not calibrate or migration == "auto"),
             "Cost calibration requires automatic migration")
        need(timing in ("eager", "payback", "confidence") and (timing=="eager" or calibrate),
             "Learned timing requires calibrated automatic migration")
        if migration != "global":
            need(adaptive and partitions > 1 and not self._path and certified(tx),
                 "Local migration requires a certified adaptive in-memory plan", "unproved")
        need(self._native is None and not self._started, "Choose layout before first transfer", "busy")
        need(tx.table in self._opening, "Open ledger before choosing layout", "uninitialized")
        if self._path or tx.parallel["native_rule"]["status"] != "proved":
            return {"engine": "python", "reason": "persistence" if self._path else "unproved_guard"}
        from .native import CommitStore
        if not tx.permissions["independent"]:
            partitions = 1
        if not all(tx.permissions[k] for k in ("budget", "credit", "same_pair")):
            merge_limit = 1
        adaptive = adaptive and partitions > 1 and tx.permissions["independent"]
        store = CommitStore(self, plan, tx, partitions, merge_limit, access, adaptive, window,
                            migration, step_rows, migration_workers, calibrate, timing)
        if self._schedule and self._schedule.pending:
            need(plan == self._schedule.plan, "Schedule uses a different ledger", "schedule")
            store.set_schedule(self, self._rev, {}, self._schedule.floors)
        self._native = store
        return {"engine": "native", "plan": plan, "partitions": partitions, "merge_limit": merge_limit,
                **({"fact_policy": "native_rechecks"} if tx.hints else {}),
                "adaptive": adaptive, "migration": migration, "calibrate": calibrate, "timing": timing,
                "placement": self._native.layout["algorithm"], "reason": self._native.layout["reason"]}

    def transact_many(self, plan, requests, trace=False, agent=None):
        """Ordered stream of individual transactions. Not an all-or-nothing batch."""
        from .native import transfer_args
        need(agent is None or (type(agent) is str and agent.strip() and len(agent) <= 128),
             "Invalid agent label", "input")
        need(type(requests) is list and type(trace) is bool, "Expected request array and trace boolean")
        with self._mutex:
            self._live()
            tx = self._transactions.get(name(plan))
            need(tx is not None, "Unknown transaction", "source")
            self._started = True
            store = self._native
            need(not store or store.plan == plan, "Different native plan", "plan")
        if store:
            packet = store.pack(requests)
            return store.unpack(packet, store.apply(self, packet, trace, agent))
        tasks = [transfer_args(r) for r in requests]
        for task in tasks:
            validate_request(tx, *task)
            need(task[1] in self._data[tx.table] and task[2] in self._data[tx.table],
                 "Both accounts must exist", "not_found")
        replies = []
        for task in tasks:
            try:
                replies.append(self.transact(plan, *task))
            except DBError as e:
                if e.error["code"] != "request_conflict":
                    raise
                replies.append({"status": "request_conflict", "request_id": task[0]})
        return {"results": replies, "profile": {"engine": "python"}}

    def _evaluate(self, tx, mode, src, dst, amount, hit, *proof):
        return tx.code[mode][1](src, dst, amount, hit, *proof)

    def transact(self, plan, request_id, source, destination, amount, mode="verified", strategy="auto", agent=None):
        """Only immutable tuples leave the mutex. No external proposal can be committed."""
        with self._mutex:
            self._live()
            tx = self._transactions.get(name(plan))
            need(tx is not None, "Unknown transaction", "source")
            self._started = True
            store = self._native
        if store:
            need(strategy == "auto" and mode == "verified", "Native plan requires verified auto")
            task = dict(request_id=request_id, source=source, destination=destination, amount=amount)
            response = self.transact_many(plan, [task], agent=agent)
            reply = response["results"][0]
            need(reply["status"] != "request_conflict", "Request id has a different payload", "request_conflict")
            return reply | {"profile": response["profile"]}
        validate_request(tx, request_id, source, destination, amount)
        need(type(strategy) is str and strategy in ("auto", "occ"), "Unknown strategy")
        need(type(mode) is str and mode in tx.code, "Unknown execution mode")
        table = tx.table
        intent = {"request_id": request_id, "table": table, "source": source,
                  "destination": destination, "amount": amount}
        pair = ((table, source), (table, destination))
        hit = [0] * len(tx.sites)
        window = self._windows[table] if strategy == "auto" else None
        stats = {"strategy": strategy, "attempts": 0, "conflicts": 0, "version_pairs": 0,
                 "hits": hit, "fallback": False, "admission": None, "waits": 0, "wait_ns": 0,
                 "mismatches": 0, "rebased": 0, "retries": 0}
        proof = ()
        if tx.hints:
            stats["facts"] = {"lookups": 0, "reused": [0] * len(tx.sites)}

        def duplicate():
            receipt = self._receipts.get(request_id)
            if receipt is not None:
                need(all(receipt[k] == v for k, v in intent.items()),
                     "Committed request id has a different payload", "request_conflict")
                return {"status": "replayed", "receipt": dict(receipt), "profile": stats}

        def versions():
            return self._versions.get(pair[0], 0), self._versions.get(pair[1], 0)

        while True:
            # On repeated conflicts, perform a final attempt holding the mutex.
            stats["fallback"] = stats["conflicts"] >= 16
            with (self._mutex if stats["fallback"] else nullcontext()):
                with self._mutex:
                    while True:
                        self._live()
                        need(self._transactions.get(plan) is tx, "Transfer plan has changed",
                             "stale_ontology")
                        require_truth(tx.totals)
                        prior = duplicate()
                        if prior:
                            return prior
                        accounts = self._data[table]
                        need(source in accounts and destination in accounts,
                             "Both accounts must exist", "not_found")
                        src, dst = accounts[source], accounts[destination]
                        admission = (window.choose(tx, source, destination, amount, src)
                                     if window else "occ")
                        if admission:
                            break
                        # No reservations are held by a waiting request. Re-read
                        # everything (including the receipt) after every wakeup.
                        stats["waits"] += 1
                        start = perf_counter_ns()
                        window.wait()
                        stats["wait_ns"] += perf_counter_ns() - start
                    read = versions()
                    # Capture immutable bits under the same lock as both rows.
                    # A retry must discard all bits from its previous read.
                    if tx.hints and mode == "verified":
                        values = tuple(f.entries[source if role == "src" else destination].value
                                       for f, role in tx.hints)
                        proof = (values, stats["facts"]["reused"])
                        stats["facts"]["lookups"] += len(values)
                    stats["admission"] = admission
                    if window:
                        window.enter(tx, source, destination, amount)
                stats["attempts"] += 1
                stats["retries"] = stats["attempts"] - 1
                try:
                    result = self._evaluate(tx, mode, src, dst, amount, hit, *proof)
                except BaseException:
                    if window:
                        with self._mutex:
                            window.leave(source, destination, amount)
                    raise
                with self._mutex:
                    # Release under the publishing mutex. A waiter cannot enter
                    # until commit (including durable write) or abort completes.
                    if window:
                        window.leave(source, destination, amount)
                    self._live()
                    need(self._transactions.get(plan) is tx, "Transfer plan has changed",
                         "stale_ontology")
                    # Another table (e.g. backing reserves) may have changed
                    # while the immutable account tuples were evaluated.
                    require_truth(tx.totals)
                    prior = duplicate()
                    if prior:
                        return prior
                    stats["version_pairs"] += 1
                    live = versions()
                    if live != read:
                        stats["mismatches"] += 1
                        current = self._data[table]
                        s, d = current[source], current[destination]
                        # Also safe against arbitrary intervening OCC writes. A
                        # changed source must still fund a previously successful
                        # debit. A rejection can only survive a stable guard.
                        allowed = window and (
                            (live[0] == read[0] and tx.permissions["credit"]) or
                            (live[0] != read[0] and tx.permissions["budget"]
                             and not isinstance(result, int) and tx.available(s) >= amount))
                        if not allowed:
                            stats["conflicts"] += 1
                            continue
                        stats["rebased"] += 1
                        if not isinstance(result, int):
                            src, dst = s, d
                            result = (s[tx.index] - amount, d[tx.index] + amount)
                    if isinstance(result, int):
                        site = tx.sites[result]
                        if site["phase"] != "requires" or site["status"] == "proved":
                            raise DBError("invariant", "A proven condition failed", site=site)
                        return {"status": "rejected", "condition": site["condition"],
                                "revision": self._rev, "profile": stats}
                    x, y = result
                    # Merge into the latest table, never the copy read before evaluation.
                    staged = self._data[table].copy()
                    staged[source] = replace(src, tx.index, x)
                    staged[destination] = replace(dst, tx.index, y)
                    if self._schedule and self._schedule.blocks(self, table, staged, (source, destination)):
                        return {"status": "rejected", "condition": "scheduled",
                                "revision": self._rev, "profile": stats}
                    receipt = intent | {"source_after": x, "destination_after": y,
                                        "revision": self._rev + 1}
                    self._commit(table, staged, touched=(source, destination), receipt=receipt)
                    return {"status": "committed", "receipt": dict(receipt), "profile": stats}
