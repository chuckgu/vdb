from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from examples.freedom import GAP, PLANS, model, rows, proposals
from vdb import Database, DBError
from vdb.freedom import certify, operations

ROOT = Path(__file__).resolve().parents[1]


def chosen(result):
    return {k:v["chosen"] for k,v in result["resolution"]["settings"].items()}


class FreedomTests(unittest.TestCase):
    def db(self, native=False):
        db=Database(ontology=model)
        self.addCleanup(db.close)
        db.seed(rows)
        if native:
            self.assertEqual(db.enable_commits("pay")["engine"],"native")
        return db

    def test_static_transition_and_counterexamples(self):
        db=self.db()
        group=proposals()
        original=deepcopy(group)
        ref=db.plan_resolution(group,1)
        self.assertEqual(chosen(ref),dict(available=180,lower=300,upper=300))
        r=db.plan_resolution(group[::-1],1,preserve=PLANS)
        self.assertEqual(r["selected"],ref["selected"])
        self.assertEqual(chosen(r),dict(available=120,lower=240,upper=500))
        self.assertEqual(r["attempts"],[])
        p=r["resolution"]["preservation"]
        self.assertTrue(p["simultaneous_maximum"])
        self.assertEqual(p["reference"],chosen(ref))
        self.assertEqual(p["affected"],{"pay":{"available":1},PLANS[1]:{"lower":1,"upper":1}})
        for item in p["operations"].values():
            self.assertTrue(item["preserved"])
            self.assertEqual(item["extra_state"],"sat")
        self.assertEqual(group,original)
        # Reverse containment would authorize losing a class of transfers.
        with self.assertRaises(DBError):
            certify(db._ontology,r["candidate"],ref["candidate"],operations(db._ontology,PLANS))

    def test_transfer_and_edit_boundaries(self):
        db=self.db()
        r=db.resolve_ontology(proposals(),1,preserve=PLANS)
        self.assertTrue(r["applied"])
        self.assertEqual(r["resolution"]["proved_goals"],4)
        self.assertEqual(db.transact("pay","bad",1,2,5871)["status"],"rejected")
        self.assertEqual(db.transact("pay","ok",1,2,5870)["status"],"committed")
        for level in (240,500,341):
            db.run(PLANS[1],dict(targetId=1,newValue=10000+level))
        for level in (239,501):
            before=db.describe()["revision"]
            with self.assertRaises(DBError):
                db.run(PLANS[1],dict(targetId=1,newValue=10000+level))
            self.assertEqual(db.describe()["revision"],before)
        self.assertEqual(db.audit("Account")["current_total"],10000)

    def test_only_mutable_formulas_move(self):
        db=self.db()
        group=proposals()
        self.assertEqual(chosen(db.plan_resolution(group,1,preserve=["pay"])),
                         dict(available=120,lower=300,upper=300))
        self.assertEqual(chosen(db.plan_resolution(group,1,preserve=PLANS[1:])),
                         dict(available=180,lower=240,upper=500))
        p=group[0]
        p["ontology"]["invariants"]["available"]=model["invariants"]["available"]
        p["ontology"]["invariants"]["frozen"]={"each":"Account","assert":"held <= 30"}
        p["objectives"]={"frozen":dict(min=10,max=80)}
        r=db.plan_resolution([p],1,preserve=PLANS)
        self.assertEqual(chosen(r),{"frozen":30})
        self.assertEqual(r["resolution"]["preservation"]["strategy"],"unchanged")

    def test_joint_tradeoff_matches_exhaustive_search(self):
        db=self.db()
        a,b=proposals()[2:]
        for item,key,expr in ((a,"lower",GAP),(b,"upper","sum(Reserve.amount)")):
            item["ontology"]["invariants"][key]={"assert":expr+" >= 8"}
            item["objectives"][key]=dict(min=0,max=8,must=[GAP+" + sum(Reserve.amount) >= 8"])
        r=db.plan_resolution([a,b],1,preserve=PLANS[1:])
        best=min((x+y,max(8-x,8-y),x,y) for x in range(9) for y in range(9) if x+y>=8)
        self.assertEqual(chosen(r),dict(lower=best[2],upper=best[3]))
        self.assertFalse(r["resolution"]["preservation"]["simultaneous_maximum"])

    def test_fallback_and_conflict_do_not_pick_a_winner(self):
        db=self.db()
        group=proposals()[:2]
        with patch("vdb.freedom.certify",side_effect=DBError("unknown","timeout")):
            r=db.resolve_ontology(group,1,preserve=PLANS,dry_run=True)
        self.assertEqual(chosen(r),dict(available=240))
        self.assertEqual(r["resolution"]["preservation"]["strategy"],"fallback")
        self.assertFalse(r["applied"])
        group[0]["objectives"]["available"]["max"]=190
        group[1]["objectives"]["available"]["min"]=250
        r=db.resolve_ontology(group,1,preserve=PLANS)
        self.assertFalse(r["applied"])
        self.assertEqual(r["withheld"],["fraud","risk"])

    def test_current_state_and_stale_version(self):
        db=self.db()
        group=proposals()[2:]
        db.run(PLANS[1],dict(targetId=1,newValue=10190))
        self.assertTrue(db.plan_resolution(group,1,preserve=PLANS)["selected"])
        r=db.resolve_ontology(group,1,preserve=PLANS)
        self.assertIn("solvency",r["withheld"])
        self.assertNotIn("lower",chosen(r))
        self.assertEqual(r["selected"],["liquidity"])
        with self.assertRaises(DBError):
            db.resolve_ontology(group,1,preserve=PLANS)

    def test_prior_hard_law_limits_expansion(self):
        m=deepcopy(model)
        m["invariants"]["available"]["assert"]="balance - held >= 155"
        with Database(ontology=m) as db:
            db.seed(rows)
            r=db.resolve_ontology(proposals()[:2],1,preserve=PLANS)
            self.assertEqual(chosen(r),dict(available=155))
            self.assertEqual(db.transact("pay","probe",1,2,5836)["status"],"rejected")

    def test_invalid_plans_never_publish(self):
        db=self.db()
        for bad in ([],["pay","pay"],["unknown"],"pay",["edit_Account_balance"],[3]):
            with self.assertRaises(DBError):
                db.resolve_ontology(proposals(),1,preserve=bad)
        self.assertEqual(db.describe()["revision"],1)

    def test_native_buffer_published_at_drain_and_old_rejection_tag_survives(self):
        db=self.db(True)
        store=db._native
        packet=store.pack([dict(request_id="prior",source=1,destination=2,amount=5991)])
        guard=store.guard
        entered,drain=threading.Event(),threading.Event()
        apply,sync=store.lib.vdb_apply,store.sync
        def wait(*args):
            entered.set()
            self.assertTrue(drain.wait(20))
            return apply(*args)
        def mark(*args):
            drain.set()
            return sync(*args)
        with patch.object(store.lib,"vdb_apply",wait),patch.object(store,"sync",mark),ThreadPoolExecutor(1) as pool:
            job=pool.submit(store.apply,db,packet)
            self.assertTrue(entered.wait(20))
            result=db.resolve_ontology(proposals()[:2],1,preserve=PLANS)
            self.assertTrue(result["applied"])
            self.assertEqual(store.unpack(packet,job.result())["results"][0]["condition"],guard)
        self.assertNotEqual(store.guard,guard)
        self.assertEqual(store.tx.buffer,120)
        batch=[dict(request_id=str(i),source=1,destination=2,amount=x)
               for i,x in enumerate([4000,1871,1870,1])]
        self.assertEqual([r["status"] for r in db.transact_many("pay",batch)["results"]],
                         ["committed","rejected","committed","rejected"])
        self.assertEqual(db.transact("pay","0",1,2,4000)["status"],"replayed")
        self.assertEqual(db.audit("Account")["current_total"],10000)

    def test_file_roundtrip_and_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"db"
            with Database(ontology=model,path=path) as db:
                db.seed(rows)
                db.resolve_ontology(proposals()[:2],1,preserve=PLANS)
                db.transact("pay","first",1,2,5870)
            with Database(path=path) as db:
                self.assertEqual(db.audit("Account")["commits"],1)
                self.assertEqual(db.transact("pay","bad",1,2,1)["status"],"rejected")
                self.assertIn("available",db.ontology_history()[-1]["objectives"])

    def test_cli(self):
        commands=[dict(op="seed",data=rows),dict(op="resolve_ontology",expected_version=1,
                     proposals=proposals()[:2],preserve=["pay"])]
        output=subprocess.check_output([sys.executable,"-B","-m","vdb","--ontology","examples/ontology.json"],
                                      input="\n".join(map(json.dumps,commands)).encode(),cwd=ROOT)
        r=json.loads(output.splitlines()[-1])["value"]
        self.assertEqual(chosen(r),dict(available=120))
