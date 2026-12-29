from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from examples.ambiguity import model as previous
from examples.context import actor, model, seed
from vdb import Database, DBError


def rules(doc):
    return doc["workflow"]["context"]


def reply(preview, goal):
    return next(c["answer"] for c in preview["choices"] if c["answer"]["goal"] == goal)


class ContextTests(unittest.TestCase):
    def db(self, doc=model):
        db = Database(ontology=doc)
        self.addCleanup(db.close)
        return db

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as exc:
            fn(*args, **kwargs)
        self.assertEqual(exc.exception.error["code"], code)

    def test_four_effective_goals_no_storage_access(self):
        db = self.db()
        text = "이번 달 고객별 매출"
        inputs = [actor("sora"), actor("kim",report="orderCohort"), actor("jun"), actor("min")]
        with patch.object(db, "_data", None), patch.object(Database, "run", side_effect=AssertionError):
            records = [db.prepare_request("p"+str(i), text, [10,20], context=ctx)
                       for i,ctx in enumerate(inputs)]
            self.assertEqual([r["intent"]["goal"] for r in records],
                             ["shippedSales","shippedByOrderDay","paymentGross","paymentNet"])
            self.assertTrue(all(r["reason"] == "context" for r in records))
            self.assertEqual(len(records[1]["context"]["evidence"][0]["proof"]["checks"]), 7)
            self.assertEqual(db.explain("p1")["business"]["context"], records[1]["context"])
            plain = db.resolve_request(text, [10,20], context=actor("yeon"))
            self.assertEqual(len(plain["choices"]), 4)
        seed(db)
        self.assertEqual([sum(r["value"] for r in db.run("p"+str(i))["rows"]) for i in range(4)],
                         [870, 780, 1670, 1300])

    def test_default_intersection_and_explicit_override(self):
        db = self.db()
        narrowed = db.resolve_request("매출액", context=actor("park"))
        self.assertEqual(narrowed["classes"], [["paymentGross"],["paymentNet"]])
        r = db.resolve_request("매출", context=actor("min"))
        self.assertEqual(r["intent"]["goal"], "paymentNet")
        self.assertEqual([f["kind"] for f in r["context"]["evidence"]], ["role","policy"])
        explicit = db.resolve_request("주문일 기준 매출", context=actor("min"))
        self.assertEqual(explicit["intent"]["goal"], "shippedByOrderDay")
        self.assertEqual(explicit["context"]["fallback"], "conflicting_defaults")
        blocked = db.resolve_request("접수 주문 건수", context=actor("woori"))
        self.assertEqual(blocked["status"], "blocked")
        self.error("unresolved", db.prepare_request, "p", "접수 주문 건수", context=actor("woori"))
        self.assertFalse(db._plans)

    def test_basis_and_mandatory_report_clash(self):
        db = self.db()
        ctx = actor("woori", report="grossPayments")
        r = db.resolve_request("결제 금액", context=ctx)
        self.assertEqual(r["context"]["blocked"], "incompatible_requirements")
        self.assertNotIn("query", r)
        self.error("answer", db.resolve_request, "결제액", context=ctx, answer={})
        ctx = actor("kim", report="orderCohort")
        for t,month in (("고객별 매출",None), ("이번 달 매출",[10,20]),
                        ("이번 달 고객별 매출",[10,21]), ("이번 달 상품 1 고객별 매출",[10,20])):
            self.assertEqual(db.resolve_request(t,month,context=ctx)["context"]["blocked"],"report_scope")
        r = db.resolve_request("결제액", context=actor("kim",day=90,report="grossPayments"))
        self.assertEqual(r["context"]["blocked"],"expired_report")

    def test_time_active_and_cross_organization(self):
        db = self.db()
        self.assertEqual(db.resolve_request("결제액",context=actor("outside"))["intent"]["goal"],"paymentGross")
        self.assertEqual(db.resolve_request("결제액",context=actor("lee",day=39))["intent"]["goal"],"paymentGross")
        self.assertEqual(db.resolve_request("결제액",context=actor("lee",day=40))["status"],"clarify")
        self.error("context", db.resolve_request, "결제액", context=actor("outside",report="grossPayments"))
        self.error("context", db.resolve_request, "매출")
        self.error("context", db.resolve_request, "매출", context=actor("unknown"))
        self.error("context", db.resolve_request, "매출", context=actor("kim",day=True))
        self.error("invalid", db.resolve_request, "매출", context=dict(actor("kim"), roles=["cashier"]))
        self.error("context", self.db(previous).resolve_request, "매출", context=actor("kim"))

    def test_conflicting_defaults_require_reply(self):
        db = self.db()
        ctx = actor("dual")
        r = db.resolve_request("재고", context=ctx)
        self.assertEqual(r["status"], "clarify")
        self.assertEqual(r["context"]["fallback"], "conflicting_defaults")
        self.assertTrue(all(f["state"] == "conflict" for f in r["context"]["evidence"]))
        chosen = db.resolve_request("재고", answer=reply(r,"freeStock"),context=ctx)
        self.assertEqual(chosen["intent"]["goal"], "freeStock")

    def test_reuse_scope_and_no_memory_leak(self):
        db = self.db()
        ctx = actor("kim","allocation")
        r = db.resolve_request("상품별 재고량", context=ctx)
        self.assertEqual(r["intent"]["goal"], "freeStock")
        r["context"]["remaining"].clear()
        self.assertEqual(db.resolve_request("상품별 재고",context=ctx)["context"]["remaining"],["freeStock"])
        for other in (actor("yeon","allocation"), actor("kim","other")):
            result = db.resolve_request("상품별 재고", context=other)
            self.assertEqual(result["status"], "clarify")
            self.assertEqual(result["context"]["evidence"], [])
        for at in (31, 50):
            self.assertEqual(db.resolve_request("상품별 재고",context=dict(ctx,day=at))["status"],"clarify")
        self.assertEqual(db.resolve_request("상품 1 상품별 재고",context=ctx)["status"],"clarify")
        self.assertEqual(db.resolve_request("재고",context=ctx)["status"],"clarify")
        self.assertEqual(db.resolve_request("상품 1 일별 배송 매출",context=actor("kim","planning"))["status"],
                         "clarify")
        self.assertEqual(db.resolve_request("이번 달 배송 매출",[1,20],context=actor("kim","pricing"))["status"],
                         "clarify")

    def test_record_revoke_and_no_self_confirmation(self):
        db = self.db()
        ctx = actor("yeon","closing")
        t = "결제액"
        answer = reply(db.resolve_request(t,context=ctx), "paymentNet")
        self.error("unresolved",db.record_request,"a",t,ctx,50,reuse=True)
        self.error("context",db.record_request,"a",t,ctx,40,answer=answer,reuse=True)
        entry = db.record_request("a",t,ctx,50,answer=answer,reuse=True)
        entry["intent"]["goal"] = "paymentGross"
        self.assertEqual(db.resolve_request(t,context=ctx)["intent"]["goal"],"paymentNet")
        self.error("exists",db.record_request,"a",t,ctx,50)
        self.error("context",db.record_request,"b",t,ctx,51,reuse=True)
        self.error("context",db.forget_request,"a","kim")
        db.forget_request("a","yeon")
        self.assertEqual(db.resolve_request(t,context=ctx)["status"],"clarify")

    def test_changed_policy_or_definition_expires_a_decision(self):
        doc = deepcopy(model)
        rules(doc)["roles"]["analysis"]["defaults"]["주문 건수"] = ["ordersPlaced"]
        db = self.db(doc)
        r = db.resolve_request("상품별 재고",context=actor("kim","allocation"))
        self.assertEqual(r["status"], "clarify")
        self.assertEqual(r["context"]["evidence"][0]["state"], "changed_definition")
        doc = deepcopy(model)
        rules(doc)["policies"]["future"] = dict(organization="market", topic="재고",
            roles=["analysis"],valid=[41,55],mode="required",goals=["freeStock","stockOnHand"])
        db = self.db(doc)
        ctx = actor("yeon","pricing")
        ans = reply(db.resolve_request("재고",context=ctx),"stockOnHand")
        db.record_request("prior","재고",ctx,50,answer=ans,reuse=True)
        self.assertEqual(db.resolve_request("재고",context=ctx)["status"],"resolved")
        current = db.resolve_request("재고",context=dict(ctx,day=41))
        self.assertEqual(current["status"],"clarify")
        self.assertIn("changed_policy",[e["state"] for e in current["context"]["evidence"]])

    def test_tokens_bound_to_user_task_day_and_applicable_history(self):
        db = self.db()
        ctx = actor("yeon")
        a = reply(db.resolve_request("주문 수",context=ctx),"paidOrders")
        for other in (actor("kim"), actor("yeon","other"), dict(ctx,day=41)):
            self.error("answer", db.resolve_request, "주문 수", answer=a, context=other)
        db.forget_request("supportRefund","kim")
        self.assertEqual(db.resolve_request("주문 수",answer=a,context=ctx)["reason"],"confirmed")
        db.record_request("observation","주문 수",ctx,45,answer=a)
        self.error("answer", db.resolve_request, "주문 수", answer=a, context=ctx)

    def test_report_proof_and_invalid_declarations(self):
        bad = deepcopy(model)
        rules(bad)["reports"]["orderCohort"]["query"]["where"][-1] = "orderedDay <= 20"
        self.error("intent_mismatch", Database, ontology=bad)
        for key, value in (("roles", ["missing"]), ("valid",[1,1]), ("goals",["stockOnHand"])):
            bad = deepcopy(model)
            rules(bad)["policies"]["netRevenue"][key] = value
            self.error("context", Database, ontology=bad)
        bad = deepcopy(model)
        rules(bad)["users"]["outside"]["roles"] = ["finance"]
        self.error("context", Database, ontology=bad)
        bad = deepcopy(model)
        rules(bad)["history"]["reviewStock"]["intent"]["goal"] = "paymentGross"
        self.error("context", Database, ontology=bad)

    def test_independent_users_and_serialized_recording(self):
        db = self.db()
        def register(user, goal):
            ctx = actor(user,"pair")
            a = reply(db.resolve_request("결제액",context=ctx),goal)
            db.record_request("key"+user,"결제액",ctx,51,answer=a,reuse=True)
            return db.resolve_request("결제액",context=ctx)["intent"]["goal"]
        expected = ["paymentNet","paymentGross"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(register,["kim","yeon"],expected)), expected)

    def test_persistence_rollback_and_jsonl(self):
        ctx = actor("yeon","followup")
        t = "상품별 재고"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"context.db"
            with Database(ontology=model,path=path) as db:
                answer = reply(db.resolve_request(t,context=ctx),"stockOnHand")
                with patch.object(db,"_persist",side_effect=OSError):
                    with self.assertRaises(OSError):
                        db.record_request("backup",t,ctx,50,answer=answer,reuse=True)
                self.assertEqual(db.resolve_request(t,context=ctx)["status"], "clarify")
                db.record_request("saved",t,ctx,50,answer=answer,reuse=True)
                self.assertIn("saved",rules(db.ontology_plan()["source"])["history"])
                seed(db)
                with patch.object(db,"_persist",side_effect=OSError):
                    with self.assertRaises(OSError):
                        db.forget_request("saved","yeon")
                self.assertEqual(db.resolve_request(t,context=ctx)["status"],"resolved")
            tasks = [dict(op="resolve_request",text=t,context=ctx),
                     dict(op="forget_request",user="yeon",key="saved"),
                     dict(op="record_request",key="again",text=t,context=ctx,expires=50,
                          answer=answer,reuse=True)]
            out = subprocess.check_output([sys.executable,"-B","-m","vdb","--file",str(path)],
                text=True,input="".join(json.dumps(q)+"\n" for q in tasks),cwd=Path(__file__).parents[1])
            entries = [json.loads(line)["value"] for line in out.splitlines()]
            self.assertEqual(entries[0]["intent"]["goal"], "stockOnHand")
            with Database(path=path) as db:
                self.assertIn("again",rules(db.ontology_plan()["source"])["history"])
                self.assertEqual(db.resolve_request(t,context=ctx)["reason"], "context")
                db.audit_workflow()


if __name__ == "__main__":
    unittest.main()
