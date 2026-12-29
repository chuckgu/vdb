"""Matched ontology dry runs and a real cutover on the same live database."""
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
from bench_ontology import MODEL, audit_native, seed
from bench_totals import AGENTS, LOTS, PARTS, ROOT, SEED, make_tasks
from bench_transactions import verify
from vdb import DBError, Database

DEFAULT = ROOT/"results/evolution.json"
# Name, live reserve margin just before the change, expected result.
CASES = [
    ("require_200", 250, "ok"),
    ("require_400", 240, "invariant"),
    ("require_100", 220, "ok"),
    ("reserve_cap", 120, "ok"),
    ("add_guarantee", 150, "ok"),
    ("sum_held", 210, "ok"),
    ("held_19", 160, "ok"),
    ("held_10", 180, "row_invariant"),
    ("held_99", 110, "ok"),
    ("require_200", 140, "invariant"),
]


def proposal(old, label, n):
    model = deepcopy(old)
    inv, concepts = model["invariants"], model["concepts"]
    data = {}
    if label.startswith("require_"):
        threshold = int(label.split("_")[1])
        for name, amount in (("buffer", 100), ("cushion", 200)):
            inv[name] = {"assert" if amount == threshold else "observe":
                         f"sum(Reserve.amount) >= sum(Claim.amount) + {amount}"}
        if threshold == 400:
            inv["cushion"] = {"assert": "sum(Reserve.amount) >= sum(Claim.amount) + 400"}
    elif label == "reserve_cap":
        concepts["Reserve"]["amount"]["max"] = n+1000
    elif label == "add_guarantee":
        concepts["Guarantee"] = {"amount": {"unit": "KRW", "min": 0}}
        model["relations"]["backer"] = {"kind": "many_to_one", "from": "Guarantee", "to": "Reserve"}
        inv["guaranteed"] = {"assert": "sum(Guarantee.amount) >= 64"}
        inv["combined"] = {"observe":
            "sum(Reserve.amount) + sum(Guarantee.amount) >= sum(Account.balance) + 250"}
        data["Guarantee"] = [dict(id=i, amount=1, backer=i) for i in range(1, 65)]
    elif label == "sum_held":
        inv["holds"] = {"observe": "sum(Account.held) >= 1"}
    else:
        concepts["Account"]["held"]["max"] = int(label.split("_")[1])
    return model, data


def attempt(db, proposed, data, version, mode, dry):
    start = now()
    try:
        outcome = db.evolve(proposed, version, data=data, mode=mode, dry_run=dry)
        error = dict(code="ok")
    except DBError as exc:
        error = dict(exc.error)
        if "report" not in error:
            raise
        outcome = error.pop("report")
    return dict(elapsed_ns=now()-start, error=error, report=outcome)


def result(trial):
    return trial["error"], {k: v["value"] for k, v in trial["report"]["proofs"].items()}


def step(db, pool, streams, i, n):
    name, margin, code = CASES[i]
    db.run("edit_Reserve_amount", dict(targetId=1, newValue=n+margin))
    original = db.ontology_plan()
    old = original["source"]
    version = original["version"]
    proposed, data = proposal(old, name, n)
    store = db._native
    apply = store.lib.vdb_apply
    admitted = threading.Barrier(AGENTS+1, timeout=60)
    go, done = threading.Event(), threading.Event()

    def synchronize(*args):
        admitted.wait()
        verify(go.wait(60), "entry timeout")
        return apply(*args)

    def worker(agent):
        before = db.proof_values(["books", "buffer", "cushion"])
        # Finish all pre-state reads before any stream can enter and wait.
        ready.wait()
        out = db.transact_many("pay", streams[agent], agent=f"agent-{agent}", trace=True)
        verify(done.wait(120), "writer timeout")
        return before, out, db.proof_values(["books", "buffer", "cushion"])

    ready = threading.Barrier(AGENTS, timeout=60)
    trials = {}
    with patch.object(store.lib, "vdb_apply", synchronize):
        jobs = [pool.submit(worker, agent) for agent in range(AGENTS)]
        try:
            admitted.wait()
            with db._mutex:
                active = store.active
                go.set()
                t = now()
                info = db.describe()  # ordinary publication barrier
                sync_ns = now()-t
                # Both controls compile and validate the identical live revision.
                modes = ["incremental", "full"] if i % 2 else ["full", "incremental"]
                for mode in modes:
                    trials[mode] = attempt(db, proposed, data, version, mode, True)
                    verify(info == db.describe(), "dry run modified live state")
                live = attempt(db, proposed, data, version, "incremental", False)
        finally:
            go.set()
            done.set()
        outputs = [job.result(timeout=60) for job in jobs]

    verify(result(trials["full"]) == result(trials["incremental"]) == result(live)
           and live["error"]["code"] == code, (name, result(live), code))
    statuses = Counter(item["status"] for _, out, _ in outputs for item in out["results"])
    commits = statuses["committed"]
    peak, share = overlap(span for _, out, _ in outputs for span in out["profile"]["spans"])
    verify(active == AGENTS and commits == store.last_sync["commits"], "stream count")
    rev = info["revision"] + (code == "ok")
    for before, _, after in outputs:
        verify(before["revision"] == info["revision"]-commits and after["revision"] == rev and
               before["values"] == after["values"] == dict(books=True, buffer=margin>=100,
                                                           cushion=margin>=200), "snapshot mismatch")
    current = db.ontology_plan()
    verify(current["version"] == version+(code == "ok") and current["source"] ==
           (proposed if code == "ok" else old), "unexpected policy")
    labels = list(current["roots"])+list(current["derived"])
    facts = db.proof_values(labels, mode="checked")
    verify(facts["revision"] == rev and all(facts["values"][k] for k in current["required"]),
           "invalid post-state")
    if code == "ok":
        verify(facts["values"] == result(live)[1], "wrong live conclusions")
    graph = db.proof_graph()
    amounts = {k: v["value"] for k, v in graph["concepts"].items()}
    verify(amounts["Account_balance"] == amounts["Claim_amount"] == n*1000 and
           amounts["Reserve_amount"] == n*1000+margin, amounts)
    if "Guarantee" in current["source"]["concepts"]:
        verify(amounts["Guarantee_amount"] == 64 and
               facts["values"]["combined"] == (margin+64 >= 250), "guarantee")
    if "holds" in labels:
        q, r = divmod(n, 20)
        verify(amounts["Account_held"] == 190*q+r*(r+1)//2, "total held")
    # Probe the effective policy after *every* accepted and rejected migration.
    minimum = 200 if "cushion" in current["required"] else 100
    try:
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=n+minimum-1))
        raise AssertionError("old or missing guard")
    except DBError as exc:
        verify(exc.error["code"] == "invariant" and db.describe()["revision"] == rev, exc.error)
    return dict(step=i+1, case=name, margin=margin, version=current["version"], revision=rev,
                commits=commits, rejected=statuses["rejected"], active=active, peak=peak,
                overlap=share, sync_ns=sync_ns, trials=trials, live=live, snapshot=facts,
                amounts=amounts, blocked_margin=minimum-1)


def summarize(rows):
    out = dict(commits=sum(r["commits"] for r in rows), rejected=sum(r["rejected"] for r in rows),
               peak=max(r["peak"] for r in rows), overlapped=sum(r["peak"]>1 for r in rows),
               changes=sum(r["live"]["report"]["applied"] for r in rows))
    for mode in ("full", "incremental"):
        stats = Counter()
        for r in rows:
            trial = r["trials"][mode]
            report = trial["report"]
            stats.update(report["work"])
            stats.update(dict(elapsed_ns=trial["elapsed_ns"], compile_ns=report["compile_ns"],
                              validation_ns=report["validation_ns"]))
        out[mode] = dict(stats)
    return out


def check(data):
    cfg, rows = data["config"], data["rounds"]
    n = cfg["accounts"]
    rev = version = 1
    verify(len(rows) == len(CASES) and data["summary"] == summarize(rows), "summary")
    model = MODEL
    history = []
    for i, row in enumerate(rows):
        label, margin, code = CASES[i]
        a, b, live = row["trials"]["incremental"], row["trials"]["full"], row["live"]
        verify(result(a) == result(b) == result(live) and live["error"]["code"] == code and
               row["case"] == label and row["margin"] == margin and row["step"] == i+1, "decision")
        rev += row["commits"] + 1
        verify(a["report"]["revision"] == b["report"]["revision"] == rev and
               a["report"]["version"] == b["report"]["version"] == version and
               not a["report"]["applied"] and not b["report"]["applied"] and
               live["report"]["applied"] == (code == "ok"), "version guard")
        if code == "ok":
            history.append(dict(version=version, through=rev, ontology=model))
            model = proposal(model, label, n)[0]
            verify(row["snapshot"]["values"] == result(live)[1], "evidence mismatch")
        rev += code == "ok"
        version += code == "ok"
        verify(row["commits"]+row["rejected"] == AGENTS*cfg["per_agent"] and row["active"] == AGENTS
               and row["revision"] == row["snapshot"]["revision"] == rev and row["version"] == version
               and row["amounts"]["Account_balance"] == row["amounts"]["Claim_amount"] == n*1000
               and row["amounts"]["Reserve_amount"] == n*1000+margin, "data")
        w = a["report"]["work"]
        verify(w == live["report"]["work"] and w["sum_rows"] ==
               {"add_guarantee": 64, "sum_held": n}.get(label, 0) and w["validated_rows"] ==
               {"held_19": n, "held_10": 11, "reserve_cap": LOTS}.get(label, 0), (label, w))
        verify(w["new_rows"] == w["references"] == (64 if label=="add_guarantee" else 0), w)
        verify(row["blocked_margin"] == (199 if i < 2 else 99) and
               row["snapshot"]["values"]["books"] and row["snapshot"]["values"]["covered"]
               and row["snapshot"]["values"]["cushion"] == (margin >= 200)
               and live["report"]["revision"] == rev and live["report"]["version"] == version,
               "guard or current policy mismatch")
    history.append(dict(version=version, through=rev, ontology=model))
    verify(history == data["history"], "history mismatch")
    audit, native = data["audit"], data["native"]
    verify(audit["replay_ok"] and native["match"] and audit["accounts"] == native["rows"] == n
           and audit["current_total"] == audit["opening_total"] == native["total"] == n*1000
           and audit["revision"] == native["revision"] == rev and audit["minimum_balance_ever"] >= 0
           and audit["commits"] == data["summary"]["commits"], "audit")
    return data["summary"]


def experiment(n, batch):
    verify(n >= LOTS and batch >= 2, "size")
    rng = random.Random(SEED)
    with Database(ontology=MODEL) as db, ThreadPoolExecutor(AGENTS) as pool:
        seed(db, n)
        engine = db.enable_commits("pay", partitions=PARTS)
        verify(engine["engine"] == "native", engine)
        rounds = []
        for i in range(len(CASES)):
            row = step(db, pool, make_tasks(rng, i, n, batch), i, n)
            rounds.append(row)
            print(row["step"], row["case"], row["live"]["error"]["code"], flush=True)
        return dict(config=dict(accounts=n, agents=AGENTS, per_agent=batch, partitions=PARTS,
                                python=platform.python_version(), z3=z3.get_version_string(), seed=SEED),
                    rounds=rounds, summary=summarize(rounds), audit=db.audit("Account"),
                    native=audit_native(db, n), history=db.ontology_history())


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
