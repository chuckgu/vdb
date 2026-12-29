import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from examples.context_graph import actor, model, scenarios, seed
from vdb import Database, DBError
from vdb.intent import Contract


def rules(db):
    return db.ontology_plan()["source"]["workflow"]["context"]


class ContextGraphTests(unittest.TestCase):
    def db(self):
        db = Database(ontology=model)
        self.addCleanup(db.close)
        return db

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as exc:
            fn(*args, **kwargs)
        self.assertEqual(exc.exception.error["code"], code)

    def test_new_policy_negative_lookup_and_transitive_invalidation(self):
        db = self.db()
        seed(db)
        db.prepare_request("sales","이번 달 배송 매출",[10,20],context=actor("kim","pricing"))
        db.prepare_request("stock","상품별 재고",context=actor("kim","allocation"))
        before = db.run("stock")
        db.run("sales")
        graph = db.proof_graph()["context"]
        self.assertIn("answer:cohortRevenue",graph["nodes"]["decision:sales"]["premises"])
        self.assertIn("lookup:market:analysis:매출",graph["nodes"]["answer:cohortRevenue"]["premises"])
        obj = db._plans["stock"]
        prior = db.audit_workflow()
        with patch.object(Contract,"verify",side_effect=AssertionError("unexpected reproof")):
            result = db.update_context(scenarios()["newPolicy"],1)
            self.assertEqual(result["answers"],["cohortRevenue"])
            self.assertEqual(result["plans"],["sales"])
            self.assertIs(db._plans["stock"],obj)
            self.assertEqual(db.run("stock"),before)
            self.assertNotIn("sales", db._results)
            self.error("source",db.run,"sales")
        self.assertEqual(prior,db.audit_workflow())
        self.assertEqual(db.resolve_request("이번 달 배송 매출",[10,20],context=actor("kim","pricing"))["status"],
                         "clarify")
        self.assertEqual(db.proof_graph()["context"]["last"]["plans"],["sales"])

    def test_report_reproof_and_plan_replacement(self):
        db = self.db()
        seed(db)
        ctx = actor("kim",report="orderCohort")
        db.prepare_request("orders","이번 달 고객별 매출",[10,20],context=ctx)
        db.prepare_request("other","결제액",context=actor("kim",report="grossPayments"))
        obj = db._workflow.context.proofs["grossPayments"]
        self.assertEqual(sum(r["value"] for r in db.run("orders")["rows"]),780)
        update = db.update_context(scenarios()["report"],1)
        self.assertEqual(update["plans"],["orders"])
        self.assertEqual(update["rechecked_reports"],["orderCohort"])
        self.assertIs(obj, db._workflow.context.proofs["grossPayments"])
        self.assertFalse(update["answers"])
        db.prepare_request("orders","이번 달 고객별 매출",[10,20],context=ctx)
        self.assertEqual(sum(r["value"] for r in db.run("orders")["rows"]),870)
        metadata = rules(db)["reports"]["orderCohort"]
        metadata["valid"] = [1,40]
        result = db.update_context({"reports":{"orderCohort":metadata}},2)
        self.assertFalse(result["rechecked_reports"])
        self.assertEqual(result["plans"],["orders"])
        self.assertEqual(db.resolve_request("이번 달 고객별 매출",[10,20],context=ctx)["status"],"blocked")

    def test_user_and_role_change_precise_in_different_topics(self):
        db = self.db()
        db.prepare_request("a","이번 달 배송 매출",[10,20],context=actor("sora"))
        db.prepare_request("b","상품별 재고",context=actor("kim","allocation"))
        db.prepare_request("c","고객 10 상품 3 결제액",context=actor("kim","close"))
        self.assertEqual(db.update_context(scenarios()["assignment"],1)["plans"],["a"])
        self.assertEqual(db.resolve_request("이번 달 배송 매출",[10,20],context=actor("sora"))["intent"]["goal"],
                         "shippedByOrderDay")
        result = db.update_context(scenarios()["role"],2)
        self.assertEqual(result["plans"],["b"])
        self.assertEqual(result["answers"],["reviewStock"])
        self.assertEqual(db.describe()["plans"],["c"])
        self.assertEqual(db.resolve_request("상품별 재고",context=actor("kim","allocation"))["intent"]["goal"],
                         "stockOnHand")

    def test_policy_move_old_new_scope_wildcard_and_validity(self):
        db = self.db()
        db.prepare_request("a","결제액",context=actor("outside"))
        db.prepare_request("b","결제액",context=actor("jun"))
        db.prepare_request("c","결제액",context=actor("min"))
        p = rules(db)["policies"]["northPayments"]
        p.update(organization="market",roles=["cashier"],goals=["paymentNet"])
        u = db.update_context({"policies":{"northPayments":p}},1)
        self.assertEqual(u["plans"],["a","b"])
        self.assertEqual(db.resolve_request("결제액",context=actor("outside"))["status"],"clarify")
        self.assertEqual(db.resolve_request("결제액",context=actor("jun"))["intent"]["goal"],"paymentNet")
        p.update(valid=[50,60],roles=[])
        u = db.update_context({"policies":{"northPayments":p}},2)
        self.assertEqual((u["plans"],u["answers"]),([],[]))
        p["valid"] = [40,60]
        u = db.update_context({"policies":{"northPayments":p}},3)
        self.assertEqual(u["plans"],["c"])
        self.assertEqual(u["answers"],["dailyCash","reviewCash"])
        db.prepare_request("d","결제액",context=actor("yeon"))
        self.assertEqual(db.update_context({"policies":{"northPayments":None}},4)["plans"],["d"])

    def test_role_change_removes_only_owner_and_no_resurrection(self):
        db = self.db()
        original = rules(db)["users"]["kim"]
        other = actor("yeon","allocation")
        a = db.resolve_request("상품별 재고",context=other)["choices"][0]["answer"]
        db.record_request("other","상품별 재고",other,55,answer=a,reuse=True)
        r = db.update_context({"users":{"kim":dict(original,roles=["review"])}},1)
        self.assertEqual(len(r["answers"]),7)
        db.update_context({"users":{"kim":original}},2)
        self.assertEqual(db.resolve_request("상품별 재고",context=actor("kim","allocation"))["status"],"clarify")
        self.assertEqual(db.resolve_request("상품별 재고",context=other)["reason"],"context")

    def test_respond_after_unrelated_edit_and_reject_changed_evidence(self):
        db = self.db()
        user = actor("yeon")
        q = db.resolve_request("재고",context=user)
        answer = q["choices"][0]["answer"]
        db.update_context(scenarios()["policy"],1)
        self.assertEqual(db.resolve_request("재고",context=user,answer=answer)["reason"],"confirmed")
        role = rules(db)["roles"]["analysis"]
        changed = deepcopy(role)
        changed["defaults"]["재고"] = ["stockOnHand","freeStock"]
        db.update_context({"roles":{"analysis":changed}},2)
        self.error("answer",db.resolve_request,"재고",context=user,answer=answer)
        db.update_context({"roles":{"analysis":role}},3)
        self.error("answer",db.resolve_request,"재고",context=user,answer=answer)

    def test_record_and_forget_invalidate_consumers(self):
        db = self.db()
        ctx = actor("yeon")
        a = db.resolve_request("결제액",context=ctx)["choices"][0]["answer"]
        db.prepare_request("approved","결제액",context=ctx,answer=a)
        db.prepare_request("unrelated","주문 수",context=ctx,
                           answer=db.resolve_request("주문 수",context=ctx)["choices"][0]["answer"])
        db.record_request("cash","결제액",ctx,50,answer=a,reuse=True)
        self.assertEqual(db.describe()["plans"],["unrelated"])
        db.prepare_request("next","결제 금액",context=ctx)
        self.assertIn("answer:cash",db.proof_graph()["context"]["nodes"]["decision:next"]["premises"])
        db.forget_request("cash","yeon")
        self.assertEqual(db.describe()["plans"],["unrelated"])
        self.assertNotIn("answer:cash",db.proof_graph()["context"]["nodes"])

    def test_atomic_preview_rejection_and_storage_failure(self):
        db = self.db()
        db.prepare_request("s","매출",context=actor("min"))
        before, graph = rules(db), db.proof_graph()
        update = scenarios()["policy"]
        preview = db.update_context(update,1,dry_run=True)
        self.assertEqual(preview["plans"],["s"])
        self.error("stale",db.update_context,update,2)
        self.error("invalid",db.update_context,{"history":{}},1)
        self.error("context",db.update_context,{"roles":{"finance":None}},1)
        self.error("context",db.update_context,{"users":{"min":dict(organization="north",roles=["analysis"])}},1)
        bad = scenarios()["report"]
        bad["reports"]["orderCohort"]["query"]["where"][-1] = "shippedDay <= 20"
        self.error("intent_mismatch",db.update_context,update|bad,1)
        with patch.object(db,"_persist",side_effect=OSError("full")):
            with self.assertRaises(OSError):
                db.update_context(update,1)
        self.assertEqual((rules(db),db.proof_graph()),(before,graph))
        self.assertEqual(db.describe()["plans"],["s"])
        self.assertEqual(db.update_context({},1)["status"],"unchanged")
        self.assertEqual(db.update_context(update,1)["plans"],preview["plans"])

    def test_jsonld_and_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"store"
            with Database(path=path,ontology=model) as db:
                db.update_context(scenarios()["newPolicy"],1)
                db.prepare_request("stock","상품별 재고",context=actor("kim","allocation"))
                entries = db.proof_graph("jsonld")["@graph"]
                ids = {e["@id"] for e in entries if "@id" in e}
                self.assertTrue(any(e.get("name")=="decision:stock" for e in entries))
                self.assertTrue(all(parent["@id"] in ids for e in entries for parent in e.get("dependsOn",[])))
            tasks = [dict(op="proof_graph"),dict(op="update_context",changes=scenarios()["report"],expected_version=2)]
            text = subprocess.check_output([sys.executable,"-B","-m","vdb","--file",str(path)],
                  text=True,input="".join(json.dumps(t)+"\n" for t in tasks),cwd=Path(__file__).parents[1])
            first,second = [json.loads(line)["value"] for line in text.splitlines()]
            self.assertEqual(first["context"]["revision"],2)
            self.assertNotIn("plan:stock",first["context"]["nodes"])
            self.assertEqual(second["revision"],3)
            with Database(path=path) as db:
                self.assertEqual(db.resolve_request("상품별 재고",context=actor("kim","allocation"))["reason"],"context")
                self.assertEqual(db.resolve_request("이번 달 배송 매출",[10,20],context=actor("kim","pricing"))["status"],
                                 "clarify")
                self.assertEqual(db.proof_graph()["context"]["revision"],3)

    def test_removing_user_does_not_revalidate_orphaned_observations(self):
        db = self.db()
        self.assertIn("observation:oneOff", db.proof_graph()["context"]["nodes"])
        u = db.update_context({"users":{"kim":None}},1)
        self.assertIn("observation:oneOff",u["invalidated"])
        with Database(ontology=db.ontology_plan()["source"]) as restored:
            self.assertEqual(restored.proof_graph()["context"]["revision"],2)
            self.error("context",restored.resolve_request,"재고",context=actor("kim"))

    def test_serialized_writers_one_wins(self):
        db = self.db()
        def apply(change):
            try:
                return db.update_context(change,1)["status"]
            except DBError as exc:
                return exc.error["code"]
        changes = scenarios()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(apply,[changes["role"],changes["policy"]])),["published","stale"])
        self.assertEqual(db.proof_graph()["context"]["revision"],2)

    def test_full_control_and_noop(self):
        db = self.db()
        db.prepare_request("r","주문 건수",context=actor("woori"))
        self.assertEqual(db.update_context({"policies":rules(db)["policies"]},1)["revision"],1)
        u = db.update_context(scenarios()["report"],1,mode="full")
        self.assertEqual((len(u["answers"]),len(u["rechecked_reports"]),len(u["plans"])),(7,6,1))
        self.assertEqual(db.resolve_request("상품별 재고",context=actor("kim","allocation"))["status"],"clarify")
        self.assertEqual(len(db.proof_graph()["context"]["nodes"]),6)


if __name__ == "__main__":
    unittest.main()
