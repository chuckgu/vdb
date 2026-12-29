"""Isolate commit locking from frontend costs and from delta folding."""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter_ns as now

import z3

from bench_transactions import ROOT, SCHEMA, PAY, account, workload, replay, verify
from vdb import Database
from vdb.native import library

CASES = ("independent", "cross", "fan_in", "fan_out", "mixed")
LAYOUTS = {"global": (1, 1), "striped": (8, 1), "merge": (8, 32), "previous": None,
           "two": (2, 1), "four": (4, 1)}


def load(case, rounds):
    if case == "mixed":
        return workload("mixed", rounds)
    # Two alternating account pairs per agent. The independent streams cannot
    # be folded, so any speedup there is from partitioning alone.
    rows = [account(k, rounds*10+500, 500) for k in range(1, 34)]
    rows[-1]["balance"] = 80*rounds+500
    streams = []
    for i in range(8):
        tasks = []
        for j in range(rounds):
            src = i+1+8*(j % 2)
            dst = src+16
            if case == "cross":
                dst = 17 + (i+1)%8 + 8*(j % 2)
            if case == "fan_in":
                dst = 33
            if case == "fan_out":
                src = 33
            tasks.append((f"agent-{i}-{j}", src, dst, 10))
        streams.append(tasks)
    return rows, streams


def request(t):
    return dict(zip(("request_id", "source", "destination", "amount"), t))


def overlap(spans):
    # Sweep half-open intervals after all workers finish. No shared tracing counter.
    edges = sorted(pair for a, b in spans if a < b for pair in ((a, 1), (b, -1)))
    peak = active = last = covered = simultaneous = 0
    for t, delta in edges:
        if active:
            covered += t-last
        if active >= 2:
            simultaneous += t-last
        active += delta
        peak, last = max(peak, active), t
    return peak, simultaneous/max(covered, 1)


def trial(case, data, layout, tracing=True, *, access=None, capture_layout=False):
    rows, streams = data
    requests = [list(map(request, tasks)) for tasks in streams]
    with Database(SCHEMA) as db:
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", rows)
        if LAYOUTS[layout]:
            p, m = LAYOUTS[layout]
            cfg = db.enable_commits("pay", p, m, access=access)
            verify(cfg["partitions"] == p and cfg["merge_limit"] == m, cfg)
        store = db._native
        start = []
        ready = threading.Barrier(len(streams), action=lambda: start.append(now()), timeout=60)
        stage = threading.Barrier(len(streams), timeout=60)

        def worker(idx):
            try:
                ready.wait()
                if store:
                    # Same call path as transact_many, plus two timed phase barriers.
                    # Avoid mixing Python unpacking with peers' native commit measurements.
                    packet = store.pack(requests[idx])
                    stage.wait()
                    raw = store.apply(db, packet, trace=tracing)
                    stage.wait()
                    out = store.unpack(packet, raw)
                    result, profile = out["results"], out["profile"]
                else:
                    result = [db.transact("pay", *t) for t in streams[idx]]
                    profile = None
                return now(), result, profile
            except BaseException:
                ready.abort()
                stage.abort()
                raise

        with ThreadPoolExecutor(max_workers=len(streams)) as pool:
            batches = list(pool.map(worker, range(len(streams))))
        duration = max(t for t, _, _ in batches) - start[0]
        begin = now()
        actual = db.records("accounts")
        snapshot_ns = now()-begin
        events = db.history("accounts")
        replies = [(task, r) for tasks, (_, batch, _) in zip(streams, batches)
                   for task, r in zip(tasks, batch)]
        audit = db.audit("accounts")
        replay(rows, events, replies, actual)
        n = sum(map(len, streams))
        verify(n == len(replies) and len(events) == sum(r["status"] == "committed" for _, r in replies),
               "missing request or receipt")
        verify(case == "mixed" or len(events) == n, "unfunded input")
        observations = dict(requests=n, commits=len(events), rejected=n-len(events),
                            duration_ns=duration, snapshot_ns=snapshot_ns, requests_s=n*1e9/duration,
                            ready_to_read_s=n*1e9/(duration+snapshot_ns), audit=audit,
                            final=[r["balance"] for r in actual])
        if store:
            profiles = [p for _, _, p in batches]
            ns = max(p["end"] for p in profiles)-min(p["start"] for p in profiles)
            counters = {k: sum(p[k] for p in profiles) for k in
                        ("groups", "acquisitions", "blocked", "wait", "holds", "cross_requests", "cross_committed",
                         "multi", "merged", "writes", "committed", "fallback", "id_wait")}
            verify(counters["committed"] == len(events), "native count mismatch")
            if capture_layout:
                placement = store.layout
                owners = dict(placement["slots"])
                crosses = sum(owners[a] != owners[b] for (_, a, b, _), _reply in replies)
                approved = sum(owners[e["source"]] != owners[e["destination"]] for e in events)
                verify(crosses == counters["cross_requests"] and approved == counters["cross_committed"],
                       "native partition counts differ from request and receipt replay")
                observations.update(placement=placement, compile_ns=placement["compile_ns"],
                                    blocked_share=counters["blocked"]/max(1, counters["acquisitions"]))
            peak, share = overlap(span for p in profiles for span in p.get("spans", ()))
            if tracing and layout == "global":
                verify(peak <= 1 and share == 0, "global overlap")
            if case == "independent":
                verify(not counters["merged"], "invalid fold")
            if layout != "merge":
                verify(counters["writes"] == 2*len(events), "unmerged write count")
            observations.update(counters, kernel_ns=ns, kernel_s=n*1e9/ns, commits_s=len(events)*1e9/ns,
                                wait_per_request_ns=counters["wait"]/n, peak=peak, overlap=share)
        return observations


def compare(case, rounds, trials):
    traffic = load(case, rounds)
    layouts = list(LAYOUTS) if case == "independent" else list(LAYOUTS)[:4]
    runs = {key: [] for key in layouts}
    for key in layouts:
        trial(case, load(case, min(64, rounds)), key)
    orders = []
    for i in range(trials):
        offset = i % len(layouts)
        order = layouts[offset:]+layouts[:offset]
        if i//len(layouts) % 2:
            order.reverse()
        orders.append(order)
        for key in order:
            runs[key].append(trial(case, traffic, key))
        if case != "mixed":
            verify(len({tuple(rs[-1]["final"]) for rs in runs.values()}) == 1, "layout mismatch")
    summary = {}
    for key, samples in runs.items():
        summary[key] = {k: median(r[k] for r in samples) for k, v in samples[0].items()
                        if type(v) in (float, int)}
        for k in ("kernel_s", "requests_s"):
            if k in samples[0]:
                rates = [r[k] for r in samples]
                summary[key][k+"_range"] = [min(rates), max(rates)]
        r = summary[key]
        print(f'{case:12} {key:10} core {r.get("kernel_s", 0):10,.0f} api {r["requests_s"]:9,.0f} '
              f'wait {r.get("wait_per_request_ns", 0):,.0f}ns peak {r.get("peak", 0)} '
              f'overlap {r.get("overlap", 0):.1%} writes {r.get("writes", 0)}', flush=True)
    return {"runs": runs, "summary": summary, "orders": orders}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=4096)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--output", type=Path, default=Path("results/commits.json"))
    a = parser.parse_args()
    if min(a.rounds, a.trials) < 1:
        parser.error("positive counts required")
    library()
    data = dict(python=platform.python_version(), z3=z3.get_version_string(), agents=8,
                compiler=subprocess.check_output(["c++", "--version"], text=True).splitlines()[0],
                cpus=len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
                trials=a.trials, rounds=a.rounds, layouts=LAYOUTS,
                cases={key: compare(key, a.rounds, a.trials) for key in CASES})
    dest = ROOT / a.output
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, indent=2) + "\n")
    if (ROOT/"report_commits.py").exists():
        from report_commits import render
        render(data, dest.with_suffix(".html"))


if __name__ == "__main__":
    main()
