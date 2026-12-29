"""Exercise process crashes with a real redb file and an independent inventory oracle."""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from bench_core import BIN, ROOT, ask, check, encode

SCHEMA = ROOT.parents[1] / "examples/core/inventory.json"
OUTPUT = ROOT / "results/core_recovery.json"


def opening(products):
    return [
        dict(id=i + 1, initial=1000, available=1000, outbound=0, capacity=1200)
        for i in range(products)
    ]


def dispatch(start, count, stock):
    moves, shipments = [], []
    for j in range(start, start + count):
        sku = (j * 37) % len(stock) + 1
        qty = 1 + (j % 7)
        item = stock[sku - 1]
        item["available"] -= qty
        item["outbound"] += qty
        shipment = dict(id=j + 1, sku=sku, qty=qty)
        shipments.append(shipment)
        moves.extend(
            [
                dict(op="insert", table="Shipment", row=shipment),
                dict(op="update", table="Stock", key=sku, add=dict(available=-qty, outbound=qty)),
            ]
        )
    return moves, shipments


def verify(db, stock, shipments, revision):
    check(ask(db, "records", table="Stock") == stock, "inventory mismatch")
    check(ask(db, "records", table="Shipment") == shipments, "dispatch mismatch")
    audit = ask(db, "audit")
    check(
        audit["revision"] == revision and audit["references"] == len(shipments), "metadata mismatch"
    )
    sums = [0] * len(stock)
    for r in shipments:
        sums[r["sku"] - 1] += r["qty"]
    for s, qty in zip(stock, sums, strict=True):
        check(
            s["outbound"] == qty and s["available"] + qty == s["initial"] and s["available"] >= 0, s
        )
    return audit


def start_db(binary, path):
    return subprocess.Popen([binary, "open", path], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def kill(child):
    child.kill()
    check(child.wait(timeout=30) == -signal.SIGKILL, "unexpected child exit")


def initialize(binary, path):
    subprocess.run([binary, "init", path, SCHEMA], stdout=subprocess.DEVNULL, check=True)


def create_sample(binary, path):
    initialize(binary, path)
    stock = opening(1000)
    with start_db(binary, path) as db:
        ask(db, "ingest", table="Stock", rows=stock)
        changes, shipments = dispatch(0, 10000, stock)
        ask(db, "txn", changes=changes, expected_revision=1)
        first = verify(db, stock, shipments, 2)
    check(db.returncode == 0, "sample close")
    with start_db(binary, path) as db:
        check(verify(db, stock, shipments, 2) == first, "sample restart mismatch")
    return dict(
        audit=first,
        initial=sum(s["initial"] for s in stock),
        available=sum(s["available"] for s in stock),
        dispatched=sum(s["qty"] for s in shipments),
    )


def exercise(binary, path):
    initialize(binary, path)
    stock, shipments = opening(1000), []
    rev = 1
    with start_db(binary, path) as db:
        ask(db, "ingest", table="Stock", rows=stock)
        previous = verify(db, stock, shipments, rev)
    trials = []
    # A flushed client request does not establish whether the server entered commit.
    # Race both ends of that window, accepting either complete state.
    for mode, delay in [("before", 0), ("after", 0)] * 5 + [
        ("race", d) for d in [0, 0.05, 0.2, 0.5, 1, 2, 5, 10, 20, 50]
    ]:
        proposed = deepcopy(stock)
        edits, extra = dispatch(len(shipments), 500, proposed)
        with start_db(binary, path) as db:
            ask(db, "begin", expected_revision=rev)
            check(ask(db, "stage", changes=edits) == dict(staged=len(edits)), "stage count")
            check(ask(db, "audit") == previous, "uncommitted data visible")
            if mode == "after":
                ack = ask(db, "commit")
                check(ack["revision"] == rev + 1, "commit acknowledgement")
            elif mode == "race":
                db.stdin.write(encode({"op": "commit"}))
                db.stdin.flush()
                time.sleep(delay / 1000)
            kill(db)
        with start_db(binary, path) as db:
            current = ask(db, "describe")["revision"]
            check(current in (rev, rev + 1), "partial commit revision")
            committed = current == rev + 1
            if mode != "race":
                check(committed == (mode == "after"), mode)
            if committed:
                rev += 1
                stock = proposed
                shipments += extra
            audit = verify(db, stock, shipments, rev)
            if not committed:
                check(audit == previous, "old snapshot changed")
            previous = audit
            trials.append(dict(mode=mode, delay_ms=delay, committed=committed, audit=audit))
    return trials


def run(binary, sample=None):
    with TemporaryDirectory(dir=ROOT, prefix=".recovery-") as tmp:
        example = create_sample(binary, sample or Path(tmp) / "inventory.redb")
        results = exercise(binary, Path(tmp) / "crash.redb")
    return dict(example=example, crashes=results)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--binary", type=Path, default=BIN)
    p.add_argument("--sample", type=Path, help="Create a new sample file, refusing to overwrite")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    report = run(args.binary.resolve(), args.sample)
    if args.check:
        baseline = json.loads(OUTPUT.read_text())
        check(report["example"] == baseline["example"], "sample changed")
        check(report["crashes"][:10] == baseline["crashes"][:10], "recovery changed")
    else:
        OUTPUT.write_text(json.dumps(report, indent=2) + "\n")
    print(report["example"])
    for mode in ("before", "after", "race"):
        sample = [e for e in report["crashes"] if e["mode"] == mode]
        print(mode, "committed", sum(r["committed"] for r in sample), "of", len(sample))
