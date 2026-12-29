import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from bench_evolution import MODEL, ROOT, proposal
from vdb import Database, DBError

BASE = json.loads((ROOT/"examples/ontology.jsonl").read_text().splitlines()[1])["data"]


def propose(label):
    return proposal(MODEL, label, 10000)[0]


class EvolutionTests(unittest.TestCase):
    def open(self, path=None):
        db = Database(path=path, ontology=MODEL)
        self.addCleanup(db.close)
        db.seed(BASE)
        return db

    def fails(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.error["code"], code, ctx.exception.error)
        return ctx.exception.error

    def test_static_implications_and_counterexample(self):
        db = self.open()
        plan = db.plan_ontology(propose("require_200"))
        a = plan["aggregate"]
        self.assertEqual(a["relation"], "stronger")
        w = a["old_implies_new"]["witness"]
        self.assertEqual(w["Claim.amount"], w["Account.balance"])
        self.assertLess(w["Reserve.amount"]-w["Claim.amount"], 200)
        self.assertEqual(db.describe()["revision"], 1)
        other = deepcopy(MODEL)
        other["invariants"]["available"]["assert"] = "balance - held >= 0"
        table = db.plan_ontology(other)["tables"]["Account"]
        self.assertEqual((table["relation"], table["action"]), ("equivalent", "reuse"))
        other["invariants"]["available"]["assert"] = "balance >= 0"
        self.assertEqual(db.plan_ontology(other)["tables"]["Account"]["relation"], "weaker")
        other["invariants"]["available"]["assert"] = "balance >= 100"
        self.assertEqual(db.plan_ontology(other)["tables"]["Account"]["relation"], "incomparable")

    def test_dry_run_is_not_a_capability_and_version_is_checked(self):
        db = self.open()
        model = propose("require_200")
        self.assertFalse(db.evolve(model, 1, dry_run=True)["applied"])
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=10199))
        before = db.describe(), db.proof_graph()
        error = self.fails("invariant", db.evolve, model, 1)
        self.assertIn("cushion", error["violations"])
        self.assertEqual(error["report"]["proofs"]["cushion"]["method"], "reuse")
        self.assertEqual((db.describe(), db.proof_graph()), before)
        db.evolve(propose("require_100"), 1)
        self.fails("stale_ontology", db.evolve, model, 1)
        self.fails("stale_ontology", db.evolve, model, True)
        self.assertEqual(db.describe()["ontology_version"], 2)

    def test_one_winner_for_two_policy_writers(self):
        db = self.open()
        start = threading.Barrier(2, timeout=15)

        def run(name):
            start.wait()
            try:
                return db.evolve(propose(name), 1)["applied"]
            except DBError as exc:
                return exc.error["code"]
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(run, ["require_200", "require_100"]), [True, "stale_ontology"])
        self.assertEqual(len(db.ontology_history()), 2)

    def test_rename_and_same_label_different_semantics(self):
        db = self.open()
        m = deepcopy(MODEL)
        m["invariants"]["booksMatch"] = m["invariants"].pop("books")
        a = db.evolve(m, 1)
        self.assertEqual(a["proofs"]["booksMatch"]["method"], "reuse")
        self.assertEqual(a["work"]["sum_rows"], 0)
        self.assertNotIn("books", db.describe()["totals"])
        m["invariants"]["cushion"] = {"observe": "sum(Reserve.amount) >= sum(Claim.amount) + 301"}
        a = db.evolve(m, 2)
        self.assertIn("cushion", a["changed_facts"])
        self.assertFalse(a["proofs"]["cushion"]["value"])
        self.assertTrue(a["proofs"]["buffer"]["value"])
        self.assertEqual(a["proofs"]["cushion"]["method"], "scalar")
        labels = list(a["proofs"])
        for amount in (10040, 10200, 10302):
            db.run("edit_Reserve_amount", dict(targetId=1, newValue=amount))
            self.assertEqual(db.proof_values(labels)["values"], db.proof_values(labels,"checked")["values"])

    def test_new_measure_and_full_control(self):
        db = self.open()
        m = propose("sum_held")
        a = db.evolve(m, 1, mode="full", dry_run=True)
        b = db.evolve(m, 1)
        self.assertEqual(a["work"]["validated_rows"], 5)
        self.assertEqual(a["work"]["sum_rows"], 6)
        self.assertEqual(b["work"]["validated_rows"], 0)
        self.assertEqual(b["work"]["sum_rows"], 2)
        self.assertEqual(b["work"]["reused_sums"], 3)
        self.assertEqual(db.proof_graph()["concepts"]["Account_held"]["value"], 10)
        db.transact("pay", "a", 1, 2, 5)
        self.assertTrue(db.proof_values(["holds"], "checked")["values"]["holds"])

    def test_aggregate_change_has_no_hidden_row_scans(self):
        class NoScan(dict):
            def fail(self, *args):
                raise AssertionError("unexpected access to an old row")

            __iter__ = items = values = keys = __getitem__ = get = fail

        db = self.open()
        for table, rows in db._data.items():
            db._data[table] = NoScan(rows)
        m = propose("require_200")
        self.assertEqual(db.plan_ontology(m)["aggregate"]["relation"], "stronger")
        self.assertEqual(db.evolve(m, 1)["work"]["validated_rows"], 0)
        self.assertTrue(db.proof_values(["cushion"])["values"]["cushion"])

    def test_cannot_change_units_even_if_all_formulas_type_check(self):
        db = self.open()
        m = deepcopy(MODEL)
        for fields in m["concepts"].values():
            for field in fields.values():
                field["unit"] = "USD"
        self.fails("incompatible", db.evolve, m, 1)
        self.assertEqual(db.ontology_plan()["version"], 1)

    def test_implied_changed_threshold_reuses_old_law(self):
        db = self.open()
        db.evolve(propose("require_200"), 1)
        m = propose("require_100")
        m["invariants"]["buffer"] = {"assert": "sum(Reserve.amount) >= sum(Claim.amount) + 120"}
        a = db.evolve(m, 2)
        self.assertEqual(a["aggregate"]["relation"], "weaker")
        self.assertEqual(a["proofs"]["buffer"]["method"], "entailed")
        self.fails("invariant", db.run, "edit_Reserve_amount", dict(targetId=1, newValue=10119))

    def test_stronger_row_rule_and_rollback(self):
        db = self.open()
        m = propose("held_19")
        self.assertEqual(db.evolve(m, 1)["work"]["validated_rows"], 2)
        m["concepts"]["Account"]["held"]["max"] = 9
        e = self.fails("row_invariant", db.evolve, m, 2)
        self.assertEqual((e["table"], e["key"]), ("Account", 1))
        self.assertEqual(db.ontology_plan()["version"], 2)
        self.assertEqual(db.evolve(propose("held_99"), 2)["work"]["validated_rows"], 0)

    def test_add_concept_and_reference_or_reject_whole_change(self):
        db = self.open()
        m = propose("add_guarantee")
        self.fails("reference", db.evolve, m, 1, {"Guarantee": [dict(id=1, amount=70, backer=2)]})
        self.fails("invariant", db.evolve, m, 1)
        self.fails("migration_data", db.evolve, m, 1, {"Reserve": []})
        self.assertNotIn("Guarantee", db.describe()["counts"])
        a = db.evolve(m, 1, {"Guarantee": [dict(id=1, amount=64, backer=1)]})
        self.assertEqual(a["work"]["references"], 1)
        self.assertEqual(a["work"]["new_rows"], 1)
        self.fails("invariant", db.run, "edit_Guarantee_amount", dict(targetId=1,newValue=63))
        self.fails("reference", db.run, "edit_Guarantee_backer", dict(targetId=1,newValue=2))
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=10185))
        self.assertFalse(db.proof_values(["combined"], "checked")["values"]["combined"])

    def test_unsafe_schema_change_rejected(self):
        db = self.open()
        m = deepcopy(MODEL)
        m["concepts"]["Reserve"]["extra"] = {"unit": "KRW"}
        self.fails("incompatible", db.plan_ontology, m)
        m = deepcopy(MODEL)
        m["relations"]["owner"]["to"] = "Reserve"
        self.fails("incompatible", db.evolve, m, 1)
        m = deepcopy(MODEL)
        m["concepts"]["Account"]["balance"]["unit"] = "USD"
        self.fails("unit", db.evolve, m, 1)
        m = deepcopy(MODEL)
        m["invariants"]["contradiction"] = {"assert":"sum(Reserve.amount) < sum(Claim.amount)"}
        self.fails("empty_domain", db.evolve, m, 1)
        self.assertEqual(db.ontology_history(), [{"version":1, "through":1, "ontology":MODEL}])

    def test_dependencies_and_ad_hoc_plans(self):
        db = self.open()
        db.certify("zero", "Account", "held == 0")
        db.certify_total("extraTotal", {"cash": {"table":"Reserve","expr":"amount"}}, "cash >= 0")
        db.derive("independent", "Reserve_amount >= Account_balance", ["covered"], agent="compliance")
        db.prepare("q", {"from":"Account", "select":{"value":"balance"}})
        db.run("q")
        m = deepcopy(MODEL)
        del m["invariants"]["covered"]
        self.fails("source", db.evolve, m, 1)
        db.run("q")
        report = db.evolve(propose("require_200"), 1)
        self.assertEqual(report["invalidate_plans"], ["q"])
        self.assertEqual(report["invalidate_results"], ["q"])
        self.fails("source", db.run, "q")
        self.assertEqual(db.explain_fact("zero")["positive"], 1)
        self.assertTrue(db.proof_values(["extraTotal", "independent"], "checked")["values"]["independent"])
        db.run("edit_Reserve_amount", dict(targetId=1, newValue=10200))
        self.assertEqual(db.check_total("extraTotal")["values"]["cash"], 10200)

    def test_historical_receipt_is_checked_with_its_own_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"archive"
            with Database(ontology=MODEL, path=path) as db:
                db.seed(BASE)
                db.transact("pay", "low", 1, 2, 5990)
                db.transact("pay", "restore", 2, 1, 5990)
                m = deepcopy(MODEL)
                m["invariants"]["available"]["assert"] = "held + 100 <= balance"
                db.evolve(m, 1)
                self.assertEqual(db.transact("pay", "denied", 1, 2, 5990)["status"], "rejected")
                db.transact("pay", "allowed", 1, 2, 100)
                db.evolve(MODEL, 2)
                db.transact("pay", "low-again", 1, 2, 5890)
                self.assertEqual(db.audit("Account")["minimum_balance_ever"], 10)
            with Database(path=path) as db:
                self.assertEqual(db.audit("Account")["commits"], 4)
                self.assertEqual([e["through"] for e in db.ontology_history()], [3,5,7])
                self.assertEqual(db.transact("pay", "low", 1, 2, 5990)["status"], "replayed")
            image = json.loads(path.read_text())
            image["epochs"][0]["through"] = 2
            path.write_text(json.dumps(image))
            self.fails("storage", Database, path=path)

    def test_durable_failure_and_reopen_new_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"archive"
            with Database(ontology=MODEL, path=path) as db:
                db.seed(BASE)
                before = path.read_bytes()
                with patch("vdb.engine.os.replace", side_effect=OSError):
                    self.assertRaises(OSError, db.evolve, propose("require_200"), 1)
                self.assertEqual(before, path.read_bytes())
                self.assertEqual(db.ontology_plan()["version"], 1)
                m = deepcopy(MODEL)
                m["concepts"]["Bin"] = {"stock": {"unit":"kg", "min":0}}
                m["relations"]["move"] = {"kind":"transfer", "of":"Bin.stock"}
                db.evolve(m, 1, dict(Bin=[dict(id=1,stock=3),dict(id=2,stock=0)]))
                db.transact("move", "x", 1, 2, 2)
            with Database(path=path) as db:
                self.assertEqual(db.audit("Bin")["current_total"], 3)
                self.assertEqual(db.audit("Account")["current_total"], 10000)

    def test_old_python_evaluation_cannot_commit(self):
        db = self.open()
        entered, release = threading.Event(), threading.Event()
        evaluate = db._evaluate

        def pause(*args):
            result = evaluate(*args)
            entered.set()
            self.assertTrue(release.wait(15))
            return result
        with patch.object(db, "_evaluate", pause), ThreadPoolExecutor(1) as pool:
            job = pool.submit(db.transact, "pay", "x", 1, 2, 5990)
            try:
                self.assertTrue(entered.wait(15))
                m = deepcopy(MODEL)
                m["invariants"]["available"]["assert"] = "held + 100 <= balance"
                db.evolve(m, 1)
            finally:
                release.set()
            self.fails("stale_ontology", job.result)
        self.assertEqual(db.transact("pay", "x", 1, 2, 5990)["status"], "rejected")
        self.assertEqual(db.audit("Account")["commits"], 0)

    def test_native_cutover_drains_admitted_stream(self):
        db = self.open()
        db.enable_commits("pay")
        store = db._native
        entered, drain = threading.Event(), threading.Event()
        apply, sync = store.lib.vdb_apply, store.sync

        def pause(*args):
            entered.set()
            self.assertTrue(drain.wait(15))
            return apply(*args)

        def mark(*args):
            drain.set()
            return sync(*args)
        with patch.object(store.lib, "vdb_apply", pause), patch.object(store, "sync", mark), \
                ThreadPoolExecutor(1) as pool:
            job = pool.submit(db.transact, "pay", "x", 1, 2, 200)
            self.assertTrue(entered.wait(15))
            self.assertEqual(db.evolve(propose("require_200"), 1)["revision"], 3)
            self.assertEqual(job.result()["receipt"]["revision"], 2)
        self.assertEqual(db.transact("pay", "x", 1, 2, 200)["status"], "replayed")
        self.assertEqual(db.transact("pay", "y", 1, 2, 100)["receipt"]["revision"], 4)
        self.assertEqual(db.audit("Account")["current_total"], 10000)
        m = deepcopy(MODEL)
        m["invariants"]["available"]["assert"] = "held + 100 <= balance"
        self.fails("incompatible_native", db.evolve, m, 2)

    def test_cli(self):
        m = propose("require_200")
        session = [{"op":"seed","data":BASE},{"op":"plan_ontology","ontology":m},
                   {"op":"evolve","ontology":m,"expected_version":1},{"op":"ontology_history"}]
        out = subprocess.check_output([sys.executable, "-B", "-m", "vdb", "--ontology",
                                       "examples/ontology.json"], cwd=ROOT,
                                      input="\n".join(map(json.dumps,session)).encode())
        replies = [json.loads(line) for line in out.splitlines()]
        self.assertTrue(all(x["ok"] for x in replies))
        self.assertEqual(replies[-1]["value"][-1]["version"], 2)
