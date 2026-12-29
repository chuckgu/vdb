import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from bench_commits import request
from bench_transactions import ROOT, SCHEMA, PAY, account
from vdb import Database, DBError


def batch(prefix, count, dst=2):
    return [request((prefix+str(i), 1, dst, 1)) for i in range(count)]


class AdaptiveTests(unittest.TestCase):
    def ledger(self, enable=True, n=8):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", [account(k, 1000, k) for k in range(n, 0, -1)])
        if enable:
            db.enable_commits("pay", partitions=2, merge_limit=1, adaptive=True, window=32)
        return db

    def test_cut_inside_submission_and_prepacked_replay(self):
        db = self.ledger()
        store = db._native
        packet = store.pack([request(("old", 1, 4, 903)), request(("over", 1, 4, 1))])
        with patch("z3.Solver.check", side_effect=AssertionError):
            out = db.transact_many("pay", batch("a", 96), agent="one", trace=True)
        p = out["profile"]
        self.assertEqual((p["first_epoch"], p["last_epoch"], p["cross_requests"]), (0, 1, 64))
        self.assertEqual(len(p["spans"]), 96)
        self.assertTrue(all(a < b for a, b in p["spans"]))
        event, = db.explain("pay")["adaptive"]["events"]
        self.assertEqual((event["revision"], event["before"], event["after"]), (65, 8000, 8000))
        old = store.unpack(packet, store.apply(db, packet))["results"]
        self.assertEqual([r["status"] for r in old], ["committed", "rejected"])
        self.assertEqual(old[0]["receipt"]["source_after"], 1)
        self.assertEqual(old[0]["receipt"]["destination_after"], 1903)
        replay = db.transact("pay", "a0", 1, 2, 1)
        self.assertEqual(replay["status"], "replayed")
        self.assertEqual(replay["receipt"], out["results"][0]["receipt"])
        with self.assertRaises(DBError) as error:
            db.transact("pay", "a0", 1, 3, 1)
        self.assertEqual(error.exception.error["code"], "request_conflict")
        self.assertEqual([r["balance"] for r in db.records("accounts")],
                         [1000]*4+[1903, 1000, 1096, 1])
        self.assertEqual(db.audit("accounts")["commits"], 97)

    def test_repeated_decisions_and_immutable_diagnostics(self):
        db = self.ledger()
        for j in range(5):
            owners = dict(db.explain("pay")["placement"]["slots"])
            dst = next(k for k in sorted(owners) if owners[k] != owners[1])
            out = db.transact_many("pay", batch(f"{j}-", 128, dst))
            self.assertEqual(out["profile"]["last_epoch"], j+1)
        monitor = db.explain("pay")["adaptive"]
        self.assertEqual([m["revision"] for m in monitor["events"]], [65+128*j for j in range(5)])
        self.assertTrue(all(m["before"] == m["after"] == 8000 for m in monitor["events"]))
        monitor["events"][0]["generation"] = 100
        self.assertEqual(db.explain("pay")["adaptive"]["events"][0]["generation"], 1)
        self.assertEqual(db.audit("accounts")["current_total"], 8000)

    def test_planning_allows_commits_and_snapshot_waits(self):
        db = self.ledger()
        started, release, reading = threading.Event(), threading.Event(), threading.Event()
        install = db._native.relocate

        def delay(plan, epoch):
            started.set()
            self.assertTrue(release.wait(10))
            return install(plan, epoch)

        def read():
            reading.set()
            return db.audit("accounts")

        with patch.object(db._native, "relocate", delay), ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(db.transact_many, "pay", batch("a", 96), agent="a")
            try:
                self.assertTrue(started.wait(10))
                other = pool.submit(db.transact_many, "pay", batch("b", 96, 4), agent="b")
                self.assertEqual(other.result(10)["profile"]["committed"], 96)
                query = pool.submit(read)
                self.assertTrue(reading.wait(10))
                self.assertFalse(query.done())
            finally:
                release.set()
            self.assertEqual(first.result(10)["profile"]["last_epoch"], 1)
            audit = query.result(10)
        self.assertEqual((audit["current_total"], audit["commits"]), (8000, 192))
        self.assertEqual(db.explain("pay")["adaptive"]["events"][0]["revision"], 161)

    def test_racing_debits_replays_and_held_balance(self):
        db = self.ledger(enable=False)
        db.enable_commits("pay", partitions=2, adaptive=True, window=128)
        ready = threading.Barrier(8, timeout=10)

        def submit(i):
            tasks = batch(f"agent{i}-", 256)
            for j in range(0, 256, 16):
                tasks[j]["request_id"] = f"shared-{j}"
            ready.wait()
            return db.transact_many("pay", tasks, agent=str(i))["results"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            streams = list(pool.map(submit, range(8)))
        results = [r for stream in streams for r in stream]
        approved = [r["receipt"] for r in results if r["status"] == "committed"]
        self.assertEqual(len(approved), 999)
        by_id = {e["request_id"]: e for e in approved}
        self.assertEqual(len(by_id), 999)
        self.assertGreater(sum(r["status"] == "rejected" for r in results), 0)
        self.assertGreaterEqual(sum(r["status"] == "replayed" for r in results), 7)
        for reply in results:
            if reply["status"] == "replayed":
                self.assertEqual(reply["receipt"], by_id[reply["receipt"]["request_id"]])
        self.assertEqual([r["balance"] for r in db.records("accounts")][-2:], [1999, 1])
        self.assertEqual(db.explain("pay")["adaptive"]["epoch"], 1)
        self.assertEqual(db.audit("accounts")["current_total"], 8000)

    def test_bad_directory_and_stale_generation_leave_state_intact(self):
        db = self.ledger()
        db.transact_many("pay", batch("a", 96))
        store = db._native
        rows = db.records("accounts")
        slots = store.layout["slots"]
        for invalid, epoch in [(slots, 0), (slots[:-1], 1), (slots[1:]+slots[1:2], 1),
                               ([[slots[0][0], 2]]+slots[1:], 1)]:
            with self.assertRaises(DBError):
                store.relocate({"slots": invalid}, epoch)
        self.assertEqual(db.transact("pay", "a1", 1, 2, 1)["profile"]["last_epoch"], 1)
        self.assertEqual(db.records("accounts"), rows)
        self.assertEqual(db.audit("accounts")["commits"], 96)

    def test_cancelled_plan_preserves_approvals_and_retries_later(self):
        db = self.ledger()
        with patch.object(db._native, "relocate", side_effect=DBError("migration", "aborted")):
            response = db.transact_many("pay", batch("a", 96))
        self.assertEqual(response["profile"]["committed"], 96)
        monitor = db.explain("pay")["adaptive"]
        self.assertEqual((monitor["epoch"], monitor["failures"]), (0, 1))
        self.assertEqual(db.transact_many("pay", batch("b", 320))["profile"]["last_epoch"], 1)
        self.assertEqual(db.audit("accounts")["commits"], 416)

    def test_transient_burst_and_unavoidable_crossings(self):
        db = self.ledger()
        db.transact_many("pay", batch("cross", 32)+batch("local", 96, 3))
        self.assertEqual(db.explain("pay")["adaptive"]["plans"], 0)
        db = self.ledger(n=2)
        db.transact_many("pay", batch("x", 256))
        monitor = db.explain("pay")["adaptive"]
        self.assertEqual((monitor["plans"], monitor["epoch"]), (1, 0))
        self.assertEqual(monitor["events"][0]["reason"], "no_clear_gain")

    def test_configuration_and_proof_required(self):
        db = self.ledger(enable=False)
        for opts in [dict(adaptive=1), dict(window=0), dict(window=True), dict(window=31)]:
            with self.assertRaises(DBError):
                db.enable_commits("pay", **opts)
        db._transactions["pay"].permissions["independent"] = False
        self.assertFalse(db.enable_commits("pay", adaptive=True)["adaptive"])
        self.assertNotIn("adaptive", db.explain("pay"))
        db = self.ledger()
        for agent in ([], " ", "a"*129):
            with self.assertRaises(DBError):
                db.transact_many("pay", batch("a", 1), agent=agent)
        self.assertEqual(db.explain("pay")["adaptive"]["seen"], 0)

    def test_example(self):
        cli = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/ledger.json"],
                             cwd=ROOT, input=(ROOT/"examples/adaptive.jsonl").read_text(),
                             capture_output=True, text=True, check=True)
        replies = [json.loads(line) for line in cli.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in replies))
        self.assertEqual(replies[4]["value"]["adaptive"]["epoch"], 1)
        self.assertEqual(replies[5]["value"]["status"], "replayed")
        self.assertEqual(replies[6]["value"]["commits"], 80)


if __name__ == "__main__":
    unittest.main()
