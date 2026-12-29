"""One million accounts, true concurrent commits and matched revalidation timings."""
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
from bench_transactions import ROOT, PAY, account, verify
from vdb import Database
from vdb.native import I

SCHEMA = json.loads((ROOT / "examples/totals.json").read_text())
SUMS = {"deposits": {"table": "accounts", "expr": "balance"},
        "backing": {"table": "reserves", "expr": "amount"}}
PREDICATE = "deposits == backing"
TX = dict(PAY, requires_totals=["backed"])
QUERY = {"from": "accounts", "sum": {"total": "balance"}}
AGENTS, LOTS, PARTS, SEED = 8, 1000, 64, 94171


def timed(fn, *args, **kwargs):
    start = now()
    result = fn(*args, **kwargs)
    return result, now() - start


def make_tasks(rng, wave, n, batch):
    streams = []
    # Alternate uniform and concentrated access. The occasional unaffordable
    # amount forces a rejection even though the aggregate predicate is true.
    width = n if wave % 2 == 0 else min(n, 4096)
    for agent in range(AGENTS):
        tasks = []
        for j in range(batch):
            a, b = rng.sample(range(1, width + 1), 2)
            amount = n*1000 + 1 if j % 127 == 0 else rng.randint(1, 80)
            tasks.append(dict(request_id=f"{wave}.{agent}.{j}", source=a,
                              destination=b, amount=amount))
        streams.append(tasks)
    return streams


def send(pool, db, streams):
    # Same three stages as transact_many. Place a barrier *after* Python input
    # validation so the GIL cannot serialize entry to the C++ commit loop.
    store = db._native
    barrier = threading.Barrier(AGENTS, timeout=60)

    def worker(tasks):
        try:
            packet = store.pack(tasks)
            barrier.wait()
            raw = store.apply(db, packet, trace=True)
            barrier.wait()
            return store.unpack(packet, raw)
        except BaseException:
            barrier.abort()
            raise

    batches = list(pool.map(worker, streams))
    profiles = [b["profile"] for b in batches]
    peak, share = overlap(span for p in profiles for span in p["spans"])
    counts = Counter(r["status"] for b in batches for r in b["results"])
    verify(set(counts) <= {"committed", "rejected"} and
           counts["committed"] == sum(p["committed"] for p in profiles), "unexpected receipt")
    return dict(peak=peak, overlap=share, commits=counts["committed"], rejected=counts["rejected"],
                native_ns=max(p["end"] for p in profiles)-min(p["start"] for p in profiles))


def observe(db, i, n, paired):
    # Drain once for both alternatives. This includes receipt processing, sparse
    # mirror refresh and the tiny proof publication, measured separately.
    info, sync_ns = timed(db.describe)
    out = dict(db._native.last_sync, sync_ns=sync_ns, revision=info["revision"])
    expected = n*1000
    modes = ["verified", "checked"] if paired else ["verified"]
    if i % 2:
        modes.reverse()
    for mode in modes:
        fact, out[mode + "_ns"] = timed(db.check_total, "backed", mode=mode)
        verify(fact["value"] and fact["values"] == dict(deposits=expected, backing=expected)
               and fact["revision"] == out["revision"] and fact["session"]["evaluations"] == 0
               and fact["session"]["predicate_checks"] == 0
               and fact["session"]["transfers"] == info["revision"]-2, "incorrect aggregate")
        out[mode + "_reads"] = fact["reads"]
        q, out[mode + "_query_ns"] = timed(db.run, "sumBalances", mode=mode, profile=True)
        verify(q["rows"] == [{"total": expected}] and q["snapshot"] == fact["revision"],
               "sum mismatch")
        out[mode + "_query_rows"] = q["profile"]["aggregate"]["input_rows"]
    return out


def native_audit(db, n):
    """One end-of-run full read of real native memory, independent of the sparse mirror."""
    store = db._native
    actual = (I*n)()
    rev = store.lib.vdb_snapshot(store.handle, actual)
    rows = db._data["accounts"]
    verify(rev == db._rev and all(actual[i] == rows[k][store.tx.index]
                                  for k, i in store.index.items()), "native mirror mismatch")
    return dict(revision=rev, total=sum(actual), minimum=min(actual), rows=n, match=True)


def experiment(n, waves, batch):
    verify(n >= LOTS and n % LOTS == 0 and waves > 0 and batch >= 2, "invalid sizing")
    config = dict(accounts=n, reserves=LOTS, agents=AGENTS, partitions=PARTS, seed=SEED,
                  waves=waves, per_agent=batch, initial=n*1000)
    data = dict(config=config, python=platform.python_version(), z3=z3.get_version_string())
    rng = random.Random(SEED)
    with Database(SCHEMA) as db, ThreadPoolExecutor(AGENTS) as pool:
        db.ingest("accounts", [account(i, 1000, i % 20) for i in range(1, n+1)])
        db.ingest("reserves", [dict(id=i, amount=n*1000//LOTS) for i in range(1, LOTS+1)])
        data["base"] = db.certify_total("backed", SUMS, PREDICATE)
        tx = db.prepare_transaction("pay", TX)
        data["transfer_proof"] = tx["aggregate_guards"]
        db.prepare("sumBalances", QUERY, strict=True)
        engine = db.enable_commits("pay", partitions=PARTS)
        verify(engine["engine"] == "native" and engine["partitions"] == PARTS, engine)
        data["engine"] = engine
        f = db._totals.items["backed"]
        for phase in ("reuse", "paired"):
            rows = data[phase] = []
            for i in range(waves):
                index = i + (waves if phase == "paired" else 0)
                streams = make_tasks(rng, index, n, batch)
                def round_trip():
                    result = send(pool, db, streams)
                    observed = observe(db, index, n, phase == "paired")
                    verify(observed["commits"] == result["commits"], "sparse drain")
                    rows.append(dict(result, **observed, wave=index+1))
                if phase == "reuse":
                    # Fail immediately if the verification path calls a full
                    # sum, a table-wide native snapshot or the regular GROUP loop.
                    with patch.object(f, "scan", side_effect=AssertionError("rescan")), \
                         patch.object(db._native.lib, "vdb_snapshot", side_effect=AssertionError("snapshot")), \
                         patch.object(db._plans["sumBalances"].group, "run",
                                      side_effect=AssertionError("group scan")):
                        round_trip()
                else:
                    round_trip()
            print(phase, sum(r["commits"] for r in rows), "committed", flush=True)
        data["last"] = db.check_total("backed")
        data["native_audit"], data["native_audit_ns"] = timed(native_audit, db, n)
        data["audit"], data["audit_ns"] = timed(db.audit, "accounts")
    return data


def summarize(data):
    rows = data["paired"]
    all_rows = data["reuse"] + rows
    sums = {k: sum(r[k] for r in all_rows) for k in ("commits", "rejected", "read_keys")}
    result = dict(sums, requests=sums["commits"] + sums["rejected"],
                  peak=max(r["peak"] for r in all_rows),
                  overlap_waves=sum(r["peak"] > 1 for r in all_rows))
    for k in ("verified_ns", "checked_ns", "verified_query_ns", "checked_query_ns",
              "sync_ns", "proof_ns", "read_keys"):
        result["median_" + k] = median(r[k] for r in rows)
    # Include proof maintenance only on the reuse side. sync_ns contains it.
    for name, live, full in [
        ("verify", lambda r: r["verified_ns"] + r["proof_ns"], lambda r: r["checked_ns"]),
        ("with_sync", lambda r: r["verified_ns"] + r["sync_ns"],
         lambda r: r["checked_ns"] + r["sync_ns"] - r["proof_ns"])]:
        new, old = sum(map(live, rows)), sum(map(full, rows))
        result[name] = dict(reuse_ns=new, full_ns=old, reduction=1-new/old)
    return result


def check(data):
    cfg = data["config"]
    n, m, w = cfg["accounts"], cfg["reserves"], cfg["waves"]
    verify(len(data["reuse"]) == len(data["paired"]) == w and data["base"]["value"]
           and data["base"]["initial_reads"] == n+m and data["base"]["rules"]["deposits"] ==
           "proved_zero_delta", "base case")
    verify(data["base"]["values"] == dict(deposits=cfg["initial"], backing=cfg["initial"])
           and data["engine"]["engine"] == "native" and data["last"]["value"]
           and data["transfer_proof"][0]["transfer"] == "proved_zero_delta", "proof coverage")
    rev = 2
    for i, r in enumerate(data["reuse"] + data["paired"]):
        rev += r["commits"]
        verify(r["revision"] == rev and r["wave"] == i+1 and r["verified_ns"] > 0
               and r["verified_query_ns"] > 0 and 0 <= r["overlap"] <= 1
               and r["commits"] + r["rejected"] == cfg["agents"]*cfg["per_agent"]
               and 0 < r["read_keys"] <= min(n, 2*r["commits"])
               and 0 <= r["proof_ns"] <= r["sync_ns"] and 1 <= r["peak"] <= cfg["agents"]
               and r["verified_reads"] == r["verified_query_rows"] == 0, "bad checkpoint")
        if i >= w:
            verify(r["checked_reads"] == n+m and r["checked_query_rows"] == n
                   and min(r["checked_ns"], r["checked_query_ns"]) > 0, "short baseline")
        else:
            verify("checked_ns" not in r, "unexpected full scan")
    stats, a, native = data["last"]["session"], data["audit"], data["native_audit"]
    verify(a["replay_ok"] and a["minimum_balance_ever"] >= 0 and native["match"]
           and native["rows"] == a["accounts"] == n and data["last"]["revision"] == rev
           and a["revision"] == native["revision"] == rev and stats["transfers"] == a["commits"] == rev-2
           and native["total"] == a["current_total"] == a["opening_total"] == cfg["initial"]
           and data["last"]["values"] == dict(deposits=cfg["initial"], backing=cfg["initial"])
           and stats["evaluations"] == stats["predicate_checks"] == stats["flips"] == 0, "audit")
    verify(summarize(data) == data["summary"], "summary")
    print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--accounts", type=int, default=1_000_000)
    parser.add_argument("--waves", type=int, default=16)
    parser.add_argument("--batch", type=int, default=1024)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT/"results/totals.json")
    opts = parser.parse_args()
    if opts.check:
        check(json.loads(opts.output.read_text()))
    else:
        d = experiment(opts.accounts, opts.waves, opts.batch)
        d["summary"] = summarize(d)
        check(d)
        opts.output.write_text(json.dumps(d, indent=2) + "\n")
