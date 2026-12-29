import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from bench_merge import MODEL, ROOT, change
from vdb import Database, DBError

BASE = json.loads((ROOT/"examples/ontology.jsonl").read_text().splitlines()[1])["data"]


def edit(agent, label, value):
    m = deepcopy(MODEL)
    if value is None:
        del m["invariants"][label]
    else:
        m["invariants"][label] = value
    return dict(agent=agent, base_version=1, ontology=m)


def batch(*names):
    return [change(MODEL, 1, name, 10000) for name in names]


class MergeTests(unittest.TestCase):
    def open(self, model=MODEL, path=None):
        db = Database(ontology=model, path=path)
        self.addCleanup(db.close)
        db.seed(BASE)
        return db

    def fails(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.error["code"], code)

    def test_identical_equivalent_and_order(self):
        db = self.open()
        requests = batch("twinB","twinA","held20","echo20","bound99")
        before = deepcopy(requests)
        p = db.plan_merge(requests, 1)
        self.assertEqual(p["attempts"], [])
        self.assertEqual(p["work"], {})
        self.assertEqual([d["method"] for d in p["coalesced"]], ["identical","equivalent"])
        q = db.merge_ontology(requests[::-1], 1, dry_run=True)
        self.assertEqual(q["candidate"], p["candidate"])
        self.assertEqual(db.ontology_plan()["version"], 1)
        result = db.merge_ontology(requests, 1)
        self.assertEqual(result["work"]["validated_rows"], 2)
        self.assertEqual(result["candidate"], p["candidate"])
        self.assertEqual(result["selected"], sorted(a["agent"] for a in requests))
        self.assertEqual(db.ontology_history()[1]["merged_by"], result["selected"])
        self.assertEqual(requests, before)
        result["candidate"]["invariants"].clear()
        self.assertEqual(db.ontology_plan()["source"], p["candidate"])

    def test_conflicting_slots_withhold_entire_proposals(self):
        db = self.open()
        tasks = batch("cash240","cash280","holds")
        tasks[0]["ontology"]["concepts"]["Account"]["held"]["max"] = 19
        result = db.merge_ontology(tasks, 1)
        self.assertEqual(result["selected"], ["holds"])
        self.assertEqual(result["conflicts"][0]["detail"]["code"], "write_conflict")
        self.assertNotIn("max", db.ontology_plan()["source"]["concepts"]["Account"]["held"])
        self.assertTrue(db.proof_values(["holds"], "checked")["values"]["holds"])

    def test_different_roles_and_input_contracts_are_not_equivalent(self):
        db = self.open()
        for x, y in [({"assert":"sum(Reserve.amount) >= 1"},{"observe":"sum(Reserve.amount) >= 1"}),
                     ({"observe":"sum(Reserve.amount) == sum(Reserve.amount)"},
                      {"observe":"sum(Claim.amount) == sum(Claim.amount)"})]:
            r = db.plan_merge([edit("a","x",x), edit("b","x",y)], 1)
            self.assertEqual(r["selected"], [])
        r = db.plan_merge([edit("a","buffer",None), edit("b","buffer",{"observe":
                           "sum(Reserve.amount) > sum(Account.balance)"})], 1)
        self.assertEqual(r["withheld"], ["a","b"])
        r = db.plan_merge([edit("a","x",{"observe":"sum(Reserve.amount) > 199"}),
                           edit("b","x",{"observe":"200 <= sum(Reserve.amount)"})], 1)
        self.assertEqual(r["coalesced"][0]["method"], "equivalent")

    def test_three_way_contradiction_each_pair_is_consistent(self):
        db = self.open()
        group = batch("high","low","ratio")
        for pair in combinations(group, 2):
            self.assertEqual(db.plan_merge(list(pair),1)["conflicts"], [])
        r = db.plan_merge(group+batch("holds"), 1)
        self.assertEqual(r["withheld"], ["high","low","ratio"])
        self.assertEqual(r["selected"], ["holds"])
        self.assertEqual(r["conflicts"][0]["detail"]["solver_status"], "unsat")
        self.assertEqual(r["attempts"], [])

    def test_overlapping_conflict_cores_and_budget(self):
        db = self.open()
        group = batch("min12","max8","cash200")+[
            edit("max9","max9",{"each":"Account","assert":"held <= 9"})]
        res = db.plan_merge(group, 1)
        self.assertEqual(res["selected"], ["cash200"])
        self.assertEqual({tuple(x["agents"]) for x in res["conflicts"]},
                         {("max8","min12"),("max9","min12")})
        with patch("vdb.merge.MAX_PROBES", 1):
            res = db.merge_ontology(group, 1)
            self.assertFalse(res["applied"])
            self.assertEqual(res["conflicts"][0]["detail"]["code"], "analysis_limit")

    def test_row_to_sum_lifting_and_empty_relations(self):
        db = self.open()
        even = edit("even","unitSize",{"each":"Reserve","assert":"amount == 2"})
        odd = edit("odd","total",{"assert":"sum(Reserve.amount) == 3"})
        zero = edit("zero","total",{"assert":"sum(Reserve.amount) == 0"})
        res = db.plan_merge([even,odd], 1)
        self.assertEqual(res["conflicts"][0]["detail"]["code"], "row_sum_conflict")
        self.assertEqual(db.plan_merge([even,zero],1)["withheld"], [])
        # A strict lower bound on each row cannot imply a nonempty table.
        positive = edit("pos","unitSize",{"each":"Reserve","assert":"amount > 2"})
        self.assertEqual(db.plan_merge([positive,zero],1)["withheld"], [])

    def test_joint_loss_of_redundant_coverage(self):
        db = self.open()
        requests = [edit(k,k,None) for k in ("backing","covered")]
        for request in requests:
            self.assertFalse(db.plan_merge([request],1)["conflicts"])
        result = db.merge_ontology(requests,1)
        self.assertEqual(result["conflicts"][0]["detail"]["code"], "lost_guarantee")
        self.assertFalse(result["applied"])
        self.assertEqual(db.ontology_plan()["version"], 1)

    def test_static_checks_never_read_live_rows(self):
        db = self.open()
        class Forbidden(dict):
            def fail(self, *args):
                raise AssertionError("accessed a stored row")
            __iter__ = __getitem__ = keys = values = get = items = fail
        db._data = {k:Forbidden(t) for k,t in db._data.items()}
        result = db.plan_merge(batch("high","low","ratio","cash200"),1)
        self.assertEqual(result["selected"], ["cash200"])

    def test_data_failure_retries_survivors_with_fresh_proofs(self):
        db = self.open()
        requests = batch("cash200","holds")
        self.assertEqual(db.merge_ontology(requests,1,dry_run=True)["withheld"], [])
        db.run("edit_Reserve_amount", {"targetId":1,"newValue":10150})
        result = db.merge_ontology(requests,1)
        self.assertEqual(result["selected"], ["holds"])
        self.assertEqual(result["conflicts"][0]["phase"], "data")
        self.assertEqual(len(result["attempts"]), 2)
        self.assertEqual(result["work"]["sum_rows"], 4)
        self.assertEqual(result["revision"], 3)
        self.assertNotIn("cushion", db.ontology_plan()["required"])
        self.assertEqual(db.proof_values(["cushion","holds"],"checked")["values"],
                         {"cushion":False, "holds":True})

    def test_rejected_row_has_one_owner(self):
        db = self.open()
        r = db.merge_ontology(batch("max8","cash200"),1)
        self.assertEqual(r["selected"], ["cash200"])
        self.assertEqual(r["conflicts"][0]["detail"]["key"], 1)
        self.assertEqual(r["work"]["validated_rows"], 1)
        self.fails("invariant", db.run, "edit_Reserve_amount", dict(targetId=1,newValue=10199))

    def test_seed_conflict_and_bad_reference(self):
        db = self.open()
        a = batch("guarantee")[0]
        a["data"]["Guarantee"] = [dict(id=1, backer=1, amount=64)]
        b = deepcopy(a)
        b["agent"] = "other"
        b["data"]["Guarantee"][0]["amount"] = 65
        r = db.merge_ontology([a,b],1)
        self.assertFalse(r["applied"])
        self.assertEqual(r["conflicts"][0]["detail"]["code"], "seed_conflict")
        b["data"]["Guarantee"][0]["backer"] = 9
        r = db.merge_ontology([b]+batch("cash200"),1)
        self.assertEqual(r["selected"], ["cash200"])
        self.assertEqual(r["conflicts"][0]["detail"]["code"], "reference")
        self.assertNotIn("Guarantee", db.describe()["counts"])

    def test_noop_invalid_stale_and_incompatible(self):
        db = self.open()
        jobs = batch("bound99","min12","cash200")
        jobs[0]["base_version"] = 0
        jobs[1]["ontology"]["concepts"]["Reserve"]["extra"] = {"unit":"KRW"}
        jobs[2]["ontology"]["concepts"]["Claim"]["amount"]["unit"] = "USD"
        jobs.append(edit("badUnits","mismatch",{"each":"Account","assert":"held >= owner"}))
        jobs.append(dict(agent="noop", base_version=1, ontology=MODEL))
        result = db.merge_ontology(jobs,1)
        self.assertFalse(result["applied"])
        self.assertEqual(result["unchanged"], ["noop"])
        self.assertEqual(result["withheld"], ["badUnits", "bound99", "cash200", "min12"])
        self.assertEqual({x["detail"]["code"] for x in result["conflicts"]},
                         {"stale_ontology","unit","incompatible"})
        self.assertEqual(db.describe()["revision"], 1)
        self.fails("agent", db.plan_merge, jobs+jobs, 1)
        self.fails("stale_ontology", db.merge_ontology, jobs, 2)

    def test_persistence_or_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"archive"
            with Database(ontology=MODEL,path=path) as db:
                db.seed(BASE)
                db.transact("pay","x",1,2,500)
                before = path.read_bytes()
                with patch("vdb.engine.os.replace",side_effect=OSError):
                    self.assertRaises(OSError,db.merge_ontology,batch("holds","cash200"),1)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(db.describe()["ontology_version"], 1)
                db.merge_ontology(batch("holds","cash200"),1)
                db.transact("pay","y",2,1,100)
            with Database(path=path) as db:
                self.assertEqual(db.ontology_history()[1]["merged_by"], ["cash200","holds"])
                self.assertEqual(db.audit("Account")["commits"], 2)
                self.fails("invariant",db.run,"edit_Reserve_amount",dict(targetId=1,newValue=10199))
            raw = json.loads(path.read_text())
            raw["epochs"][0]["next_merge_agents"] = ["foo","foo"]
            path.write_text(json.dumps(raw))
            self.fails("storage", Database, path=path)

    def test_concurrent_batches_same_version(self):
        db = self.open()
        ready = threading.Barrier(2,timeout=15)
        def submit(agent):
            ready.wait()
            try:
                return db.merge_ontology(batch(agent),1)["applied"]
            except DBError as e:
                return e.error["code"]
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(submit, ["holds","cash200"]), [True,"stale_ontology"])

    def test_native_policy_barrier_and_idempotent_request(self):
        db = self.open()
        db.enable_commits("pay")
        store = db._native
        started, proceed = threading.Event(), threading.Event()
        apply, sync = store.lib.vdb_apply, store.sync
        def pause(*args):
            started.set()
            self.assertTrue(proceed.wait(15))
            return apply(*args)
        def mark(*args):
            proceed.set()
            return sync(*args)
        with patch.object(store.lib,"vdb_apply",pause), patch.object(store,"sync",mark), \
                ThreadPoolExecutor(1) as pool:
            task = pool.submit(db.transact, "pay","transfer",1,2,100)
            self.assertTrue(started.wait(15))
            r = db.merge_ontology(batch("holds","cash200"),1)
            self.assertEqual(task.result()["receipt"]["revision"], 2)
        self.assertEqual(r["revision"], 3)
        self.assertEqual(db.transact("pay","transfer",1,2,100)["status"], "replayed")
        self.assertEqual(db.audit("Account")["current_total"], 10000)

    def test_cli(self):
        calls = [dict(op="seed",data=BASE)]+[dict(op=op,proposals=batch("min12","max8","holds"),
                      expected_version=1) for op in ("plan_merge","merge_ontology")]
        result = subprocess.check_output([sys.executable,"-B","-m","vdb","--ontology","examples/ontology.json"],
                 input="\n".join(map(json.dumps,calls)).encode(),cwd=ROOT)
        replies = [json.loads(line)["value"] for line in result.splitlines()]
        self.assertEqual(replies[-2]["withheld"], ["max8","min12"])
        self.assertEqual(replies[-1]["selected"], ["holds"])
