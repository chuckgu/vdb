"""Durable Python VDB and Rust/redb compared over the same synchronous JSONL pipes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parent
BIN = Path(os.environ.get("CARGO_TARGET_DIR", ROOT.parents[1] / "target")) / "release" / "vdb"
SCHEMA = ROOT.parent / "pilot/examples/schema.json"
OUTPUT = ROOT / "results/core.json"
# (input size, requests, records per request)
CASES = {
    "single": (0, 200, 1),
    "append": (5000, 100, 1),
    "batch": (0, 100, 100),
    "bulk": (0, 1, 10000),
    "update": (5000, 100, 1),
    "get": (5000, 500, 1),
    "records": (10000, 10, 10000),
}


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def encode(request):
    return (json.dumps(request, separators=(",", ":")) + "\n").encode()


def decode(raw):
    response = json.loads(raw)
    check(response["ok"], response)
    return response["value"]


def exchange(child, raw):
    child.stdin.write(raw)
    child.stdin.flush()
    line = child.stdout.readline()
    if not line:
        raise RuntimeError(f"engine stopped with {child.poll()}")
    return line


def ask(child, op, **args):
    return decode(exchange(child, encode(dict(op=op, **args))))


@contextmanager
def process(command):
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=ROOT.parent / "pilot")
    try:
        yield child
        child.stdin.close()
        check(child.wait(timeout=30) == 0, "nonzero exit")
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        child.stdout.close()
        child.stdin.close()


def account(i):
    return dict(id=i, balance=100000 + i * 3, held=i % 41)


def workload(name, engine):
    n, requests, size = CASES[name]
    expected = [account(i + 1) for i in range(n)]
    inputs = []
    for j in range(requests):
        if name == "records":
            data = dict(op="records", table="accounts")
        elif name in ("get", "update"):
            key = 1 + (j * 3137) % n
            if name == "update":
                expected[key - 1]["balance"] += 1
            if engine == "python":
                data = dict(op="run", plan="point", args=dict(key=key))
            elif name == "get":
                data = dict(op="get", table="accounts", key=key)
            else:
                data = dict(
                    op="txn",
                    changes=[dict(op="update", table="accounts", key=key, add={"balance": 1})],
                )
        else:
            rows = [account(len(expected) + i + 1) for i in range(size)]
            expected.extend(rows)
            data = dict(op="ingest", table="accounts", rows=rows)
        inputs.append(encode(data))
    return inputs, expected


def trial(name, engine, binary, path):
    n, requests, size = CASES[name]
    inputs, expected = workload(name, engine)
    if engine == "python":
        reopen = [sys.executable, "-B", "-u", "-m", "vdb", "--file", str(path)]
        initial = reopen + ["--schema", str(SCHEMA)]
    else:
        subprocess.run([binary, "init", path, SCHEMA], stdout=subprocess.DEVNULL, check=True)
        initial = reopen = [binary, "open", path]
    with process(initial) as db:
        check(ask(db, "describe")["revision"] == 0, "dirty start")
        if n:
            ask(db, "ingest", table="accounts", rows=[account(i + 1) for i in range(n)])
        if name in ("get", "update") and engine == "python":
            q = {"from": "accounts", "params": {"key": "Id"}, "where": ["id == key"]}
            if name == "get":
                q["select"] = {k: k for k in account(1)}
            else:
                q["set"] = {"balance": "balance + 1"}
            ask(db, "prepare", plan="point", query=q)
        # Exactly one outstanding request at a time. Prebuilt client requests,
        # no client JSON decoding or correctness assertions inside the timer.
        start = perf_counter_ns()
        responses = [exchange(db, raw) for raw in inputs]
        elapsed = perf_counter_ns() - start
        for j, raw in enumerate(responses):
            r = decode(raw)
            if name == "records":
                check(r == expected, "incorrect scan")
            elif name in ("get", "update"):
                key = 1 + (j * 3137) % n
                if engine == "python" or name == "get":
                    row = r["rows"][0] if engine == "python" else r["row"]
                    check(row == expected[key - 1], "wrong value")
            else:
                check(r["rows"] == size, "batch count mismatch")
        revision = int(n > 0) + (0 if name in ("get", "records") else requests)
        check(ask(db, "describe")["revision"] == revision, "revision")
        check(ask(db, "records", table="accounts") == expected, "before restart")
    disk = path.stat().st_size
    start = perf_counter_ns()
    with process(reopen) as db:
        current = ask(db, "describe")["revision"]
        ready = perf_counter_ns() - start
        check(current == revision, "restart revision")
        actual = ask(db, "records", table="accounts")
        check(actual == expected, "restart data")
    digest = hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest()
    return dict(
        ns=elapsed,
        rows_per_second=requests * size * 1e9 / elapsed,
        bytes=disk,
        reopen_ns=ready,
        revision=revision,
        rows=len(actual),
        sha256=digest,
    )


def experiment(binary, repeats):
    results = {}
    with TemporaryDirectory(dir=ROOT, prefix=".bench-") as directory:
        for name, (seed, requests, size) in CASES.items():
            trials = {"python": [], "rust": []}
            for j in range(repeats):
                for engine in list(trials) if j % 2 == 0 else reversed(trials):
                    path = Path(directory) / f"{name}-{j}-{engine}.db"
                    trials[engine].append(trial(name, engine, binary, path))
                    path.unlink()
            fingerprints = {
                (row["sha256"], row["revision"]) for rows in trials.values() for row in rows
            }
            check(len(fingerprints) == 1, ("engine mismatch", name))
            rates = {
                k: median([v["rows_per_second"] for v in group]) for k, group in trials.items()
            }
            ratio = rates["rust"] / rates["python"]
            results[name] = dict(
                seed=seed,
                requests=requests,
                batch=size,
                samples=trials,
                median_rows_s=rates,
                speedup=ratio,
            )
            print(
                f"{name:>9} {rates['python']:10,.1f} {rates['rust']:10,.1f} {ratio:6.2f}x",
                flush=True,
            )
    return dict(
        repeats=repeats,
        python=platform.python_version(),
        platform=platform.platform(),
        rustc=subprocess.check_output(["rustc", "--version"], text=True).strip(),
        binary=subprocess.check_output([binary, "--version"], text=True).strip(),
        redb="5.0.1",
        cases=results,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--binary", type=Path, default=BIN)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    check(args.repeats > 0, "positive repetitions required")
    d = experiment(args.binary.resolve(), 1 if args.check else args.repeats)
    if args.check:
        saved = json.loads(OUTPUT.read_text())
        for name, r in d["cases"].items():
            for engine, rows in r["samples"].items():
                for key in ("sha256", "rows", "revision"):
                    check(
                        rows[0][key] == saved["cases"][name]["samples"][engine][0][key], (name, key)
                    )
    else:
        OUTPUT.write_text(json.dumps(d, indent=2) + "\n")
