import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from examples.ambiguity import model, seed
from examples.intent import model as previous
from vdb import Database, DBError


class RequestTests(unittest.TestCase):
    def db(self, source=model):
        db = Database(ontology=source)
        self.addCleanup(db.close)
        return db

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as exc:
            fn(*args, **kwargs)
        self.assertEqual(exc.exception.error["code"], code)

    def test_no_live_access_or_install_before_reply(self):
        db = self.db()
        text = "10일부터 19일까지 고객별 환불액을 보여줘"
        with patch.object(db, "_data", None), patch.object(Database, "run", side_effect=AssertionError):
            preview = db.resolve_request(text)
            self.assertEqual(preview["status"], "clarify")
            self.assertNotIn("query", preview)
            self.error("unresolved", db.prepare_request, "x", text)
            self.assertFalse(db._plans)
            answer = preview["choices"][1]["answer"]
            chosen = db.prepare_request("x", text, answer=answer)
            self.assertEqual(chosen["intent"], dict(goal="refundByPayment", period=[10,20], by=["buyer"]))
        seed(db)
        with patch("z3.SolverFor", side_effect=AssertionError):
            self.assertEqual(sum(x["value"] for x in db.run("x")["rows"]), 370)

    def test_same_request_two_independent_agents(self):
        db = self.db()
        text = "이번 달 배송 매출"
        options = db.resolve_request(text, month=[10,20])["choices"]
        def prepare(i):
            return db.prepare_request("p"+str(i), text, [10,20], options[i]["answer"])
        with ThreadPoolExecutor(max_workers=2) as workers:
            choices = list(workers.map(prepare, [0, 1]))
        self.assertNotEqual(choices[0]["intent"], choices[1]["intent"])
        seed(db)
        self.assertEqual([db.run(k)["rows"][0]["value"] for k in ("p0", "p1")], [870, 780])
        self.assertEqual(db.resolve_request(text, [10,20])["status"], "clarify")

    def test_aggregate_and_inverse_fk_reuse(self):
        db = self.db()
        for text in ("판매 수량", "상품 1 구매자별 출고 수량", "이번 달 일별 판매 수량"):
            result = db.resolve_request(text, [10,20] if "이번" in text else None)
            self.assertEqual(result["reason"], "equivalent")
            self.assertNotIn("question", result)
            self.assertIn("shipmentsByOrder", result["comparisons"][0]["proof"]["reused"])

    def test_projection_period_and_scope_change_decision(self):
        db = self.db()
        self.assertEqual(db.resolve_request("상품별 배송 매출")["reason"], "equivalent")
        x = db.resolve_request("상품 12 일별 배송 매출")["comparisons"][0]["witness"]
        self.assertNotEqual(x["left"][0]["day"], x["right"][0]["day"])
        self.assertEqual(x["opening"]["Stock"][0]["id"], 12)
        self.assertEqual(x["left"][0]["value"], x["right"][0]["value"])
        y = db.resolve_request("1일부터 1일까지 배송 매출")["comparisons"][0]["witness"]
        self.assertEqual(y["left"], [])
        self.assertEqual(y["right"], [dict(value=1)])

    def test_merge_only_matching_options(self):
        db = self.db()
        a = db.resolve_request("매출")
        b = db.resolve_request("일별 매출")
        self.assertEqual([len(a["choices"]), len(b["choices"])], [3, 4])
        self.assertEqual(a["classes"][0], ["shippedSales", "shippedByOrderDay"])
        self.assertEqual(sum(c["verdict"] == "different" for c in a["comparisons"]), 3)
        self.assertEqual(sum(c["verdict"] == "different" for c in b["comparisons"]), 6)

    def test_replay_at_empty_live_snapshot(self):
        db = self.db()
        text = "고객 7 상품 3 결제액"
        db.seed({k: [] for k in model["concepts"]})
        pair = db.resolve_request(text)["comparisons"][0]
        counter = pair["witness"]
        shadow = self.db()
        shadow.seed(counter["opening"])
        for step in counter["actions"]:
            shadow.run_action(**step)
        shadow.audit_workflow()
        for k in ("left", "right"):
            intent = dict(goal=pair[k], scope={"buyer":7, "product":3})
            db.prepare_intent(k, intent)
            shadow.prepare_intent(k, intent)
            self.assertEqual(db.run(k)["rows"], [])
            self.assertEqual(shadow.run(k)["rows"], counter[k])
        self.assertNotEqual(counter["left"], counter["right"])

    def test_incomplete_search_never_guesses(self):
        source = deepcopy(model)
        source["workflow"]["language"]["paths"] = [["place", "reserve", "pay"]]
        db = self.db(source)
        r = db.resolve_request("결제액")
        self.assertEqual((r["status"], r["comparisons"][0]["verdict"]), ("unproved", "unknown"))
        self.assertNotIn("choices", r)
        self.error("unresolved", db.prepare_request, "p", "결제액")
        self.assertFalse(db._plans)
        self.assertEqual(db.resolve_request("판매 수량")["reason"], "equivalent")

    def test_immutable_cached_reports_and_bound_answers(self):
        db = self.db()
        text = "이번 달 환불액"
        p = db.resolve_request(text, [1,5])
        reply = p["choices"][0]["answer"]
        p["classes"].clear()
        p["comparisons"][0]["witness"].clear()
        q = db.resolve_request(text, [1,5])
        self.assertTrue(q["classes"] and q["comparisons"][0]["witness"])
        self.error("answer", db.resolve_request, text, [2,5], reply)
        self.error("answer", db.resolve_request, "이번 달 고객별 환불액", [1,5], reply)
        self.error("answer", db.resolve_request, text, [1,5], dict(reply, goal="freeStock"))
        self.error("answer", db.resolve_request, "환불액", answer=reply)
        changed = deepcopy(model)
        changed["workflow"]["language"]["labels"]["refundAmount"] = "처리일"
        self.error("answer", self.db(changed).resolve_request, text, [1,5], reply)
        ok = db.resolve_request(text, [1,5], reply)
        ok["query"]["where"].clear()
        self.assertTrue(db.resolve_request(text, [1,5], reply)["query"]["where"])

    def test_unknown_language_negation_bad_dates_and_context(self):
        db = self.db()
        p = db.resolve_request("이번 달 환불액")
        self.assertEqual(p["status"], "needs_context")
        self.assertEqual(p["field"], "month")
        self.error("unresolved", db.prepare_request, "p", "이번 달 환불액")
        for text, code in (("취소 제외 주문 건수", "unsupported"), ("환불액 빼지 말고", "unsupported"),
                           ("고객별 재고", "intent"), ("배송일 기준 순결제액", "conflict"),
                           ("고객 3 고객 4 매출", "input"), ("상품 0 매출", "intent"),
                           ("고객별 고객별 매출", "conflict"), ("이번 달 전체 기간 매출", "conflict"),
                           ("10일부터 9일까지 주문 건수", "input"), ("이번 달 재고", "intent")):
            self.error(code, db.resolve_request, text)
        for month in (True, [3, False], [3,3], [0,2], [1, 1<<64]):
            self.error("input", db.resolve_request, "이번 달 매출", month)
        self.error("conflict", db.resolve_request, "매출", [1,5])
        self.assertFalse(db._plans)

    def test_other_domain_and_mutated_laws(self):
        # Two different predicates imply the same result under the row law.
        book = dict(concepts={"Loan":{"days":{"unit":"Days","min":0}}},
                    relations={}, invariants={"bounded":{"each":"Loan","assert":"days <= 7"}},
                    workflow=dict(bootstrap={"Loan":[]}, actions={},
                        goals={k:{"from":"Loan", "terms":{"d":"days"}, "where":[c],
                                  "count":True, "dimensions":[]}
                               for k,c in (("week","d <= 7"),("allLoans","d >= 0"))},
                        language=dict(labels={"week":"일주일 이내","allLoans":"전체"},
                            topics=[dict(terms=["대출 수"],goals=["week","allLoans"],question="어느 쪽인가요?")],
                            qualifiers={}, groups={}, scopes={}, paths=[[]])))
        self.assertEqual(self.db(book).resolve_request("대출 수")["reason"], "equivalent")
        book["invariants"].clear()
        p = self.db(book).resolve_request("대출 수")
        self.assertEqual(p["status"], "clarify")
        self.assertEqual(p["comparisons"][0]["witness"]["opening"]["Loan"][0]["days"], 8)

    def test_configuration_and_previous_schema(self):
        self.error("language", self.db(previous).resolve_request, "환불액")
        for key, value in (("labels", {"missing":"없는 목적"}), ("paths", [["unknown"]]),
                           ("paths", [["pay"]]), ("groups", {"빈별":"undefined"})):
            source = deepcopy(model)
            source["workflow"]["language"][key] = value
            self.error("language", Database, ontology=source)
        source = deepcopy(model)
        source["workflow"]["language"]["topics"][0]["goals"] = ["stockOnHand","paymentGross"]
        self.error("language", self.db(source).resolve_request, "매출")

    def test_persisted_jsonl_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"store"
            with Database(ontology=model, path=path) as db:
                seed(db)
                answer = db.resolve_request("결제액")["choices"][1]["answer"]
            tasks = [dict(op="resolve_request", text="결제액"),
                     dict(op="prepare_request", plan="net", text="결제액", answer=answer),
                     dict(op="run", plan="net")]
            out = subprocess.check_output([sys.executable, "-B", "-m", "vdb", "--file", str(path)],
                  text=True, input="".join(json.dumps(t)+"\n" for t in tasks), cwd=Path(__file__).parents[1])
            data = [json.loads(line)["value"] for line in out.splitlines()]
            self.assertEqual(data[0]["status"], "clarify")
            self.assertEqual(data[1]["intent"], {"goal":"paymentNet"})
            self.assertEqual(data[2]["count"], 1)


if __name__ == "__main__":
    unittest.main()
