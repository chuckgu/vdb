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

from examples.commerce import candidate, model, opening, fanout, revenue
from vdb import Database,DBError


def order(oid=1,sku=1):
    return dict(oid=oid,sku=sku,cid=1,units=2,quote=100)


class WorkflowTests(unittest.TestCase):
    def db(self):
        db=Database(ontology=model)
        self.addCleanup(db.close)
        db.seed(opening(2,2))
        return db

    def error(self,code,fn,*args,**kwargs):
        with self.assertRaises(DBError) as c:
            fn(*args,**kwargs)
        self.assertEqual(c.exception.error["code"],code,c.exception.error)
        return c.exception.error

    def paid(self,db):
        db.run_action("place",order())
        db.run_action("reserve",dict(oid=1,sku=1))
        db.run_action("pay",dict(oid=1,pid=2,cash=100))

    def test_symbolic_mutations_and_equivalence(self):
        db=self.db()
        with patch.object(db,"_data",None):
            bad=candidate("ship")
            bad["where"][0]="Order_status >= 2"
            e=self.error("unsafe_action",db.prepare_action,"test","ship",bad)
            self.assertGreater(e["counterexample"]["Order_status"],2)
            bad=candidate("pay")
            bad["effects"]["Payment"]["set"]["amount"]="cash + 1"
            self.error("unsafe_action",db.prepare_action,"test","pay",bad)
            bad=candidate("reserve")
            bad["effects"]["Stock"]["set"]["reserved"]="Order_total"
            self.error("unit",db.prepare_action,"test","reserve",bad)
            bad=candidate("cancelPaid")
            bad["effects"].pop("Stock")
            self.error("write_set",db.prepare_action,"test","cancelPaid",bad)
            good=candidate("reserve")
            good["where"][-1]="Stock_reserved + Order_qty <= Stock_onHand"
            good["effects"]["Stock"]["set"]["reserved"]="Order_qty + Stock_reserved"
            result=db.prepare_action("test","reserve",good)
            self.assertIn("reservationsByItem",result["proved"])
            good["where"].clear()
            result["rows"].clear()
        db.run_action("place",order())
        db.run_action("test",dict(oid=1,sku=1))
        self.error("precondition",db.run_action,"test",dict(oid=1,sku=1))
        self.assertEqual(db.audit_workflow()["revision"],3)

    def test_ontology_must_itself_preserve_groups(self):
        for action,table,field,value in (("pay","Payment","amount","1"),
                ("reserve","Stock","reserved","Stock_reserved"),("ship","Shipment","qty","1"),
                ("refundPart","Refund","amount","1")):
            bad=deepcopy(model)
            bad["workflow"]["actions"][action]["effects"][table]["set"][field]=value
            self.error("group_invariant",Database,ontology=bad)
        bad=deepcopy(model)
        del bad["workflow"]["actions"]["reserve"]["requires"][-1]
        self.error("unsafe_action",Database,ontology=bad)

    def test_lifecycle_partial_refund_and_reference(self):
        db=self.db()
        self.paid(db)
        self.error("referenced",db.run_action,"deleteCustomer",dict(cid=1))
        self.error("precondition",db.run_action,"discard",dict(oid=1))
        db.run_action("cancelPaid",dict(oid=1,sku=1))
        db.run_action("refundPart",dict(oid=1,pid=2,rid=3,cash=40))
        self.error("precondition",db.run_action,"refundPart",dict(oid=1,pid=2,rid=4,cash=61))
        self.error("duplicate",db.run_action,"refundFinal",dict(oid=1,pid=2,rid=3,cash=60))
        db.run_action("refundFinal",dict(oid=1,pid=2,rid=4,cash=60))
        self.assertEqual(db.records("Payment")[0]["refunded"],100)
        self.assertEqual(db.records("Order")[0]["status"],6)
        db.prepare("total",{"from":"Refund","sum":{"refundVolume":"amount"}})
        self.assertEqual(db.run("total")["rows"],[dict(refundVolume=100)])
        self.assertEqual(db.audit_workflow()["revision"],7)
        self.error("precondition",db.run_action,"ship",dict(oid=1,sku=1,sid=1))
        db.run_action("place",order(2))
        db.run_action("discard",dict(oid=2))
        self.assertEqual(len(db.records("Order")),1)

    def test_query_semantics(self):
        db=self.db()
        with patch.object(db,"_data",None):
            risk=self.error("fanout",db.prepare,"unsafe",fanout)
            self.assertEqual(*risk["key_pairs"]["id"])
            self.assertNotEqual(*risk["key_pairs"]["r_id"])
            db.prepare("limited",dict(fanout,where=["r_id == 7"]))
            db.prepare("detail",dict(fanout,sum={"refunds":"r_amount"},group_by=["id"]))
            self.error("fanout",db.prepare,"expr",dict(fanout,sum={"net":"amount - r_amount"}))
            self.error("metric",db.prepare,"bad",dict(revenue,where=["status >= 3"]))
            self.error("metric",db.prepare,"rename",{"from":"Order","select":{"shippedRevenue":"total"}})
            db.prepare("good",dict(revenue,where=["status > 2","status < 4"]))
        self.paid(db)
        self.assertEqual(db.run("good")["count"],0)
        db.run_action("ship",dict(oid=1,sku=1,sid=1))
        self.assertEqual(db.run("good")["rows"],[dict(shippedRevenue=100)])
        self.assertEqual(db.records("Stock")[0]["sold"],2)

    def test_unique_reference_in_proof_and_live_index(self):
        paid={"from":"Order","join":[{"from":"Payment","as":"p","left":"id","right":"bill"}],
              "sum":{"cash":"total"}}
        with Database(ontology=model) as db:
            db.seed(opening())
            self.paid(db)
            db.prepare("paid",paid)
            self.assertEqual(db.run("paid")["rows"],[{"cash":100}])
        weak=deepcopy(model)
        del weak["workflow"]["unique"]
        with Database(ontology=weak) as db:
            db.seed(opening())
            self.error("fanout",db.prepare,"paid",paid)
        strong=deepcopy(model)
        strong["workflow"]["unique"]["Order"]=["customer"]
        with Database(ontology=strong) as db:
            db.seed(opening())
            db.run_action("place",order())
            self.error("duplicate",db.run_action,"place",order(2))
            db.run_action("discard",dict(oid=1))
            db.run_action("place",order(2))
            self.assertEqual(db.audit_workflow()["revision"],4)

    def test_protected_surfaces_and_version(self):
        db=self.db()
        self.error("sealed",db.ingest,"Customer",[{"id":5}])
        self.error("sealed",db.prepare,"hack",{"from":"Order","set":{"status":"3"}})
        self.error("sealed",db.prepare_transaction,"tx",{})
        self.error("sealed",db.certify,"fact","Stock","sold >= 0")
        self.error("sealed",db.evolve,model,1)
        self.error("stale",db.run_action,"place",order(),0)
        self.error("input",db.run_action,"place",dict(order(),units=True))
        self.error("missing",db.run_action,"place",order(sku=3))
        self.assertEqual(db.audit_workflow()["revision"],1)
        with Database(ontology=model) as fresh:
            data=opening()
            data["Order"]=[dict(id=1,qty=1,total=1,status=0,item=1,customer=1)]
            self.error("bootstrap",fresh.seed,data)
            fresh.seed(opening())

    def test_deliberately_colliding_checkouts(self):
        db=self.db()
        for i in range(1,9):
            db.run_action("place",order(i))
        op=db._workflow.plans["reserve"]
        evaluate=op.evaluate
        gate=threading.Barrier(8,timeout=10)
        def pause(*args):
            result=evaluate(*args)
            gate.wait()
            return result
        def attempt(i):
            try:
                return db.run_action("reserve",dict(oid=i,sku=1))["status"]
            except DBError as e:
                return e.error["code"]
        with patch.object(op,"evaluate",pause),ThreadPoolExecutor(8) as pool:
            self.assertCountEqual(pool.map(attempt,range(1,9)),["committed"]+["conflict"]*7)
        self.assertEqual(sum(x["status"] for x in db.records("Order")),1)
        self.assertEqual(db.audit_workflow()["revision"],10)

    def test_delete_race_detects_new_reverse_reference(self):
        db=self.db()
        op=db._workflow.plans["deleteCustomer"]
        evaluate=op.evaluate
        def interleave(*args):
            result=evaluate(*args)
            db.run_action("place",order())
            return result
        with patch.object(op,"evaluate",interleave):
            self.error("referenced",db.run_action,"deleteCustomer",dict(cid=1))
        self.assertEqual(db.audit_workflow()["revision"],2)

    def test_restart_rollback_and_corrupt_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"store"
            with Database(ontology=model,path=path) as db:
                db.seed(opening())
                self.paid(db)
                before=path.read_bytes()
                with patch("vdb.engine.os.replace",side_effect=OSError):
                    self.assertRaises(OSError,db.run_action,"ship",dict(oid=1,sku=1,sid=8))
                self.assertEqual(before,path.read_bytes())
                self.assertEqual(db.audit_workflow()["revision"],4)
            with Database(path=path) as db:
                self.error("referenced",db.run_action,"deleteCustomer",dict(cid=1))
                db.run_action("ship",dict(oid=1,sku=1,sid=8))
            image=json.loads(path.read_text())
            image["rows"]["Shipment"][0]["qty"]=3
            path.write_text(json.dumps(image))
            self.error("group_invariant",Database,path=path)

    def test_reuse_on_another_domain(self):
        m=dict(concepts={"Room":{"booked":{"unit":"Flag","min":0,"max":1}}},
               relations={},invariants={},workflow=dict(bootstrap={"Room":["booked == 0"]},
                actions={"book":{"params":{"room":"RoomId"},"rows":{"Room":"room"},
                   "requires":["Room_booked == 0"],"effects":{"Room":{"op":"update","set":{"booked":"1"}}}}}))
        with Database(ontology=m) as db:
            db.seed(dict(Room=[dict(id=1,booked=0)]))
            db.run_action("book",dict(room=1))
            self.error("precondition",db.run_action,"book",dict(room=1))

    def test_cli(self):
        tasks=[dict(op="seed",data=opening()),dict(op="prepare_action",plan="createOrder",
               action="place",candidate=candidate("place")),dict(op="run_action",plan="createOrder",
               args=order()),dict(op="audit_workflow")]
        out=subprocess.check_output([sys.executable,"-B","-m","vdb","--ontology","examples/commerce_ontology.json"],
            text=True,input="".join(json.dumps(t)+"\n" for t in tasks),cwd=Path(__file__).parents[1])
        self.assertTrue(all(json.loads(t)["ok"] for t in out.splitlines()),out)
