import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from bench_transactions import PAY, ROOT, SCHEMA, account, experiment
from vdb import Database, DBError
from vdb.model import MAX


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(SCHEMA)
        self.addCleanup(self.db.close)

    def error(self, code, fn, *args, **kw):
        with self.assertRaises(DBError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.error["code"], code, cm.exception.error)
        return cm.exception.error

    def open(self):
        self.db.prepare_transaction("pay", PAY)
        self.db.ingest("accounts", [account(1, 10000, 500), account(2, 0), account(3, 2000)])

    def test_proof_obligations_and_interference(self):
        d = self.db
        plan = d.prepare_transaction("pay", PAY)
        self.assertEqual([s["status"] for s in plan["sites"]], ["runtime"] + ["proved"] * 8)
        self.assertEqual(plan["validation"]["both"]["status"], "proved")
        for label in ("source_only", "destination_only", "neither"):
            witness = plan["validation"][label]["values"]
            self.assertNotEqual(witness["total_before"], witness["total_after"])
            if label == "source_only":
                self.assertEqual(witness["read_src"], witness["live_src"])
            if label == "destination_only":
                self.assertEqual(witness["read_dst"], witness["live_dst"])
        self.assertEqual(d.explain("pay")["kernels"]["verified"].count("if not"), 1)
        self.assertEqual(d.explain("pay")["kernels"]["checked"].count("if not"), 9)
        self.error("exists", d.prepare_transaction, "pay", PAY)
        self.error("exists", d.prepare, "pay", {"from": "accounts", "select": {"v": "balance"}})

    def test_faulty_definitions_uninstallable(self):
        wrong = [
            (dict(PAY, requires=[]), "source_range"),
            (dict(PAY, requires=["src_balance >= amount"]), "src: held <= balance"),
            (dict(PAY, set={**PAY["set"], "dst_balance": "dst_balance + amount + 1"}), "total_conserved"),
            (dict(PAY, set={"src_balance": "src_balance", "dst_balance": "dst_balance"}),
             "new_src_balance == src_balance - amount"),
            (dict(PAY, ensures=["new_src_balance == src_balance"]), "new_src_balance == src_balance"),
        ]
        for spec, label in wrong:
            err = self.error("unproved", self.db.prepare_transaction, "bad", spec)
            self.assertIn(label, [g["condition"] for g in err["failures"]])
        self.error("empty_domain", self.db.prepare_transaction, "bad", dict(PAY, requires=["amount < 0"]))
        self.error("unit", self.db.prepare_transaction, "bad", dict(PAY, amount_type="Money"))
        self.error("unit", self.db.prepare_transaction, "bad", dict(PAY, amount_type="Account"))
        self.error("invalid", self.db.prepare_transaction, "bad", dict(PAY, set=PAY["set"] | {"src_held": "0"}))
        self.assertEqual(self.db.describe()["transactions"], [])

    def test_cap_initial_and_sum_but_not_repeated_join(self):
        d = self.db
        self.error("total_limit", d.ingest, "accounts", [account(1, MAX), account(2, 1)])
        self.assertEqual(d.describe()["revision"], 0)
        d.ingest("accounts", [account(1, MAX), account(2, 0)])
        d.prepare_transaction("pay", PAY)
        resp = d.transact("pay", "r1", 1, 2, MAX)
        self.assertEqual(resp["receipt"]["destination_after"], MAX)
        totals = {"from": "accounts", "sum": {"total": "balance"}, "returns": {"total": "Money"}}
        d.prepare("s", totals, strict=True)
        self.assertEqual(d.run("s")["rows"], [{"total": MAX}])
        join = {"from": "accounts", "as": "others", "left": "held", "right": "held"}
        self.error("unproved", d.prepare, "bad", dict(totals, join=[join]), strict=True)

    def test_without_total_cap_receiver_guard_is_needed(self):
        schema = deepcopy(SCHEMA)
        del schema["tables"]["accounts"]["ledger"]["total_limit"]
        with Database(schema) as d:
            p = d.prepare_transaction("pay", PAY)
            self.assertEqual([s["status"] for s in p["sites"]][:2], ["runtime"] * 2)
            self.error("unproved", d.prepare_transaction, "bad", dict(PAY, requires=PAY["requires"][:1]))
            d.ingest("accounts", [account(1, 1), account(2, MAX)])
            self.assertEqual(d.transact("pay", "a", 1, 2, 1)["status"], "rejected")
            self.assertEqual(d.audit("accounts")["current_total"], MAX+1)

    def test_no_bypass_and_no_alias(self):
        self.open()
        d = self.db
        self.error("sealed", d.ingest, "accounts", [account(4, 999)])
        self.error("sealed", d.prepare, "bad", {"from": "accounts", "set": {"balance": "0", "held": "0"}})
        self.error("sealed", d.prepare, "bad", {"from": "accounts", "into": "accounts",
                                               "select": {"id": "9", "balance": "balance", "held": "held"}})
        self.error("same_account", d.transact, "pay", "same", 1, 1, 1)
        self.error("not_found", d.transact, "pay", "unknown", 1, 4, 1)
        for invalid in (0, -1, True, 1.5, "1", MAX + 1):
            self.error("input", d.transact, "pay", "bad", 1, 2, invalid)
        self.error("input", d.transact, "pay", "bad", True, 2, 5)
        self.error("input", d.transact, "pay", "", 1, 2, 5)
        self.assertEqual(d.audit("accounts")["commits"], 0)

    def test_held_amount_and_no_solver_on_execution(self):
        self.open()
        d = self.db
        with patch("z3.Solver.check", side_effect=AssertionError), patch("z3.Optimize.check", side_effect=AssertionError):
            for mode in ("checked", "verified"):
                rejected = d.transact("pay", "too_big", 1, 2, 9501, mode)
                self.assertEqual(rejected["status"], "rejected")
                self.assertEqual(d.describe()["revision"], 1)
            r = d.transact("pay", "exact", 1, 2, 9500)
            self.assertEqual(r["receipt"]["source_after"], 500)
            self.assertEqual(r["profile"]["hits"], [1]+[0]*8)
            r["receipt"]["source_after"] = 0
            self.assertEqual(d.history("accounts")[0]["source_after"], 500)
            self.assertEqual(d.audit("accounts")["current_total"], 12000)

    def test_persistence_atomic_receipts_and_retry(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp) / "bank"
            with Database(SCHEMA, path) as d:
                d.prepare_transaction("pay", PAY)
                d.ingest("accounts", [account(1, 1000), account(2, 0)])
                old = path.read_bytes()
                with patch("vdb.engine.os.replace", side_effect=OSError("simulated")):
                    with self.assertRaises(OSError):
                        d.transact("pay", "tx", 1, 2, 100)
                self.assertEqual(path.read_bytes(), old)
                self.assertEqual(d.history("accounts"), [])
                self.assertEqual(d.records("accounts")[0]["balance"], 1000)
                r = d.transact("pay", "tx", 1, 2, 100)
            with Database(path=path) as d:
                d.prepare_transaction("pay", PAY)
                again = d.transact("pay", "tx", 1, 2, 100)
                self.assertEqual(again["status"], "replayed")
                self.assertEqual(again["receipt"], r["receipt"])
                self.error("request_conflict", d.transact, "pay", "tx", 1, 2, 101)
                self.error("sealed", d.ingest, "accounts", [account(3, 0)])
                self.assertEqual(d.audit("accounts")["commits"], 1)
            corrupt = json.loads(path.read_text())
            corrupt["ledger"]["receipts"][0]["amount"] = 2
            path.write_text(json.dumps(corrupt))
            self.error("storage", Database, path=path)

    def test_version_changes_even_when_balance_returns_to_previous_value(self):
        self.open()
        d = self.db
        original = d._evaluate
        triggered = False

        def interleave(*args):
            nonlocal triggered
            val = original(*args)
            if not triggered:
                triggered = True
                d.transact("pay", "before", 3, 2, 100)
                d.transact("pay", "after", 2, 3, 100)
            return val
        with patch.object(d, "_evaluate", side_effect=interleave):
            out = d.transact("pay", "main", 1, 2, 500, strategy="occ")
        self.assertEqual(out["profile"]["conflicts"], 1)
        self.assertEqual(d.audit("accounts")["commits"], 3)

    def test_same_source_and_persistent_conflict(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp)/"example"
            r = experiment("duel", path=path)
            self.assertEqual((r["committed"],r["rejected"],r["conflicts"]),(1,1,1))
            self.assertEqual(sorted(r["final"]), [0,3000,7000])
            with Database(path=path) as d:
                self.assertEqual(d.audit("accounts"), r["audit"])

    def test_concurrent_stress_and_comparison(self):
        for case in ("independent","fan_in","duplicate","opposite","mixed"):
            with self.subTest(case=case):
                r = experiment(case, rounds=17)
                self.assertTrue(r["serial_replay"])
                self.assertEqual(r["checks"], r["attempts"])
                self.assertEqual(r["audited_commits"], r["committed"])
                self.assertGreaterEqual(r["audit"]["minimum_balance_ever"], 0)
                if case == "independent":
                    checked = experiment(case, rounds=17, mode="checked")
                    self.assertEqual(checked["final"], r["final"])
                    self.assertEqual(checked["checks"], r["checks"] * 9)

    def test_cli(self):
        result = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/ledger.json"],
                                input=(ROOT/"examples/transfers.jsonl").read_text(), text=True,
                                cwd=ROOT, capture_output=True, check=True)
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in responses))
        self.assertEqual([r["value"]["status"] for r in responses[3:6]],
                         ["committed", "rejected", "replayed"])


if __name__ == "__main__":
    unittest.main()
