"""Reproduce the rule-vs-key retention test and verify its audit trail."""

import argparse
import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path

import bench_rust_vdl as parity

BASE = Path(__file__).resolve().parent
RESULT = BASE / "results/rust_keys.json"
MODES = ("auto", "adaptive")
PHASES = ("hot_a", "hot_b", "spread", "return_a")
CHILDREN = {
    "reservation": "Booking",
    "hr": "Leave",
    "health": "Prescription",
    "logistics": "Shipment",
    "saas": "Document",
}


def check(condition, label):
    if not condition:
        raise ValueError(label)


def validate(d, data):
    check(data["domain"] == d and data["agents"] == 4, d)
    check(data["groups"] * data["members"] == 1_000_000, "initial group count")
    check(tuple(data["modes"]) == MODES, "modes")
    check(tuple(p["name"] for p in data["phases"]) == PHASES, "phases")
    initial = data["initial"]
    check(initial[0]["audit"] == initial[1]["audit"], "seed")
    check(initial[0]["audit"]["rows"][CHILDREN[d]] == 1_000_000, "business rows")
    for phase, p in enumerate(data["phases"]):
        ends = p["end"]
        check(ends[0]["audit"] == ends[1]["audit"], f"{d} {phase} digest")
        check(ends[0]["audit"]["revision"] == 1 + 1024 * (phase + 1), "version")
        for i, mode in enumerate(MODES):
            report = ends[i]["proofs"]
            check(
                report["policy"] == mode and report["revision"] == ends[i]["audit"]["revision"],
                "stale plan",
            )
            check(
                sum(r["certificates"] for r in report["rules"]) == report["certificates"],
                "fact count",
            )
            check(len(p["blocks"][i]) == 8, "missing block")
            for b in p["blocks"][i]:
                check(b["operations"] == 128, "incomplete block")
                check(b["previous"] == b["retained"] + b["refreshed"] + b["removed"], "accounting")
        # Disjoint writer groups. No group from a previous phase should remain
        # after 1,024 successful commits with no further accesses to that group.
        offset = 320 if d == "logistics" else 0
        first = offset + (9 if phase == 1 else 1)
        expected = set(range(first, first + 4)) if phase != 2 else set()
        keys = {k for r in ends[1]["proofs"]["rules"] for k in r["sample_keys"]}
        check(keys == expected, f"{d}, phase {phase}, keys {keys}")
    for i, opened in enumerate(data["opened"]):
        end = data["phases"][-1]["end"][i]
        for field in ("revision", "rows", "sha256", "references"):
            check(opened["audit"][field] == end["audit"][field], field)
        check(opened["proofs"] == {**end["proofs"], "status": "reused"}, "restart")
    check(data["opened"][0]["audit"] == data["opened"][1]["audit"], "audit")


def combine(domains, phases):
    pairs = [d["phases"][j] for d in domains for j in phases]
    results = {}
    for i, mode in enumerate(MODES):
        blocks = [b for p in pairs for b in p["blocks"][i]]
        snapshots = [d["phases"][phases[-1]]["end"][i] for d in domains]

        def total(k, blocks=blocks):
            return sum(b[k] for b in blocks)

        n = total("operations")
        results[mode] = {
            "operations": n,
            "tps": n * 1e9 / total("wall_ns"),
            "verify_us": total("verify_ns") / (1000 * n),
            "candidate_rows": total("candidate_rows"),
            "reconstructed_rows": total("reconstructed_rows"),
            "hits": total("key_hits"),
            "misses": total("key_misses"),
            "expired": total("expired"),
            "fact_edits": total("created") + total("removed") + total("refreshed"),
            "facts": sum(s["proofs"]["certificates"] for s in snapshots),
            "routed_members": sum(s["proofs"]["routed_members"] for s in snapshots),
            "cached_rows": sum(s["proofs"]["cached_rows"] for s in snapshots),
            **{
                k: sum(s[k] for s in snapshots)
                for k in ("file_bytes", "proof_bytes", "facts_bytes")
            },
        }
        if len(phases) == 4:
            results[mode].update(
                init_s=sum(d["initial"][i]["init_ns"] for d in domains) / len(domains) / 1e9,
                open_s=sum(d["opened"][i]["open_ns"] for d in domains) / len(domains) / 1e9,
            )
    before, after = (results[m] for m in MODES)
    results["change_pct"] = {
        k: 100 * (after[k] / before[k] - 1) if before[k] else None for k in before
    }
    results["block_count"] = len(pairs) * 8
    results["wins"] = sum(
        a["wall_ns"] > b["wall_ns"] for p in pairs for a, b in zip(*p["blocks"], strict=True)
    )
    return results


def summary(domains):
    out = {}
    for name in [*domains, "combined"]:
        selected = list(domains.values()) if name == "combined" else [domains[name]]
        out[name] = {
            "total": combine(selected, list(range(len(PHASES)))),
            **{p: combine(selected, [i]) for i, p in enumerate(PHASES)},
        }
    return out


def run_test(name, root):
    env = {**os.environ, "VDB_KEYS_DIR": str(root)}
    for var in ("VDB_KEYS_SMOKE", "VDB_KEYS_DOMAIN"):
        env.pop(var, None)
    subprocess.run(
        [
            "cargo",
            "test",
            "--release",
            "--locked",
            "--lib",
            f"vdl::proof_bench::keys::{name}",
            "--",
            "--ignored",
            "--exact",
            "--nocapture",
        ],
        cwd=BASE.parents[1],
        env=env,
        check=True,
    )


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument(
        "--measured", type=Path, help="read one scale result per domain from a prior run directory"
    )
    args = arg.parse_args()
    subprocess.run(
        ["cargo", "build", "--locked", "--release", "--bin", "vdb"], cwd=BASE.parents[1], check=True
    )
    control = json.loads((BASE / "results/rust_vdl.json").read_text())
    with tempfile.TemporaryDirectory(dir=BASE) as t:
        tmp = Path(t)
        for d in parity.DOMAINS:
            parity.same(
                parity.compare(d, tmp, init_options=("--adaptive-proofs",)),
                control["domains"][d],
                d,
            )
        if args.measured is None:
            run_test("scale", tmp)
        root = args.measured or tmp
        domains = {d: json.loads((root / f"{d}.json").read_text()) for d in parity.DOMAINS}
        for d, r in domains.items():
            validate(d, r)
        run_test("recovery", tmp)
        crashes = json.loads((tmp / "crashes.json").read_text())
        check(
            len(crashes) == 10
            and {(k["domain"], k["phase"]) for k in crashes}
            == {(d, p) for d in domains for p in ("staged", "committed")},
            "crash matrix",
        )
        for c in crashes:
            check(
                c["audit"]["revision"] == (257 if c["phase"] == "staged" else 258), "crash version"
            )
    results = {
        "domains": domains,
        "summary": summary(domains),
        "crashes": crashes,
        "parity": control["totals"],
        "environment": {
            "platform": platform.platform(),
            "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
            "z3": subprocess.check_output(
                [os.environ.get("VDB_Z3", "z3"), "-version"], text=True
            ).strip(),
            "redb": "5.0.1",
            "durability": "Immediate",
        },
    }
    RESULT.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    for name, metrics in results["summary"].items():
        r = metrics["total"]
        print(
            name,
            *(round(r[m]["tps"]) for m in MODES),
            *(
                round(r["change_pct"][k], 2)
                for k in ("proof_bytes", "file_bytes", "verify_us", "tps", "open_s")
            ),
        )


if __name__ == "__main__":
    main()
