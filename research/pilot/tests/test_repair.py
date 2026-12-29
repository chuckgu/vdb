from copy import deepcopy
from itertools import combinations, product
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from examples.context_graph import actor, model, scenarios, seed
from examples.repair import basis
from vdb import Database, DBError
from vdb.intent import Contract
from vdb.repair import compare_choices


S, O, G = "shippedSales", "shippedByOrderDay", "paymentGross"


def stock_window():
    return {"policies": {"countStock": dict(organization="market",roles=["analysis"],
        topic="재고", goals=["stockOnHand"], mode="required",valid=[40,45])}}


def choose(db, ctx):
    q = db.resolve_request("이번 달 매출",[10,20],context=ctx)
    return next(c["answer"] for c in q["choices"] if c["answer"]["goal"] == S)


def history(db):
    return db.ontology_plan()["source"]["workflow"]["context"]["history"]


class ImplicationTests(unittest.TestCase):
    def test_all_subsets_and_preference_profiles(self):
        universe = ["a","b","c","d"]
        subsets = [set(q) for n in range(len(universe)+1) for q in combinations(universe,n)]
        profiles = [(h,p) for h in subsets for p in subsets if p <= h]

        def selected(q, profile):
            hard, preferred = profile
            allowed = q & hard
            return (allowed & preferred) or allowed

        for left,right in product(profiles,repeat=2):
            proof = compare_choices(universe,left,right)
            all_pairs = [(selected(q,left),selected(q,right)) for q in subsets]
            self.assertEqual(proof["old_implies_new"],all(a <= b for a,b in all_pairs))
            self.assertEqual(proof["new_implies_old"],all(b <= a for a,b in all_pairs))
            for key in ("lost_witness","gained_witness"):
                w = proof[key]
                if w:
                    self.assertEqual(sorted(selected(set(w["input"]),left)),w["before"])
                    self.assertEqual(sorted(selected(set(w["input"]),right)),w["after"])
                    self.assertNotEqual(w["before"],w["after"])

    def test_preference_is_not_a_hard_restriction(self):
        goals = [S,O,G]
        r = compare_choices(goals,(goals,[S]),(goals,[S,G]))
        self.assertEqual(r["relation"],"incomparable")
        self.assertEqual(r["lost_witness"]["input"],[O,G])
        self.assertEqual(r["gained_witness"]["input"],[S,G])


class RepairTests(unittest.TestCase):
    def db(self):
        db = Database(ontology=model)
        self.addCleanup(db.close)
        return db

    def test_weakening_preserves_only_approved_choice(self):
        db = self.db()
        ctx = actor("yeon","close",day=32)
        db.record_request("choice","이번 달 매출",ctx,55,[10,20],answer=choose(db,ctx),reuse=True)
        first = db.update_context(basis(S),1,mode="repair")
        self.assertEqual(first["repair"]["answers"]["choice"]["windows"],[[32,55]])
        for task in ("close","adHoc"):
            db.prepare_request(task,"이번 달 매출",[10,20],context=actor("yeon",task))
        original = db._plans["close"]
        r = db.update_context(basis(S,G),2,mode="repair")
        proof = next(x for x in r["repair"]["scopes"] if x["user"]=="yeon")
        self.assertEqual(proof["choices"]["relation"],"weakened")
        self.assertEqual(proof["required"]["gained"],[G])
        self.assertEqual(r["plans"],["adHoc"])
        self.assertIs(db._plans["close"],original)
        self.assertEqual(db.resolve_request("이번 달 매출",[10,20],context=actor("yeon","adHoc"))["status"],
                         "clarify")
        self.assertEqual(db.resolve_request("이번 달 매출",[11,20],context=actor("yeon","close"))["status"],
                         "clarify")
        db.forget_request("choice","yeon")
        self.assertNotIn("close",db._plans)

    def test_reuse_without_solver_and_relink_on_next_edit(self):
        db = self.db()
        ctx = actor("kim","pricing")
        db.prepare_request("sales","이번 달 배송 매출",[10,20],context=ctx)
        seed(db)
        before = db.run("sales")
        change = scenarios()["newPolicy"]
        with patch.object(Contract,"verify",side_effect=AssertionError("reproof")):
            u = db.update_context(change,1,mode="repair")
            self.assertFalse(u["plans"] or u["answers"])
            self.assertEqual(u["repair"]["answers"]["cohortRevenue"]["windows"],[[32,50]])
            self.assertEqual(db.run("sales"),before)
        nodes = db.proof_graph()["context"]["nodes"]
        for key in ("answer:cohortRevenue","decision:sales"):
            self.assertIn("policy:dispatchBasis",nodes[key]["premises"])
        self.assertIn("answer:cohortRevenue",nodes["decision:sales"]["premises"])
        change["policies"]["dispatchBasis"].update(mode="required",goals=[S])
        u = db.update_context(change,2,mode="repair")
        self.assertEqual(u["plans"],["sales"])
        self.assertNotIn("sales",db._results)
        self.assertEqual(u["repair"]["answers"]["cohortRevenue"]["windows"],[[32,40]])
        self.assertEqual(db.resolve_request("이번 달 배송 매출",[10,20],context=ctx)["intent"]["goal"],S)

    def test_partial_approval_no_resurrection_or_expiry_extension(self):
        db = self.db()
        def stock(at):
            r = db.resolve_request("상품별 재고",context=actor("kim","allocation",at))
            return r["intent"]["goal"] if r["status"] == "resolved" else r["status"]
        u = db.update_context(stock_window(),1,mode="repair")
        span = [[32,40],[45,50]]
        self.assertEqual(u["repair"]["answers"]["reviewStock"]["windows"],span)
        self.assertEqual([stock(i) for i in (31,32,39,40,44,45,49,50)],
              ["clarify","freeStock","freeStock","stockOnHand","stockOnHand","freeStock","freeStock","clarify"])
        db.update_context({"policies":{"countStock":None}},2,mode="repair")
        self.assertEqual(history(db)["reviewStock"]["windows"],span)
        self.assertEqual(stock(42),"clarify")
        self.assertEqual(stock(46),"freeStock")

    def test_cold_cache_derive_only_new_link_then_reuse_it(self):
        db = self.db()
        ctx = actor("yeon")
        db.update_context(basis(S),1,mode="repair")
        db.prepare_request("total","배송 매출",context=ctx)
        original = db._plans["total"]
        db._workflow.language.cache.clear()
        calls = []
        verify = Contract.verify
        def counted(contract, query, plan):
            calls.append(plan)
            return verify(contract,query,plan)
        with patch.object(Contract,"verify",counted):
            u = db.update_context(basis(S,O),2,mode="repair")
            self.assertEqual(u["repair"]["plans"]["total"]["derived"],[O])
            self.assertEqual(u["repair"]["plans"]["total"]["reused"],[S])
            db.update_context(basis(O),3,mode="repair")
            self.assertEqual(original.business["intent"]["request"]["goal"],O)
            db.update_context(basis(S,O),4,mode="repair")
        self.assertEqual(calls,[original])
        self.assertIs(db._plans["total"],original)
        self.assertEqual(original.business["intent"]["request"]["goal"],S)

    def test_all_time_equality_cannot_cover_day_or_period(self):
        db = self.db()
        ctx = actor("yeon")
        db.update_context(basis(S),1,mode="repair")
        for label,text in (("daily","일별 배송 매출"),("monthly","이번 달 배송 매출")):
            db.prepare_request(label,text,[10,20] if label=="monthly" else None,context=ctx)
        db._workflow.language.cache.clear()
        # This is the right pair but the wrong query grain for both plans.
        db.resolve_request("배송 매출",context=actor("yeon",day=34))
        u = db.update_context(basis(S,O),2,mode="repair")
        self.assertEqual(u["plans"],["daily","monthly"])
        self.assertEqual(db.resolve_request("일별 배송 매출",context=ctx)["status"],"clarify")
        self.assertEqual(db.resolve_request("이번 달 배송 매출",[10,20],context=ctx)["status"],"clarify")

    def test_unknown_never_authorizes_a_new_branch(self):
        db = self.db()
        db.update_context(basis(S),1,mode="repair")
        db.prepare_request("a","배송 매출",context=actor("yeon"))
        db._workflow.language.cache.clear()
        with patch.object(Contract,"verify",side_effect=DBError("unproved","timeout")):
            u = db.update_context(basis(S,O),2,mode="repair")
        self.assertEqual(u["plans"],["a"])
        self.assertEqual(u["repair"]["plans"]["a"]["error"],"unproved")

    def test_one_off_confirmation_is_not_consent(self):
        db = self.db()
        ctx = actor("yeon")
        a = choose(db,ctx)
        db.prepare_request("a","이번 달 매출",[10,20],answer=a,context=ctx)
        update = db.update_context(basis(S,G),1,mode="repair")
        self.assertEqual(update["plans"],["a"])
        with self.assertRaises(DBError):
            db.resolve_request("이번 달 매출",[10,20],answer=a,context=ctx)

    def test_moved_principal_and_removed_user(self):
        db = self.db()
        original = model["workflow"]["context"]["users"]["kim"]
        db.prepare_request("stock","상품별 재고",context=actor("kim","allocation"))
        change = {"users":{"kim":dict(original,roles=["review"])}}
        u = db.update_context(change,1,mode="repair")
        self.assertIn("reviewStock",u["answers"])
        self.assertEqual(u["repair"]["answers"]["reviewStock"]["reason"],"principal_changed")
        db.update_context({"users":{"kim":original}},2,mode="repair")
        self.assertEqual(db.resolve_request("상품별 재고",context=actor("kim","allocation"))["status"],"clarify")
        db.prepare_request("orders","주문 건수",context=actor("woori"))
        u = db.update_context({"users":{"woori":None}},3,mode="repair")
        self.assertIn("orders",u["plans"])

    def test_logically_equivalent_rewrite_and_reordered_roles(self):
        db = self.db()
        user = dict(organization="market",roles=["analysis","legacy"])
        db.update_context({"users":{"yeon":user}},1,mode="repair")
        ctx = actor("yeon","close",day=32)
        db.record_request("choice","이번 달 매출",ctx,55,[10,20],answer=choose(db,ctx),reuse=True)
        db.update_context(basis(S,O),2,mode="repair")
        db.prepare_request("close","이번 달 매출",[10,20],context=actor("yeon","close"))
        policy = basis(O,S)["policies"]["basis"]
        changes = dict(policies=dict(basis=None,renamed=policy),
                       users=dict(yeon=dict(user,roles=["legacy","analysis"])))
        with patch.object(Contract,"verify",side_effect=AssertionError("unexpected verification")):
            result = db.update_context(changes,3,mode="repair")
        self.assertFalse(result["answers"] or result["plans"])
        self.assertTrue(all(x["choices"]["relation"]=="equivalent"
                            for x in result["repair"]["scopes"]))
        nodes = db.proof_graph()["context"]["nodes"]
        for name in ["answer:choice","decision:close"]:
            self.assertIn("policy:renamed",nodes[name]["premises"])
            self.assertNotIn("policy:basis",nodes[name]["premises"])

    def test_blocked_report_and_unchanged_definition(self):
        db = self.db()
        ctx = actor("kim",report="orderCohort")
        db.prepare_request("cohort","이번 달 고객별 매출",[10,20],context=ctx)
        report = model["workflow"]["context"]["reports"]["orderCohort"]
        u = db.update_context({"reports":{"orderCohort":dict(report,valid=[1,40])}},1,mode="repair")
        self.assertEqual(u["plans"],["cohort"])
        self.assertEqual(u["repair"]["plans"]["cohort"]["reason"],"blocked")
        self.assertFalse(u["rechecked_reports"])

    def test_preview_and_failed_commit_are_atomic(self):
        db = self.db()
        db.prepare_request("a","배송 매출",context=actor("sora"))
        original = db._plans["a"]
        before = deepcopy((original.business,db.proof_graph(),db.ontology_plan()["source"]))
        edit = scenarios()["assignment"] | stock_window()
        preview = db.update_context(edit,1,mode="repair",dry_run=True)
        with patch.object(db,"_persist",side_effect=OSError("full")):
            with self.assertRaises(OSError):
                db.update_context(edit,1,mode="repair")
        self.assertEqual(before,(original.business,db.proof_graph(),db.ontology_plan()["source"]))
        r = db.update_context(edit,1,mode="repair")
        self.assertEqual(dict(preview,status="published"),r)
        self.assertIs(db._plans["a"],original)
        self.assertEqual(original.business["intent"]["request"]["goal"],O)
        self.assertEqual(db.proof_graph()["context"]["last"]["repair"],r["repair"])

    def test_restart_jsonl_and_invalid_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"store"
            with Database(path=path,ontology=model):
                pass
            op = dict(op="update_context",changes=stock_window(),expected_version=1,mode="repair")
            text = subprocess.check_output([sys.executable,"-B","-m","vdb","--file",str(path)],
                input=json.dumps(op)+"\n",text=True,cwd=Path(__file__).parents[1])
            self.assertEqual(json.loads(text)["value"]["repair"]["answers"]["reviewStock"]["windows"],
                             [[32,40],[45,50]])
            with Database(path=path) as db:
                self.assertEqual(db.resolve_request("상품별 재고",context=actor("kim","allocation",46))["reason"],
                                 "context")
                self.assertIn("answer:reviewStock",db.proof_graph()["context"]["nodes"])
                source = db.ontology_plan()["source"]
            source["workflow"]["context"]["history"]["reviewStock"]["windows"] = [[32,42],[41,50]]
            with self.assertRaises(DBError):
                Database(ontology=source)


if __name__ == "__main__":
    unittest.main()
