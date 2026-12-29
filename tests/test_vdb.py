import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vdb import Database, DBError
from vdb.model import MAX

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "examples/schema.json").read_text())
SESSION = [json.loads(line) for line in (ROOT / "examples/session.jsonl").read_text().splitlines()]
ELIGIBLE, QUOTE, SAVE = [s["query"] for s in SESSION[:3]]
ALL = {**ELIGIBLE, "where": []}
ACCOUNTS = SESSION[4]["rows"]
REFUND = {"from": "payments", "params": {"amount": "Positive"},
          "set": {"refunded": "refunded + amount"}}


def run_query(db, name, **args):
    return db.run(name, profile=True, **args)


class Tests(unittest.TestCase):
    def setUp(self):
        self.db = Database(SCHEMA)
        self.addCleanup(self.db.close)

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.error["code"], code, caught.exception.error)
        return caught.exception.error

    def test_relational_evidence_survives_two_materializations(self):
        d = self.db
        for op in SESSION[:3]:
            d.prepare(op["plan"], op["query"], strict=True)
        plan = d.explain("quote")
        self.assertEqual(plan["types"]["net"]["range"], [5000, MAX - 1])
        self.assertNotIn("fail(", plan["kernels"]["verified"])
        self.assertEqual(plan["kernels"]["checked"].count("fail("), 2)
        self.assertEqual(d.ingest("accounts", ACCOUNTS)["checks"], 10)
        # Editing an exported result cannot change a typed handle.
        outside = d.run("eligible")["rows"]
        outside[0]["gross"] = -9999
        quote = run_query(d, "quote", args={"fee": 3000})
        self.assertEqual(quote["rows"][0]["net"], 10000)
        self.assertEqual(quote["profile"]["hits"], [0, 0])
        self.assertEqual(run_query(d, "save")["profile"]["checks"], 1)
        self.assertEqual(d.records("payouts"), quote["rows"])

    def test_checked_and_verified_profile(self):
        for mode, expected in [("checked", [1, 1]), ("verified", [0, 0])]:
            with Database(SCHEMA) as d:
                d.prepare("eligible", ELIGIBLE)
                d.prepare("quote", QUOTE)
                d.ingest("accounts", ACCOUNTS)
                d.run("eligible", mode=mode)
                q = run_query(d, "quote", args={"fee": 5000}, mode=mode)
                self.assertEqual(q["profile"]["hits"], expected)
                self.assertEqual(q["rows"][0]["net"], 8000)

    def test_unsafe_plan_returns_counterexample_or_keeps_one_check(self):
        d = self.db
        d.prepare("eligible", ALL)
        err = self.error("unproved", d.prepare, "x", QUOTE, strict=True)
        c = err["counterexample"]
        self.assertLess(c["gross"] - c["locked"], c["fee"])
        info = d.prepare("q", QUOTE)
        self.assertEqual([x["status"] for x in info["sites"]], ["runtime", "proved"])
        d.ingest("accounts", ACCOUNTS)
        d.run("eligible")
        for mode in ("checked", "verified"):
            err = self.error("violation", d.run, "q", {"fee": 5000}, mode)
            self.assertEqual(err["row"], 1)

    def test_optional_postconditions_compare_old_and_new(self):
        d = self.db
        bad = dict(REFUND, where=["paid - refunded >= amount"],
                   set={"refunded": "refunded"}, ensures=["new_refunded == refunded + amount"])
        self.error("impossible", d.prepare, "bad", bad)
        d.prepare("valid", dict(bad, set=REFUND["set"]), strict=True)

    def test_nominal_unit_and_range_errors(self):
        d = self.db
        self.error("unit", d.prepare, "mix", {"from": "accounts", "select": {"v": "balance + id"}})
        self.error("unit", d.prepare, "mix", {"from": "accounts", "select": {"v": "held"},
                                             "returns": {"v": "Count"}})
        for invalid in (True, None, 1.5, "100", -1, MAX + 1):
            self.error("input", d.ingest, "accounts",
                       [ACCOUNTS[0], {"id": 3, "balance": invalid, "held": 0}])
        self.error("input", d.ingest, "accounts", [{"id": 1, "balance": 1, "held": 2}])
        self.error("shape", d.ingest, "accounts", [{"id": 1}])
        self.assertEqual(d.records("accounts"), [])

    def test_params_and_expression_whitelist(self):
        d = self.db
        for expr in ["id.__class__", "str(held)", "balance // 1", "True", "[balance][0]"]:
            self.error("expression", d.prepare, "bad", {"from": "accounts", "select": {"x": expr}})
        d.prepare("eligible", ELIGIBLE)
        d.prepare("quote", QUOTE)
        for fee in (False, 0, 5001, 1.0):
            self.error("input", d.run, "quote", {"fee": fee})
        self.error("shape", d.run, "quote", {"fee": 1, "extra": 2})
        self.error("missing_result", d.run, "quote", {"fee": 1})

    def test_update_rollback_and_where(self):
        for mode in ("verified", "checked"):
            with Database(SCHEMA) as d:
                data = [{"id": 1, "paid": 10, "refunded": 0}, {"id": 2, "paid": 4, "refunded": 3}]
                d.ingest("payments", data)
                d.prepare("refund", REFUND)
                self.error("violation", d.run, "refund", {"amount": 4}, mode)
                self.assertEqual(d.records("payments"), data)
                self.assertEqual(d.describe()["revision"], 1)
                d.prepare("safe", dict(REFUND, where=["paid - refunded >= amount"]), strict=True)
                out = run_query(d, "safe", args={"amount": 4}, mode=mode)
                self.assertEqual(out["count"], 1)
                self.assertEqual([r["refunded"] for r in d.records("payments")], [4, 3])
                self.error("immutable", d.prepare, "mutate", {"from": "payments", "set": {"id": "5"}})

    def test_integer_overflow_preserves_guard(self):
        d = self.db
        info = d.prepare("add", {"from": "accounts", "params": {"credit": "Positive"},
                                 "set": {"balance": "balance + credit"}})
        self.assertEqual([x["status"] for x in info["sites"]], ["runtime", "proved"])
        d.ingest("accounts", [{"id": 9, "balance": MAX, "held": 0}])
        self.error("violation", d.run, "add", {"credit": 1})

    def test_stale_snapshot_cannot_write(self):
        d = self.db
        for op in SESSION[:3]:
            d.prepare(op["plan"], op["query"])
        self.error("exists", d.prepare, "eligible", ALL)
        d.ingest("accounts", ACCOUNTS)
        d.run("eligible")
        d.ingest("accounts", [{"id": 99, "balance": 9000, "held": 0}])
        self.assertEqual(d.run("quote", {"fee": 1})["snapshot"], 1)
        self.error("stale", d.run, "save")
        self.assertEqual(d.records("payouts"), [])

    def test_duplicate_write_atomic(self):
        d = self.db
        d.ingest("accounts", ACCOUNTS)
        d.prepare("copy", {"from": "accounts", "select": {"id": "1", "net": "balance", "fee": "5"},
                           "into": "payouts"})
        self.error("duplicate", d.run, "copy")
        self.assertEqual(d.records("payouts"), [])
        self.error("duplicate", d.ingest, "accounts", ACCOUNTS)

    def test_reopen_exclusive_and_revalidate(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            file = Path(tmp) / "data"
            with Database(SCHEMA, file) as d:
                d.ingest("accounts", ACCOUNTS)
                self.error("busy", Database, path=file)
                with patch("vdb.engine.os.replace", side_effect=OSError("simulated")):
                    with self.assertRaises(OSError):
                        d.ingest("accounts", [{"id": 3, "balance": 0, "held": 0}])
                self.assertEqual(d.records("accounts"), ACCOUNTS)
            with Database(path=file) as other:
                self.assertEqual(other.records("accounts"), ACCOUNTS)
            raw = json.loads(file.read_text())
            raw["rows"]["accounts"][0]["balance"] = -10
            file.write_text(json.dumps(raw))
            self.error("input", Database, path=file)

    def test_seeded_differential_and_direct_oracle(self):
        rng = random.Random(417)
        rows = []
        for i in range(1, 801):
            balance = rng.choice([MAX, 0, rng.randrange(100000)])
            rows.append({"id": i, "balance": balance, "held": rng.randint(0, balance)})
        d = self.db
        d.prepare("eligible", ELIGIBLE)
        d.prepare("quote", QUOTE)
        d.ingest("accounts", rows)
        d.run("eligible")
        for fee in [1, 5000] + [rng.randint(1, 5000) for _ in range(12)]:
            expected = [{"id": r["id"], "fee": fee, "net": r["balance"] - r["held"] - fee}
                        for r in rows if r["balance"] - r["held"] >= 10000]
            for mode in ("verified", "checked"):
                out = d.run("quote", {"fee": fee}, mode=mode, limit=len(rows))
                self.assertEqual(out["rows"], expected)

    def test_jsonl_cli(self):
        commands = 'bad\n{"op":"describe","op":"describe"}\n' + (ROOT/"examples/session.jsonl").read_text()
        proc = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/schema.json"],
                              input=commands, capture_output=True, text=True, cwd=ROOT, check=True)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["ok"] for r in replies], [False]*2 + [True]*len(SESSION))
        self.assertEqual(replies[-1]["value"][0]["net"], 10000)

    def test_solver_not_called_on_prepared_path(self):
        d = self.db
        for op in SESSION[:3]:
            d.prepare(op["plan"], op["query"])
        with patch("z3.Solver.check", side_effect=AssertionError("solver in hot path")), \
                patch("z3.Optimize.check", side_effect=AssertionError("optimizer in hot path")):
            d.ingest("accounts", ACCOUNTS)
            d.run("eligible")
            for fee in (1, 1000, 5000):
                d.run("quote", {"fee": fee})
            self.assertEqual(d.run("save")["rows"][0]["net"], 8000)

    def test_same_parameter_name_is_fresh_in_child(self):
        d = self.db
        d.prepare("parent", {"from": "accounts", "params": {"fee": "Fee"},
                             "select": {"first": "fee"}})
        child = {"from": "@parent", "params": {"fee": "Fee"},
                 "select": {"delta": "first - fee"}, "returns": {"delta": "Money"}}
        self.error("unproved", d.prepare, "child", child, strict=True)
        d.prepare("child", child)
        d.ingest("accounts", ACCOUNTS)
        d.run("parent", {"fee": 1})
        self.error("violation", d.run, "child", {"fee": 2})

    def test_unsatisfiable_filter_does_not_prove_by_vacuity(self):
        self.error("empty_domain", self.db.prepare, "empty",
                   dict(ELIGIBLE, where=["balance < held"]))

    def test_trace_counts_and_loss_of_evidence(self):
        from bench import inputs, trace
        data = inputs(200)
        verified, rows, plans = trace("typed", data, "verified")
        external, other, _ = trace("copy", data, "verified")
        checked, expected, _ = trace("typed", data, "checked")
        self.assertEqual(rows, expected)
        self.assertEqual(rows, other)
        n = verified["eligible"]["rows"]
        self.assertGreater(n, 0)
        self.assertEqual(verified["quote"]["checks"], 1)
        self.assertEqual(external["quote"]["checks"], n + 1)
        self.assertEqual(checked["quote"]["checks"], 2*n + 1)
        self.assertEqual(verified["save"]["checks"], n)
        self.assertEqual(plans["quote"]["types"]["net"]["range"][0], 5000)
