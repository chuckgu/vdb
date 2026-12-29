import itertools
import json
import random
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bench_commits import request, trial
from bench_placement import history, workload
from bench_transactions import ROOT, SCHEMA, PAY, account
from vdb import Database, DBError
from vdb.placement import Sample, compile_placement, group_locks, intersections


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.rows = [account(k, 100, 5) for k in range(1, 9)]
        self.access = [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]

    def db(self, rows=None):
        d = Database(SCHEMA)
        self.addCleanup(d.close)
        d.prepare_transaction("pay", PAY)
        d.ingest("accounts", self.rows if rows is None else rows)
        return d

    def test_intersection_count_matches_bruteforce(self):
        rng = random.Random(453)
        for n in range(48):
            pairs = [(rng.randrange(6), rng.randrange(6)) for _ in range(n)]
            direct = sum(bool(set(a) & set(b)) for a, b in itertools.combinations(pairs, 2))
            self.assertEqual(intersections(pairs), direct)
        # Reverse direction and same-destination accesses share real keys,
        # unlike two disjoint requests routed to the same partition.
        sample = Sample([[(1, 2), (1, 2)], [(2, 1), (3, 4)], [(5, 2)]])
        scores = sample.evaluate({i: i%2 for i in range(1, 6)})
        self.assertEqual((scores["independent_pairs"], scores["shared_key_pairs"],
                          scores["false_conflicts"]), (1, 3, 1))

    def test_immutable_physical_order_and_unseen_keys(self):
        d = self.db(self.rows[::-1])
        d.enable_commits("pay", partitions=2, access=self.access)
        layout = d.explain("pay")["placement"]
        self.assertEqual(layout["algorithm"], "streams")
        self.assertEqual(layout["row_counts"], [4, 4])
        self.assertEqual(layout["slots"], [[k, (k-1)//4] for k in range(1, 9)])
        layout["slots"].clear()
        self.access.clear()
        self.assertEqual(len(d.explain("pay")["placement"]["slots"]), 8)
        with patch("z3.Solver.check", side_effect=AssertionError):
            out = d.transact_many("pay", [request(("a", 2, 1, 30)), request(("b", 2, 6, 10))])
        self.assertEqual(out["profile"]["cross_requests"], 1)
        self.assertEqual(out["profile"]["cross_committed"], 1)
        self.assertEqual(out["profile"]["multi"], 1)
        actual = d.records("accounts")
        self.assertEqual([row["id"] for row in actual], list(range(8, 0, -1)))
        self.assertEqual([row["balance"] for row in actual], [100,100,110,100,100,100,60,130])
        self.assertEqual(d.audit("accounts")["current_total"], 800)
        self.assertEqual(d.transact("pay", "b", 2, 6, 10)["status"], "replayed")

    def test_fallback_and_replay_count_requests_individually(self):
        d = self.db()
        d.enable_commits("pay", partitions=2, access=self.access)
        tasks = [("a",1,5,60), ("b",1,6,60), ("a",1,5,60), ("a",1,7,10), ("c",1,2,5)]
        reply = d.transact_many("pay", list(map(request, tasks)))
        self.assertEqual([r["status"] for r in reply["results"]],
                         ["committed","rejected","replayed","request_conflict","committed"])
        self.assertEqual(reply["profile"]["cross_requests"], 4)
        self.assertEqual(reply["profile"]["cross_committed"], 1)
        self.assertGreater(reply["profile"]["fallback"], 0)
        self.assertEqual(d.audit("accounts")["commits"], 2)

    def test_cleanup_after_invalid_inputs(self):
        d = self.db()
        for invalid in [True, [None], [[[1,1]]], [[["1",2]]], [[[1,99]]], [[True]],
                        [[{"source": 1}]], [[[True,2]]], [[[1,2,3]]]]:
            with self.assertRaises(DBError) as cm:
                d.enable_commits("pay", 2, access=invalid)
            self.assertEqual(cm.exception.error["code"], "profile")
            self.assertIsNone(d._native)
        d.enable_commits("pay", 2, access=[[{"source":a,"destination":b} for a,b in s]
                                         for s in self.access])
        self.assertTrue(d.explain("pay")["placement"]["packed"])
        d.transact("pay","x",1,2,10)
        with self.assertRaises(DBError):
            d.enable_commits("pay", 2, access=self.access)

    def test_conservative_routes(self):
        d = self.db()
        self.assertEqual(d.enable_commits("pay", 2)["placement"], "modulo")
        self.assertEqual(d.explain("pay")["placement"]["slots"], [[k,k%2] for k in range(1,9)])
        d = self.db()
        d._transactions["pay"].permissions["independent"] = False
        cfg = d.enable_commits("pay", 2, access=self.access)
        self.assertEqual((cfg["partitions"], cfg["placement"]), (1,"modulo"))
        self.assertEqual(d.explain("pay")["placement"]["row_counts"], [8])

    def test_validation_rejects_shift_in_observations(self):
        d = self.db()
        changed = [[[1,2]]*12 + [[1,5]]*4, [[5,6]]*12 + [[2,6]]*4]
        plan = d.enable_commits("pay", 2, access=changed)
        layout = d.explain("pay")["placement"]
        self.assertTrue(layout["holdout"])
        self.assertEqual(layout["scores"]["modulo"]["fit"]["cross"],24)
        self.assertEqual(layout["scores"]["modulo"]["check"]["cross"],0)
        self.assertEqual(plan["placement"],"modulo")

    def test_independent_lock_aliases_and_row_budget(self):
        tx = SimpleNamespace(permissions={"independent": True})
        for n, p in [(9, 3), (17, 8), (5, 16), (64, 5), (128, 8)]:
            rng = random.Random(n)
            keys = list(range(1,n+1))
            samples = [[rng.sample(keys,2) for _ in range(43)] for _ in range(5)]
            info = compile_placement(tx, dict.fromkeys(keys), p, samples)
            self.assertEqual(sorted(k for k, _ in info["slots"]),keys)
            self.assertLessEqual(max(info["row_counts"]), (n+p-1)//p)
            self.assertEqual(info["slots"], compile_placement(tx,dict.fromkeys(keys),p,samples)["slots"])
        info = compile_placement(tx, dict.fromkeys(range(1,129)), 8, history("aliases",128))
        old, new = (info["scores"][k]["check"] for k in ("modulo", info["algorithm"]))
        self.assertEqual(old["cross"], new["cross"])
        self.assertGreater(old["false_conflicts"], 0)
        self.assertEqual(new["false_conflicts"], 0)

    def test_folded_lock_cost_can_veto_smaller_cut(self):
        tx = SimpleNamespace(permissions={"independent": True})
        accounts = dict.fromkeys(range(1, 34))
        streams = history("fan_in", 512)
        raw = compile_placement(tx, accounts, 8, streams, 1)
        self.assertNotEqual(raw["algorithm"], "modulo")
        guarded = compile_placement(tx, accounts, 8, streams, 32)
        self.assertEqual(guarded["reason"], "more_group_locks")
        self.assertEqual(guarded["algorithm"], "modulo")
        scores = guarded["scores"]
        old, new = (scores[k]["check"] for k in ("modulo", guarded["candidate"]))
        self.assertLess(new["cross"], old["cross"])
        self.assertEqual((old["group_locks"],new["group_locks"]), (60,80))

    def test_lock_estimator_matches_funded_native_requests(self):
        d = self.db()
        d.enable_commits("pay", partitions=2, merge_limit=3, access=self.access)
        owners = dict(d.explain("pay")["placement"]["slots"])
        pairs = [(1,2),(1,3),(1,4),(1,5),(8,5),(3,5),(6,3),(8,4)]
        predicted = group_locks([pairs], owners, 3)
        r = d.transact_many("pay",[request((str(i),a,b,1)) for i,(a,b) in enumerate(pairs)])
        self.assertEqual(r["profile"]["acquisitions"],predicted)
        self.assertEqual(r["profile"]["fallback"],0)

    def test_real_parallel_transfers_and_adverse_shift(self):
        for case in ("cross", "communities", "aliases", "mixed", "fan_in", "drift"):
            data = workload(case, 48, training=False)
            with self.subTest(case=case):
                old = trial(case, data, "merge", capture_layout=True)
                new = trial(case, data, "merge", access=history(case, 128), capture_layout=True)
                if case != "mixed":
                    self.assertEqual(old["final"],new["final"])
                self.assertEqual(new["audit"]["opening_total"],new["audit"]["current_total"])
                if case == "cross":
                    self.assertEqual(new["cross_requests"], 0)
                    self.assertEqual(new["blocked"], 0)
                if case == "drift":
                    self.assertGreater(new["cross_requests"],old["cross_requests"])

    def test_cli_example(self):
        result = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/ledger.json"],
                                cwd=ROOT, input=(ROOT/"examples/placement.jsonl").read_text(),
                                capture_output=True, text=True, check=True)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in replies))
        self.assertEqual(replies[3]["value"]["placement"]["algorithm"], "streams")
        self.assertEqual(replies[4]["value"]["profile"]["cross_committed"], 1)
        self.assertEqual(replies[5]["value"]["commits"], 3)


if __name__ == "__main__":
    unittest.main()
