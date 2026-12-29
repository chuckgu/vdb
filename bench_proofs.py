"""Live overlap and a matched replay of VDB proof maintenance only."""
from __future__ import annotations

import argparse
import json
import platform
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter_ns as now
from unittest.mock import patch

import z3

from bench_commits import overlap
from bench_totals import AGENTS, LOTS, PARTS, ROOT, SEED, make_tasks, native_audit, timed
from bench_transactions import PAY, account, verify
from vdb import Database, DBError
from vdb.proofs import Graph
from vdb.totals import Total, Totals

SCHEMA = json.loads((ROOT/"examples/proofs.json").read_text())
SESSION = [json.loads(x) for x in (ROOT/"examples/proofs.jsonl").read_text().splitlines()]
BASE = [dict((k, v) for k, v in op.items() if k != "op") for op in SESSION if op["op"] == "certify_total"]
RULES = [dict((k, v) for k, v in op.items() if k != "op") for op in SESSION if op["op"] == "derive"]
LABELS = [r["fact"] for r in RULES]
QUERY = next(x["query"] for x in SESSION if x.get("plan") == "summary")
EDIT = next(x["query"] for x in SESSION if x.get("plan") == "change")
START = 300
MARGINS = [250, 210, 150, 120, 30, 0, -1, -80, -10, 10, 180, START]


def install(db, n):
    db.ingest("accounts", [account(i, 1000, i % 20) for i in range(1, n+1)])
    db.ingest("liabilities", [dict(id=1, amount=n*1000)])
    db.ingest("reserves", [dict(id=i, amount=n + (START if i == 1 else 0))
                            for i in range(1, LOTS+1)])
    for b in BASE:
        db.certify_total(**b)
    for r in RULES:
        db.derive(**r)
    db.prepare("margin", QUERY, strict=True)
    db.prepare("change", EDIT)
    # Transfers between customer accounts do not move reserves. Keep running
    # even during a shortfall. The payout quote separately requires covered.
    db.prepare_transaction("pay", dict(PAY, requires_totals=["positive", "cashPositive"]))


def expected(n, margin):
    return dict(large=True, positive=True, extra=margin >= 200, guarded=margin >= 100,
                covered=margin >= 0, noDeficit=margin >= 0, liquid=n*1000+margin >= 10000,
                cashPositive=True)


def concurrent_step(db, pool, rng, i, n, batch, old_margin, margin):
    store = db._native
    streams = make_tasks(rng, i, n, batch)
    ready = threading.Barrier(AGENTS, timeout=30)
    admitted = threading.Barrier(AGENTS+1, timeout=30)
    go, published = threading.Event(), threading.Event()
    apply = store.lib.vdb_apply

    def synchronize(*args):
        # Arrive after the stream has acquired its lease and validated the
        # aggregate guards. The reserve writer then races actual native work.
        admitted.wait()
        verify(go.wait(30), "stream timeout")
        return apply(*args)

    def worker(agent):
        before = db.proof_values(LABELS)
        ready.wait()
        output = db.transact_many("pay", streams[agent], trace=True, agent=f"agent-{agent}")
        verify(published.wait(30), "writer timeout")
        after = db.proof_values(LABELS)
        return before, after, output["profile"]

    with patch.object(store.lib, "vdb_apply", synchronize):
        jobs = [pool.submit(worker, agent) for agent in range(AGENTS)]
        try:
            admitted.wait()
            with db._mutex:
                active = store.active
                go.set()
                # The ordinary VDB write path drains active streams before it
                # can publish any change to the reserve table.
                result, writer_ns = timed(db.run, "change", {"v": n+margin})
        finally:
            go.set()
            published.set()
        results = [j.result(timeout=30) for j in jobs]
    rev = result["snapshot"]
    profiles = [x[2] for x in results]
    commits = sum(p["committed"] for p in profiles)
    peak, share = overlap(span for p in profiles for span in p["spans"])
    for a, b, _ in results:
        verify(a["revision"] == rev - commits - 1 and b["revision"] == rev, "torn publication")
        verify(a["values"] == expected(n, old_margin) and b["values"] == expected(n, margin),
               "stale agent decision")
    verify(active == AGENTS and store.last_sync["commits"] == commits, "missing active streams")
    g = db.proof_graph()
    verify(g["concepts"]["cash"]["value"] == n*1000+margin and
           g["concepts"]["deposits"]["value"] == n*1000, "measure mismatch")
    try:
        q = db.run("margin", profile=True)
        verify(margin >= 0 and q["rows"] == [{"margin": margin}] and q["profile"]["hits"] == [0],
               "invalid payout quote")
    except DBError as error:
        verify(margin < 0 and error.error["code"] == "fact_false", error.error)
    cached, scalar_ns = timed(db.proof_values, LABELS, mode="cached")
    full, full_ns = timed(db.proof_values, [b["fact"] for b in BASE]+LABELS, mode="checked")
    verify(cached["values"] == {k: full["values"][k] for k in LABELS} == expected(n, margin),
           "independent scan")
    return dict(step=i+1, revision=rev, old=old_margin, margin=margin, active=active,
                peak=peak, overlap=share, commits=commits, rejected=AGENTS*batch-commits,
                verified_agent_reads=2*AGENTS, writer_ns=writer_ns, scalar_ns=scalar_ns,
                full_ns=full_ns, full_rows=full["reads"], live=g["last"],
                nodes={k: {key: node[key] for key in ("value", "support", "method", "evidence_revision")}
                       for k, node in g["nodes"].items()})


class Replay:
    """Real previous Total.stage/publish vs shared roots plus Graph.stage/publish."""
    def __init__(self, db, graph):
        self._totals = Totals(db, {})
        self.graph = None
        for b in BASE:
            self._totals.items[b["fact"]] = Total(db, **b)
        if graph:
            self.graph = Graph(self, [])
            for r in RULES:
                node = self.graph.build(db, r["fact"], r["predicate"], r["premises"],
                                        r.get("alternatives", []), r["agent"])
                self.graph.install(node)
        else:
            for node in db._proofs.nodes.values():
                self._totals.items[node.name] = Total(db, node.name, node.sums, node.predicate)

    def advance(self, args):
        start = now()
        changes = self._totals.stage(*args)
        if self.graph:
            proposed = self.graph.stage(changes, args[4])
        self._totals.publish(changes)
        if self.graph:
            self.graph.publish(proposed)
        duration = now()-start
        root_checks = sum(changes[b["fact"]][2]["predicate_checks"]
                          for b in BASE if b["fact"] in changes)
        if self.graph:
            checks = self.graph.last["scalar"]
            values = {k: self.graph.nodes[k].truth for k in LABELS}
        else:
            checks = sum(changes[k][2]["predicate_checks"] for k in LABELS if k in changes)
            values = {k: self._totals.items[k].truth for k in LABELS}
        return duration, root_checks, checks, values


def replay(engines, rows, n, repeats):
    # Each live round consists of a transfer publication, then one reserve edit.
    # The previous VDB also has a proved zero-delta rule. No scan or per-key
    # ledger input is needed by either maintenance function during this replay.
    for r in rows:
        r["timings"] = {k: {"transfer": [], "reserve": []} for k in engines}
    rev = 3
    for repeat in range(repeats):
        order = list(engines) if repeat % 2 == 0 else list(reversed(engines))
        for r in rows:
            for stage in ("transfer", "reserve"):
                if stage == "transfer":
                    rev += r["commits"]
                    args = ("accounts", {}, {}, (), rev, r["commits"])
                    target = expected(n, r["old"])
                else:
                    rev += 1
                    args = ("reserves", {1:(1, n+r["old"])}, {1:(1, n+r["margin"])}, (1,), rev, 0)
                    target = expected(n, r["margin"])
                for key in order:
                    ns, root, checks, decisions = engines[key].advance(args)
                    verify(decisions == target, "replay differs")
                    verify(root == (3 if stage == "reserve" else 0), "root checks")
                    if stage == "transfer":
                        verify(checks == 0, "unexpected transfer evaluation")
                    else:
                        verify(checks == (r["live"]["scalar"] if key == "graph" else 6),
                               "maintenance disagreement")
                        r[key+"_checks"] = checks
                    r["timings"][key][stage].append(ns)


def summary(rows):
    result = {k: sum(r[k] for r in rows) for k in ("commits", "rejected", "flat_checks",
              "graph_checks", "verified_agent_reads", "full_rows")}
    result.update({k: sum(r["live"][k] for r in rows)
                   for k in ("switched", "lost", "restored", "flips", "untouched", "refuted")})
    result["blocked"] = sum(r["margin"] < 0 for r in rows)
    result["overlapping"] = sum(r["peak"] > 1 for r in rows)
    for stage in ("transfer", "reserve", "combined"):
        totals = {}
        for mode in ("flat", "graph"):
            samples = []
            for i in range(len(rows[0]["timings"][mode]["reserve"])):
                samples.append(sum(arr[i] for r in rows for key, arr in r["timings"][mode].items()
                                   if stage == "combined" or key == stage))
            totals[mode] = median(samples)
        totals["reduction"] = 1-totals["graph"]/totals["flat"]
        result[stage] = totals
    result["full_ns"] = sum(r["full_ns"] for r in rows)
    return result


def check(d):
    c, rows = d["config"], d["steps"]
    n, rev, margin = c["accounts"], 3, START
    verify(len(rows) == c["cycles"]*len(MARGINS) and c["agents"] == AGENTS, "size")
    for i, r in enumerate(rows):
        rev += r["commits"]+1
        verify(r["old"] == margin and r["margin"] == MARGINS[i % len(MARGINS)]
               and r["active"] == AGENTS and r["revision"] == r["live"]["revision"] == rev
               and r["commits"]+r["rejected"] == AGENTS*c["batch"], "revisions")
        margin = r["margin"]
        verify({k:node["value"] for k,node in r["nodes"].items()} == expected(n, margin),
               "predicate mismatch")
        verify(1 <= r["peak"] <= c["agents"] and 0 <= r["overlap"] <= 1 and
               r["verified_agent_reads"] == 2*c["agents"], "stream accounting")
        known = dict(books=True, cushion=margin >= 200, buffer=margin >= 100,
                     floor=margin >= 0, claimFloor=True)
        for k in LABELS:
            node = r["nodes"][k]
            path = node["support"]
            rule = d["initial"]["nodes"][k]
            if path:
                allowed = ([rule["premises"], *rule["alternatives"]] if node["value"]
                           else rule["refutations"])
                verify(path in allowed and all(known[p.lstrip("!")] == (not p.startswith("!"))
                                               for p in path), "invalid active proof")
            else:
                verify(node["method"] in ("scalar", "unchanged_inputs"), "missing evidence")
            verify(node["evidence_revision"] <= rev, "future evidence")
            known[k] = node["value"]
        verify(r["full_rows"] == n+LOTS+1 and r["flat_checks"] == 6 and
               r["graph_checks"] == r["live"]["scalar"] and
               r["live"]["scalar"] + r["live"]["carried"] + r["live"]["inferred"] +
               r["live"]["refuted"] == len(r["live"]["affected"]) and
               r["live"]["visited"] + r["live"]["untouched"] == len(LABELS), "counts")
        for mode in ("flat", "graph"):
            verify(all(len(samples) == c["repeats"] and min(samples) > 0
                       for samples in r["timings"][mode].values()), "timings")
    verify(summary(rows) == d["summary"], "summary")
    verify(d["session"]["publications"] == 2*len(rows) and
           d["session"]["visited"] == sum(r["live"]["visited"] for r in rows),
           "unexpected propagation during transfers")
    a, b = d["audit"], d["native"]
    verify(a["revision"] == b["revision"] == rev and a["replay_ok"] and b["match"]
           and a["opening_total"] == a["current_total"] == b["total"] == n*1000
           and a["minimum_balance_ever"] >= 0 and a["commits"] == d["summary"]["commits"]
           and d["session"]["scalar"] == d["summary"]["graph_checks"], "audit")
    print(json.dumps(d["summary"], indent=2))


def experiment(n, batch, cycles, repeats):
    verify(n >= LOTS and batch >= 2 and cycles >= 1 and repeats > 0, "invalid size")
    cfg = dict(accounts=n, reserves=LOTS, agents=AGENTS, batch=batch, cycles=cycles, repeats=repeats,
               seed=SEED, partitions=PARTS, python=platform.python_version(), z3=z3.get_version_string())
    rng = random.Random(SEED)
    with Database(SCHEMA) as db, ThreadPoolExecutor(AGENTS) as pool:
        install(db, n)
        initial = db.proof_graph()
        engines, setup = {}, {}
        for key in ("flat", "graph"):
            engines[key], setup[key] = timed(Replay, db, key == "graph")
        cfg["initial_build_ns"] = setup
        engine = db.enable_commits("pay", partitions=PARTS)
        verify(engine["engine"] == "native", engine)
        margin, rows = START, []
        for i, next_margin in enumerate(MARGINS*cycles):
            rows.append(concurrent_step(db, pool, rng, i, n, batch, margin, next_margin))
            margin = next_margin
        native = native_audit(db, n)
        audit = db.audit("accounts")
        replay(engines, rows, n, repeats)
        return dict(config=cfg, initial=initial, steps=rows, native=native, audit=audit,
                    session=db.proof_graph()["session"], summary=summary(rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--accounts", type=int, default=1_000_000)
    p.add_argument("--batch", type=int, default=1024)
    p.add_argument("--cycles", type=int, default=2)
    p.add_argument("--repeats", type=int, default=100)
    p.add_argument("--output", type=Path, default=ROOT/"results/proofs.json")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    if args.check:
        check(json.loads(args.output.read_text()))
    else:
        result = experiment(args.accounts, args.batch, args.cycles, args.repeats)
        check(result)
        args.output.write_text(json.dumps(result, separators=(",",":"))+"\n")
