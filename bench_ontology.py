"""Exercise only generated plans and facts. Compare to full scans at the same revision."""
from __future__ import annotations

import argparse
import json
import platform
import random
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter_ns as now
from unittest.mock import patch

import z3

from bench_commits import overlap
from bench_totals import AGENTS, LOTS, PARTS, ROOT, SEED, make_tasks, timed
from bench_transactions import verify
from vdb import Database, DBError
from vdb.native import I
from vdb.totals import Total

MODEL = json.loads((ROOT / "examples/ontology.json").read_text())
START = 300
MARGINS = [250, 210, 150, 120, 30, 0, -1, -80, -10, 10, 180, START]
DEFAULT = ROOT / "results/ontology.json"


def seed(db, n):
    owners = min(n, 10_000)
    return db.seed({
        "Customer": [dict(id=i) for i in range(1, owners+1)],
        "Account": [dict(id=i, balance=1000, held=i % 20, owner=(i-1) % owners + 1)
                    for i in range(1, n+1)],
        "Claim": [dict(id=1, amount=n*1000)],
        "Reserve": [dict(id=i, amount=n + (START if i == 1 else 0)) for i in range(1, LOTS+1)]
    })


def expected(margin):
    return dict(books=True, backing=True, covered=True, buffer=margin >= 100, cushion=margin >= 200,
                via_books_buffer=margin >= 100, via_books_cushion=margin >= 200)


def wave(db, pool, streams, i, n, old, proposed, labels):
    store = db._native
    ready = threading.Barrier(AGENTS, timeout=30)
    admitted = threading.Barrier(AGENTS+1, timeout=30)
    go, published = threading.Event(), threading.Event()
    apply = store.lib.vdb_apply
    stage = db._proofs.stage
    work = {}

    def observe(changes, revision):
        # Count actual work even for an aborted proposal. Never publish it here.
        result = stage(changes, revision)
        counts = [value[2] for value in changes.values()]
        key = "transfer" if any(c["transfers"] for c in counts) else "reserve"
        verify(key not in work, "unexpected publication")
        work[key] = dict(roots=sorted(changes), checks=sum(c["predicate_checks"] for c in counts),
                         contributions=sum(c["evaluations"] for c in counts), **result[1])
        return result

    def synchronize(*args):
        admitted.wait()
        verify(go.wait(30), "stream timeout")
        return apply(*args)

    def worker(agent):
        before = db.proof_values(labels)
        ready.wait()
        out = db.transact_many("pay", streams[agent], trace=True, agent=f"agent-{agent}")
        verify(published.wait(30), "writer timeout")
        return before, db.proof_values(labels), out

    violations = []
    with patch.object(db._proofs, "stage", observe), patch.object(store.lib, "vdb_apply", synchronize):
        jobs = [pool.submit(worker, a) for a in range(AGENTS)]
        try:
            admitted.wait()
            with db._mutex:
                active = store.active
                go.set()
                # Ordinary writes wait for already admitted transfers before
                # touching evidence. No mock bypasses the publication protocol.
                start = now()
                try:
                    db.run("edit_Reserve_amount", {"targetId": 1, "newValue": n+proposed})
                except DBError as e:
                    verify(e.error["code"] == "invariant", e.error)
                    violations = e.error["violations"]
                writer_ns = now()-start
        finally:
            go.set()
            published.set()
        results = [j.result(timeout=30) for j in jobs]
    applied = old if violations else proposed
    g = db.proof_graph()
    rev = g["revision"]
    profiles = [r["profile"] for _, _, r in results]
    counts = Counter(t["status"] for _, _, out in results for t in out["results"])
    commits = counts["committed"]
    verify(commits == sum(p["committed"] for p in profiles) == store.last_sync["commits"],
           "missing receipts")
    peak, share = overlap(span for p in profiles for span in p["spans"])
    for a, b, _ in results:
        verify(a["revision"] == rev-commits-int(not violations) and b["revision"] == rev
               and a["values"] == expected(old) and b["values"] == expected(applied)
               and a["reads"] == b["reads"] == a["evaluations"] == b["evaluations"] == 0,
               "stale result or torn publication")
    amounts = {k: c["value"] for k, c in g["concepts"].items()}
    verify(amounts == {"Account_balance": n*1000, "Claim_amount": n*1000,
                       "Reserve_amount": n*1000+applied}, amounts)
    modes = ("verified", "checked") if i % 2 else ("checked", "verified")
    times = {}
    for mode in modes:
        read, times[mode+"_ns"] = timed(db.proof_values, labels, mode)
        verify(read["revision"] == rev and read["values"] == expected(applied), read)
        times[mode+"_rows"] = read["reads"]
    return dict(step=i+1, revision=rev, old=old, proposed=proposed, applied=applied,
                violations=violations, active=active, peak=peak, overlap=share, commits=commits,
                rejected=counts["rejected"], sync_keys=store.last_sync["read_keys"],
                writer_ns=writer_ns, work=work, amounts=amounts, values=read["values"],
                nodes={k: {key: v[key] for key in ("method", "support", "evidence_revision")}
                       for k, v in g["nodes"].items()}, **times)


def audit_native(db, n):
    store = db._native
    actual = (I*n)()
    revision = store.lib.vdb_snapshot(store.handle, actual)
    rows = db._data[store.tx.table]
    owner = list(db._schema.tables[store.tx.table].fields).index("owner")
    verify(revision == db._rev and len(store.index) == n and all(
        rows[k][store.tx.index] == actual[i] >= rows[k][store.tx.floor_index] >= 0
        and rows[k][owner] in db._data["Customer"] for k, i in store.index.items()),
        "native image, floor or ownership mismatch")
    return dict(revision=revision, rows=n, total=sum(actual), minimum=min(actual), match=True)


def summary(rounds):
    reserve = [r["work"]["reserve"] for r in rounds]
    return dict(commits=sum(r["commits"] for r in rounds), rejected=sum(r["rejected"] for r in rounds),
                blocked=sum(bool(r["violations"]) for r in rounds),
                peak=max(r["peak"] for r in rounds), concurrent_rounds=sum(r["peak"]>1 for r in rounds),
                reserve_checks=sum(c["checks"] for c in reserve),
                reserve_contributions=sum(c["contributions"] for c in reserve),
                visited=sum(c["visited"] for c in reserve), scalar=sum(c["scalar"] for c in reserve),
                untouched=sum(c["untouched"] for c in reserve),
                sync_keys=sum(r["sync_keys"] for r in rounds),
                checked_rows=sum(r["checked_rows"] for r in rounds),
                checked_ns=median(r["checked_ns"] for r in rounds),
                verified_ns=median(r["verified_ns"] for r in rounds))


def check(data):
    cfg, plan, rounds = data["config"], data["plan"], data["rounds"]
    n, batch = cfg["accounts"], cfg["per_agent"]
    s = summary(rounds)
    verify(data["summary"] == s and plan["source"] == MODEL, "summary/model mismatch")
    verify(set(plan["schema"]["tables"]) == set(MODEL["concepts"]) and
           set(plan["roots"]) == {"backing", "books", "cushion"} and
           set(plan["derived"]) == set(expected(0))-set(plan["roots"]) and
           plan["propagation"]["Account.balance"]["method"] == "proved_zero_delta" and
           [t["status"] for t in plan["transfers"]["pay"]["sites"]].count("proved") == 10 and
           data["engine"]["engine"] == "native", "compiler output mismatch")
    verify(data["base"]["references"] == n and data["base"]["aggregate_reads"] == n+LOTS+1 and
           data["base"]["counts"]["Account"]["row_rule"] == n, "invalid seed")
    verify(len(rounds) == len(MARGINS)*cfg["cycles"] and cfg["agents"] == AGENTS, "wave count")
    rev, margin = 1, START
    for i, r in enumerate(rounds):
        proposed = MARGINS[i % len(MARGINS)]
        verify(r["step"] == i+1 and r["old"] == margin and r["proposed"] == proposed
               and r["violations"] == (["backing", "covered"] if proposed < 0 else []), r)
        if proposed >= 0:
            margin = proposed
            rev += 1
        rev += r["commits"]
        verify(r["active"] == AGENTS and r["revision"] == rev and r["applied"] == margin
               and r["commits"]+r["rejected"] == AGENTS*batch and r["rejected"] >= AGENTS
               and r["checked_rows"] == n+LOTS+1 and r["verified_rows"] == 0
               and r["values"] == expected(margin) and r["amounts"] == {
                   "Reserve_amount": n*1000+margin, "Account_balance": n*1000, "Claim_amount": n*1000}, r)
        t, w = r["work"]["transfer"], r["work"]["reserve"]
        verify(t["roots"] == ["books"] and t["checks"] == t["contributions"] == t["visited"] == 0
               and w["roots"] == ["backing", "cushion"] and w["checks"] == 2
               and w["contributions"] == 4 and w["untouched"] + w["visited"] == 4, r)
    a, b = data["audit"], data["native"]
    verify(a["revision"] == rev == b["revision"] and a["replay_ok"] and b["match"]
           and a["accounts"] == b["rows"] == n and a["commits"] == s["commits"]
           and a["opening_total"] == a["current_total"] == b["total"] == n*1000
           and 0 <= a["minimum_balance_ever"] <= b["minimum"], "audit mismatch")
    return s


def experiment(n, cycles, batch):
    verify(n >= LOTS and cycles >= 1 and batch >= 2, "Invalid sizing")
    cfg = dict(accounts=n, customers=min(n, 10000), reserves=LOTS, agents=AGENTS, partitions=PARTS,
               cycles=cycles, per_agent=batch, seed=SEED, python=platform.python_version(),
               z3=z3.get_version_string())
    rng = random.Random(SEED)
    db, compile_ns = timed(Database, ontology=MODEL)
    with db, ThreadPoolExecutor(AGENTS) as pool, patch.object(
            z3.Solver, "check", side_effect=AssertionError("unexpected runtime solver")):
        plan = db.ontology_plan()
        labels = list(plan["roots"])+list(plan["derived"])
        base, seed_ns = timed(seed, db, n)
        engine = db.enable_commits("pay", partitions=PARTS)
        verify(engine["engine"] == "native", engine)
        rounds, margin = [], START
        with patch.object(Total, "scan", side_effect=AssertionError("unexpected SUM scan")), \
                patch.object(db._native.lib, "vdb_snapshot", side_effect=AssertionError("full copy")):
            for i, proposed in enumerate(MARGINS*cycles):
                streams = make_tasks(rng, i, n, batch)
                row = wave(db, pool, streams, i, n, margin, proposed, labels)
                margin = row["applied"]
                rounds.append(row)
        return dict(config=cfg, compile_ns=compile_ns, plan=plan, seed_ns=seed_ns, base=base,
                    engine=engine, rounds=rounds, summary=summary(rounds),
                    audit=db.audit("Account"), native=audit_native(db, n))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--accounts", type=int, default=1_000_000)
    parser.add_argument("--cycles", type=int, default=2)
    parser.add_argument("--batch", type=int, default=1024)
    parser.add_argument("--output", type=Path, default=DEFAULT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.loads(args.output.read_text()) if args.check else
            experiment(args.accounts, args.cycles, args.batch))
    print(json.dumps(check(data), indent=2))
    if not args.check:
        args.output.write_text(json.dumps(data, indent=2)+"\n")
