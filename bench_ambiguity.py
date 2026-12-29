"""Paired purpose-selection benchmark. Gold partitions and slots are external
to the resolver. One simulated user per distinct admissible result class.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from bench_intent import check, execute, oracle as old_oracle, snapshot
from examples.ambiguity import model, seed
from vdb import Database, DBError

OUTPUT = Path(__file__).resolve().parent / "results/ambiguity.json"
WINDOW = [10, 20]


def cases():
    # Each inner list contains interchangeable answers FOR THIS REQUEST.
    # In particular, equal values on our particular fixture do not define ties.
    S, O = "shippedSales", "shippedByOrderDay"
    G, N = "paymentGross", "paymentNet"
    R, P = "refundAmount", "refundByPayment"
    U, V = "unitSales", "orderUnits"
    H, F = "stockOnHand", "freeStock"
    A, B = "ordersPlaced", "paidOrders"
    def add(text, groups, by="", period=None, month=None, **scope):
        slots = {}
        if by:
            slots["by"] = by.split()
        if scope:
            slots["scope"] = scope
        if period or month:
            slots["period"] = period or month
        return dict(text=text, gold=groups, slots=slots, month=month)
    yield add("10일부터 19일까지 환불액을 보여줘", [[R], [P]], period=WINDOW)
    yield add("전체 기간 환불액을 보여줘", [[R, P]])
    yield add("상품별 판매 수량", [[U, V]], "product")
    yield add("이번 달 고객별 매출", [[S], [O], [G], [N]], "buyer", month=WINDOW)
    yield add("전체 기간 매출", [[S, O], [G], [N]])
    yield add("고객 10 상품 3 결제액", [[G], [N]], buyer=10, product=3)
    yield add("상품별 재고량", [[H], [F]], "product")
    yield add("주문 건수", [[A], [B]])
    yield add("배송일 기준 고객별 매출", [[S]], "buyer")
    yield add("주문일 기준 매출액", [[O]])
    yield add("결제일 기준 매출 알려줘", [[G], [N]])
    yield add("이번 달 결제 기준 상품별 매출액", [[G], [N]], "product", month=WINDOW)
    yield add("환불 차감 후 매출", [[N]])
    yield add("10일부터 19일까지 환불 차감 전 매출", [[G]], period=WINDOW)
    yield add("상품 2 고객별 환불 금액", [[R, P]], "buyer", product=2)
    yield add("고객 20 상품별 환불액", [[R, P]], "product", buyer=20)
    yield add("고객별 상품별 환불액", [[R, P]], "buyer product")
    yield add("일별 환불액", [[R], [P]], "day")
    yield add("10일부터 19일까지 고객별 환불액", [[R], [P]], "buyer", WINDOW)
    yield add("고객 30 이번 달 환불액", [[R], [P]], month=WINDOW, buyer=30)
    yield add("원결제일 기준 고객별 환불액", [[P]], "buyer")
    yield add("이번 달 처리일 기준 환불 금액", [[R]], month=WINDOW)
    yield add("고객별 배송 완료 매출", [[S, O]], "buyer")
    yield add("배송 매출 알려주세요", [[S, O]])
    yield add("상품 1 배송 완료 매출액", [[S, O]], product=1)
    yield add("고객 30 상품별 배송 매출", [[S, O]], "product", buyer=30)
    yield add("이번 달 배송 매출", [[S], [O]], month=WINDOW)
    yield add("배송 완료 일별 매출", [[S], [O]], "day")
    yield add("상품 1 일별 배송 매출액", [[S], [O]], "day", product=1)
    yield add("판매 수량", [[U, V]])
    yield add("고객별 출고 수량", [[U, V]], "buyer")
    yield add("상품 1 고객별 판매 수량", [[U, V]], "buyer", product=1)
    yield add("10일부터 19일까지 고객별 상품별 출고 수량", [[U, V]], "buyer product", WINDOW)
    yield add("이번 달 일별 판매 수량", [[U, V]], "day", month=WINDOW)
    yield add("주문 기록 기준 판매 수량", [[V]])
    yield add("상품 3 재고", [[H], [F]], product=3)
    yield add("예약 제외 상품별 재고 보여 줘", [[F]], "product")
    yield add("상품 2 실물 재고", [[H]], product=2)
    yield add("상태별 주문 수", [[A], [B]], "state")
    yield add("고객 10 상품 3 주문 건수", [[A], [B]], buyer=10, product=3)
    yield add("이번 달 접수 주문 건수", [[A]], month=WINDOW)
    yield add("결제 이력이 있는 주문 건수", [[B]])
    yield add("결제 금액", [[G], [N]])
    yield add("구매자별 순결제액", [[N]], "buyer")
    yield add("고객 20 상품별 총결제액", [[G]], "product", buyer=20)
    yield add("30일부터 31일까지 매출", [[S], [O], [G], [N]], period=[30, 32])
    yield add("고객 20 상품별 매출액", [[S, O], [G], [N]], "product", buyer=20)
    yield add("상품 2 일별 결제 금액", [[G], [N]], "day", product=2)


def oracle(data, intent):
    # Independent fixture calculation for the six additional business goals.
    goal = intent["goal"]
    if goal not in {"stockOnHand", "shippedByOrderDay", "paidOrders", "paymentGross",
                    "refundByPayment", "orderUnits"}:
        return old_oracle(data, intent)
    amounts = Counter()
    def add(amount, day=None, order=None, product=None):
        dims = dict(day=day, product=product)
        if order:
            dims.update(product=order["item"], buyer=order["customer"], state=order["status"])
        if "period" in intent:
            a, b = intent["period"]
            if not a <= day < b:
                return
        if all(dims[k] == v for k, v in intent.get("scope", {}).items()):
            amounts[tuple(dims[d] for d in intent.get("by", []))] += amount
    orders = data["Order"]
    if goal == "stockOnHand":
        for item, row in data["Stock"].items():
            add(row["initial"] - row["sold"], product=item)
    elif goal == "orderUnits":
        for shipment in data["Shipment"].values():
            order = orders[shipment["delivery"]]
            add(shipment["qty"], order["shippedDay"], order)
    elif goal == "shippedByOrderDay":
        for shipment in data["Shipment"].values():
            order = orders[shipment["delivery"]]
            add(order["total"], order["orderedDay"], order)
    elif goal == "refundByPayment":
        for r in data["Refund"].values():
            p = data["Payment"][r["charge"]]
            add(r["amount"], p["paidDay"], orders[p["bill"]])
    else:
        for p in data["Payment"].values():
            order = orders[p["bill"]]
            if goal == "paidOrders":
                add(1, order["orderedDay"], order)
            else:
                add(order["total"], p["paidDay"], order)
    return sorted([*k, v] for k, v in amounts.items())


def replay(comparison, slots):
    trace = comparison["witness"]
    with Database(ontology=model) as db:
        db.seed(trace["opening"])
        for step in trace["actions"]:
            db.run_action(**step)
        db.audit_workflow()
        for side in ("left", "right"):
            intent = dict(goal=comparison[side], **slots)
            db.prepare_intent(side, intent)
            rows = db.run(side)["rows"]
            check(rows == trace[side], ("replay", comparison))
        check(trace["left"] != trace["right"], "spurious witness")


def score(case, policies):
    gold = case["gold"]
    needed = len(gold) > 1
    for policy, stats in policies.items():
        asks = case["asks"][policy]
        for selected, acceptable in zip(case["selected"][policy], gold, strict=True):
            stats.update(requests=1, questions=int(asks), unnecessary=int(asks and not needed),
                         missed=int(not asks and needed), wrong=int(selected not in acceptable),
                         automatic=int(not asks), pending_without_reply=int(asks))


def experiment():
    policies = {k: Counter() for k in ("first", "multiple", "syntax", "snapshot", "proof")}
    corpus = list(cases())
    witnesses = equalities = outputs = 0
    with Database(ontology=model) as db:
        # All ambiguity decisions, answers and synthesized plans precede seed.
        with patch.object(db, "_data", None):
            for i, c in enumerate(corpus):
                text, month, gold = c["text"], c["month"], c["gold"]
                report = db.resolve_request(text, month)
                c["report"] = report
                ids = [r["intent"]["goal"] for r in report["candidates"]]
                check(set(ids) == {k for group in gold for k in group}, ("recall", text))
                check(all(r["intent"] == dict(goal=k, **c["slots"])
                          for k, r in zip(ids, report["candidates"])), ("slots", text))
                check({frozenset(g) for g in report["classes"]} == {frozenset(g) for g in gold},
                      ("partition", text))
                check(report["status"] in ("resolved", "clarify"), ("incomplete", text))
                c["queries"] = {}
                for k in ids:
                    name = f"p{i}_{k}"
                    intent = dict(goal=k, **c["slots"])
                    c["queries"][k] = db.prepare_intent(name, intent)["query"]
                c["proof_selected"] = []
                for j, acceptable in enumerate(gold):
                    answer = None
                    if report["status"] == "clarify":
                        options = [o for o in report["choices"] if o["answer"]["goal"] in acceptable]
                        check(len(options) == 1, ("answer", text))
                        answer = options[0]["answer"]
                    resolution = db.prepare_request(f"chosen{i}_{j}", text, month, answer)
                    c["proof_selected"].append(resolution["intent"]["goal"])
                for pair in report["comparisons"]:
                    if pair["verdict"] == "different":
                        replay(pair, c["slots"])
                        witnesses += 1
                    else:
                        check(pair["verdict"] == "equal", text)
                        equalities += 1
        seed(db)
        data = snapshot(db)
        for i, c in enumerate(corpus):
            queries, gold = c["queries"], c["gold"]
            first = next(iter(queries))
            actual = {}
            for k in queries:
                actual[k] = execute(db, f"p{i}_{k}")
                expected = oracle(data, dict(goal=k, **c["slots"]))
                check(actual[k] == expected, ("oracle", c["text"], k, expected, actual[k]))
                outputs += 1
            for j, chosen in enumerate(c["proof_selected"]):
                check(execute(db, f"chosen{i}_{j}") == actual[chosen], "installation")
            c["results"] = actual
            c["asks"] = dict(first=False, multiple=len(queries) > 1,
                             syntax=any(q != queries[first] for q in queries.values()),
                             snapshot=any(r != actual[first] for r in actual.values()),
                             proof=c["report"]["status"] == "clarify")
            # Give every asking policy the very same truthful class-level reply.
            c["selected"] = {k: [group[0] if asks else first for group in gold]
                             for k, asks in c["asks"].items()}
            c["selected"]["proof"] = c.pop("proof_selected")
            score(c, policies)
    categories = Counter("distinct" if len(c["gold"]) > 1 else
                         "equal" if len(c["gold"][0]) > 1 else "unique" for c in corpus)
    rejected = {}
    with Database(ontology=model) as db:
        for text in ("이번 달 환불액", "매출 세금 제외", "배송일 기준 순결제액",
                     "고객별 재고", "9일부터 2일까지 매출", "취소 제외 주문 건수"):
            try:
                rejected[text] = db.resolve_request(text)["status"]
            except DBError as exc:
                rejected[text] = exc.error["code"]
        check(not db._plans and all(s in ("needs_context", "unsupported", "conflict", "intent", "input")
                                    for s in rejected.values()), "out of scope")
    return dict(policies=policies, categories=categories, witnesses=witnesses, equalities=equalities,
                outputs=outputs, rejected=rejected, cases=corpus)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = experiment()
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}, ensure_ascii=False, indent=2))
    if args.check:
        check(json.loads(OUTPUT.read_text()) == result, "benchmark changed")
    else:
        OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
