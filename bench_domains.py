"""VDL cross-domain study. Model compilation and live execution have separate budgets."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import z3

from examples.domain_cases import MUTATIONS, mutate, scenarios
from examples.domains import DOMAINS, ROOT, load
from vdb import Database, DBError
from vdl import Model, Store

BASE = Path(__file__).parent
OUTPUT = BASE / "results/domains.json"


def fingerprint():
    h = sha256()
    for package in ("vdb", "vdl"):
        for path in sorted((BASE / package).iterdir()):
            if path.suffix in (".py", ".cpp", ".hpp"):
                h.update(path.name.encode() + b"\0" + path.read_bytes())
    return h.hexdigest()


def check(ok, info):
    if not ok:
        raise AssertionError(info)


def summarize(reports):
    counts = Counter()
    for p in reports.values():
        counts["actions"] += 1
        if all(c["stage"] == "static" for c in p["checks"]):
            counts["without_residual"] += 1
        for c in p["checks"]:
            if c["kind"] == "range":
                counts["range_" + c["stage"]] += 1
            else:
                counts["business"] += 1
                counts[c.get("basis", "runtime")] += 1
                if c["stage"] == "static":
                    counts["static"] += 1
    return counts


def snapshot(store, domain, source):
    actors = [1, 2] if domain == "saas" else [None]
    return {
        str(actor): {t: store.read(t, actor=actor) for t in source["entities"]} for actor in actors
    }


def experiment():
    digest = fingerprint()
    catalog = json.loads((ROOT / "catalog.json").read_text())
    results, total = {}, Counter()
    for domain, steps in scenarios().items():
        spec, opening = load(domain)
        with patch.object(
            Database, "__init__", side_effect=AssertionError("DB opened by compiler")
        ):
            m = Model(spec)
            report = m.explain()
            mutants = []
            for path, value, expected in MUTATIONS[domain]:
                try:
                    Model(mutate(spec, path, value))
                except DBError as e:
                    check(e.error["code"] == expected, (domain, path, e.error))
                    mutants.append(dict(path=path, value=value, error=e.error))
                else:
                    raise AssertionError((domain, path, "accepted invalid declaration"))
        counts = summarize(report)
        counts["compile_rejections"] += len(mutants)
        names = set(spec["rules"])
        for label, action in spec["actions"].items():
            for contract in ("require", "ensure"):
                names.update(label + "." + x for x in action.get(contract, {}))
        counts["named"] += len(names)
        requested = catalog[domain]["rules"]
        check(requested.keys() <= names and len(requested) == 5, (domain, "missing policy"))
        counts["catalog"] += len(requested)
        counts["outside"] += 1
        check({s["action"] for s in steps} == set(report), (domain, "missing execution"))
        check(fingerprint() == digest, "compiler changed between models")
        with Store(m, opening) as db:
            with patch.object(z3.Solver, "check", side_effect=AssertionError("live solver call")):
                for case in steps:
                    before = snapshot(db, domain, spec)
                    revision = db.audit()["revision"]
                    try:
                        db.run(case["action"], case["args"], actor=case["actor"])
                        actual = "ok"
                    except DBError as e:
                        actual = e.error.get("condition", e.error["code"])
                        check(before == snapshot(db, domain, spec), (case, "partial write"))
                    check(actual == case["result"], (domain, case, actual))
                    counts["committed" if actual == "ok" else "rejected"] += 1
                    check(db.audit()["revision"] == revision + (actual == "ok"), (case, "revision"))
                final = snapshot(db, domain, spec)
        total.update(counts)
        results[domain] = dict(
            catalog[domain],
            summary=counts,
            plans=report,
            mutants=mutants,
            scenarios=steps,
            final=final,
            declaration=spec,
        )
    check(list(results) == list(DOMAINS), "domain mismatch")
    return dict(compiler=digest, domains=results, totals=total)


def stable(data):
    # Countermodels need not be unique. Compare all other decisions and results.
    fixed = deepcopy(data)
    for d in fixed["domains"].values():
        for a in d["plans"].values():
            for c in a["checks"]:
                c.pop("counterexample", None)
        for case in d["mutants"]:
            case["error"].pop("counterexample", None)
    return fixed


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    data = experiment()
    if args.check:
        check(stable(data) == stable(json.loads(OUTPUT.read_text())), "changed result")
    else:
        OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    for key, d in data["domains"].items():
        print(key, dict(d["summary"]))
    print("all", dict(data["totals"]))
