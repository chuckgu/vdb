import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import z3

from bench_parallel import COMPATIBLE, traffic, trial
from bench_transactions import ROOT, SCHEMA, PAY, account
from vdb import Database, DBError
from vdb.commutativity import PATTERNS, pattern


def request(rid, src, dst, amount):
    return dict(request_id=rid, source=src, destination=dst, amount=amount)


class ParallelTests(unittest.TestCase):
    def open(self, schema=SCHEMA, pay=PAY, path=None):
        db = Database(schema, path)
        self.addCleanup(db.close)
        db.prepare_transaction("pay", pay)
        db.ingest("accounts", [account(i, 105, 5) for i in range(1, 6)])
        return db

    def test_certificates_and_counterexamples_before_ingestion(self):
        with Database(SCHEMA) as db:
            p = db.prepare_transaction("pay", PAY)["parallel"]
            self.assertTrue(all(p["permissions"].values()))
            for label, item in p["cases"].items():
                self.assertEqual(item["independent"], label == "disjoint")
                self.assertEqual(item["commutes"]["status"], "proved" if label in
                                 ("disjoint", "same_destination") else "counterexample")
                if "values" in item["commutes"]:
                    x = item["commutes"]["values"]
                    self.assertNotEqual((x["AB_A"], x["AB_B"]), (x["BA_A"], x["BA_B"]))
                if "funded" in item:
                    self.assertEqual(item["funded"]["status"], "proved")
            self.assertEqual(len(p["cases"]), 7)
            p["permissions"].clear()
            self.assertEqual(len(db.explain("pay")["parallel"]["permissions"]), 4)

    def test_key_partition(self):
        for a, b in permutations(range(4), 2):
            for c, d in permutations(range(4), 2):
                canonical = list(dict.fromkeys([a, b, c, d]))
                self.assertEqual(PATTERNS[pattern(a, b, c, d)], (canonical.index(c), canonical.index(d)))

    def test_held_bound_preview_no_solver(self):
        db = self.open()
        a = request("a", 1, 2, 60)
        with patch("z3.Solver.check", side_effect=AssertionError):
            for src, dst, value, expected in [(3, 4, 10, "independent"), (3, 2, 10, "credit"),
                                             (1, 3, 40, "budget"), (1, 2, 40, "budget_credit"),
                                             (1, 3, 41, "wait"), (2, 3, 10, "wait"),
                                             (2, 1, 20, "wait"), (3, 1, 30, "wait")]:
                out = db.explain_pair("pay", a, request("b", src, dst, value))
                self.assertEqual(out["admission"], expected)
            self.assertEqual(db.describe()["revision"], 1)
            self.assertEqual(db.transact("pay", **a)["profile"]["strategy"], "auto")
        with self.assertRaises(DBError):
            db.explain_pair("pay", a, a)
        with self.assertRaises(DBError):
            db.transact("pay", "new", 1, 2, 1, strategy="credit")

    def test_no_assumption_of_receiving_capacity(self):
        unbounded = deepcopy(SCHEMA)
        del unbounded["tables"]["accounts"]["ledger"]["total_limit"]
        for schema, spec in [(unbounded, PAY), (SCHEMA, PAY | {"requires":
                                PAY["requires"] + ["dst_balance < 150"]})]:
            db = self.open(schema, spec)
            p = db.explain("pay")["parallel"]
            self.assertFalse(p["permissions"]["credit"])
            self.assertFalse(p["permissions"]["budget"])
            self.assertEqual(p["destination_stable"]["status"], "counterexample")
            self.assertEqual(p["cases"]["same_destination"]["commutes"]["status"], "counterexample")
            result = db.explain_pair("pay", request("a", 1, 2, 60), request("b", 3, 2, 60))
            self.assertEqual(result["admission"], "wait")

    def test_unknown_and_unreachable_never_authorize(self):
        with patch("vdb.commutativity.solver") as mock:
            mock.return_value.check.return_value = z3.unknown
            db = self.open()
            self.assertFalse(any(db.explain("pay")["parallel"]["permissions"].values()))
            result = db.explain_pair("pay", request("a", 1, 2, 1), request("b", 3, 4, 1))
            self.assertEqual(result["admission"], "wait")
        two = deepcopy(SCHEMA)
        two["types"]["Account"]["max"] = 2
        with Database(two) as db:
            p = db.prepare_transaction("pay", PAY)["parallel"]
            self.assertEqual(p["cases"]["disjoint"]["commutes"]["status"], "unreachable")
            self.assertFalse(p["permissions"]["independent"])

    def test_snapshot_overlap_and_actual_commits(self):
        for case in COMPATIBLE:
            data = traffic(case, 10)
            old, new = (trial(case, data, s, "snapshot") for s in ("occ", "auto"))
            self.assertEqual(old["final"], new["final"])
            self.assertEqual(new["attempts"], 80)
            self.assertEqual(new["rebased"], 0 if case == "independent" else 70)
            self.assertGreaterEqual(old["retries"], new["rebased"])
            self.assertEqual(new["blocked"], 0)
            self.assertEqual(new["admissions"]["alone"], 10)
            self.assertTrue(new["replay_ok"])

    def test_three_way_reservation_is_not_pairwise(self):
        # Every pair of 40 fits in 100. Only two requests may enter at once.
        db = self.open()
        win = db._windows["accounts"]
        waiting = threading.Event()
        release = threading.Event()
        both = threading.Barrier(3, timeout=5)
        evaluate, wait = db._evaluate, win.wait

        def stall(*args):
            result = evaluate(*args)
            if not release.is_set():
                both.wait()
                self.assertTrue(release.wait(5))
            return result

        def observe():
            waiting.set()
            wait()

        with patch.object(db, "_evaluate", stall), patch.object(win, "wait", observe), \
                ThreadPoolExecutor(max_workers=3) as pool:
            initial = [pool.submit(db.transact, "pay", str(i), 1, i, 40) for i in (2, 3)]
            try:
                both.wait()
                extra = pool.submit(db.transact, "pay", "4", 1, 4, 40)
                self.assertTrue(waiting.wait(5))
                self.assertEqual(win.debits, {1: 80})
            finally:
                release.set()
            self.assertTrue(all(f.result()["status"] == "committed" for f in initial))
            rejected = extra.result()
            self.assertEqual(rejected["status"], "rejected")
            self.assertGreater(rejected["profile"]["waits"], 0)
            self.assertEqual(rejected["profile"]["retries"], 0)
        self.assertEqual(db.audit("accounts")["minimum_balance_ever"], 25)
        self.assertFalse(win.debits or win.credits)

    def test_interleaved_occ_rechecks_invalidated_guards(self):
        for spec, inner, outer, wanted in [
            (PAY, (1, 3, 90), (1, 2, 60), "rejected"),
            (PAY, (3, 1, 90), (1, 2, 150), "committed"),
            (PAY | {"requires": PAY["requires"] + ["dst_balance < 150"]},
             (3, 2, 60), (1, 2, 30), "rejected"),
        ]:
            db = self.open(pay=spec)
            evaluate = db._evaluate
            first = True

            def overlap(*args):
                nonlocal first
                value = evaluate(*args)
                if first:
                    first = False
                    db.transact("pay", "inner", *inner, strategy="occ")
                return value

            with patch.object(db, "_evaluate", overlap):
                reply = db.transact("pay", "outer", *outer)
            self.assertEqual(reply["status"], wanted)
            self.assertEqual(reply["profile"]["retries"], 1)
            self.assertEqual(reply["profile"]["rebased"], 0)
            self.assertTrue(db.audit("accounts")["replay_ok"])

    def test_rejection_reason_is_observable(self):
        # The additional guard is redundant for approval. A change of receiver
        # can still change *which* guard fails when the source lacks funds.
        extra = "src_balance + dst_balance >= amount"
        db = self.open(pay=PAY | {"requires": [extra] + PAY["requires"]})
        p = db.explain("pay")["parallel"]
        self.assertEqual(p["cases"]["same_destination"]["commutes"]["status"], "counterexample")
        self.assertFalse(p["permissions"]["credit"])
        before = db.transact("pay", "a", 1, 2, 250)
        db.transact("pay", "b", 3, 2, 60)
        after = db.transact("pay", "a", 1, 2, 250)
        self.assertEqual(before["status"], after["status"])
        self.assertEqual((before["condition"], after["condition"]), (extra, PAY["requires"][0]))

    def test_unproved_overlap_waits_before_reading(self):
        spec = PAY | {"requires": PAY["requires"] + ["dst_balance < 150"]}
        db = self.open(pay=spec)
        entered, release, waiting = (threading.Event() for _ in range(3))
        win = db._windows["accounts"]
        evaluate, wait = db._evaluate, win.wait

        def pause(tx, mode, src, dst, amount, hit):
            if src[0] == 1:
                entered.set()
                self.assertTrue(release.wait(5))
            return evaluate(tx, mode, src, dst, amount, hit)

        def observe():
            waiting.set()
            wait()

        with patch.object(db, "_evaluate", pause), patch.object(win, "wait", observe), \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(db.transact, "pay", "a", 1, 2, 60)
            try:
                self.assertTrue(entered.wait(5))
                second = pool.submit(db.transact, "pay", "b", 3, 2, 20)
                self.assertTrue(waiting.wait(5))
            finally:
                release.set()
            self.assertEqual(first.result()["status"], "committed")
            response = second.result()
            self.assertEqual(response["status"], "rejected")
            self.assertEqual(response["condition"], "dst_balance < 150")
            self.assertEqual(response["profile"]["attempts"], 1)
        self.assertEqual(db.audit("accounts")["commits"], 1)

    def test_duplicate_arrival_only_publishes_once(self):
        db = self.open()
        gate = threading.Barrier(2, timeout=5)
        evaluate = db._evaluate

        def overlap(*args):
            gate.wait()
            return evaluate(*args)

        with patch.object(db, "_evaluate", overlap), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: db.transact("pay", "id", 1, 2, 50), range(2)))
        self.assertEqual(sorted(r["status"] for r in results), ["committed", "replayed"])
        self.assertEqual(results[0]["receipt"], results[1]["receipt"])
        self.assertEqual(db.audit("accounts")["commits"], 1)

    def test_failed_evaluation_releases_claims(self):
        db = self.open()
        with patch.object(db, "_evaluate", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                db.transact("pay", "a", 1, 2, 50)
        win = db._windows["accounts"]
        self.assertFalse(win.debits or win.credits)
        self.assertEqual(db.transact("pay", "b", 2, 1, 50)["status"], "committed")

    def test_durable_rebase_and_serial_receipts(self):
        with TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp) / "ledger"
            db = self.open(path=path)
            gate = threading.Barrier(3, timeout=5)
            evaluate = db._evaluate

            def overlap(*args):
                gate.wait()
                return evaluate(*args)

            with patch.object(db, "_evaluate", overlap), ThreadPoolExecutor(max_workers=3) as pool:
                r = list(pool.map(lambda i: db.transact("pay", str(i), i, 5, 30, "checked"), [1, 2, 3]))
            self.assertEqual(sum(x["profile"]["rebased"] for x in r), 2)
            db.close()
            with Database(path=path) as reopened:
                self.assertEqual([e["destination_after"] for e in reopened.history("accounts")],
                                 [135, 165, 195])
                self.assertEqual(reopened.audit("accounts")["current_total"], 525)

    def test_example(self):
        result = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/ledger.json"],
                                cwd=ROOT, input=(ROOT/"examples/parallel.jsonl").read_text(),
                                capture_output=True, text=True, check=True)
        responses = list(map(json.loads, result.stdout.splitlines()))
        self.assertTrue(all(r["ok"] for r in responses))
        self.assertEqual([r["value"]["admission"] for r in responses[2:7]],
                         ["independent", "credit", "budget", "wait", "wait"])


if __name__ == "__main__":
    unittest.main()
