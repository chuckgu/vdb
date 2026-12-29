"""Concurrent, causal drift experiment. No phase signal is sent to the DB."""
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

from bench_commits import ROOT, SCHEMA, PAY, Database, account, library, replay, request, verify
from bench_placement import history
from vdb.migration import schedule

CASES = ("drift", "reshuffle", "stable")
STAGES = ("before", "change", "tail")
AGENTS = 8
WINDOW = 4096


def traffic(case, rounds):
    keys = list(range(1, 129))
    random.Random(1301).shuffle(keys)
    original = [keys[i*16:i*16+16] for i in range(AGENTS)]
    if case == "drift":
        target = [[k for k in keys if k%8 == i] for i in range(AGENTS)]
    elif case == "reshuffle":
        random.Random(4925).shuffle(keys)
        target = [keys[i*16:i*16+16] for i in range(AGENTS)]
    elif case == "stable":
        target = original
    else:
        raise ValueError(case)
    rows = [account(k, 500 + rounds*100*AGENTS*4, 500) for k in sorted(keys)]
    rng = random.Random(5731)
    streams = [[] for _ in range(AGENTS)]
    for stage, groups, count in zip(STAGES, (original, target, target), (rounds, rounds, rounds*2)):
        for i, stream in enumerate(streams):
            tasks = []
            for j in range(count):
                a, b = rng.sample(groups[i], 2)
                if rng.random() < .05:
                    b = rng.choice(groups[(i+rng.randrange(1, 8))%8])
                tasks.append((f"{stage}-{i}-{j}", a, b, rng.randint(1, 100)))
            stream.append((tasks, list(map(request, tasks))))
    return rows, streams


def combine(items):
    result = {k: sum(part[k] for part in items) for k in
              ("requests", "elapsed_ns", "apply_ns", "blocked", "wait", "gate_wait",
               "gate_blocks", "cross_committed", "acquisitions", "id_wait", "groups", "route_retries")}
    n = result["requests"]
    result.update(commit_wait_ns=(result["wait"]+result["id_wait"]+result["gate_wait"])/n,
                  requests_s=n*1e9/result["elapsed_ns"], apply_s=n*1e9/result["apply_ns"],
                  wait_per_request_ns=result["wait"]/n, cross_rate=result["cross_committed"]/n,
                  blocked_rate=result["blocked"]/result["acquisitions"])
    return result


def trial(data, adaptive, access, window=WINDOW, migration="global", step_rows=256, migration_workers=4,
          *, calibrate=False, stage_names=STAGES, timing="eager", review=None, confirm_windows=2):
    rows, streams = data
    with Database(SCHEMA) as db:
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", rows)
        cfg = db.enable_commits("pay", partitions=8, merge_limit=32, access=access,
                                adaptive=adaptive, window=window, migration=migration, step_rows=step_rows,
                                migration_workers=migration_workers, calibrate=calibrate, timing=timing)
        verify(cfg["adaptive"] == adaptive, "monitor not installed")
        store = db._native
        if store.monitor:
            store.monitor.confirm_windows = confirm_windows
        directories = [(1, store.layout["slots"])]
        install = store.relocate
        def record_move(plan, epoch, **kwargs):
            result = install(plan, epoch, **kwargs)
            if "generation" in result:
                directories.append((result["revision"], plan["slots"]))
            return result
        store.relocate = record_move
        # Measure end-to-end and the entire apply phase, including Python
        # monitoring, scoring, any drain, copy and pause. Identical barriers.
        stamps = []
        gate = threading.Barrier(AGENTS, action=lambda: stamps.append(now()), timeout=90)

        def worker(i):
            out = []
            try:
                for _tasks, batch in streams[i]:
                    gate.wait()
                    packet = store.pack(batch)
                    gate.wait()
                    raw = store.apply(db, packet, agent=f"client-{i}")
                    gate.wait()
                    out.append(store.unpack(packet, raw))
                    gate.wait()
                return out
            except BaseException:
                gate.abort()
                raise

        with ThreadPoolExecutor(max_workers=AGENTS) as pool:
            records = list(pool.map(worker, range(AGENTS)))
        # All validations below are post-measurement. Migration's own balance
        # and directory checks are synchronous and included in both timings.
        begin = now()
        actual = db.records("accounts")
        snapshot = now()-begin
        events = db.history("accounts")
        audit = db.audit("accounts")
        telemetry = db.explain("pay").get("adaptive", {"events": [], "epoch": 0, "checks": 0})
        moves = [e for e in telemetry["events"] if "generation" in e]
        total = sum(row["balance"] for row in rows)
        for move in moves:
            if move["strategy"] == "global":
                verify(move["before"] == move["after"] == total, "unsafe cutover")
            else:
                verify(sum(m["count"] for m in move["steps"]) == move["moved"]
                       and all(m["before"] == m["after"] for m in move["steps"]), "unsafe step")
        verify(not telemetry.get("failures"), "failed plan")
        stages, responses = {}, []
        for j, stage in enumerate(stage_names):
            t0, t1, t2, t3 = stamps[j*4:j*4+4]
            profiles = [r[j]["profile"] for r in records]
            size = sum(len(stream[j][0]) for stream in streams)
            for stream, result in zip(streams, records):
                responses.extend(zip(stream[j][0], result[j]["results"]))
            metrics = {k:sum(p[k] for p in profiles) for k in
                       ("blocked","wait","gate_wait","gate_blocks","acquisitions","cross_committed",
                        "id_wait","groups","route_retries")}
            verify(sum(p["committed"] for p in profiles) == size, "lost approval")
            stages[stage] = combine([dict(requests=size, elapsed_ns=t3-t0, apply_ns=t2-t1, **metrics)])
            stages[stage]["midstream"] = sum(p["first_epoch"] != p["last_epoch"] for p in profiles)
        stages["post"] = combine([stages[k] for k in stage_names[1:]])
        stages["whole"] = combine([stages[k] for k in stage_names])
        n = stages["whole"]["requests"]
        verify(len(responses) == len(events) == audit["commits"] == n, "receipt count")
        verify(telemetry.get("seen", n) == n, "missed observations")
        replay(rows, events, responses, actual)
        # Match each receipt to its actual physical layout at publication.
        verify(len(directories) == telemetry["epoch"] + 1, "missing migration")
        routed = 0
        j = 0
        owners = dict(directories[0][1])
        changes = []
        for (revision, slots), move in zip(directories[1:], moves):
            if move["strategy"] == "global":
                changes.append((revision, dict(slots)))
            else:
                steps = schedule(store.tx, dict(directories[move["old_epoch"]][1]), slots, 8, step_rows)
                for (wave, a, b, keys), step in zip(steps, move["steps"], strict=True):
                    verify((wave,a,b,len(keys)) == tuple(step[k] for k in ("wave","source","destination","count")),
                           "step coverage mismatch")
                    changes.append((step["revision"], dict.fromkeys(keys, b)))
        changes.sort(key=lambda pair: pair[0])
        for r in events:
            while j < len(changes) and r["revision"] > changes[j][0]:
                owners.update(changes[j][1])
                j += 1
            routed += owners[r["source"]] != owners[r["destination"]]
        verify(routed == stages["whole"]["cross_committed"], "wrong directory revision")
        if review is not None:
            review(moves,directories,events)
        return dict(stages=stages, monitor=telemetry, audit=audit, snapshot_ns=snapshot,
                    final=[r["balance"] for r in actual], replays_ok=True)


def compare(case, rounds, trials, offset):
    access = history("communities", 512)
    inputs = traffic(case, rounds)
    runs = {"fixed": [], "adaptive": []}
    orders = []
    for k in runs:
        trial(traffic(case, min(rounds, 64)), k == "adaptive", access)
    for i in range(trials):
        order = list(runs)
        if (i+offset)%2:
            order.reverse()
        orders.append(order)
        for k in order:
            runs[k].append(trial(inputs, k == "adaptive", access))
        verify(runs["fixed"][-1]["final"] == runs["adaptive"][-1]["final"], "final balances differ")
        live = runs["adaptive"][-1]
        print(case, i+1, "changes", live["monitor"]["epoch"], "post req/s",
              *[round(runs[k][-1]["stages"]["post"]["requests_s"]) for k in runs], flush=True)
    summary = {}
    for key, samples in runs.items():
        buckets = summary[key] = {}
        for stage in samples[0]["stages"]:
            buckets[stage] = {k: median(r["stages"][stage][k] for r in samples)
                              for k in samples[0]["stages"][stage]}
    return dict(runs=runs, summary=summary, orders=orders)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=4096)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--output", type=Path, default=Path("results/adaptive.json"))
    args = parser.parse_args()
    if min(args.rounds,args.trials) < 1:
        parser.error("positive rounds and trials required")
    library()
    data = dict(python=platform.python_version(), agents=AGENTS, rounds=args.rounds,
                trials=args.trials, window=WINDOW, cases={
                    case:compare(case,args.rounds,args.trials,i) for i,case in enumerate(CASES)})
    path = ROOT / args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2)+"\n")
    if (ROOT/"report_adaptive.py").exists():
        from report_adaptive import render
        render(data, path.with_suffix(".html"))


if __name__ == "__main__":
    main()
