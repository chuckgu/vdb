"""Context-aware verification demo. Run python -m examples.context."""
from copy import deepcopy
import json
from pathlib import Path

from examples.ambiguity import seed
from vdb import Database

source = Path(__file__).with_name("context_ontology.json")
model = json.loads(source.read_text())


def actor(user, task="analysis", day=40, report=None):
    binding = dict(user=user, task=task, day=day)
    if report:
        binding["report"] = report
    return binding


def replay_history():
    """Rebuild the saved evidence through the public API before today's workload."""
    base = deepcopy(model)
    base["workflow"]["context"]["history"] = {}
    with Database(ontology=base) as db:
        def remember(key, task, text, chosen, *, month=None, reuse=True, expires=50):
            ctx = actor("kim", task, day=32)
            prior = db.resolve_request(text, month=month, context=ctx)
            reply = next(x["answer"] for x in prior["choices"] if x["answer"]["goal"] == chosen)
            db.record_request(key, text, ctx, expires, month=month, answer=reply, reuse=reuse)
        remember("supportRefund", "support", "10일부터 19일까지 환불 금액", "refundByPayment")
        remember("reviewCash", "close", "고객 10 상품 3 결제 금액", "paymentNet")
        remember("reviewStock", "allocation", "상품별 재고", "freeStock")
        remember("cohortRevenue", "pricing", "이번 달 배송 완료 매출액", "shippedByOrderDay", month=[10,20])
        remember("orderVolume", "launch", "고객 10 상품 3 주문 수", "ordersPlaced")
        remember("dailyCash", "support", "상품 2 일별 결제액", "paymentGross")
        remember("oldPayment", "planning", "결제 기준 매출", "paymentGross", expires=40)
        remember("oneOff", "planning", "상품 1 일별 배송 매출", "shippedSales", reuse=False)
        return db.ontology_plan()["source"]["workflow"]["context"]["history"]


if __name__ == "__main__":
    with Database(ontology=model) as db:
        text = "이번 달 고객별 매출"
        for ctx in [actor("sora"), actor("min"), actor("kim", report="orderCohort"), actor("kim")]:
            preview = db.resolve_request(text, month=[10,20], context=ctx)
            print(ctx, preview["status"], preview.get("intent", preview.get("question")))
        approval = db.prepare_request("refund", "10일부터 19일까지 환불액", context=actor("kim","support"))
        print(approval["context"])
        seed(db)
        print(db.run("refund")["rows"])
