"""Two live ledgers with identical funded requests. Serial gets a conflict oracle."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import platform
import random
import threading
from time import perf_counter_ns as now
from unittest.mock import patch

import z3

from bench_commits import overlap
from bench_evolution import proposal
from bench_ontology import MODEL, audit_native, seed
from bench_totals import AGENTS, PARTS, ROOT, SEED, make_tasks
from bench_transactions import verify
from vdb import Database, DBError

DEFAULT = ROOT/"results/merge.json"
# Margin, distinct serial changes in a known safe order, equivalent submissions, withheld.
CASES = [
    (250, ["bound99","held60","held20","cash200"], ["echo20"], []),
    (300, ["reserve900","reserve800","reserve700","twinA"], ["twinB"], ["cash240","cash280"]),
    (230, ["holds","release200","cash100"], [], ["low","ratio","high"]),
    (150, ["guarantee","positive"], [], ["cash400"]),
    (180, ["guaranteeCap","reserve600","watch"], [], ["min12","max8"]),
    (130, ["reserve500","reserve450","reserve400"], [], ["delete20","deleteTwin"]),
]


def change(base, version, agent, n):
    """One author sees exactly their own copy of the common business model."""
    m = deepcopy(base)
    inv, concepts = m["invariants"], m["concepts"]
    data = {}
    if agent == "bound99":
        concepts["Account"]["held"]["max"] = 99
    elif agent in ("held60","held20","echo20","twinA","twinB","min12","max8"):
        key = {"echo20":"held20", "twinA":"twin", "twinB":"twin"}.get(agent,agent)
        law = dict(held60="held < 60", held20="held <= 20", echo20="held <= 20",
                   twinA="held < 21", twinB="21 > held", min12="held >= 12", max8="held <= 8")
        inv[key] = {"each":"Account", "assert":law[agent]}
    elif agent.startswith("cash"):
        value = int(agent[4:])
        inv["buffer" if value==100 else "cushion"] = {
            "assert":f"sum(Reserve.amount) >= sum(Claim.amount) + {value}"}
    elif agent.startswith("reserve"):
        offset = int(agent[7:])
        if offset in (900,450):
            concepts["Reserve"]["amount"]["max"] = n+offset
        else:
            inv[agent] = {"each":"Reserve", "assert":f"amount <= {n+offset}"}
    elif agent == "positive":
        concepts["Reserve"]["amount"]["min"] = 1
    elif agent in ("low","ratio","high"):
        inv[agent] = {"assert":dict(low="sum(Account.held) >= 400",
            ratio="sum(Reserve.amount) >= sum(Claim.amount) + sum(Account.held)",
            high="sum(Reserve.amount) <= sum(Claim.amount) + 350")[agent]}
    elif agent == "release200":
        inv["cushion"] = deepcopy(MODEL["invariants"]["cushion"])
    elif agent == "holds":
        inv[agent] = {"observe":"sum(Account.held) >= 1"}
    elif agent == "guarantee":
        m, data = proposal(m, "add_guarantee", n)
    elif agent == "guaranteeCap":
        inv[agent] = {"each":"Guarantee", "assert":"amount <= 10"}
    elif agent == "watch":
        inv[agent] = {"observe":"sum(Reserve.amount) >= sum(Account.balance) + 150"}
    elif agent in ("delete20","deleteTwin"):
        del inv["held20" if agent == "delete20" else "twin"]
    else:
        raise AssertionError(agent)
    return dict(agent=agent, base_version=version, ontology=m, data=data)


def proposals(model, version, i, n, pool):
    _, selected, duplicates, withheld = CASES[i]
    return list(pool.map(lambda a: change(model, version, a, n), selected+duplicates+withheld))


def serial(model, version, i, n):
    # Favor the old engine: only safe, distinct changes, already rebased. No discovery cost.
    tasks = []
    for agent in CASES[i][1]:
        p = change(model, version, agent, n)
        model = p["ontology"]
        tasks.append(dict(ontology=model, expected_version=version, data=p["data"]))
        version += 1
    return tasks


def send(db, pool, streams, tasks, mode, *, preserve=None):
    store = db._native
    admitted = threading.Barrier(AGENTS+1, timeout=60)
    go = threading.Event()
    apply, sync = store.lib.vdb_apply, store.sync
    drained = []

    def enter(*args):
        admitted.wait()
        verify(go.wait(60), "entry timeout")
        return apply(*args)

    def drain(*args):
        sync(*args)
        if not drained:
            drained.append(now())

    with patch.object(store.lib, "vdb_apply", enter), patch.object(store, "sync", drain):
        jobs = [pool.submit(db.transact_many, "pay", stream, trace=True, agent=f"sender-{i}")
                for i, stream in enumerate(streams)]
        try:
            admitted.wait()
            with db._mutex:
                active = store.active
                start = now()
                go.set()
                if mode in ("merge", "resolve"):
                    submit = db.resolve_ontology if mode == "resolve" else db.merge_ontology
                    options = dict(preserve=preserve) if preserve else {}
                    batch = submit(tasks, tasks[0]["base_version"], **options)
                    reports = [batch["report"]]
                else:
                    reports = [db.evolve(**t) for t in tasks]
                end = now()
        finally:
            go.set()
        results = [j.result(timeout=60) for j in jobs]
    peak, share = overlap(span for out in results for span in out["profile"]["spans"])
    counts = Counter(r["status"] for out in results for r in out["results"])
    verify(counts["committed"] == store.last_sync["commits"] and active == AGENTS, "lost commits")
    verify(all(r and r["applied"] for r in reports), "publication missing")
    info = dict(elapsed_ns=end-drained[0], sync_ns=drained[0]-start, active=active,
                peak=peak, overlap=share, commits=counts["committed"], rejected=counts["rejected"],
                publications=len(reports))
    if mode in ("merge", "resolve"):
        info.update({k:batch[k] for k in ("selected","withheld","conflicts","coalesced","attempts",
                                        "changes","work","validation_ns","version")})
        if mode == "resolve":
            info.update({k:batch[k] for k in ("resolution","live_solver_ns","objective_rows")})
            if preserve:
                info["preservation_ns"] = batch["preservation_ns"]
    else:
        work = Counter()
        for r in reports:
            work.update(r["work"])
        info.update(work=dict(work), validation_ns=sum(r["validation_ns"] for r in reports),
                    version=reports[-1]["version"])
    return info


def experiment(n, batch):
    verify(n >= 1000 and 2 <= batch <= 1024, "size")
    rng, rows, budget = random.Random(SEED), [], Counter()
    with Database(ontology=MODEL) as merge, Database(ontology=MODEL) as baseline, \
            ThreadPoolExecutor(AGENTS) as pool:
        for db in (merge, baseline):
            seed(db, n)
            verify(db.enable_commits("pay", partitions=PARTS)["engine"] == "native", "not native")
        for i, (margin, selected, duplicates, withheld) in enumerate(CASES):
            streams = make_tasks(rng, i, n, batch)
            # Keep deliberate overdrafts. Bound *all* other debits without counting
            # incoming credits, so either concurrent order has the same endpoint.
            for stream in streams:
                for tx in stream:
                    if tx["amount"] <= 80:
                        tx["amount"] = 1+tx["amount"]%3
                        budget[tx["source"]] += tx["amount"]
            verify(max(budget.values()) <= 980, "workload requires more funding")
            row = dict(step=i+1, margin=margin)
            engines = [("serial", baseline), ("merge", merge)]
            if i % 2:
                engines.reverse()
            for mode, db in engines:
                db.run("edit_Reserve_amount", dict(targetId=1, newValue=n+margin))
                current = db.ontology_plan()
                args = (current["source"], current["version"], i, n)
                tasks = proposals(*args, pool) if mode=="merge" else serial(*args)
                row[mode] = send(db, pool, streams, tasks, mode)
                p = db.ontology_plan()
                labels = list(p["roots"])+list(p["derived"])
                checked = db.proof_values(labels, mode="checked")
                verify(all(checked["values"][k] for k in p["required"]), "required predicate")
                totals = {k:v["value"] for k,v in db.proof_graph()["concepts"].items()}
                verify(totals["Account_balance"] == totals["Claim_amount"] == n*1000 and
                       totals["Reserve_amount"] == n*1000+margin, "bad totals")
                row[mode].update(revision=checked["revision"], values=checked["values"], totals=totals)
                # A rejected write must not publish evidence or advance the revision.
                try:
                    floor = 200 if i < 2 else 100
                    db.run("edit_Reserve_amount", dict(targetId=1, newValue=n+floor-1))
                    raise AssertionError("missing reserve guard")
                except DBError as e:
                    verify(e.error["code"]=="invariant" and db.describe()["revision"]==checked["revision"],
                           e.error)
            m, s = row["merge"], row["serial"]
            verify(m["selected"] == sorted(selected+duplicates) and m["withheld"] == sorted(withheld),
                   (i, m["selected"], m["conflicts"]))
            verify(merge.ontology_plan()["source"] == baseline.ontology_plan()["source"] and
                   s["values"] == m["values"] and s["totals"] == m["totals"] and
                   merge._data == baseline._data, "different committed image")
            row["same_image"] = True
            rows.append(row)
            print(i+1, m["selected"], m["withheld"], flush=True)
        audits = {mode:dict(replay=db.audit("Account"), native=audit_native(db, n))
                  for mode, db in engines}
        return dict(config=dict(accounts=n, agents=AGENTS, batch=batch, seed=SEED, partitions=PARTS,
                    python=platform.python_version(), z3=z3.get_version_string()),
                    rounds=rows, summary=summary(rows), audits=audits, history=merge.ontology_history())


def summary(rows):
    totals = {}
    for mode in ("serial","merge"):
        runs = [r[mode] for r in rows]
        total = {k:sum(x[k] for x in runs) for k in (
            "commits","rejected","publications","elapsed_ns","validation_ns","sync_ns")}
        total.update(peak=max(x["peak"] for x in runs), overlapped=sum(x["peak"]>1 for x in runs))
        work = Counter()
        for x in runs:
            work.update(x["work"])
        totals[mode] = dict(total, work=dict(work))
    totals.update(selected=sum(len(r["merge"]["selected"]) for r in rows),
                  withheld=sum(len(r["merge"]["withheld"]) for r in rows),
                  coalesced=sum(len(r["merge"]["coalesced"]) for r in rows))
    return totals


def check(data):
    rows, cfg = data["rounds"], data["config"]
    n = cfg["accounts"]
    verify(len(rows) == len(CASES) and summary(rows)==data["summary"], "summary mismatch")
    rev = dict(serial=1, merge=1)
    versions = rev.copy()
    model = MODEL
    verify(data["history"][0]["ontology"] == MODEL and len(data["history"]) == len(rows)+1, "history")
    for i, (margin, selected, duplicates, withheld) in enumerate(CASES):
        row = rows[i]
        m, s = row["merge"], row["serial"]
        verify(row["step"] == i+1 and row["margin"] == margin and row["same_image"] and
               m["values"]==s["values"] and m["totals"]==s["totals"], "comparison")
        verify(m["selected"]==sorted(selected+duplicates) and m["withheld"]==sorted(withheld)
               and sorted(a for g in m["conflicts"] for a in g["agents"]) == sorted(withheld)
               and len(m["coalesced"]) == len(duplicates), "selection")
        verify([x["phase"] for x in m["conflicts"]] == (["data" if i==3 else "compile"] if withheld
                                                           else []), "stage")
        if withheld:
            detail = m["conflicts"][0]["detail"]
            verify(detail["code"] == [None,"write_conflict","empty_domain","invariant",
                                      "schema","lost_guarantee"][i], "conflict reason")
            if i in (2,4):
                verify(detail["solver_status"] == "unsat", "missing contradiction proof")
        verify(len(m["attempts"]) == (2 if i==3 else 1) and m["attempts"][-1]["error"] is None
               and m["attempts"][-1]["agents"] == m["selected"], "retry trace")
        actual = Counter()
        for attempt in m["attempts"]:
            actual.update(attempt["work"])
        verify(dict(actual) == m["work"] and sum(t["validation_ns"] for t in m["attempts"]) ==
               m["validation_ns"], "attempt costs")
        verify(s["work"]["validated_rows"] == [3*n,3000,0,1000,1064,3000][i]
               and m["work"]["validated_rows"] == [n,1000,0,2000,1064,1000][i], "row counts")
        verify(m["totals"]["Account_balance"] == m["totals"]["Claim_amount"] == n*1000 and
               m["totals"]["Reserve_amount"] == n*1000+margin and m["values"]["books"]
               and m["values"]["covered"], "conservation")
        for mode in rev:
            r = row[mode]
            count = 1 if mode=="merge" else len(selected)
            rev[mode] += 1+r["commits"]+count
            versions[mode] += count
            verify(r["active"]==AGENTS and r["publications"]==count and r["revision"]==rev[mode]
                   and r["version"]==versions[mode] and r["commits"]+r["rejected"]==AGENTS*cfg["batch"]
                   and r["rejected"]==AGENTS*((cfg["batch"]+126)//127), "receipt sequence")
        model = serial(model, i+1, i, n)[-1]["ontology"]
        version = data["history"][i+1]
        verify(version["ontology"]==model and version["merged_by"]==m["selected"]
               and version["version"]==i+2 and data["history"][i]["through"]==m["revision"]-1,
               "provenance")
    for mode in rev:
        replay, native = data["audits"][mode]["replay"], data["audits"][mode]["native"]
        verify(replay["replay_ok"] and native["match"] and replay["revision"]==native["revision"]==rev[mode]
               and replay["current_total"]==replay["opening_total"]==native["total"]==n*1000
               and replay["commits"]==data["summary"][mode]["commits"]
               and replay["minimum_balance_ever"]>=0 and native["rows"]==n, "audit")
    return data["summary"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--accounts", default=1_000_000, type=int)
    p.add_argument("--batch", default=1024, type=int)
    p.add_argument("--output", default=DEFAULT, type=Path)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    data = json.loads(args.output.read_text()) if args.check else experiment(args.accounts, args.batch)
    print(json.dumps(check(data), indent=2))
    if not args.check:
        args.output.write_text(json.dumps(data, indent=2)+"\n")
