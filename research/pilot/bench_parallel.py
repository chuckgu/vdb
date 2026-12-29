"""Compare the two admission strategies on identical requests to a real in-memory VDB."""
from __future__ import annotations

import argparse
import json
import platform
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from statistics import median

import z3

from bench_transactions import ROOT, SCHEMA, PAY, account, replay, verify, workload
from vdb import Database

CASES = ("fan_in", "fan_out", "independent", "opposite", "mixed")
COMPATIBLE = ("fan_in", "fan_out", "independent", "same_pair")
STRATEGIES = ("occ", "auto")


def traffic(case, rounds):
    if case in ("fan_out", "same_pair"):
        opening = [account(1, 80 * rounds + 500, 500)]
        opening += [account(i, 0) for i in range(2, 10)]
        return opening, [[(f"agent-{i}-{j}", 1, 2 if case == "same_pair" else i+2, 10)
                          for j in range(rounds)] for i in range(8)]
    return workload(case, rounds)


class OverlapDB(Database):
    """Only for the controlled experiments. No extra work in the native benchmark."""
    def _evaluate(self, *args):
        result = super()._evaluate(*args)
        if self.sync is not None:
            if self.worker.first:
                self.worker.first = False
                self.sync.wait()
        else:
            time.sleep(0)  # yield on every evaluation, including OCC retries
        return result


def trial(case, data, strategy, schedule):
    opening, streams = data
    n = len(streams)
    same = schedule == "snapshot"
    if same and case not in COMPATIBLE:
        raise ValueError("Forcing the same snapshot would block an ordered transfer")
    sync = threading.Barrier(n, timeout=30) if same else None
    cls = Database if schedule == "native" else OverlapDB
    with cls(SCHEMA) as db:
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", opening)
        if cls is OverlapDB:
            db.sync, db.worker = sync, threading.local()

        def agent(tasks):
            answers = []
            try:
                start.wait()
                for task in tasks:
                    if same:
                        sync.wait()
                        db.worker.first = True
                    answers.append((task, db.transact("pay", *task, strategy=strategy)))
                return time.perf_counter_ns(), answers
            except BaseException:
                if same:
                    sync.abort()
                start.abort()
                raise

        # Release only after all workers have been created. The barrier action
        # records time while all workers are still waiting for release.
        clock = []
        start = threading.Barrier(n+1, action=lambda: clock.append(time.perf_counter_ns()), timeout=30)
        with ThreadPoolExecutor(max_workers=n) as pool:
            jobs = [pool.submit(agent, tasks) for tasks in streams]
            start.wait()
            completed = [job.result() for job in jobs]
        elapsed = max(t for t, _ in completed) - clock[0]

        # All correctness observations and metric reductions are outside the timer.
        responses = [item for _, batch in completed for item in batch]
        events, actual = db.history("accounts"), db.records("accounts")
        audit = db.audit("accounts")
        replay(opening, events, responses, actual)
        counts = Counter(reply["status"] for _, reply in responses)
        verify(counts["committed"] == len(events) == audit["commits"], "lost receipt")
        verify(len(responses) == sum(map(len, streams)), "lost request")
        if case in COMPATIBLE + ("opposite",):
            verify(len(events) == len(responses), "unexpected rejection")
        profiles = [r["profile"] for _, r in responses]
        metrics = {k: sum(p[k] for p in profiles) for k in
                   ("attempts", "mismatches", "conflicts", "retries", "rebased", "wait_ns", "fallback")}
        metrics["blocked"] = sum(p["waits"] > 0 for p in profiles)
        metrics["admissions"] = dict(Counter(p["admission"] for p in profiles))
        verify(metrics["conflicts"] + metrics["rebased"] == metrics["mismatches"], "bad accounting")
        verify(metrics["attempts"] == len(responses) + metrics["retries"], "retry mismatch")
        if strategy == "auto":
            verify(metrics["conflicts"] == metrics["retries"] == 0, "unexpected retry")
        if same:
            lower = 0 if case == "independent" else len(responses) - len(streams[0])
            verify(metrics["mismatches"] >= lower, "snapshot did not overlap")
            if strategy == "auto":
                verify(metrics["rebased"] == lower, "missed merge")
        return metrics | {"agents": n, "requests": len(responses), "committed": len(events),
                          "rejected": counts["rejected"], "elapsed_ns": elapsed,
                          "requests_s": len(responses)*1e9/elapsed, "commits_s": len(events)*1e9/elapsed,
                          "audit": audit, "replay_ok": True, "final": [r["balance"] for r in actual]}


def compare(case, rounds, schedule, trials, offset):
    data = traffic(case, rounds)
    samples = {s: [] for s in STRATEGIES}
    orders = []
    # One unmeasured warm-up per strategy and workload for timed runs.
    if schedule != "snapshot":
        for s in STRATEGIES:
            trial(case, traffic(case, min(rounds, 60)), s, schedule)
    for i in range(trials):
        order = STRATEGIES if (i+offset) % 2 == 0 else STRATEGIES[::-1]
        orders.append(order)
        for s in order:
            samples[s].append(trial(case, data, s, schedule))
        if case != "mixed":
            verify(samples["occ"][-1]["final"] == samples["auto"][-1]["final"], "final mismatch")
    summary = {}
    for s, runs in samples.items():
        summary[s] = {k: median(r[k] for r in runs) for k in (
            "attempts", "mismatches", "conflicts", "retries", "rebased", "blocked", "wait_ns",
            "committed", "rejected", "requests_s", "commits_s")}
        summary[s]["range_s"] = [min(r["requests_s"] for r in runs), max(r["requests_s"] for r in runs)]
    summary["ratio"] = summary["auto"]["requests_s"] / summary["occ"]["requests_s"]
    summary["faster_trials"] = sum(x["requests_s"] < y["requests_s"]
                                   for x, y in zip(samples["occ"], samples["auto"]))
    first = samples["auto"][0]
    print(f'{schedule:10s} {case:12s} retries {summary["occ"]["retries"]} -> {summary["auto"]["retries"]}'
          f'  waits {summary["auto"]["blocked"]}  req/s {summary["occ"]["requests_s"]:.0f} -> '
          f'{summary["auto"]["requests_s"]:.0f}  ({summary["ratio"]:.2f}x)', flush=True)
    return {"summary": summary, "runs": samples, "orders": orders,
            "agents": first["agents"], "requests": first["requests"]}


def compilation():
    no_cap = deepcopy(SCHEMA)
    del no_cap["tables"]["accounts"]["ledger"]["total_limit"]
    plans = {}
    for label, schema, spec in [
        ("pay", SCHEMA, PAY), ("no_cap", no_cap, PAY),
        ("limited", SCHEMA, PAY | {"requires": PAY["requires"] + ["dst_balance < 150"]}),
    ]:
        with Database(schema) as db:
            plans[label] = db.prepare_transaction("pay", spec)["parallel"]
    return plans


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=1000)
    parser.add_argument("--native-rounds", type=int, help="Per-agent length of ungated trials")
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--output", type=str, default="results/parallel.json")
    args = parser.parse_args()
    native = args.rounds if args.native_rounds is None else args.native_rounds
    if min(args.rounds, native, args.trials) < 1:
        parser.error("rounds and trials must be positive")
    report = {"rounds": args.rounds, "native_rounds": native, "trials": args.trials, "python": platform.python_version(),
              "z3": z3.get_version_string(), "switch_interval": sys.getswitchinterval(),
              "plans": compilation(), "schedules": {}}
    for schedule in ("snapshot", "native", "yield"):
        report["schedules"][schedule] = {
            case: compare(case, native if schedule == "native" else args.rounds, schedule, 1 if schedule == "snapshot" else args.trials, i)
            for i, case in enumerate(COMPATIBLE if schedule == "snapshot" else CASES)}
    path = ROOT / args.output
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    if (ROOT / "report_parallel.py").exists():
        from report_parallel import render
        render(report, path.with_suffix(".html"))


if __name__ == "__main__":
    main()
