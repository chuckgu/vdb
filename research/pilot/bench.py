"""Paired, deterministic profiling. Run from this directory with Python 3.10+."""
import argparse
import gc
import json
import platform
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import z3

from vdb import Database

ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT/"examples/schema.json").read_text())
SCHEMA["tables"]["copied"] = {"key": "id", "fields": {"id": "Id", "gross": "Money", "locked": "Money"},
                               "checks": ["locked <= gross"]}
DEMO = [json.loads(line) for line in (ROOT/"examples/session.jsonl").read_text().splitlines()]
ELIGIBLE, QUOTE, SAVE = (step["query"] for step in DEMO[:3])
REFUND = {"from": "payments", "params": {"amount": "Positive"},
          "set": {"refunded": "refunded + amount"}}
CASES = {
    "typed": [("eligible", ELIGIBLE, {}), ("quote", QUOTE, {"fee": 3000}), ("save", SAVE, {})],
    "copy": [("eligible", ELIGIBLE, {}), ("quote", dict(QUOTE, **{"from": "copied"}), {"fee": 3000}),
             ("save", SAVE, {})],
    "all": [("eligible", dict(ELIGIBLE, where=[]), {}), ("quote", QUOTE, {"fee": 3000}),
            ("save", SAVE, {})],
    "refund": [("refund", REFUND, {"amount": 3000})],
    "guarded": [("refund", dict(REFUND, where=["paid - refunded >= amount"]), {"amount": 3000})],
    "credit": [("credit", {"from": "accounts", "params": {"amount": "Positive"},
                           "set": {"balance": "balance + amount"}}, {"amount": 3000})],
}


def inputs(n):
    accounts, payments = [], []
    for i in range(n):
        held = (i * 73) % 30000
        free = 5000 + (i * 37) % 10000
        accounts.append({"id": i+1, "balance": held + free, "held": held})
        payments.append({"id": i+1, "paid": held + free, "refunded": held})
    return {"accounts": accounts, "payments": payments}


def prepare(db, case):
    start = perf_counter_ns()
    for name, query, _ in CASES[case]:
        db.prepare(name, query)
    return perf_counter_ns() - start


def trace(case, data, mode):
    """Instrumented runs capture every executed contract site and compare full outputs."""
    detail, outputs = {}, []
    table = CASES[case][0][1]["from"]
    with Database(SCHEMA) as d:
        prepare(d, case)
        detail["ingest"] = d.ingest(table, data[table])
        for key, _, args in CASES[case]:
            res = d.run(key, args, mode, profile=True, limit=len(data[table]))
            rows = res.pop("rows")
            outputs.append(rows)
            detail[key] = res["profile"] | {"rows": res["count"], "scan": res["scanned"]}
            if key == "eligible" and case == "copy":
                # A real JSON round trip discards the evidence carried by the in-session handle.
                external = json.loads(json.dumps(rows))
                detail["reimport"] = d.ingest("copied", external)
        outputs.append(d.records(d.explain(key)["target"]))
        plans = {k: d.explain(k) for k, _, _ in CASES[case]}
        return detail, outputs, plans


def measure_cases(data):
    results = {}
    saved = None
    for case in CASES:
        checked, baseline, _ = trace(case, data, "checked")
        verified, result, plans = trace(case, data, "verified")
        if baseline != result:
            raise RuntimeError(f"Output mismatch for {case}")
        if case in ("typed", "copy"):
            if saved is not None and result != saved:
                raise RuntimeError("Comparison of the same inputs was not equivalent")
            saved = result
        for k, plan in plans.items():
            for i, site in enumerate(plan["sites"]):
                if checked[k]["hits"][i] != checked[k]["rows"]:
                    raise RuntimeError("Missing reference guard")
                expected = 0 if site["status"] == "proved" else checked[k]["hits"][i]
                if verified[k]["hits"][i] != expected:
                    raise RuntimeError("Elision not reflected by observed counts")
        totals = [sum(v["checks"] for v in detail.values()) for detail in (checked, verified)]
        sites = [s for plan in plans.values() for s in plan["sites"]]
        results[case] = {"plans": plans, "checked": checked, "verified": verified,
                         "counts": totals, "same_output": True, "sites": len(sites),
                         "proved": sum(s["status"] == "proved" for s in sites)}
        print(case, "checks", totals, "proved", results[case]["proved"], "/", len(sites))
    return results


def timed(data, mode):
    # Fresh in-memory tables, same programs. No profile counters or result serialization.
    with Database(SCHEMA) as db:
        times = {"prepare": prepare(db, "typed")}
        start = perf_counter_ns()
        db.ingest("accounts", data["accounts"])
        times["ingest"] = perf_counter_ns() - start
        for key, _, args in CASES["typed"]:
            start = perf_counter_ns()
            db.run(key, args, mode, profile=False, limit=0)
            times[key] = perf_counter_ns() - start
        times["execution"] = sum(times[k] for k in ("ingest", "eligible", "quote", "save"))
        return times


def benchmark(n, repeats):
    data = inputs(n)
    results = measure_cases(data)
    samples = {"checked": [], "verified": []}
    for mode in samples:
        timed(data, mode)
    for i in range(repeats):
        for mode in (list(samples) if i % 2 == 0 else reversed(samples)):
            gc.collect()
            gc.disable()
            try:
                samples[mode].append(timed(data, mode))
            finally:
                gc.enable()
    ms = {mode: {k: round(median(t[k] for t in values)/1e6, 4) for k in values[0]}
          for mode, values in samples.items()}
    print("Median milliseconds", ms)
    return {"n": n, "pairs": repeats, "python": platform.python_version(),
            "z3": z3.get_version_string(), "system": platform.system(), "results": results,
            "median_ms": ms, "samples_ns": samples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=40000)
    parser.add_argument("--pairs", type=int, default=11)
    options = parser.parse_args()
    if min(options.rows, options.pairs) < 1:
        parser.error("positive row and pair counts required")
    metrics = benchmark(options.rows, options.pairs)
    dest = ROOT/"results"
    dest.mkdir(exist_ok=True)
    (dest/"metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    if (ROOT/"report.py").exists():
        from report import render
        render(metrics, dest/"report.html")
