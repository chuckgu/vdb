"""Reproducible predicate counts and a separate contended correctness run."""
import argparse
import json
import platform
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import z3

from bench_transactions import ROOT, PAY, account, verify
from vdb import Database

SCHEMA = json.loads((ROOT / "examples/facts.json").read_text())
PRED = "balance - held >= 100"
TX = dict(PAY, amount_type="Small")
Q = {"from": "accounts", "select": {"id": "id", "net": "balance - held - 80"},
     "returns": {"net": "Money"}}
N, REQUESTS, PERIOD, AGENTS = 1024, 4096, 64, 8
SEED = 70421


def workload(kind, n=N):
    rng = random.Random(SEED)
    rows = []
    for i in range(1, n + 1):
        held = rng.randrange(20)
        free = 2000 if kind == "funded" else rng.randrange(201)
        rows.append(account(i, free + held, held))
    tasks = []
    for i in range(REQUESTS):
        src, dst = rng.sample(range(1, n + 1), 2)
        tasks.append((str(i), src, dst, rng.randint(1, 100)))
    return rows, tasks


def configure(d, stored):
    start = perf_counter_ns()
    if stored:
        d.certify("liquid", "accounts", PRED)
    built = perf_counter_ns()
    tx = dict(TX, using_facts={"src": ["liquid"]}) if stored else TX
    d.prepare_transaction("pay", tx)
    q = dict(Q, where_facts=["liquid"]) if stored else dict(Q, where=[PRED])
    d.prepare("q", q, strict=True)
    return {"build_ns": built-start if stored else 0, "compile_ns": perf_counter_ns()-built}


def reference(rows, tasks):
    """Independent sequential replay, explicitly rechecking every row after each commit."""
    free = {r["id"]: r["balance"] - r["held"] for r in rows}
    statuses, scans = [], []
    full = touched = flips = 0
    flags = {i: v >= 100 for i, v in free.items()}
    for k, (_, src, dst, amount) in enumerate(tasks, 1):
        if free[src] < amount:
            statuses.append("rejected")
        else:
            statuses.append("committed")
            free[src] -= amount
            free[dst] += amount
            flags2 = {i: v >= 100 for i, v in free.items()}
            full += len(flags2)
            for i in (src, dst):
                verify(flags2[i] == (free[i] >= 100), "changed-key oracle")
                touched += 1
                flips += int(flags2[i] != flags[i])
            flags = flags2
        if k % PERIOD == 0:
            scans.append([{"id": i, "net": free[i]-80} for i in free if flags[i]])
    return (statuses, scans, free), dict(full=full, touched=touched, flips=flips)


def measure(rows, tasks, stored, oracle):
    with Database(SCHEMA) as d:
        d.ingest("accounts", rows)
        times = configure(d, stored)
        statuses, scans = [], []
        query = guard = reused = lookups = 0
        start = perf_counter_ns()
        for k, task in enumerate(tasks, 1):
            reply = d.transact("pay", *task)
            statuses.append(reply["status"])
            p = reply["profile"]
            guard += p["hits"][0]
            if stored:
                reused += p["facts"]["reused"][0]
                lookups += p["facts"]["lookups"]
            if k % PERIOD == 0:
                out = d.run("q", profile=True, limit=N)
                scans.append(out["rows"])
                profile = out["profile"]
                if stored:
                    lookups += profile["facts"]["lookups"]
                    query += profile["facts"]["filter_checks"]
                else:
                    query += profile["filter_rows"]  # exactly one original WHERE
        times["work_ns"] = perf_counter_ns() - start
        free = {r["id"]: r["balance"] - r["held"] for r in d.records("accounts")}
        verify((statuses, scans, free) == oracle, "decision, projection or balance mismatch")
        audit = d.audit("accounts")
        maintenance = {}
        if stored:
            fact = d.explain_fact("liquid")
            maintenance = fact["session"].copy()
            maintenance["checked"] -= N
            maintenance["touched"] -= N
            del maintenance["inserted"]
            verify(fact["positive"] == sum(x >= 100 for x in free.values()), "coverage")
            verify(d.run("q", mode="checked", limit=N)["rows"] == scans[-1], "checked result")
        counts = dict(query=query, guard=guard, reused=reused, lookups=lookups,
                      build=N if stored else 0, maintenance=maintenance, audit=audit)
        counts["total"] = query + guard + counts["build"] + maintenance.get("checked", 0)
        return times, counts


def compare(kind, trials):
    rows, tasks = workload(kind)
    oracle, comparison = reference(rows, tasks)
    runs = {"plain": [], "stored": []}
    results = {}
    for i in range(trials):
        order = ("plain", "stored") if not i % 2 else ("stored", "plain")
        for label in order:
            timing, counts = measure(rows, tasks, label == "stored", oracle)
            verify(counts == results.setdefault(label, counts), "nonrepeatable counts")
            runs[label].append(timing)
    return dict(oracle=comparison, counts=results, runs=runs, equal=True)


class Overlap(Database):
    """Force the first reads to overlap. No sleep or change to engine decisions."""
    def __init__(self):
        super().__init__(SCHEMA)
        self.barrier = threading.Barrier(AGENTS, timeout=20)
        self.local = threading.local()

    def _evaluate(self, *args):
        result = super()._evaluate(*args)
        if not getattr(self.local, "started", False):
            self.local.started = True
            self.barrier.wait()
        return result


def concurrent():
    rows, tasks = workload("mixed", 32)
    rows[0] = account(1, 135)
    for i in range(AGENTS):
        tasks[i] = (str(i), 1, i+2, 80)
    with Overlap() as d:
        d.ingest("accounts", rows)
        configure(d, True)

        def worker(i):
            return [(task, d.transact("pay", *task, strategy="occ")) for task in tasks[i::AGENTS]]

        with ThreadPoolExecutor(AGENTS) as pool:
            pairs = [p for batch in pool.map(worker, range(AGENTS)) for p in batch]
        audit = d.audit("accounts")
        verify(len(pairs) == REQUESTS and audit["commits"] == sum(r["status"] == "committed"
               for _, r in pairs), "incomplete execution")
        # Reconstruct each revision. A rejection is ordered after the receipt
        # at that revision and before the next receipt.
        free = {r["id"]: r["balance"] - r["held"] for r in rows}
        attempts = hits = reuse = 0
        lowest = min(free.values())
        events = []
        for task, reply in pairs:
            ok = reply["status"] == "committed"
            rev = reply["receipt"]["revision"] if ok else reply["revision"]
            events.append((rev, not ok, task))
            p = reply["profile"]
            attempts += p["attempts"]
            hits += p["hits"][0]
            reuse += p["facts"]["reused"][0]
        flips = 0
        for _, rejected, (_, src, dst, amount) in sorted(events):
            verify((free[src] < amount) == rejected, "invalid decision at commit revision")
            if not rejected:
                before = free[src], free[dst]
                free[src] -= amount
                free[dst] += amount
                lowest = min(lowest, free[src])
                flips += int((before[0] >= 100) != (free[src] >= 100))
                flips += int((before[1] >= 100) != (free[dst] >= 100))
        verify(free == {r["id"]: r["balance"]-r["held"] for r in d.records("accounts")}, "final state")
        verify(d.run("q", limit=N)["rows"] == [{"id": k, "net": v-80}
               for k, v in free.items() if v >= 100], "stale facts")
        stats = d.explain_fact("liquid")["session"]
        verify(stats["gained"] + stats["lost"] == flips, "missed change")
        return dict(agents=AGENTS, requests=REQUESTS, attempts=attempts, checked=hits,
                    reused=reuse, audit=audit, minimum_free=lowest, flips=flips, equal=True)


def edits():
    with Database(SCHEMA) as d:
        d.ingest("quotes", [dict(id=i, tag=i, net=(i-1) % 200) for i in range(1, 1001)])
        d.certify("enough", "quotes", "net >= 100")
        d.prepare("passRows", {"from": "quotes", "where_facts": ["enough"],
                               "select": {"id": "id"}})
        out = []
        for label, assignment, condition in [
            ("unrelated", {"tag": "1"}, []),
            ("increase", {"net": "net + 20"}, []),
            ("decrease", {"net": "net - 20"}, []),
            ("output", {"net": "120"}, ["id <= 100"]),
            ("point", {"net": "net - 50"}, ["id == 1"])]:
            d.prepare(label, {"from": "quotes", "set": assignment, "where": condition})
            d.run(label)
            verify(d.run("passRows", limit=1000) == d.run("passRows", mode="checked", limit=1000),
                   "incremental result")
            info = d.explain_fact("enough")
            out.append(dict(label=label, positive=info["positive"], **info["last"]))
        d.ingest("offers", [dict(id=i, gross=i+100, fee=501) for i in range(401, 1401)])
        # Split the cohort evenly around 500 before shifting both operands.
        d.certify("eligible", "offers", "gross - fee >= 500")
        d.prepare("both", {"from": "offers", "params": {"bump": "Small"},
                           "set": {"gross": "gross + bump", "fee": "fee + bump"}})
        d.run("both", {"bump": 20})
        d.prepare("kept", {"from": "offers", "where_facts": ["eligible"], "select": {"id": "id"}})
        verify(d.run("kept", limit=1000) == d.run("kept", limit=1000, mode="checked"), "equivalence")
        info = d.explain_fact("eligible")
        out.append(dict(label="equivalent", positive=info["positive"], **info["last"]))
        return out


def check(data):
    verify(data["config"] == config(), "configuration")
    for kind in ("funded", "mixed"):
        case = data["cases"][kind]
        a, b = (case["counts"][k] for k in ("plain", "stored"))
        fields = b["maintenance"]
        n = case["oracle"]
        verify(case["equal"] and a["audit"] == b["audit"], "results")
        audit = b["audit"]
        verify(audit["replay_ok"] and audit["opening_total"] == audit["current_total"] and
               audit["minimum_balance_ever"] >= 0, "audit")
        verify(n["full"] == N*audit["commits"] and n["flips"] == fields["gained"]+fields["lost"]
               and n["touched"] == fields["touched"] == 2*audit["commits"]
               and fields["touched"] == fields["checked"] + fields["preserved"], "maintenance")
        verify(a["query"] == N * (REQUESTS//PERIOD) and a["guard"] == REQUESTS
               and a["total"] == a["query"] + a["guard"] == b["lookups"]
               and b["query"] == 0 and b["guard"] + b["reused"] == REQUESTS
               and b["total"] == N + fields["checked"] + b["guard"], "counts")
        verify(all(len(runs) == data["trials"] and all(x["work_ns"] > 0 for x in runs)
                   for runs in case["runs"].values()), "timings")
        print(kind, a["total"], "->", b["total"], "work ms",
              [round(median(t["work_ns"] for t in runs)/1e6, 2) for runs in case["runs"].values()])
    c = data["concurrent"]
    verify(c["agents"] == AGENTS and c["attempts"] == c["checked"] + c["reused"]
           and c["attempts"] >= REQUESTS + AGENTS-1 and c["equal"] and c["minimum_free"] >= 0
           and c["audit"]["opening_total"] == c["audit"]["current_total"], "concurrency")
    verify([e["checked"] for e in data["edits"]] == [0, 500, 600, 0, 1, 0] and
           data["edits"][-1]["equivalent"] == 1000, "edits")


def config():
    return dict(accounts=N, requests=REQUESTS, scan_period=PERIOD, seed=SEED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=6)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "results/facts.json")
    opts = parser.parse_args()
    if opts.check:
        check(json.loads(opts.output.read_text()))
    else:
        verify(opts.trials > 0, "positive trial count")
        data = dict(config=config(), trials=opts.trials, python=platform.python_version(),
                    z3=z3.get_version_string(), cases={k: compare(k, opts.trials)
                    for k in ("funded", "mixed")}, concurrent=concurrent(), edits=edits())
        check(data)
        opts.output.write_text(json.dumps(data, indent=2) + "\n")
