"""Differential tests against the live Python VDL implementation and durable Rust timings."""

import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
from itertools import groupby
from pathlib import Path

# The Python oracle is isolated from all Rust builds and installs.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pilot"))

from examples.domain_cases import MUTATIONS, mutate, scenarios
from vdl import DBError, Model, Store

from examples.domains import DOMAINS, ROOT, load

BASE = Path(__file__).resolve().parent
BIN = (Path(os.environ.get("CARGO_TARGET_DIR", BASE.parents[1] / "target")) / "release/vdb").resolve()
MODES = ("off", "verified", "recheck")


def same(actual, expected, context):
    if actual != expected:
        raise AssertionError((context, actual, expected))


def cli(*args, commands=None, reject=False):
    data = "".join(json.dumps(item) + "\n" for item in commands or [])
    p = subprocess.run(
        [BIN, *args], input=data, text=True, capture_output=True, check=False, timeout=90
    )
    same(p.returncode, int(reject), (args, p.stderr))
    if reject:
        return json.loads(p.stderr)["error"]
    results = [json.loads(line) for line in p.stdout.splitlines()]
    if commands is None:
        return results[0]["value"]
    same(len(results), len(commands), args)
    return results


def normalize(reports):
    # A SAT formula may have many different witnesses. Require a witness in both.
    for plan in reports.values():
        for check in plan["checks"]:
            same("counterexample" in check, check["stage"] == "runtime", check)
            check.pop("counterexample", None)
    return reports


def snapshots(db, actor, entities):
    return [sorted(db.read(t, actor=actor), key=lambda r: r["id"]) for t in entities]


def hashes(d):
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT / f"{d}.json", ROOT / f"{d}.seed.json")
    }


def compare(d, tmp, *, init_options=()):
    files = hashes(d)
    spec, seed = load(d)
    model = Model(spec)
    source, initial = ROOT / f"{d}.json", ROOT / f"{d}.seed.json"
    plans = normalize(cli("compile", source))
    same(plans, normalize(model.explain()), d)
    checks = [c for p in plans.values() for c in p["checks"]]
    business = [c for c in checks if c["kind"] != "range"]
    counts = {
        "actions": len(plans),
        "all_static": sum(all(c["stage"] == "static" for c in p["checks"]) for p in plans.values()),
        "invariants": sum(c.get("basis") == "invariants" for c in business),
        "guarded": sum(c.get("basis") == "guarded" for c in business),
        "runtime": sum(c["stage"] == "runtime" for c in business),
        "range_static": sum(c["stage"] == "static" and c["kind"] == "range" for c in checks),
        "range_runtime": sum(c["stage"] == "runtime" and c["kind"] == "range" for c in checks),
    }
    variants = []
    for path, value, expected in MUTATIONS[d]:
        altered = mutate(spec, path, value)
        variant = tmp / "invalid.json"
        variant.write_text(json.dumps(altered))
        failure = cli("compile", variant, reject=True)
        try:
            Model(altered)
        except DBError as e:
            same(failure["code"], expected, path)
            same(e.error["code"], expected, path)
            same(failure.get("condition"), e.error.get("condition"), path)
            if expected == "unsafe_action" and not failure.get("counterexample"):
                raise AssertionError(path)
        else:
            raise AssertionError(path)
        variants.append(
            {"path": path, "value": value, "error": expected, "condition": failure.get("condition")}
        )

    path = tmp / f"{d}.redb"
    init = cli("vdl-init", path, source, initial, *init_options)
    same(cli("open", path, reject=True)["code"], "format", d)
    cases = []
    entities = list(spec["entities"])

    def session(actor, commands):
        options = [] if actor is None else ["--actor", str(actor)]
        return cli("vdl-open", path, *options, commands=commands)

    reads = [{"op": "read", "table": t} for t in entities]
    with Store(model, seed) as db:
        same(init["revision"], db.audit()["revision"], d)
        for actor, steps in groupby(scenarios()[d], key=lambda x: x["actor"]):
            commands = []
            expected = []
            for step in steps:
                action = step["action"]
                args = step["args"]
                commands.append({"op": "run", "action": action, "args": args})
                try:
                    db.run(action, args, actor=actor)
                    code = result = "ok"
                except DBError as e:
                    code = e.error["code"]
                    result = e.error.get("condition", code)
                same(result, step["result"], step)
                rev = db.audit()["revision"]
                expected.append((code, result, rev))
                cases.append(dict(**step, revision=rev, code=code))
                if actor is not None or not model.actor:
                    commands.extend(reads)
                    expected.extend(snapshots(db, actor, entities))
            replies = session(actor, commands)
            for op, reply, want in zip(commands, replies, expected, strict=True):
                if op["op"] == "read":
                    same(reply.get("value"), want, (d, op))
                elif reply["ok"]:
                    same(("ok", "ok", reply["value"]["revision"]), want, (d, op))
                else:
                    err = reply["error"]
                    same((err["code"], err.get("condition", err["code"])), want[:2], (d, op))
        # Re-open from the single redb file, with no declaration supplied.
        audit = cli("vdl-audit", path)
        same(audit["revision"], db.audit()["revision"], d)
        for actor in [1, 2] if model.actor else [None]:
            replies = session(actor, [{"op": "explain"}, *reads])
            same(normalize(replies[0]["value"]), plans, d)
            same([r["value"] for r in replies[1:]], snapshots(db, actor, entities), d)
    same(files, hashes(d), d)
    counts["accepted"] = sum(step["code"] == "ok" for step in cases)
    counts["rejected"] = len(cases) - counts["accepted"]
    counts["invalid_models"] = len(variants)
    print(d, counts, flush=True)
    return {
        "files": files,
        "counts": counts,
        "plans": plans,
        "cases": cases,
        "invalid": variants,
        "reopened": audit,
    }


def summarize(samples):
    rows = {}
    for d in (*DOMAINS, "combined"):
        by_mode = {}
        for mode in MODES:
            rates = []
            for n in range(1, 13):
                subset = [
                    s
                    for s in samples
                    if s["round"] == n
                    and s["mode"] == mode
                    and (d == "combined" or s["domain"] == d)
                ]
                same(len(subset), 5 if d == "combined" else 1, (d, n))
                rates.append(
                    1e9 * sum(s["operations"] for s in subset) / sum(s["ns"] for s in subset)
                )
            by_mode[mode] = {
                "median": statistics.median(rates),
                "low": min(rates),
                "high": max(rates),
                "tps": rates,
            }
        v = by_mode["verified"]["median"]
        rows[d] = {
            "modes": by_mode,
            "vs_off_pct": 100 * (v / by_mode["off"]["median"] - 1),
            "vs_recheck_pct": 100 * (v / by_mode["recheck"]["median"] - 1),
        }
    return rows


def main():
    subprocess.run(
        ["cargo", "build", "--locked", "--release", "--bin", "vdb"], cwd=BASE.parents[1], check=True
    )
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        tmp = Path(folder)
        parity = {d: compare(d, tmp) for d in DOMAINS}
        totals = {
            k: sum(v["counts"][k] for v in parity.values()) for k in parity[DOMAINS[0]]["counts"]
        }
        print(totals, flush=True)
        subprocess.run(
            [
                "cargo",
                "test",
                "--locked",
                "--release",
                "--lib",
                "vdl::measure::durable",
                "--",
                "--ignored",
                "--exact",
                "--nocapture",
            ],
            cwd=BASE.parents[1],
            env={**os.environ, "VDB_MEASURE_DIR": folder},
            check=True,
        )
        samples = json.loads((tmp / "samples.json").read_text())
    summary = summarize(samples)
    env = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
        "z3": subprocess.check_output(
            [os.environ.get("VDB_Z3", "z3"), "-version"], text=True
        ).strip(),
    }
    report = {
        "environment": env,
        "domains": parity,
        "totals": totals,
        "throughput": summary,
        "samples": samples,
    }
    (BASE / "results/rust_vdl.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    for domain, row in summary.items():
        print(
            domain,
            *(round(row["modes"][mode]["median"]) for mode in MODES),
            round(row["vs_off_pct"], 2),
            round(row["vs_recheck_pct"], 2),
        )


if __name__ == "__main__":
    main()
