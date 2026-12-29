"""Contending clients of the real VDB engine. Instrumentation is only in this harness."""
from __future__ import annotations

import argparse
import json
import platform
import random
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import z3

from vdb import Database, DBError

ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "examples/ledger.json").read_text())
PAY = json.loads((ROOT / "examples/transfers.jsonl").read_text().splitlines()[0])["transaction"]


def account(i, value, held=0):
    return {"id": i, "balance": value, "held": held}


def verify(ok, context):
    if not ok:
        raise AssertionError(context)


class ObservedDB(Database):
    """Deliberately overlap snapshots. Never change the transfer or publication logic."""
    def __init__(self, agents, path=None):
        self.gate = threading.Barrier(agents, timeout=15)
        self.worker = threading.local()
        self.scans = 0
        self.min_seen = None
        self.initial = None
        super().__init__(SCHEMA, path)

    def _evaluate(self, *args):
        value = super()._evaluate(*args)
        if self.worker.first:
            self.worker.first = False
            self.gate.wait()   # all agents have evaluated the same pre-commit state
        return value

    def _commit(self, table, staged, **kwargs):
        super()._commit(table, staged, **kwargs)
        # An independent, full-table observation while the commit mutex is held.
        # These debug scans are outside the generated kernel and its counters.
        rows = self.records(table)
        total = sum(r["balance"] for r in rows)
        if self.initial is None:
            self.initial = total
            self.min_seen = min(r["balance"] for r in rows)
        else:
            self.scans += 1
        verify(total == self.initial, "non-conserving published state")
        for row in rows:
            verify(row["balance"] >= row["held"] >= 0, "overdrawn published state")
            self.min_seen = min(self.min_seen, row["balance"])


def workload(case, rounds):
    n = 2 if case in ("duel", "opposite") else 8
    steps = 1 if case in ("duel", "duplicate") else rounds
    rng = random.Random(2046)
    if case == "duel":
        opening = [10000, 0, 0]
    elif case == "opposite":
        opening = [steps*10, steps*10]
    elif case == "independent":
        opening = [steps*10]*n + [0]*n
    elif case == "fan_in":
        opening = [steps*10]*n + [0]
    elif case == "duplicate":
        opening = [10000, 0]
    elif case == "mixed":
        opening = [10000]*16
    else:
        raise ValueError(case)
    rows = [account(i, v, 500 if case == "mixed" else 0) for i, v in enumerate(opening, 1)]
    streams = []
    for i in range(1, n+1):
        stream = []
        for j in range(steps):
            rid = f"agent-{i}-{j}"
            if case == "duel":
                task = (rid, 1, i+1, 7000)
            elif case == "opposite":
                task = (rid, i, 3-i, 10)
            elif case == "duplicate":
                task = ("once", 1, 2, 7000)
            elif case == "fan_in":
                task = (rid, i, n+1, 10)
            elif case == "independent":
                task = (rid, i, n+i, 10)
            else:
                a, b = rng.sample(range(1, 17), 2)
                task = (rid, a, b, rng.randint(1, 5000))
            stream.append(task)
        streams.append(stream)
    return rows, streams


def replay(opening, events, responses, actual):
    """Validate even failed operations at the revision where they were decided."""
    balances = {r["id"]: r["balance"] for r in opening}
    held = {r["id"]: r["held"] for r in opening}
    history = {e["request_id"]: e for e in events}
    verify(len(history) == len(events), "duplicate publication")
    rejected = {}
    for task, reply in responses:
        rid, src, dst, amount = task
        if reply["status"] == "rejected":
            rejected.setdefault(reply["revision"], []).append(task)
        else:
            e = history[rid]
            verify(reply["receipt"] == e and (src, dst, amount) ==
                   (e["source"], e["destination"], e["amount"]), "receipt mismatch")
    for revision in range(1, len(events)+2):
        if revision > 1:
            event = events[revision-2]
            verify(event["revision"] == revision, "non-contiguous publication")
            x, y, a = event["source"], event["destination"], event["amount"]
            verify(balances[x] - held[x] >= a, "unfunded transfer")
            balances[x] -= a
            balances[y] += a
            verify(balances[x] == event["source_after"] and balances[y] == event["destination_after"],
                   "serial replay mismatch")
        for _, src, _, amount in rejected.pop(revision, []):
            verify(balances[src] - held[src] < amount, "spurious rejection")
    verify(not rejected, "unknown rejection revision")
    verify(balances == {r["id"]: r["balance"] for r in actual}, "final balances differ")


def experiment(case, rounds=1000, mode="verified", path=None):
    opening, streams = workload(case, rounds)
    with ObservedDB(len(streams), path) as db:
        info = db.prepare_transaction("pay", PAY)
        db.prepare("sum_all", {"from": "accounts", "sum": {"total": "balance"},
                               "returns": {"total": "Money"}}, strict=True)
        db.ingest("accounts", opening)

        def agent(tasks):
            answers = []
            try:
                for task in tasks:
                    db.gate.wait()  # everyone finished the preceding round
                    db.worker.first = True
                    answers.append((task, db.transact("pay", *task, mode=mode, strategy="occ")))
                return answers
            except BaseException:
                db.gate.abort()
                raise

        with ThreadPoolExecutor(max_workers=len(streams)) as pool:
            responses = [item for stream in pool.map(agent, streams) for item in stream]
        counts = Counter(reply["status"] for _, reply in responses)
        stats = [reply["profile"] for _, reply in responses]
        hits = [sum(profile["hits"][i] for profile in stats) for i in range(len(info["sites"]))]
        summary = {key: sum(profile[key] for profile in stats)
                   for key in ("attempts", "conflicts", "version_pairs", "fallback")}
        summary.update({k: counts[k] for k in ("committed", "rejected", "replayed")})
        events = db.history("accounts")
        actual = db.records("accounts")
        audit = db.audit("accounts")
        replay(opening, events, responses, actual)
        verify(audit["current_total"] == db.run("sum_all")["rows"][0]["total"] == db.initial,
               "SUM and audit disagree")
        verify(audit["minimum_balance_ever"] == db.min_seen, "minimum mismatch")
        verify(db.scans == len(events) == counts["committed"], "missing commit")
        if case == "duel":
            verify((counts["committed"], counts["rejected"], summary["conflicts"]) == (1, 1, 1),
                   "two concurrent withdrawals")
        if case == "duplicate":
            verify(counts["committed"] == 1 and counts["replayed"] == len(streams)-1,
                   "duplicate delivery")
        if case == "independent":
            verify(summary["conflicts"] == 0, "unnecessary conflict")
        if case in ("opposite", "fan_in"):
            verify(summary["conflicts"] >= rounds*(len(streams)-1), "missed conflicts")
        if case in ("independent", "opposite", "fan_in"):
            verify(counts["committed"] == len(responses), "unexpected rejection")
        return summary | {"agents": len(streams), "requests": len(responses), "hits": hits,
                          "checks": sum(hits), "audited_commits": db.scans, "audit": audit,
                          "final": [r["balance"] for r in actual], "mode": mode,
                          "sample": events[:3], "serial_replay": True}


def compilation():
    cases = {}
    with Database(SCHEMA) as db:
        db.prepare_transaction("pay", PAY)
        cases["bounded"] = db.explain("pay")
        for k, q in [
            ("no_funds_check", dict(PAY, requires=PAY["requires"][1:])),
            ("mint", dict(PAY, set=dict(PAY["set"], dst_balance="dst_balance + amount + 1"))),
            ("wrong_amount", dict(PAY, set={"src_balance": "src_balance", "dst_balance": "dst_balance"}))
        ]:
            try:
                db.prepare_transaction(k, q)
            except DBError as e:
                verify(e.error["code"] == "unproved", "unexpected error")
                cases[k] = e.error
            else:
                raise AssertionError("bad transfer installed")
    unbounded = deepcopy(SCHEMA)
    del unbounded["tables"]["accounts"]["ledger"]["total_limit"]
    with Database(unbounded) as db:
        db.prepare_transaction("pay", PAY)
        cases["no_cap"] = db.explain("pay")
    return cases


def main():
    parser = argparse.ArgumentParser(description="Multi-agent VDB transfer experiment")
    parser.add_argument("--rounds", type=int, default=1000)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    results = {}
    for case in ("duel", "independent", "fan_in", "opposite", "duplicate", "mixed"):
        r = results[case] = experiment(case, args.rounds)
        print(case, *(f"{k}={r[k]}" for k in ("committed", "rejected", "replayed", "conflicts", "checks")))
    baseline = experiment("independent", args.rounds, "checked")
    verify(baseline["final"] == results["independent"]["final"], "baseline mismatch")
    print("checked independent", baseline["checks"])
    data = {"rounds": args.rounds, "python": platform.python_version(), "z3": z3.get_version_string(),
            "plans": compilation(), "cases": results, "checked": baseline}
    dest = ROOT/"results"
    dest.mkdir(exist_ok=True)
    (dest/"transactions.json").write_text(json.dumps(data, indent=2) + "\n")
    if (ROOT/"report_transactions.py").exists():
        from report_transactions import render
        render(data, dest/"transactions.html")


if __name__ == "__main__":
    main()
