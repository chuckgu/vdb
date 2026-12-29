import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import z3
from examples.commerce import model as original
from examples.intent import model, refunds, sales, seed, wrong_day
from vdb import Database, DBError


class IntentTests(unittest.TestCase):
    def db(self):
        db = Database(ontology=model)
        self.addCleanup(db.close)
        return db

    def test_no_row_reads_or_live_solver(self):
        db = self.db()
        with patch.object(db,"_data",None):
            report = db.prepare_intent("p",refunds)
            self.assertEqual(report["proof"]["joins"],2)
            self.assertEqual(len(report["query"]["join"]),2)
            self.assertEqual(db.plan_intent(sales,wrong_day)["status"],"rejected")
        seed(db)
        with patch("z3.SolverFor",side_effect=AssertionError("solver on read")):
            values=db.run("p")["rows"]
            self.assertEqual(sum(r["value"] for r in values),390)
            self.assertEqual(len(values),4)

    def test_previous_missed_case_and_plan_isolation(self):
        with Database(ontology=original) as db:
            i={"goal":"shippedRevenue"}
            candidate={"from":"Order","sum":{"gross":"total"}}
            result=db.plan_intent(i,candidate)
            self.assertNotEqual(result["error"]["counterexample"]["Order.status"],3)
            self.assertEqual(result["error"]["condition"],"extra_rows")
            with self.assertRaises(DBError) as e:
                db.prepare_intent("p",i,candidate)
            self.assertEqual(e.exception.error["code"],"intent_rejected")
            self.assertNotIn("p",db.describe()["plans"])
            report=db.prepare_intent("p",i,result["generated"])
            report["query"]["where"].clear()
            result["generated"]["where"].clear()
            i.clear()
            self.assertEqual(db.explain("p")["business"]["intent"]["query"]["where"],["status == 3"])

    def test_double_implication_and_rewrites(self):
        db=self.db()
        good={"from":"Order","group_by":["customer"],"sum":{"gross":"total + qty - qty"},
              "where":["status > 2","status < 4","shippedDay > 9","shippedDay <= 19","qty > 0"]}
        self.assertEqual(db.plan_intent(sales,good)["error"]["code"],"unit")
        good["sum"]["gross"]="total + total - total"
        db.prepare_intent("mine",sales,good)
        db.prepare_intent("generated",sales)
        seed(db)
        self.assertEqual(db.run("mine"),db.run("generated"))
        for condition,test in [("missing_rows",dict(where=good["where"]+["customer != 10"])),
                               ("extra_rows",dict(where=["status == 3"])),
                               ("dimension",dict(group_by=["item"])),
                               ("grain",dict(group_by=[])),
                               ("contribution",dict(sum={"gross":"total + 1"})),
                               ("projection",dict(select={"x":"customer","y":"gross - 1"})),
                               ("having",dict(having=["gross > 200"]))]:
            result=db.plan_intent(sales,good|test)
            self.assertEqual(result["error"]["condition"],condition,result)
        self.assertEqual(db.plan_intent(sales,dict(good,having=["gross > 0"]))["status"],"proved")

    def test_day_boundaries_snapshot_refresh_and_scope(self):
        db=self.db()
        db.prepare_intent("part",dict(sales,scope={"product":1}))
        db.prepare_intent("empty",dict(sales,period=[55,60]))
        db.prepare_intent("units",dict(goal="unitSales",period=[10,20]))
        seed(db)
        self.assertEqual(db.run("part")["rows"],[{"buyer":10,"value":200},{"buyer":20,"value":390}])
        self.assertEqual(db.run("empty")["rows"],[])
        self.assertEqual(db.run("units")["rows"],[{"value":7}])
        db.run_action("ship",dict(oid=14,sku=1,sid=999,day=55))
        self.assertEqual(db.run("empty")["rows"],[{"buyer":30,"value":330}])
        self.assertEqual(db.run("units")["rows"],[{"value":7}])

    def test_reverse_syntax_total_join_and_optional_child(self):
        db=self.db()
        reordered={"from":"Order","join":[
            {"from":"Payment","as":"p","left":"id","right":"bill"},
            {"from":"Refund","as":"r","left":"p_id","right":"charge"}],
            "where":["r_postedDay >= 10","r_postedDay < 20"],"group_by":["customer","item"],
            "sum":{"refund":"r_amount"}}
        db.prepare_intent("custom",refunds,reordered)
        db.prepare_intent("auto",refunds)
        seed(db)
        self.assertCountEqual(db.run("custom")["rows"],db.run("auto")["rows"])
        q={"from":"Order","join":[{"from":"Payment","as":"p","left":"id","right":"bill"}],
           "count":"n"}
        result=db.plan_intent({"goal":"ordersPlaced"},q)
        self.assertEqual(result["status"],"rejected")
        self.assertEqual(result["error"]["condition"],"missing_join")
        via_bill={"from":"Order","join":q["join"],"where":["status == 3"],"sum":{"money":"p_amount"}}
        result=db.prepare_intent("withPayment",{"goal":"shippedRevenue"},via_bill)
        self.assertEqual(result["proof"]["reused"],["paymentsByOrder"])
        self.assertEqual(db.run("withPayment")["rows"],[{"value":1100}])
        partial={"from":"Payment","join":[{"from":"Refund","as":"r","left":"id","right":"charge"}],
                 "sum":{"net":"r_amount"}}
        self.assertEqual(db.plan_intent({"goal":"paymentNet"},partial)["status"],"unproved")
        bad={"from":"Payment","join":[{"from":"Refund","as":"r","left":"id","right":"charge"}],
             "sum":{"net":"amount - refunded"}}
        self.assertEqual(db.plan_intent({"goal":"paymentNet"},bad)["error"]["code"],"fanout")

    def test_untrusted_shapes_and_vacuous_proof(self):
        db=self.db()
        for candidate in (dict(sales,period=[11,10]),dict(sales,period=[1,True]),
                          dict(sales,by=["amount"]),dict(sales,by=["buyer","buyer"]),
                          dict(sales,scope={"buyer":False}),dict(sales,scope={"buyer":0}),
                          dict(sales,scope={"unknown":42}),dict(goal="freeStock",period=[1,2]),
                          dict(goal="unknown"),dict(sales,where=["1 == 1"])):
            with self.assertRaises(DBError):
                db.plan_intent(candidate)
        q=db.plan_intent(sales)["query"]
        for candidate in (dict(q,where=["status == 10"]),dict(q,requires=["value > 5"]),
                          dict(q,params={"limit":"OrderId"}),dict(q,where=["__import__('sys')"]),
                          {"from":"Order","set":{"total":"0"}}):
            self.assertNotEqual(db.plan_intent(sales,candidate)["status"],"proved")
        with patch("z3.Solver.check",return_value=z3.unknown):
            with self.assertRaises(DBError):
                db.prepare_intent("unknown",sales)
        self.assertNotIn("unknown",db.describe()["plans"])

    def test_count_and_arithmetic(self):
        db=self.db()
        for goal in ("freeStock","ordersPlaced","paymentNet"):
            db.prepare_intent(goal,dict(goal=goal))
        seed(db)
        self.assertEqual(db.run("ordersPlaced")["rows"],[dict(value=16)])
        for k,t,a,b in [("freeStock","Stock","onHand","reserved"),("paymentNet","Payment","amount","refunded")]:
            self.assertEqual(db.run(k)["rows"][0]["value"],sum(r[a]-r[b] for r in db.records(t)))
        good={"from":"Payment","sum":{"net":"-refunded + amount"}}
        self.assertEqual(db.plan_intent(dict(goal="paymentNet"),good)["status"],"proved")
        split={"from":"Payment","sum":{"a":"amount","b":"refunded"},"select":{"net":"a - b"}}
        db.prepare_intent("split",dict(goal="paymentNet"),split)
        self.assertEqual(db.run("split"),db.run("paymentNet"))
        split["select"]["net"]="a + b"
        self.assertEqual(db.plan_intent(dict(goal="paymentNet"),split)["status"],"rejected")
        split["select"]["net"]="a - b + 1"
        self.assertEqual(db.plan_intent(dict(goal="paymentNet"),split)["status"],"unproved")

    def test_group_equality_rewrite_and_boundaries(self):
        db=self.db()
        q={"from":"Order","where":["status == 3"],"sum":{"units":"qty"}}
        r=db.prepare_intent("units",dict(goal="unitSales"),q)
        self.assertEqual(r["proof"]["reused"],["shipmentsByOrder"])
        self.assertEqual(db.plan_intent(dict(goal="unitSales"),dict(q,where=[]))["status"],"rejected")
        self.assertEqual(db.plan_intent(dict(goal="unitSales",period=[10,20]),q)["status"],"unproved")
        # Payment.refunded may be zero even if Refund is empty.
        wrong={"from":"Payment","sum":{"x":"refunded"}}
        self.assertEqual(db.plan_intent(dict(goal="refundVolume"),wrong)["status"],"unproved")
        seed(db)
        self.assertEqual(db.run("units")["rows"],[{"value":9}])

    def test_custom_domain_and_bad_paths(self):
        book=dict(concepts={"Branch":{},"Loan":{"days":{"unit":"Days","min":0}}},
                  relations={"office":{"kind":"many_to_one","from":"Loan","to":"Branch"}},
                  invariants={},workflow=dict(bootstrap={"Branch":[],"Loan":[]},actions={},
                  goals={"overdue":{"from":"Loan","terms":{"delay":"days","branch":"office.id"},
                          "count":True,"where":["delay > 0"],"dimensions":["branch"]}}))
        with Database(ontology=book) as db:
            db.seed(dict(Branch=[dict(id=1)],Loan=[dict(id=k,office=1,days=k-1) for k in (1,2,3)]))
            db.prepare_intent("late",dict(goal="overdue",by=["branch"]))
            self.assertEqual(db.run("late")["rows"],[dict(branch=1,value=2)])
        for broken in (dict(dimensions=["missing"]),dict(terms={"delay":"office.notAColumn"}),
                       dict(where=["delay < 0"]),dict(sum="delay")):
            invalid=deepcopy(book)
            invalid["workflow"]["goals"]["overdue"].update(broken)
            with self.assertRaises(DBError):
                Database(ontology=invalid)

    def test_reopen_and_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"store"
            with Database(path=path,ontology=model) as db:
                seed(db)
            with Database(path=path) as db:
                db.prepare_intent("p",sales)
                self.assertEqual(sum(x["value"] for x in db.run("p")["rows"]),870)
            tasks=[dict(op="plan_intent",intent=sales,candidate=wrong_day),
                   dict(op="prepare_intent",plan="p",intent=sales),dict(op="run",plan="p")]
            out=subprocess.check_output([sys.executable,"-B","-m","vdb","--file",str(path)],
                text=True,input="".join(json.dumps(t)+"\n" for t in tasks),cwd=Path(__file__).parents[1])
            rows=[json.loads(t)["value"] for t in out.splitlines()]
            self.assertEqual([rows[0]["status"],rows[1]["status"],rows[2]["count"]],["rejected","proved",3])


if __name__=="__main__":
    unittest.main()
