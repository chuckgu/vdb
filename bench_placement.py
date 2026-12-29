"""Paired measurements on unseen streams using the same instrumented C++ engine."""
from __future__ import annotations

import argparse
import json
import platform
import random
import subprocess
from pathlib import Path
from statistics import median

import z3

from bench_commits import ROOT, account, library, load, trial, verify

CASES = ("cross", "communities", "aliases", "fan_in", "mixed", "drift")
TRAIN, TEST = 7231, 65239
AGENTS = 8


def workload(case, rounds, *, training):
    """Each stream is sequential. Different streams run concurrently."""
    rng = random.Random(TRAIN if training else TEST)
    if case in ("cross", "fan_in"):
        # The earlier benchmark's fixed pairs. Historical frequencies are sampled
        # independently. The future requests alternate between the two pairs.
        rows, streams = load(case, rounds)
        if training:
            for i, stream in enumerate(streams):
                for j in range(rounds):
                    a = 1+i+8*rng.randrange(2)
                    b = 33 if case == "fan_in" else 17+(i+1)%8+8*((a-1)//8)
                    stream[j] = (f"old-{i}-{j}", a, b, 1)
        return rows, streams
    if case == "mixed" and not training:
        return load("mixed", rounds)
    keys = list(range(1, 129))
    random.Random(1301).shuffle(keys)  # latent communities, not provided to the compiler
    groups = [keys[i*16:i*16+16] for i in range(8)]
    if case == "drift" and not training:
        # Explicit adverse shift to locally numbered actors.
        groups = [[k for k in keys if k % 8 == i] for i in range(8)]
    rows = [account(k, 500 + rounds*100*AGENTS, 500) for k in sorted(keys)]
    streams = []
    for i in range(AGENTS):
        tasks = []
        for j in range(rounds):
            if case == "aliases":
                # Every edge is already local. Disjoint workers nevertheless
                # contend for the same modulo partitions.
                a = 1+8*i+rng.randrange(8)
                b = a+64
            elif case in ("communities", "drift"):
                a, b = rng.sample(groups[i], 2)
                if rng.random() < 0.05:
                    b = rng.choice(groups[(i+rng.randrange(1, 8))%8])
            elif case == "mixed":
                a, b = rng.sample(range(1, 17), 2)
            else:
                raise ValueError(case)
            tasks.append((f'{"old" if training else "new"}-{i}-{j}', a, b, rng.randint(1, 100)))
        streams.append(tasks)
    return rows, streams


def history(case, count):
    _, streams = workload(case, count, training=True)
    return [[[a, b] for _, a, b, _ in stream] for stream in streams]


def matrices(streams, slots):
    """Post-timing route counts and per-worker partition touches."""
    owners = dict(slots)
    routes = [[0]*AGENTS for _ in range(AGENTS)]
    workers = [[0]*AGENTS for _ in streams]
    for i, stream in enumerate(streams):
        for _, src, dst, _ in stream:
            a, b = owners[src], owners[dst]
            routes[a][b] += 1
            workers[i][a] += 1
            if a != b:
                workers[i][b] += 1
    return routes, workers


def experiment(case, rounds, trials, samples, offset):
    access = history(case, samples)
    traffic = workload(case, rounds, training=False)
    configurations = {"modulo": None, "auto": access}
    runs = {k: [] for k in configurations}
    layouts, orders = {}, []

    def execute(key, data):
        measured = trial(case, data, "merge", access=configurations[key], capture_layout=True)
        plan = measured.pop("placement")
        if key in layouts:
            verify(plan["slots"] == layouts[key]["slots"], "non-deterministic mapping")
        else:
            layouts[key] = plan
        return measured

    for key in runs:
        execute(key, workload(case, min(rounds, 128), training=False))
    for i in range(trials):
        order = list(runs)
        if (offset + i) % 2:
            order.reverse()
        orders.append(order)
        for key in order:
            runs[key].append(execute(key, traffic))
        if case != "mixed":
            verify(runs["modulo"][-1]["final"] == runs["auto"][-1]["final"], "final mismatch")
    summary = {}
    for key, results in runs.items():
        summary[key] = {k: median(row[k] for row in results)
                        for k, value in results[0].items() if type(value) in (int, float)}
        r = summary[key]
        matrix, r["workers"] = matrices(traffic[1], layouts[key]["slots"])
        verify(sum(map(sum, matrix))-sum(matrix[j][j] for j in range(8)) == r["cross_requests"],
               "partition matrix mismatch")
        r["routes"] = matrix
        print(f'{case:12s} {key:7s} {layouts[key]["algorithm"]:8s} '
              f'cross {r["cross_requests"]:6} blocked {r["blocked"]:6} wait {r["wait_per_request_ns"]:6.0f}ns '
              f'kernel {r["kernel_s"]:10,.0f} API {r["requests_s"]:9,.0f}', flush=True)
    return dict(placements=layouts, runs=runs, summary=summary, orders=orders)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=4096)
    parser.add_argument("--trials", type=int, default=9)
    parser.add_argument("--samples", type=int, default=512)
    parser.add_argument("--output", type=Path, default=Path("results/placement.json"))
    a = parser.parse_args()
    if min(a.rounds, a.trials, a.samples) < 1:
        parser.error("positive counts required")
    library()
    data = dict(python=platform.python_version(), z3=z3.get_version_string(), agents=AGENTS,
                partitions=8, merge_limit=32, sample_seed=TRAIN, test_seed=TEST, samples=a.samples,
                compiler=subprocess.check_output(["c++", "--version"], text=True).splitlines()[0],
                rounds=a.rounds, trials=a.trials,
                cases={case: experiment(case, a.rounds, a.trials, a.samples, i)
                       for i, case in enumerate(CASES)})
    dest = ROOT / a.output
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, indent=2) + "\n")
    if (ROOT/"report_placement.py").exists():
        from report_placement import render
        render(data, dest.with_suffix(".html"))


if __name__ == "__main__":
    main()
