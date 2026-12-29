import json
import random
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import z3

from bench_ontology import MODEL, ROOT, check, expected, experiment
from vdb import DBError, Database

SESSION = [json.loads(x) for x in (ROOT/"examples/ontology.jsonl").read_text().splitlines()]
BASE = SESSION[1]["data"]
LABELS = list(expected(0))


class OntologyTests(unittest.TestCase):
    def open(self, model=MODEL, data=BASE):
        db = Database(ontology=model)
        self.addCleanup(db.close)
        if data is not None:
            db.seed(data)
        return db

    def fails(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.error["code"], code, ctx.exception.error)
        return ctx.exception.error

    def test_compile_without_rows(self):
        model = deepcopy(MODEL)
        db = self.open(model, None)
        model["concepts"].clear()
        plan = db.ontology_plan()
        self.assertFalse(plan["initialized"])
        self.assertEqual(plan["source"], MODEL)
        self.assertEqual(plan["schema"]["tables"]["Account"]["fields"]["owner"], "CustomerId")
        self.assertEqual(plan["derived"]["covered"]["premises"], ["backing", "books"])
        self.assertEqual(plan["derived"]["buffer"]["premises"], ["cushion"])
        self.assertEqual(plan["refutations"]["buffer"], [])
        self.assertEqual(plan["refutations"]["covered"], [["!backing", "books"]])
        self.assertEqual(plan["propagation"]["Reserve.amount"]["roots"], ["backing", "cushion"])
        self.assertEqual(plan["propagation"]["Account.balance"]["method"], "proved_zero_delta")
        sites = db.explain("pay")["sites"]
        self.assertEqual([s["condition"] for s in sites if s["status"] != "proved"],
                         ["src_held <= src_balance - amount"])
        self.assertEqual(len(sites), 11)
        plan["schema"]["tables"].clear()
        self.assertEqual(len(db.describe()["schema"]["tables"]), 4)
        self.fails("uninitialized", db.records, "Reserve")
        self.fails("uninitialized", db.ingest, "Customer", BASE["Customer"])
        self.fails("uninitialized", db.proof_values, LABELS)

    def test_unspecified_conclusion_is_inferred(self):
        model = deepcopy(MODEL)
        del model["invariants"]["covered"]
        db = self.open(model)
        self.assertEqual(db.ontology_plan()["derived"]["via_books_backing"]["predicate"],
                         "Reserve_amount >= Account_balance")
        self.assertTrue(db.proof_values(["via_books_backing"])["values"]["via_books_backing"])
        self.assertNotIn("via_books_backing", db.ontology_plan()["required"])

    def test_order_independent(self):
        model = {k: dict(reversed(v.items())) for k, v in MODEL.items()}
        a, b = self.open(), self.open(model)
        for k in ("derived", "schema", "roots", "propagation", "references", "refutations"):
            self.assertEqual(a.ontology_plan()[k], b.ontology_plan()[k])

    def test_invalid_models(self):
        for prop, val, code in [
            ("mismatch", "sum(Claim.amount) == sum(Reserve.missing)", "field"),
            ("rowId", "sum(Account.id) >= 0", "field"),
            ("fk", "sum(Account.owner) >= 0", "field"),
            ("bare", "Claim_amount > 0", "expression"),
            ("wrong", "avg(Claim.amount) > 0", "expression"),
            ("unsafe", "__import__('sys').exit()", "expression"),
            ("contradiction", "sum(Claim.amount) > sum(Reserve.amount)", "empty_domain"),
            ("negative", "sum(Claim.amount) < 0", "empty_domain")]:
            m = deepcopy(MODEL)
            m["invariants"][prop] = {"assert": val}
            with self.subTest(prop):
                self.fails(code, Database, ontology=m)
        m = deepcopy(MODEL)
        m["concepts"]["Claim"]["amount"]["unit"] = "USD"
        self.fails("unit", Database, ontology=m)
        m["concepts"]["Claim"]["amount"]["unit"] = "CustomerId"
        self.fails("unit", Database, ontology=m)
        m = deepcopy(MODEL)
        m["relations"]["owner"]["to"] = "Ghost"
        self.fails("schema", Database, ontology=m)
        m = deepcopy(MODEL)
        m["invariants"]["available"]["assert"] = "balance < 0"
        self.fails("schema", Database, ontology=m)
        self.fails("schema", Database, ontology=dict(
            concepts={"A": {"xId": {"unit": "kg"}}, "Property_A_x": {}},
            relations={}, invariants={}))

    def test_nonfinancial_transfer_and_single_root(self):
        m = dict(concepts={"Bin": {"stock": {"unit": "kg", "min": 0},
                                   "minimum": {"unit": "kg", "min": 0}}, "Depot": {}},
                 relations={"depot": {"kind": "one_to_many", "from": "Depot", "to": "Bin"},
                            "shift": {"kind": "transfer", "of": "Bin.stock"}},
                 invariants={"floor": {"each": "Bin", "assert": "stock >= minimum"},
                             "mass": {"assert": "sum(Bin.stock) == 15"}})
        db = self.open(m, dict(Depot=[dict(id=1)],
                    Bin=[dict(id=1, stock=10, minimum=5, depot=1),
                         dict(id=2, stock=5, minimum=0, depot=1)]))
        self.assertEqual(db.explain("shift")["parallel"]["floor"], "minimum")
        self.assertEqual(db.enable_commits("shift")["engine"], "native")
        self.assertEqual(db.transact("shift", "a", 1, 2, 6)["status"], "rejected")
        self.assertEqual(db.transact("shift", "b", 1, 2, 5)["status"], "committed")
        self.assertEqual(db.proof_graph()["concepts"]["Bin_stock"]["value"], 15)
        self.assertTrue(db.proof_graph()["roots"]["mass"]["value"])
        self.assertEqual(db.ontology_plan()["last_write"]["preserved"], 1)
        self.assertEqual(db.audit("Bin")["current_total"], 15)

    def test_atomic_seed_and_retry_without_solver(self):
        db = self.open(data=None)
        with patch.object(z3.Solver, "check", side_effect=AssertionError("solver called")):
            for table, key, value, code in [
                ("Account", "owner", 8, "reference"), ("Account", "balance", 2, "input"),
                ("Reserve", "amount", 9999, "invariant"), ("Claim", "amount", 9999, "invariant"),
                ("Customer", "id", True, "input")]:
                data = deepcopy(BASE)
                data[table][0][key] = value
                self.fails(code, db.seed, data)
                self.assertFalse(any(db.describe()["counts"].values()))
                self.assertEqual(db.describe()["revision"], 0)
            self.assertEqual(db.seed(BASE)["aggregate_reads"], 4)
            self.fails("exists", db.seed, BASE)
            self.assertEqual(db.transact("pay", "x", 1, 2, 5990)["status"], "committed")
            self.assertEqual(db.transact("pay", "y", 1, 2, 1)["status"], "rejected")
            self.assertEqual(db.check_total("books")["session"]["predicate_checks"], 0)
            self.assertEqual(db.proof_graph()["last"]["visited"], 0)

    def test_new_rows_and_ad_hoc_writes_cannot_bypass(self):
        db = self.open()
        self.fails("sealed", db.ingest, "Account", BASE["Account"])
        self.fails("invariant", db.ingest, "Claim", [dict(id=2, amount=1)])
        db.prepare("unsafe", {"from": "Reserve", "set": {"amount": "0"}})
        self.fails("invariant", db.run, "unsafe")
        db.prepare("appendClaim", {"from": "Claim", "select": {"id": "2", "amount": "amount"},
                                   "into": "Claim"})
        self.fails("invariant", db.run, "appendClaim")
        self.assertEqual(db.describe()["revision"], 1)
        self.assertEqual(db.records("Claim"), BASE["Claim"])
        self.assertEqual(db.records("Reserve"), BASE["Reserve"])
        db.ingest("Reserve", [dict(id=2, amount=100)])
        self.assertEqual(db.proof_graph()["concepts"]["Reserve_amount"]["value"], 10400)

    def test_reference_updates_and_cycles(self):
        m = dict(concepts={"A": {}, "B": {}}, invariants={}, relations={
            "child": {"kind": "many_to_one", "from": "A", "to": "B"},
            "parent": {"kind": "many_to_one", "from": "B", "to": "A"}})
        db = self.open(m, dict(A=[dict(id=1, child=1)], B=[dict(id=1, parent=1)]))
        self.fails("reference", db.ingest, "A", [dict(id=2, child=9)])
        self.fails("reference", db.run, "edit_A_child", dict(targetId=1, newValue=2))
        self.assertEqual(db.records("A"), [dict(id=1, child=1)])
        db.ingest("B", [dict(id=2, parent=1)])
        db.run("edit_A_child", dict(targetId=1, newValue=2))
        self.assertEqual(db.ontology_plan()["last_write"]["references"], 1)

    def test_strict_query_uses_generated_fact_and_current_truth(self):
        db = self.open()
        db.prepare("quote", {"from": "#via_books_buffer",
                   "select": {"margin": "Reserve_amount - Account_balance"},
                   "ensures": ["new_margin >= 100"]}, strict=True)
        self.assertEqual(db.run("quote", profile=True)["profile"]["hits"], [0])
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=10150))
        self.assertEqual(db.run("quote")["rows"], [{"margin": 150}])
        self.assertEqual(db.proof_graph()["nodes"]["buffer"]["method"], "scalar")
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=10099))
        self.fails("fact_false", db.run, "quote")
        self.assertEqual(db.proof_graph()["nodes"]["via_books_buffer"]["method"], "refutation")
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=10200))
        self.assertEqual(db.proof_graph()["nodes"]["buffer"]["method"], "implication")
        db.prepare("total", {"from": "Account", "sum": {"cash": "balance"}})
        self.assertEqual(db.run("total", profile=True)["scanned"], 0)

    def test_randomized_proposed_images_including_rejections(self):
        db = self.open()
        rng = random.Random(42)
        margin = 300
        for _ in range(150):
            next_margin = rng.randint(-50, 260)
            previous = db.proof_graph()
            args = dict(targetId=1, newValue=10000+next_margin)
            if next_margin < 0:
                err = self.fails("invariant", db.run, "edit_Reserve_amount", args)
                self.assertEqual(err["violations"], ["backing", "covered"])
                self.assertEqual(previous, db.proof_graph())
            else:
                db.run("edit_Reserve_amount", args)
                margin = next_margin
            self.assertEqual(db.proof_values(LABELS, "checked")["values"], expected(margin))
            self.assertEqual(db.proof_values(LABELS)["values"], expected(margin))

    def test_storage_rollback_restore_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"base.vdb"
            with Database(path=path, ontology=MODEL) as db:
                with patch("vdb.engine.os.replace", side_effect=OSError):
                    self.assertRaises(OSError, db.seed, BASE)
                self.assertFalse(db.describe()["initialized"])
            with Database(path=path) as db:
                db.seed(BASE)
                db.transact("pay", "a", 1, 2, 500)
                db.run("edit_Reserve_amount", dict(targetId=1, newValue=10100))
                before = path.read_bytes()
                self.fails("invariant", db.run, "edit_Claim_amount", dict(targetId=1, newValue=10))
                self.assertEqual(before, path.read_bytes())
            with Database(path=path) as db:
                self.assertEqual(db.audit("Account")["commits"], 1)
                self.assertEqual(db.proof_values(LABELS)["values"], expected(100))
                self.fails("invariant", db.run, "edit_Reserve_amount", dict(targetId=1, newValue=0))
            self.fails("storage", Database, path=path, ontology={})
            raw = json.loads(before)
            raw["rows"]["Account"][0]["owner"] = 999
            path.write_text(json.dumps(raw))
            self.fails("reference", Database, path=path)
            raw = json.loads(before)
            raw["proofs"][-1]["agent"] = "tampered"
            path.write_text(json.dumps(raw))
            self.fails("storage", Database, path=path)

    def test_concurrent_generated_only(self):
        data = experiment(2000, 1, 16)
        self.assertEqual(check(data)["blocked"], 3)

    def test_cli(self):
        out = subprocess.check_output([sys.executable, "-B", "-m", "vdb",
                    "--ontology", "examples/ontology.json"], cwd=ROOT,
                    input=(ROOT/"examples/ontology.jsonl").read_bytes())
        rows = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([r["error"]["code"] for r in rows if not r["ok"]], ["invariant"])
        self.assertEqual(rows[-1]["value"]["commits"], 1)
