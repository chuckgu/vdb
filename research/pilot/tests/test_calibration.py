import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import patch

from bench_commits import ROOT, SCHEMA, PAY, account, request
from vdb import Database, DBError
from vdb.calibration import CostModel, feedback
from vdb.migration import choose, pressure


def base_plan():
    load = pressure({1:0,2:1}, [[(1,2)]*128], 0, 128, 0, 4)
    return choose(64, [(0,0,1,[1]),(1,1,0,[2])], 4, load)


class LearningTests(unittest.TestCase):
    def test_causal_scoring_reorders_only_legal_options(self):
        model = CostModel()
        base = base_plan()
        frozen = deepcopy(base)
        first = model.predict(base)
        self.assertNotIn("parallel", first["costs"])
        self.assertEqual(first["selected"], "staged")
        self.assertEqual(first["costs"]["staged"]["cost_ns"],base["costs"]["staged"]["cost_ns"])
        f = feedback(first, 50000, 4000, model)
        self.assertEqual(f["actual"],dict(cost_ns=51000,publication_ns=50000,service_loss_ns=1000))
        self.assertEqual(f["abs_error_ns"],f["base_abs_error_ns"])
        second = model.predict(base)
        self.assertEqual(second["selected"],"global")
        self.assertEqual(second["costs"]["global"]["samples"],0)
        self.assertEqual(second["costs"]["staged"]["samples"],1)
        self.assertEqual(second["base_selected"],"staged")
        g = feedback(second, 6000, 0, model)
        self.assertEqual(g["base_ns"],base["costs"]["global"]["cost_ns"])
        self.assertEqual(base,frozen)
        self.assertEqual(model.report()["samples"],2)
        self.assertFalse(feedback(first, 4000, 1, model)["learned"])
        self.assertIsNone(feedback(model.predict(base),0,1,model))
        self.assertIsNone(feedback(model.predict(base),1,-1,model))
        self.assertEqual(model.version,2)

    def test_shift_outlier_and_eviction(self):
        model, base = CostModel(), base_plan()
        del base["costs"]["global"]
        def sample(ns):
            return feedback(model.predict(base),ns,0,model)["abs_error_ns"]
        errors = [sample(24000) for _ in range(12)]
        self.assertLess(errors[-1], errors[0]*.15)
        sample(500_000_000)
        self.assertLess(sample(24000),errors[0]*.15)
        shifted = [sample(8000) for _ in range(12)]
        self.assertLess(shifted[-1],shifted[0]*.1)
        self.assertEqual(model.report()["samples"],model.window)
        for i in range(model.capacity):
            other = dict(base,rows=1<<(8+i))
            self.assertTrue(feedback(model.predict(other),12000,0,model)["learned"])
        self.assertEqual(model.report()["contexts"],model.capacity)
        self.assertEqual(model.predict(base)["costs"]["staged"]["samples"],0)

    def test_no_cross_context_or_unobserved_feedback(self):
        model, base = CostModel(), base_plan()
        feedback(model.predict(base),100000000,0,model)
        self.assertLessEqual(model.predict(base)["costs"]["staged"]["publication_ns"],30000)
        for diff in (dict(active=0), dict(blocked_rate=.25), dict(width=2), dict(moved=10)):
            self.assertEqual(model.predict(base|diff)["costs"]["staged"]["samples"],0)
        self.assertFalse(feedback(base,10000,20)["learned"])
        self.assertEqual(CostModel().version,0)


class CalibrationTests(unittest.TestCase):
    def ledger(self, enabled=True):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts",[account(k,1000,k) for k in range(1,33)])
        if enabled:
            db.enable_commits("pay",adaptive=True,migration="auto",calibrate=True,window=32,step_rows=1)
        return db

    def test_option_and_proof_required(self):
        db = self.ledger(False)
        for opts in [dict(calibrate=1),dict(migration="staged"),dict(adaptive=False)]:
            with self.assertRaises(DBError):
                db.enable_commits("pay", **(dict(adaptive=True,migration="auto",calibrate=True)|opts))
        cert = db._transactions["pay"].parallel["migration"]["disjoint_move"]
        with patch.dict(cert,status="unknown"), self.assertRaises(DBError):
            db.enable_commits("pay", adaptive=True, migration="auto",calibrate=True)
        self.assertIsNone(db._native)

    def test_no_training_on_rejected_or_partial_publication(self):
        db = self.ledger()
        store = db._native
        change = dict(slots=[[k,p^1] for k,p in store.layout["slots"]])
        with self.assertRaises(DBError):
            store.relocate(change,1)
        partial = {"reason":"partial","generation":1}
        with patch.object(store,"_local",return_value=partial), patch.object(store,"_global",return_value=partial):
            e = store.relocate(change,0)
        self.assertNotIn("feedback",e)
        self.assertEqual(store.model.version,0)
        self.assertEqual(db.audit("accounts")["current_total"],32000)

    def test_live_causal_history_and_isolation(self):
        db = self.ledger()
        with patch("z3.Solver.check",side_effect=AssertionError):
            for j in range(4):
                owners = dict(db.explain("pay")["placement"]["slots"])
                dst = next(k for k in sorted(owners) if owners[k]!=owners[1])
                tasks = [request((f"{j}-{i}",1,dst,1)) for i in range(128)]
                db.transact_many("pay",tasks,agent="a")
        m = db.explain("pay")["adaptive"]
        self.assertEqual(m["calibration"]["version"],4)
        self.assertEqual(m["epoch"],4)
        self.assertEqual([e["decision"]["model_version"] for e in m["events"]],list(range(4)))
        for e in m["events"]:
            self.assertTrue(e["feedback"]["learned"])
            self.assertGreaterEqual(e["publication_ns"],e["feedback"]["actual"]["publication_ns"])
            self.assertEqual(e["feedback"]["client_wait_ns"],0)
        m["calibration"].clear()
        m["events"][0]["decision"].clear()
        check = db.explain("pay")["adaptive"]
        self.assertEqual(check["calibration"]["version"],4)
        self.assertEqual(check["events"][0]["decision"]["model_version"],0)
        self.assertEqual(db.audit("accounts")["current_total"],32000)

    def test_telemetry_failure_preserves_published_directory(self):
        db = self.ledger()
        with patch("vdb.native.feedback",side_effect=MemoryError):
            db.transact_many("pay",[request((str(i),1,2,1)) for i in range(128)],agent="a")
        m = db.explain("pay")["adaptive"]
        self.assertEqual((m["epoch"],m["calibration"]["version"]),(1,0))
        self.assertIsNone(m["events"][0]["feedback"])
        self.assertEqual(dict(db._native.layout["slots"]),dict(db._native.physical_slots()))
        self.assertEqual(db.audit("accounts")["commits"],128)

    def test_competing_agents_cannot_spend_the_floor_or_replay_twice(self):
        db = self.ledger()
        gate = threading.Barrier(8, timeout=20)
        def submit(i):
            batch = [request((f"{i}-{j}" if j%16 else f"shared-{j}",1,2,1)) for j in range(256)]
            gate.wait()
            return db.transact_many("pay",batch,agent=str(i))["results"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = [r for group in pool.map(submit,range(8)) for r in group]
        self.assertEqual(sum(r["status"]=="committed" for r in results),999)
        self.assertGreaterEqual(sum(r["status"]=="replayed" for r in results),7)
        self.assertEqual(db.records("accounts")[0]["balance"],1)
        self.assertEqual(db.audit("accounts")["current_total"],32000)
        m = db.explain("pay")["adaptive"]
        self.assertEqual(m["epoch"],m["calibration"]["version"])

    def test_cli_example(self):
        proc = subprocess.run([sys.executable,"-B","-m","vdb","--schema","examples/ledger.json"],
                              cwd=ROOT,input=(ROOT/"examples/calibration.jsonl").read_text(),
                              capture_output=True,text=True,check=True)
        results = [json.loads(line)["value"] for line in proc.stdout.splitlines()]
        self.assertEqual(results[-1]["commits"],448)
        self.assertEqual(results[-2]["status"],"replayed")
        self.assertEqual(results[-3]["adaptive"]["calibration"]["version"],4)


if __name__ == "__main__":
    unittest.main()
