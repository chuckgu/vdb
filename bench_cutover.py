"""Replay matched, precompiled placement changes against the real native ABI.

Only the timed native part is isolated here. bench_staged.py measures the
complete adaptive path, including the Python frontend and the live planner.
"""
import argparse
import ctypes as c
import json
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter_ns as now

from bench_commits import SCHEMA, PAY, ROOT, Database, library, verify
from vdb.calibration import CostModel, feedback
from vdb.migration import choose, overlap, pressure, schedule
from vdb.native import I, U, Input, Output, Stats, Stage, Move

P = 8
CHUNK = 512
BALANCE = 10000000


def prepare(tx, n, rounds, periods, moving, *, pattern="pairs", step_rows=256, start_epoch=0):
    original = {k:k % P for k in range(n)}
    banks = {"single":2, "pairs":4, "wide":8, "dense":8, "quiet":8}[pattern]
    if pattern in ("quiet","dense"):
        changed = {k:(a + k//P % P) % P for k,a in original.items()}
    else:
        stride = n*banks//(P*moving)
        changed = {k:(a ^ 1 if a < banks and k//P % stride == 0 else a) for k,a in original.items()}
    verify(sum(original[k]!=dst for k,dst in changed.items())==moving, "unexpected movement volume")
    values = (I*(3*n))()
    for k, a in original.items():
        values[3*k], values[3*k+1], values[3*k+2] = BALANCE, 100+k%31, a
    plans = []
    rng = random.Random(14313 + start_epoch)
    for epoch in range(periods):
        src, target = (original, changed) if epoch%2 == 0 else (changed, original)
        ordered = sorted(target.items(), key=lambda kv:(kv[1],kv[0]))
        steps = schedule(tx, src, ordered, P, step_rows)
        logical = [k for _,_,_,keys in steps for k in keys]
        groups = [[] for _ in range(P)]
        for key, owner in ordered:
            if pattern != "quiet" or src[key]==owner:
                groups[owner].append(key)
        batches = []
        for agent, keys in enumerate(groups):
            packet = (Input*rounds)()
            for i in range(rounds):
                a,b = rng.sample(keys, 2)
                rid = f"{epoch+start_epoch}.{agent}.{i}".encode()
                packet[i] = (rid,len(rid),a,b,rng.randint(1,100))
            batches.append(packet)
        stages = (Stage*len(steps))(*(Stage(w,a,b,len(keys)) for w,a,b,keys in steps))
        # Compress the first chunk of each prerecorded client. This histogram
        # becomes eligible only after those exact chunks have committed.
        prefix = [[(op.src,op.dst) for op in batch[:CHUNK]] for batch in batches]
        profile = pressure(src, prefix, 0, 0, 0, P)
        plans.append(dict(target=target, profile=profile, banks=banks, steps=steps, commands=stages, batches=batches,
                          ids=(U*len(logical))(*logical), keys=(U*n)(*(k for k,_ in ordered)),
                          owners=(U*n)(*(p for _,p in ordered))))
    return values, plans


def run(lib, mode, n, rounds, prepared, *, matched=False, workers=4, calibrate=False):
    model = CostModel() if calibrate else None
    values, plans = prepared
    s = lib.vdb_new(n,P,32,1,values)
    verify(s, "native allocation")
    local = mode != "global"
    if local:
        enable = lib.vdb_enable_auto if mode == "auto" else lib.vdb_enable_stages
        verify(enable(s) == 0, "reserve slots")
    phases, elapsed = [], 0
    expected = [BALANCE]*n
    first_rev = 1
    try:
        with ThreadPoolExecutor(max_workers=P+1) as pool:
            for epoch, plan in enumerate(plans):
                stats = [Stats() for _ in range(P)]
                answers = [(Output*rounds)() for _ in range(P)]
                # Pointer arithmetic and request creation are outside timing.
                calls = [[(c.cast(c.byref(inputs,j*c.sizeof(Input)),c.POINTER(Input)),
                           c.cast(c.byref(out,j*c.sizeof(Output)),c.POINTER(Output)))
                          for j in range(0,rounds,CHUNK)]
                         for inputs,out in zip(plan["batches"],answers)]
                marks = []
                fence = threading.Barrier(P+1, action=lambda:marks.append(now()), timeout=30)
                trigger = threading.Event()
                move, done = Move(), U()
                timing, observed = [], []
                decision, measurement = {}, {}
                selected = [mode]

                def worker(agent):
                    try:
                        fence.wait()
                        if agent == P:
                            verify(trigger.wait(20), "no client progress")
                            t = now()
                            width = workers
                            if mode == "auto":
                                blocked, locks, waited = map(sum,zip(*observed))
                                load = dict(plan["profile"], blocked_rate=blocked/max(locks,1),
                                            wait_ns=waited/max(locks,1))
                                base = choose(n, plan["steps"], workers, load)
                                decision.update(model.predict(base) if model else base)
                                selected[0], width = decision["selected"], decision["workers"]
                            started = now()
                            if selected[0] != "global":
                                ids, cmd = plan["ids"], plan["commands"]
                                args = (s, epoch, ids, len(ids), cmd, len(cmd), c.byref(done))
                                rc = (lib.vdb_parallel(*args, width) if selected[0]=="parallel"
                                      else lib.vdb_stages(*args))
                            else:
                                rc = lib.vdb_relocate(s, epoch, plan["keys"], plan["owners"], n, c.byref(move))
                            elapsed_ns = now()-started
                            verify(rc == 0, "publication failed")
                            if decision:
                                if selected[0] == "global":
                                    waited = move.client_wait_ns
                                else:
                                    verify(done.value == len(cmd), "partial publication")
                                    waited = sum(x.client_wait_ns for x in cmd)
                                measurement.update(feedback(decision, elapsed_ns, waited, model))
                            timing.append(now()-t)
                        else:
                            for j, (inputs, out) in enumerate(calls[agent]):
                                rc = lib.vdb_apply(s, inputs, out, CHUNK, c.byref(stats[agent]), None)
                                verify(rc == 0, "native commit error")
                                if j == 0:
                                    v = stats[agent]
                                    observed.append((v.blocked,v.acquisitions,v.wait))
                                    if not matched or len(observed)==P:
                                        trigger.set()
                        fence.wait()
                    except BaseException:
                        fence.abort()
                        trigger.set()
                        raise

                list(pool.map(worker,range(P+1)))
                elapsed += marks[1]-marks[0]
                info = dict(selected=selected[0], decision=decision, feedback=measurement,
                            elapsed_ns=marks[1]-marks[0], migration_ns=timing[0],
                            moved=len(plan["ids"]), gate_ns=sum(m.gate_wait for m in stats),
                            gate_blocks=sum(m.gate_blocks for m in stats),
                            lock_ns=sum(m.wait for m in stats), id_ns=sum(m.id_wait for m in stats),
                            retries=sum(m.route_retries for m in stats),
                            isolated_ns=sum(m.wait+m.id_wait+m.gate_wait for m in stats[plan["banks"]:]))
                if selected[0] != "global":
                    cmd = plan["commands"]
                    verify(done.value == len(cmd) and all(x.published and
                           (x.before_lo,x.before_hi)==(x.after_lo,x.after_hi) for x in cmd), "step invariant")
                    peak, parallel_ns, busy_ns = overlap((x.pin_ns,x.finish_ns) for x in cmd)
                    independent = overlap((x.start_rev,x.revision) for x in cmd)[2]
                    verify(peak <= (workers if selected[0]=="parallel" else 1), "worker bound")
                    info.update(steps=len(cmd), independent=independent, peak=peak,
                                overlap_ns=parallel_ns, busy_ns=busy_ns,
                                peak_pair_ns=max(x.held_ns for x in cmd), global_pause_ns=0,
                                planner_wait_ns=sum(x.wait_ns for x in cmd))
                else:
                    verify(move.before_lo == move.after_lo == n*BALANCE and not move.before_hi
                           and not move.after_hi and move.moved == len(plan["ids"]), "global invariant")
                    info.update(steps=1, independent=0, peak=1, overlap_ns=0, busy_ns=move.pause_ns,
                                peak_pair_ns=0, global_pause_ns=move.pause_ns,
                                planner_wait_ns=move.drain_ns)
                # Independently replay every response at its revision and check
                # the physical owner and balance of every key after each switch.
                ordered = [None]*(rounds*P)
                for inputs, outputs in zip(plan["batches"], answers):
                    for op, out in zip(inputs, outputs):
                        i = out.revision-first_rev-1
                        verify(out.status==1 and 0 <= i < len(ordered) and ordered[i] is None,
                               "lost or duplicate receipt")
                        ordered[i] = (op.src,op.dst,op.amount,out.x,out.y)
                for a,b,amount,x,y in ordered:
                    expected[a] -= amount
                    expected[b] += amount
                    verify(x == expected[a] and y == expected[b] and x >= 100+a%31, "receipt mismatch")
                first_rev += len(ordered)
                data, owners, pos = (I*n)(), (U*n)(), (U*n)()
                verify(lib.vdb_snapshot(s,data)==first_rev, "bad revision")
                lib.vdb_layout(s,owners)
                lib.vdb_positions(s,pos)
                verify(len(set(pos))==n and all(owners[k if local else pos[k]] == v
                                                for k,v in plan["target"].items()), "routing mismatch")
                verify(list(data)==expected and sum(data)==n*BALANCE, "snapshot mismatch")
                info.update(total=sum(data), minimum=min(data), replay_ok=True)
                phases.append(info)
    finally:
        lib.vdb_free(s)
    count = rounds*P*len(phases)
    unaffected = sum(rounds*(P-plan["banks"]) for plan in plans)
    return dict(phases=phases, requests=count, apply_s=count*1e9/elapsed,
                migration_ns=sum(x["migration_ns"] for x in phases)/len(phases),
                overlap_ns=sum(x["overlap_ns"] for x in phases), peak=max(x["peak"] for x in phases),
                commit_wait_ns=sum(x["lock_ns"]+x["id_ns"]+x["gate_ns"] for x in phases)/count,
                isolated_wait_ns=sum(x["isolated_ns"] for x in phases)/unaffected if unaffected else None,
                gate_wait_ns=sum(x["gate_ns"] for x in phases)/count,
                independent=sum(x["independent"] for x in phases),
                retries=sum(x["retries"] for x in phases), total=sum(expected))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--rounds", type=int, default=4096)
    parser.add_argument("--accounts", type=int, default=65536)
    parser.add_argument("--moving", type=int, help="fixed number of migrating rows per plan")
    parser.add_argument("--periods", type=int, default=4)
    parser.add_argument("--output", type=Path, default=Path("results/cutover.json"))
    args = parser.parse_args()
    n, r, periods = args.accounts, args.rounds, args.periods
    if n < 32 or n%32 or r < CHUNK*2 or r%CHUNK or min(args.trials,periods) < 1:
        parser.error("use multiples of 32 accounts and at least two 512-request chunks")
    moving = args.moving if args.moving is not None else n//8
    if moving <= 0 or moving%4 or n%(2*moving):
        parser.error("moving must be a multiple of 4 dividing half of accounts")
    lib = library()
    with Database(SCHEMA) as db:
        proof = db.prepare_transaction("pay",PAY)["parallel"]["migration"]
        verify(proof["status"]=="proved","missing migration proof")
        prepared = prepare(db._transactions["pay"], n,r,periods,moving)
    runs = {k:[] for k in ("global","staged")}
    orders = []
    for k in runs:
        run(lib,k,n,r,(prepared[0],prepared[1][:1]))
    for i in range(args.trials):
        order = list(runs)[::1 if i%2==0 else -1]
        orders.append(order)
        for k in order:
            a = run(lib,k,n,r,prepared)
            runs[k].append(a)
            print(i+1,k,round(a["commit_wait_ns"]),round(a["isolated_wait_ns"]),
                  round(a["apply_s"]),a["independent"],flush=True)
    summary = {mode:{k:median(row[k] for row in rows) for k in rows[0] if k!="phases"}
               for mode,rows in runs.items()}
    result = dict(accounts=n, rounds=r, agents=P, periods=periods, chunk=CHUNK, trials=args.trials,
                  proof=proof, orders=orders, runs=runs, summary=summary)
    path = ROOT/args.output
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    main()
