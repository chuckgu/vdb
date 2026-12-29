"""Reproducible multi-table experiment. SQLite is an independent oracle, never the VDB backend."""
from __future__ import annotations

import argparse
import gc
import json
import platform
import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import z3

from vdb import Database

ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "examples/commerce.json").read_text())
SESSION = [json.loads(line) for line in (ROOT / "examples/commerce.jsonl").read_text().splitlines()]
BASE, SETTLE, SAVE = [s["query"] for s in SESSION[:3]]
TAG = {"from": "tags", "as": "tag", "left": "shop", "right": "shop"}
CASES = ("direct", "copy", "no_filter", "wide", "many", "many_raw", "having", "dedup")


def dataset(shops):
    rates = [{"id": i+1, "fee": 300 + 55*i} for i in range(8)]
    businesses = [{"id": i, "tier": (i-1) % 8 + 1, "reserve": 1 + (i*173) % 5000}
                  for i in range(1, shops+1)]
    tags = [{"id": i+1, "shop": i//2+1} for i in range(2*shops)]
    orders = []
    for i in range(shops*10):
        shop = businesses[i % shops]
        fee = rates[shop["tier"]-1]["fee"]
        # Exactly one order per shop fails the 5,000 KRW contribution filter.
        contribution = 1000 if i < shops else 5000 + (i*71) % 50000
        orders.append({"id": i+1, "shop": shop["id"], "gross": fee + contribution})
    return {"orders": orders, "shops": businesses, "rates": rates, "tags": tags}


def setup(case):
    schema = deepcopy(SCHEMA)
    totals, settle = deepcopy(BASE), deepcopy(SETTLE)
    if case in ("many", "many_raw", "having"):
        totals["join"].append(TAG)
    if case in ("no_filter", "many_raw"):
        totals["where"] = []
    if case == "having":
        totals["having"] = ["lines <= 1000000"]
    if case == "wide":
        del schema["types"]["OrderId"]["max"]
    if case == "copy":
        settle["from"] = "imported"
    plans = {}
    if case == "dedup":
        plans["tagged"] = {"from": "tags", "group_by": ["shop"], "count": "tag_count"}
        totals["join"].append({**TAG, "from": "@tagged", "at_most_one": True})
    return schema, plans | {"totals": totals, "settle": settle, "save": SAVE}


def reference(data, case):
    """Independent bag semantics for these specific queries, including the empty case."""
    tags = case in ("many", "many_raw", "having")
    use_filter = case not in ("no_filter", "many_raw")
    with closing(sqlite3.connect(":memory:")) as db:
        for table, spec in SCHEMA["tables"].items():
            if table not in data:
                continue
            cols = list(spec["fields"])
            db.execute(f'CREATE TABLE {table} (' + ','.join(c+' INTEGER' for c in cols) + ')')
            db.executemany(f'INSERT INTO {table} VALUES (' + ','.join(':'+c for c in cols) + ')',
                           data[table])
        sql = """SELECT o.shop, s.reserve, SUM(o.gross), SUM(r.fee), COUNT(*),
                        SUM(o.gross) - SUM(r.fee) - s.reserve
                 FROM orders o JOIN shops s ON o.shop=s.id JOIN rates r ON s.tier=r.id """
        if tags:
            sql += " JOIN tags t ON o.shop=t.shop "
        if case == "dedup":
            sql += " JOIN (SELECT shop, COUNT(*) FROM tags GROUP BY shop) t ON o.shop=t.shop "
        if use_filter:
            sql += " WHERE o.gross-r.fee>=5000 "
        sql += " GROUP BY o.shop, s.reserve "
        if case == "having":
            sql += " HAVING COUNT(*)<=1000000 "
        return db.execute(sql + " ORDER BY o.shop").fetchall()


def compare_sql(outputs, expected):
    groups = sorted((r["shop"], r["s_reserve"], r["revenue"], r["fees"], r["lines"])
                    for r in outputs["totals"])
    if groups != [r[:5] for r in expected]:
        raise AssertionError("Group membership or sums differ from SQLite")
    want = [(r[0], r[5]) for r in expected]
    for stage in ("settle", "save", "stored"):
        if sorted((r["id"], r["net"]) for r in outputs[stage]) != want:
            raise AssertionError(f"{stage} differs from SQLite")


def execute(case, data, mode, profile):
    schema, queries = setup(case)
    stats, outputs, times = {}, {}, {}
    with Database(schema) as d:
        begin = perf_counter_ns()
        for name, query in queries.items():
            d.prepare(name, query)
        times["compile"] = perf_counter_ns() - begin
        start = perf_counter_ns()
        for table in ("orders", "shops", "rates", "tags"):
            if table == "tags" and len(queries["totals"]["join"]) == 2:
                continue
            stats[table] = d.ingest(table, data[table])
        times["ingest"] = perf_counter_ns() - start
        for name in queries:
            start = perf_counter_ns()
            response = d.run(name, mode=mode, profile=profile, limit=len(data["shops"]) if profile else 0)
            times[name] = perf_counter_ns() - start
            if profile:
                stats[name] = response["profile"] | {"rows": response["count"]}
                outputs[name] = response["rows"]
            if case == "copy" and name == "totals":
                stats["reimport"] = d.ingest("imported", json.loads(json.dumps(outputs[name])))
        if profile:
            outputs["stored"] = d.records("payouts")
            return stats, outputs, {k: d.explain(k) for k in queries}
        times["post"] = times["settle"] + times["save"]
        times["execution"] = times["ingest"] + times["totals"] + times["post"]
        return times


def experiment(data):
    cases, baseline = {}, {}
    for case in CASES:
        expected = reference(data, case)
        checked, before, _ = execute(case, data, "checked", True)
        verified, after, plans = execute(case, data, "verified", True)
        if before != after:
            raise AssertionError("Different outputs in checked and verified modes")
        compare_sql(after, expected)
        if case in ("direct", "many"):
            baseline[case] = after
        if case in ("wide", "copy", "having", "dedup") and any(
                after[k] != baseline["many" if case == "having" else "direct"][k]
                for k in ("totals", "settle", "save", "stored")):
            raise AssertionError("Matched-data control changed the results")
        for stage, plan in plans.items():
            for i, site in enumerate(plan["sites"]):
                hits = checked[stage]["hits"][i]
                expected_hits = 0 if site["status"] == "proved" else hits
                if hits != checked[stage]["rows"] or verified[stage]["hits"][i] != expected_hits:
                    raise AssertionError("Guard trace disagrees with the compiled plan")
        counts = {label: [sum(x[k]["checks"] for k in stages) for x in (checked, verified)]
                  for label, stages in [("settle", ["settle"]), ("post", ["settle", "save"]),
                                        ("total", list(checked))]}
        cases[case] = {"checked": checked, "verified": verified, "plans": plans, "counts": counts,
                       "checked_equal": True, "sqlite_equal": True,
                       "example": after["totals"][0] if after["totals"] else None}
        print(case, counts, flush=True)
    return cases


def timing(data, pairs):
    samples = {"checked": [], "verified": []}
    for mode in samples:
        execute("direct", data, mode, False)
    for i in range(pairs):
        for mode in (list(samples) if i % 2 == 0 else reversed(samples)):
            gc.collect()
            gc.disable()
            try:
                samples[mode].append(execute("direct", data, mode, False))
            finally:
                gc.enable()
    ms = {mode: {k: round(median(r[k] for r in records)/1e6, 4) for k in records[0]}
          for mode, records in samples.items()}
    print("Median ms", ms)
    return {"pairs": pairs, "samples_ns": samples, "median_ms": ms}


def main():
    parser = argparse.ArgumentParser(description="VDB join and aggregate comparison")
    parser.add_argument("--shops", type=int, default=4000)
    parser.add_argument("--pairs", type=int, default=11)
    options = parser.parse_args()
    if not 1 <= options.shops <= 100000 or options.pairs < 1:
        parser.error("Use 1–100000 shops and at least one pair")
    data = dataset(options.shops)
    metrics = {"input_rows": {k: len(v) for k, v in data.items()},
               "python": platform.python_version(), "z3": z3.get_version_string(),
               "sqlite": sqlite3.sqlite_version, "cases": experiment(data),
               **timing(data, options.pairs)}
    dest = ROOT / "results"
    dest.mkdir(exist_ok=True)
    (dest / "groups.json").write_text(json.dumps(metrics, indent=2) + "\n")
    if (ROOT / "report_groups.py").exists():
        from report_groups import render
        render(metrics, dest / "groups.html")


if __name__ == "__main__":
    main()
