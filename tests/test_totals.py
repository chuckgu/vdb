import json
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import z3

from bench_commits import request
from bench_totals import PREDICATE, QUERY, ROOT, SCHEMA, SUMS, TX
from bench_transactions import PAY, account
from vdb import DBError, Database
from vdb.model import MAX

ROWS = [account(1, 145, 10), account(2, 30), account(3, 180, 20)]
RESERVES = [dict(id=1, amount=200), dict(id=2, amount=155)]
EDIT = {"from": "reserves", "params": {"v": "Money"}, "where": ["id == 2"],
        "set": {"amount": "v"}}
GAP = {"from": "#backed", "select": {"gap": "backing - deposits"},
       "ensures": ["new_gap == 0"]}


class TotalsTests(unittest.TestCase):
    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.error["code"], code, caught.exception.error)

    def setup_db(self, path=None):
        db = Database(SCHEMA, path)
        self.addCleanup(db.close)
        db.ingest("accounts", ROWS)
        db.ingest("reserves", RESERVES)
        db.certify_total("backed", SUMS, PREDICATE)
        db.prepare("change", EDIT)
        return db

    def test_cross_table_proof_into_query_and_transfer(self):
        d = self.setup_db()
        plan = d.prepare("proof", GAP, strict=True)
        self.assertEqual(plan["sites"][0]["status"], "proved")
        d.prepare("next", {"from": "@proof", "select": {"x": "gap"},
                           "requires": ["gap == 0"]}, strict=True)
        tx = d.prepare_transaction("pay", TX)
        self.assertEqual(tx["aggregate_guards"][0]["transfer"], "proved_zero_delta")
        d.prepare("total", QUERY)
        f = d._totals.items["backed"]
        with patch.object(f, "scan", side_effect=AssertionError), \
             patch.object(f, "test", side_effect=AssertionError), \
             patch.dict(f.functions, {"deposits": None, "backing": None}), \
             patch("z3.Solver.check", side_effect=AssertionError):
            for rid, amount, expected in [("A", 80, "committed"), ("A", 80, "replayed"),
                                          ("B", 80, "rejected"), ("C", 30, "committed")]:
                self.assertEqual(d.transact("pay", rid, 1, 2, amount)["status"], expected)
            self.assertEqual(d.run("proof", profile=True)["profile"]["hits"], [0])
            self.assertEqual(d.run("next")["rows"], [{"x": 0}])
            result = d.run("total", profile=True)
            self.assertEqual((result["scanned"], result["rows"]), (0, [{"total": 355}]))
            report = d.check_total("backed")
        self.assertEqual(report["session"]["transfers"], 2)
        self.assertEqual(report["session"]["evaluations"], 0)
        self.assertEqual(d.check_total("backed", "checked")["reads"], 5)
        self.assertEqual(d.run("total", mode="checked")["rows"], result["rows"])

    def test_other_table_revokes_and_repairs_without_recompilation(self):
        d = self.setup_db()
        d.prepare("proof", GAP, True)
        d.prepare("write", {"from": "@proof", "select": {"id": "4", "amount": "gap"},
                            "into": "reserves"})
        d.prepare_transaction("pay", TX)
        d.run("proof")
        d.run("change", {"v": 154})
        result = d.check_total("backed", "checked")
        self.assertFalse(result["value"])
        self.assertEqual(result["values"], {"backing": 354, "deposits": 355})
        self.assertEqual(result["last"]["evaluations"], 2)
        self.error("stale", d.run, "write")
        for mode in ("verified", "checked"):
            self.error("fact_false", d.run, "proof", mode=mode)
        self.error("fact_false", d.transact, "pay", "p", 1, 2, 80)
        d.run("change", {"v": 155})
        self.assertEqual(d.check_total("backed")["session"]["flips"], 2)
        self.assertEqual(d.transact("pay", "p", 1, 2, 80)["status"], "committed")
        self.assertEqual(d.run("proof")["rows"], [{"gap": 0}])

    def test_ordinary_writes_independent_and_multiple_terms(self):
        d = self.setup_db()
        sums = {**SUMS, "free": {"table": "accounts", "expr": "balance - held"}}
        d.certify_total("auditRule", sums, "backing - free == 30")
        d.prepare_transaction("pay", PAY)
        d.transact("pay", "p", 1, 3, 90)
        r = d.check_total("auditRule", "checked")
        self.assertEqual(r["values"]["free"], 325)
        self.assertTrue(r["value"])
        d.ingest("reserves", [dict(id=3, amount=10)])
        self.assertFalse(d.check_total("auditRule")["value"])
        d.prepare("copy", {"from": "accounts", "select": {"id": "id + 10", "amount": "balance"},
                           "into": "reserves"})
        d.run("copy")
        r = d.check_total("auditRule", "checked")
        self.assertEqual(r["last"]["evaluations"], 3)
        self.assertEqual(r["values"]["backing"], 720)

    def test_before_ingest_empty_sum_and_large_exact_values(self):
        with Database(SCHEMA) as d:
            d.certify_total("backed", SUMS, PREDICATE)
            d.prepare("totals", dict(QUERY, count="n"))
            self.assertEqual(d.run("totals")["rows"], [])
            self.assertEqual(d.run("totals", mode="checked")["rows"], [])
            d.ingest("accounts", ROWS)
            self.assertFalse(d.check_total("backed")["value"])
            self.assertEqual(d.run("totals")["rows"], [{"total": 355, "n": 3}])
            d.ingest("reserves", [dict(id=1, amount=MAX), dict(id=2, amount=MAX)])
            self.assertEqual(d.check_total("backed", "checked")["values"]["backing"], 2*MAX)

    def test_sum_optimizer_guards_filters_groups_and_joins(self):
        d = self.setup_db()
        d.certify("big", "accounts", "balance >= 100")
        for i, ctx in enumerate([
            {"where": ["held == 0"]}, {"where_facts": ["big"]}, {"group_by": ["held"]},
            {"sum": {"total": "balance - held"}},
            {"join": [{"from": "reserves", "left": "id", "right": "id", "as": "book"}]}]):
            label = "q" + str(i)
            self.assertNotIn("sum_sources", d.prepare(label, QUERY | ctx))
            result = d.run(label)
            self.assertEqual(result["scanned"], 3)
            self.assertEqual(result, d.run(label, mode="checked"))
        d.prepare("having", dict(QUERY, having=["total > 355"]))
        self.assertEqual(d.run("having")["rows"], [])

    def test_transaction_rereads_cross_table_guard_before_commit(self):
        d = self.setup_db()
        d.prepare_transaction("pay", TX)
        evaluated, resume = threading.Event(), threading.Event()
        original = d._evaluate

        def pause(*args):
            result = original(*args)
            evaluated.set()
            self.assertTrue(resume.wait(10))
            return result

        with patch.object(d, "_evaluate", pause), ThreadPoolExecutor(1) as pool:
            attempt = pool.submit(d.transact, "pay", "race", 1, 2, 80)
            try:
                self.assertTrue(evaluated.wait(5))
                d.run("change", {"v": 154})
            finally:
                resume.set()
            self.error("fact_false", attempt.result, timeout=5)
        self.assertEqual(d.audit("accounts")["commits"], 0)
        self.assertFalse(d._windows["accounts"].debits)

    def test_two_sealed_ledgers_and_late_registration(self):
        schema = deepcopy(SCHEMA)
        schema["tables"]["other"] = deepcopy(schema["tables"]["accounts"])
        with Database(schema) as d:
            for table in ("accounts", "other"):
                d.ingest(table, ROWS)
                d.prepare_transaction("send_" + table, dict(PAY, table=table))
            d.certify_total("equal", {"a": SUMS["deposits"],
                                     "b": {"table": "other", "expr": "balance"}}, "a == b")
            d.prepare("eq", {"from": "#equal", "select": {"a": "a", "b": "b"},
                             "requires": ["a - b == 0"]}, strict=True)
            for table in ("accounts", "other"):
                d.transact("send_" + table, table, 1, 2, 40)
            self.assertEqual(d.check_total("equal", "checked")["session"]["transfers"], 2)
            self.assertEqual(d.run("eq")["rows"], [{"a": 355, "b": 355}])

    def test_partial_batch_failure_cannot_publish_a_delta(self):
        d = self.setup_db()
        d.prepare("debit", {"from": "reserves", "set": {"amount": "amount - 160"}})
        old = d.check_total("backed")
        self.error("violation", d.run, "debit")
        self.error("duplicate", d.ingest, "reserves", [dict(id=3, amount=40), RESERVES[0]])
        self.assertEqual(old, d.check_total("backed"))
        self.assertEqual(d.records("reserves"), RESERVES)

    def test_native_sparse_reads_replays_rejections_and_gate(self):
        d = self.setup_db()
        d.certify("liquid", "accounts", "balance >= 100")
        d.prepare_transaction("pay", TX)
        d.enable_commits("pay", partitions=2)
        tasks = [request(t) for t in [("A", 1, 2, 80), ("A", 1, 2, 80),
                                      ("A", 2, 3, 30), ("B", 1, 3, 80), ("C", 1, 2, 30)]]
        with patch.object(d._native.lib, "vdb_snapshot", side_effect=AssertionError):
            out = d.transact_many("pay", tasks)
            self.assertEqual([r["status"] for r in out["results"]],
                             ["committed", "replayed", "request_conflict", "rejected", "committed"])
            self.assertTrue(d.check_total("backed")["value"])
            self.assertEqual(d._native.last_sync["read_keys"], 2)
            self.assertFalse(d.explain_fact("liquid", 1)["evidence"]["value"])
            d.transact("pay", "A", 1, 2, 80)
            self.assertEqual(d.check_total("backed")["session"]["transfers"], 2)
            self.assertEqual(d._native.last_sync["read_keys"], 0)
            d.run("change", {"v": 150})
            self.error("fact_false", d.transact, "pay", "new", 2, 1, 1)
            d.run("change", {"v": 155})
            d.transact("pay", "new", 2, 1, 1)
            self.assertTrue(d.check_total("backed", "checked")["value"])
            self.assertEqual(d.audit("accounts")["commits"], 3)

    def test_native_reserve_update_waits_for_inflight_batch(self):
        d = self.setup_db()
        d.prepare_transaction("pay", TX)
        d.enable_commits("pay")
        lib = d._native.lib
        started, resume = threading.Event(), threading.Event()
        apply = lib.vdb_apply

        def pause(*args):
            started.set()
            self.assertTrue(resume.wait(10))
            return apply(*args)

        with patch.object(lib, "vdb_apply", pause), ThreadPoolExecutor(2) as pool:
            transfer = pool.submit(d.transact, "pay", "p", 1, 2, 80)
            try:
                self.assertTrue(started.wait(5))
                change = pool.submit(d.run, "change", {"v": 154})
                self.assertFalse(change.done())
            finally:
                resume.set()
            self.assertLess(transfer.result()["receipt"]["revision"], change.result()["snapshot"])
        self.error("fact_false", d.transact, "pay", "next", 1, 2, 1)

    def test_file_failure_reopen_forgery_and_both_fact_kinds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"state"
            d = self.setup_db(path)
            d.certify("hasCash", "accounts", "balance >= 80")
            d.prepare_transaction("pay", TX)
            d.transact("pay", "first", 1, 3, 10)
            before = d.check_total("backed")
            with patch("vdb.engine.os.replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    d.run("change", {"v": 2})
                with self.assertRaises(OSError):
                    d.certify_total("new", SUMS, PREDICATE)
            self.assertEqual(d.check_total("backed"), before)
            self.assertEqual(d.describe()["totals"], ["backed"])
            d.close()
            with Database(path=path) as d:
                self.assertEqual(d.describe()["facts"], ["hasCash"])
                self.assertEqual(d.check_total("backed")["initial_reads"], 5)
                d.prepare("gap", GAP, True)
                self.assertEqual(d.run("gap")["rows"], [{"gap": 0}])
            original = json.loads(path.read_text())
            for key, value in [("values", {"backing": 1, "deposits": 1}), ("value", 1)]:
                image = deepcopy(original)
                image["totals"]["backed"][key] = value
                path.write_text(json.dumps(image))
                self.error("storage", Database, path=path)

    def test_invalid_specs_unknown_solver_and_no_name_spoofing(self):
        d = self.setup_db()
        self.error("exists", d.certify, "backed", "accounts", "balance > 0")
        self.error("exists", d.certify_total, "backed", SUMS, PREDICATE)
        self.error("source", d.prepare, "oops", dict(GAP, **{"from": "#missing"}))
        self.error("source", d.prepare_transaction, "oops", dict(TX, requires_totals=["missing"]))
        self.error("invalid", d.prepare, "oops", {"from": "#backed", "set": {"gap": "1"}})
        self.error("unit", d.certify_total, "bad",
                   dict(SUMS, backing={"table": "reserves", "expr": "id"}), PREDICATE)
        self.error("expression", d.certify_total, "bad", SUMS, "abs(deposits) == backing")
        with patch("z3.Solver.check", return_value=z3.unknown):
            self.error("unproved", d.certify_total, "unknown", SUMS, PREDICATE)
        self.error("unproved", d.prepare_transaction, "bad", dict(TX, set={
            "src_balance": "src_balance - amount", "dst_balance": "dst_balance + amount + 1"}))
        self.assertEqual(d.describe()["totals"], ["backed"])

    def test_false_initial_proof_and_explain_copy(self):
        d = self.setup_db()
        d.run("change", {"v": 100})
        info = d.certify_total("extra", SUMS, PREDICATE)
        self.assertFalse(info["value"])
        info["value"] = True
        info["values"]["backing"] = 355
        info["sums"]["deposits"]["expr"] = "held"
        d.prepare("extra", GAP | {"from": "#extra"})
        self.error("fact_false", d.run, "extra")
        self.assertEqual(d.check_total("extra")["values"]["backing"], 300)
        d.run("change", {"v": 155})
        self.assertEqual(d.run("extra")["rows"], [{"gap": 0}])

    def test_many_edits_and_transfers_differential(self):
        d = self.setup_db()
        d.prepare_transaction("free", PAY)
        rng = random.Random(70)
        for i in range(150):
            if i % 3:
                a, b = rng.sample([1, 2, 3], 2)
                d.transact("free", str(i), a, b, rng.randrange(1, 100))
            else:
                d.run("change", {"v": rng.choice([10, 155, 210])})
            info = d.check_total("backed", "checked")
            self.assertEqual(info["values"]["deposits"], 355)
            self.assertEqual(info["value"], info["values"]["backing"] == 355)
        self.assertEqual(d.audit("accounts")["commits"], info["session"]["transfers"])

    def test_bad_mirror_is_detected_by_independent_scan(self):
        d = self.setup_db()
        d._totals.items["backed"].values["deposits"] = 1
        self.error("invariant", d.check_total, "backed", "checked")

    def test_jsonl(self):
        run = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/totals.json"],
                             cwd=ROOT, input=(ROOT / "examples/totals.jsonl").read_text(),
                             check=True, capture_output=True, text=True)
        lines = [json.loads(x) for x in run.stdout.splitlines()]
        self.assertTrue(all(x["ok"] for x in lines))
        self.assertEqual(lines[8]["value"]["scanned"], 0)
        self.assertFalse(lines[13]["value"]["value"])
        self.assertTrue(lines[-1]["value"]["replay_ok"])
