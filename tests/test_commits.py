import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bench_commits import load, request, trial
from bench_transactions import PAY, ROOT, SCHEMA, account
from vdb import Database, DBError
from vdb.model import MAX


class CommitTests(unittest.TestCase):
    def open(self, rows=None, partitions=8, limit=32):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", rows or [account(i, 105, 5) for i in range(1, 10)])
        cfg = db.enable_commits("pay", partitions, limit)
        self.assertEqual(cfg["engine"], "native")
        return db

    def test_delta_prefix_and_snapshot(self):
        db = self.open()
        db.prepare("sum_all", {"from": "accounts", "sum": {"total": "balance"}})
        tasks = [request((str(i), i, 9, 40)) for i in (1, 2, 3)]
        with patch("z3.Solver.check", side_effect=AssertionError):
            r = db.transact_many("pay", tasks, trace=True)
            self.assertEqual([x["receipt"]["destination_after"] for x in r["results"]], [145,185,225])
            self.assertEqual([r["profile"][k] for k in ("groups", "merged", "writes", "multi")],
                             [1, 2, 4, 1])
            self.assertEqual(len(r["profile"]["spans"]), 1)
            r["results"][0]["receipt"]["destination_after"] = 0
            self.assertEqual(db.history("accounts")[0]["destination_after"], 145)
            q = db.run("sum_all")
            self.assertEqual(q["snapshot"], 4)
            self.assertEqual(q["rows"][0]["total"], 945)
            self.assertEqual(db.audit("accounts")["commits"], 3)

    def test_prefix_funding_and_long_group(self):
        db = self.open()
        tasks = [request((str(i), 1, 2+i%2, 1)) for i in range(105)]
        r = db.transact_many("pay", tasks)
        self.assertEqual(r["profile"]["committed"], 100)
        self.assertGreater(r["profile"]["fallback"], 0)
        self.assertEqual(r["results"][100]["revision"], 101)
        self.assertEqual(r["results"][-1]["status"], "rejected")
        self.assertEqual(db.audit("accounts")["minimum_balance_ever"], 5)
        db.transact("pay", "refund", 2, 1, 10)
        self.assertEqual(db.transact("pay", "100", 1, 2, 1)["status"], "committed")
        self.assertTrue(db.audit("accounts")["replay_ok"])

    def test_ordered_dependency_and_receipt_prefix(self):
        db = self.open()
        tasks = [request(t) for t in [("a", 1, 2, 100), ("b", 2, 3, 200), ("c", 3, 1, 300)]]
        r = db.transact_many("pay", tasks)
        self.assertEqual(r["profile"]["groups"], 3)
        self.assertEqual(r["results"][-1]["receipt"]["destination_after"], 305)
        self.assertEqual(db.audit("accounts")["commits"], 3)

    def test_replayed_and_conflicting_ids_in_one_batch(self):
        db = self.open()
        tasks = [request(t) for t in [("한\0a",1,2,10), ("한\0b",1,2,10), ("한\0a",1,2,10),
                                      ("한\0a",3,4,20), ("z",3,4,100)]]
        results = db.transact_many("pay", tasks)["results"]
        self.assertEqual([r["status"] for r in results],
                         ["committed","committed","replayed","request_conflict","committed"])
        self.assertEqual(results[0]["receipt"], results[2]["receipt"])
        with self.assertRaises(DBError) as cm:
            db.transact("pay", "z", 3, 4, 1)
        self.assertEqual(cm.exception.error["code"], "request_conflict")
        self.assertEqual(db.audit("accounts")["commits"], 3)

    def test_conflicting_ids_across_disjoint_partitions(self):
        db = self.open()
        start = threading.Barrier(8, timeout=10)

        def worker(i):
            src = 1 if i%2 else 3
            items = [request((str(k),src,src+1,1)) for k in range(100)]
            start.wait()
            return [r["status"] for r in db.transact_many("pay", items)["results"]]
        with ThreadPoolExecutor(max_workers=8) as pool:
            answers = [r for thread in pool.map(worker, range(8)) for r in thread]
        self.assertEqual(answers.count("committed"), 100)
        self.assertEqual(answers.count("replayed"), 300)
        self.assertEqual(answers.count("request_conflict"), 400)
        self.assertEqual(db.audit("accounts")["commits"], 100)

    def test_mixed_layouts_replay(self):
        for case in ("independent","cross","fan_in","fan_out","mixed"):
            inputs = load(case, 40)
            for layout in ("global","striped","merge"):
                with self.subTest(case=case, layout=layout):
                    r = trial(case, inputs, layout)
                    self.assertTrue(r["audit"]["replay_ok"])
                    if layout == "global":
                        self.assertEqual(r["peak"], 1)
                    if case in ("fan_in","fan_out") and layout == "merge":
                        self.assertEqual(r["groups"], 16)
                        self.assertEqual(r["writes"], 48)
                    if case == "cross" and layout == "striped":
                        self.assertEqual(r["multi"], 320)

    def test_snapshot_waits_then_replays(self):
        db = self.open()
        lib = db._native.lib
        original = lib.vdb_apply
        started, resume = threading.Event(), threading.Event()

        def pause(*args):
            value = original(*args)
            started.set()
            self.assertTrue(resume.wait(5))
            return value

        with patch.object(lib, "vdb_apply", pause), ThreadPoolExecutor(max_workers=2) as pool:
            writer = pool.submit(db.transact, "pay", "a", 1, 2, 100)
            try:
                self.assertTrue(started.wait(5))
                reader = pool.submit(db.audit, "accounts")
                self.assertFalse(reader.done())
            finally:
                resume.set()
            self.assertEqual(writer.result()["status"], "committed")
            self.assertEqual(reader.result()["commits"], 1)

    def test_no_hybrid_partial_commit(self):
        db = self.open()
        for bad in [(True, 1, 2, 10), ("b", 1, 1, 1), ("b", 1, 10, 1), ("b", 1, 2, -1)]:
            with self.assertRaises(DBError):
                db.transact_many("pay", [request(("a",1,2,20)),request(bad)])
        self.assertFalse(db.history("accounts"))
        self.assertEqual(db.transact_many("pay", [])["results"], [])
        with self.assertRaises(DBError):
            db.transact("pay", "x", 1, 2, 5, strategy="occ")
        db.close()
        with self.assertRaises(DBError):
            db.transact_many("pay", [])

    def test_64bit_boundary(self):
        db = self.open([account(1, MAX), account(2, 0)])
        r = db.transact_many("pay",[request(("x",1,2,MAX)), request(("y",1,2,MAX))])
        self.assertEqual(r["results"][0]["receipt"]["destination_after"], MAX)
        self.assertEqual(r["results"][1]["status"], "rejected")
        self.assertEqual(db.audit("accounts")["current_total"], MAX)

    def test_fallback_on_unproved_guard_persistence_and_unknown(self):
        schema = deepcopy(SCHEMA)
        del schema["tables"]["accounts"]["ledger"]["total_limit"]
        limit = PAY | {"requires": PAY["requires"] + ["dst_balance < 50"]}
        with TemporaryDirectory(dir=ROOT) as tmp:
            for schema_, spec, path in [(schema,PAY,None), (SCHEMA,limit,None),
                                        (SCHEMA,PAY,Path(tmp)/"bank")]:
                with Database(schema_,path) as db:
                    db.prepare_transaction("pay", spec)
                    db.ingest("accounts", [account(1,100),account(2,60)])
                    self.assertEqual(db.enable_commits("pay")["engine"], "python")
                    r = db.transact_many("pay",[request(("a",1,2,5))])
                    self.assertEqual(r["results"][0]["status"],
                                     "rejected" if spec is limit else "committed")
                    self.assertTrue(db.audit("accounts")["replay_ok"])

    def test_global_revision_with_nonledger_activity(self):
        schema = deepcopy(SCHEMA)
        schema["tables"]["other"] = dict(fields={"id":"Account"}, key="id")
        with Database(schema) as db:
            db.prepare_transaction("pay", PAY)
            db.ingest("accounts", [account(1,100),account(2,0)])
            db.enable_commits("pay")
            db.transact("pay","a",1,2,5)
            db.ingest("other",[dict(id=3)])
            db.transact("pay","b",1,2,10)
            self.assertEqual([e["revision"] for e in db.history("accounts")], [2,4])
            self.assertTrue(db.audit("accounts")["replay_ok"])

    def test_jsonl(self):
        result = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/ledger.json"],
                                input=(ROOT/"examples/commits.jsonl").read_text(), text=True,
                                capture_output=True, cwd=ROOT, check=True)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in replies))
        self.assertEqual(replies[3]["value"]["profile"]["merged"], 2)
        self.assertEqual(replies[-2]["value"]["commits"], 4)


if __name__ == "__main__":
    unittest.main()
