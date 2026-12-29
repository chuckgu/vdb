"""Reproduce the concurrent proof comparison, crash tests and live Python parity."""

import argparse
import json
import os
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path

import bench_rust_vdl as parity

BASE = Path(__file__).resolve().parent
RESULT = BASE / "results/rust_retention.json"
SIZES = (8, 768, 3072)
MODES = ("none", "all", "auto")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def summarize(data):
    rows = data["samples"]
    rounds = data["rounds"]
    check(len(rows) == len(MODES) * rounds * len(SIZES) * len(parity.DOMAINS), "sample count")
    check(
        {(s["domain"], s["phase"]) for s in data["crashes"]}
        == {(d, p) for d in parity.DOMAINS for p in ("staged", "committed")},
        "crash cases",
    )
    check(len(data["crashes"]) == 10, "crash count")
    fingerprints = {}
    for s in rows:
        audit = s["restart"]["audit"]
        size = s["groups"] * s["per_group"]
        key = (s["domain"], size)
        check(fingerprints.setdefault(key, audit) == audit, f"different final states for {key}")
        check(audit["revision"] == s["run"]["operations"] + 1 == 513, "lost revision")
        if s["mode"] != "none":
            p = s["restart"]["proofs"]
            check(p["status"] == "reused" and p["revision"] == audit["revision"], "restart missed")
            check(p["policy"] == s["mode"], "policy mismatch")
            check(
                sum(rule["certificates"] for rule in p["rules"]) == p["certificates"], "group count"
            )
            if s["mode"] == "auto":
                selection = p["selection"]
                check(selection["planned_at"] + p["window_commits"] == p["revision"], "stale plan")
                check(selection["observations"] == 64, "missing profile")
                for rule, decision in zip(p["rules"], selection["rules"], strict=True):
                    check(
                        rule["rule"] == decision["rule"]
                        and rule["persisted"] == decision["persist"],
                        "plan mismatch",
                    )
                    check(rule["persisted"] or rule["certificates"] == 0, "unexpected fact")
            r = s["run"]
            check(r["retained"] + r["refreshed"] + r["removed"] == r["previous"], "fact accounting")
    for item in data["crashes"]:
        if item["phase"] == "staged":
            check(item["audit"] == fingerprints[(item["domain"], 768)], "staged data leaked")
        else:
            check(item["audit"]["revision"] == 514, "durable write lost")

    def metrics(size, domain, mode, n):
        selected = [
            s
            for s in rows
            if s["groups"] * s["per_group"] == size
            and (domain == "combined" or s["domain"] == domain)
            and s["mode"] == mode
            and s["round"] == n
        ]
        check(len(selected) == (5 if domain == "combined" else 1), "missing matched sample")

        def total(field):
            return sum(s["run"][field] for s in selected)

        reports = [s["restart"]["proofs"] for s in selected if s["restart"]["proofs"]]
        return {
            "certificates": sum(p["certificates"] for p in reports),
            "rules_saved": sum(r["persisted"] for p in reports for r in p["rules"]),
            "switches": sum(p["selection"]["switches"] for p in reports if p.get("selection")),
            "edits": sum(total(k) for k in ("created", "refreshed", "removed")),
            "tps": total("operations") * 1e9 / total("wall_ns"),
            "verify_us": total("verify_ns") / total("operations") / 1e3,
            "open_ms": sum(s["restart"]["open_ns"] for s in selected) / len(selected) / 1e6,
            "candidate_rows": total("candidate_rows") / total("operations"),
            "kb": sum(s["bytes"] for s in selected) / 1024,
            "retained_pct": 100 * total("retained") / max(1, total("previous")),
            "derived_pct": 100 * total("derived_retained") / max(1, total("derived_previous")),
            "reads": total("aggregate_reads"),
        }

    def compare(size, domain):
        result = {}
        for mode in MODES:
            points = [metrics(size, domain, mode, n) for n in range(1, rounds + 1)]
            result[mode] = {k: statistics.median(p[k] for p in points) for k in points[0]}
            result[mode]["trials"] = points
        for first, second in (("none", "all"), ("none", "auto"), ("all", "auto")):
            old, new = result[first], result[second]
            result[f"{second}_vs_{first}"] = {
                "tps_delta": 100 * (new["tps"] / old["tps"] - 1),
                "wins": sum(
                    q["tps"] > p["tps"] for p, q in zip(old["trials"], new["trials"], strict=True)
                ),
                "verify_saved": 100 * (1 - new["verify_us"] / old["verify_us"]),
                "open_saved": 100 * (1 - new["open_ms"] / old["open_ms"]),
            }
        result["recovery_pp"] = (
            result["auto_vs_none"]["tps_delta"] - result["all_vs_none"]["tps_delta"]
        )
        return result

    return {str(n): {d: compare(n, d) for d in (*parity.DOMAINS, "combined")} for n in SIZES}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--measured", type=Path, help="summarize an existing raw experiment")
    args = parser.parse_args()
    subprocess.run(
        ["cargo", "build", "--release", "--locked", "--bin", "vdb"], cwd=BASE.parents[1], check=True
    )
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        temp = Path(folder)
        controls = json.loads((BASE / "results/rust_vdl.json").read_text())
        for name in parity.DOMAINS:
            parity.same(parity.compare(name, temp), controls["domains"][name], name)
        file = args.measured
        if file is None:
            subprocess.run(
                [
                    "cargo",
                    "test",
                    "--locked",
                    "--release",
                    "--lib",
                    "vdl::proof_bench::retention",
                    "--",
                    "--ignored",
                    "--exact",
                    "--nocapture",
                ],
                check=True,
                cwd=BASE.parents[1],
                env={**os.environ, "RETENTION_DIR": folder},
            )
            file = temp / "measured.json"
        data = json.loads(file.read_text())
    data["summary"] = summarize(data)
    data["parity"] = controls["totals"]
    data["environment"] = {
        "platform": platform.platform(),
        "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
        "z3": subprocess.check_output(
            [os.environ.get("VDB_Z3", "z3"), "-version"], text=True
        ).strip(),
        "redb": "5.0.1",
        "durability": "Immediate",
    }
    RESULT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    for size, group in data["summary"].items():
        for d, r in group.items():
            print(
                size,
                d,
                *(round(r[k]["tps"]) for k in MODES),
                *(
                    round(r[k]["tps_delta"], 2)
                    for k in ("all_vs_none", "auto_vs_none", "auto_vs_all")
                ),
                r["auto_vs_all"]["wins"],
            )


if __name__ == "__main__":
    main()
