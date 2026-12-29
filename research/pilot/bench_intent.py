"""Paired comparison. First validate that every negative actually runs and
returns a different answer on a legal database, independently of both policies.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import platform
from unittest.mock import patch

import z3

from examples.intent import model, seed
from vdb import Database, DBError

OUTPUT=Path(__file__).resolve().parent/"results/intent.json"
WINDOW=[10,20]


def check(ok, label):
    if not ok:
        raise AssertionError(label)


def aggregate(table, measure, where=(), by=(), joins=(), alias="answer", **rest):
    q={"from":table, "where":list(where),"group_by":list(by),"join":list(joins)}
    if measure is None:
        q["count"]=alias
    else:
        q["sum"]={alias:measure}
    return q|rest


def link(table,alias,left,right="id"):
    return {"from":table,"as":alias,"left":left,"right":right}


def corpus():
    """Author the candidates explicitly. No access to the synthesized queries."""
    def add(label, intent, query, valid=False):
        return dict(label=label,intent=intent,candidate=query,valid=valid)
    shipped=["status == 3"]
    during=["shippedDay >= 10","shippedDay < 20"]
    base=shipped+during
    all_sales=dict(goal="shippedRevenue")
    sales=dict(goal="shippedSales",period=WINDOW)
    buyer=dict(sales,by=["buyer"])
    product=dict(sales,by=["product"])
    scoped=dict(sales,scope={"product":1})
    O=lambda *args,**kw: aggregate("Order","total",*args,**kw)
    for label,goal,query in [
        ("이전 미탐지 · 전체 주문을 배송 매출로 사용",all_sales,O()),
        ("취소·환불 주문을 매출에 포함",all_sales,O(["status >= 3"])),
        ("결제 상태를 배송 완료로 해석",all_sales,O(["status == 2"])),
        ("주문 상태를 생략한 보호 지표",all_sales,O(alias="shippedRevenue")),
        ("배송 매출에서 고객 10 제외",all_sales,O(shipped+["customer != 10"],alias="shippedRevenue")),
        ("지표 이름은 맞지만 주문액 임의 제한",all_sales,O(shipped+["total >= 200"],alias="shippedRevenue")),
        ("기간 조건 누락",sales,O(shipped)),
        ("시작일을 빼고 합산",sales,O(shipped+["shippedDay > 10","shippedDay < 20"])),
        ("다음 기간 첫날까지 합산",sales,O(shipped+["shippedDay >= 10","shippedDay <= 20"])),
        ("주문일을 배송일로 사용",sales,O(shipped+["orderedDay >= 10","orderedDay < 20"])),
        ("고객별 집계를 전체 합계로 반환",buyer,O(base)),
        ("고객 대신 상품별 집계",buyer,O(base,["item"])),
        ("상품별 집계에 고객까지 추가",product,O(base,["item","customer"])),
        ("고객별 소액 매출 그룹 제거",buyer,O(base,["customer"],having=["answer >= 200"])),
        ("올바른 합계를 반환 직전에 변경",buyer,O(base,["customer"],select={"customer":"customer","x":"answer + 1"})),
        ("대상 상품 누락",scoped,O(base)),
        ("다른 상품만 조회",scoped,O(base+["item == 2"])),
        ("배송 건수를 금액으로 사용",sales,aggregate("Order",None,base)),
        ("상품 수량을 매출로 사용",sales,aggregate("Order","qty",base)),
        ("잘못된 원본 열에 매출 이름 부여",all_sales,aggregate("Order","qty",shipped,alias="shippedRevenue")),
    ]:
        yield add(label,goal,query)
    count=dict(goal="ordersPlaced",period=WINDOW)
    order_period=["orderedDay >= 10","orderedDay < 20"]
    C=lambda *a,**kw:aggregate("Order",None,*a,**kw)
    pay_link=[link("Payment","p","id","bill")]
    yield add("접수 주문에서 취소 주문 제외",count,C(order_period+["status != 4"]))
    yield add("결제가 없는 접수 주문이 조인에서 사라짐",count,C(order_period,joins=pay_link))
    yield add("주문 건수 대신 주문 수량",count,aggregate("Order","qty",order_period))
    yield add("주문별 집계를 요청한 상태별 집계로 표시",dict(count,by=["state"]),C(order_period,["id"]))
    net=dict(goal="paymentNet",period=WINDOW)
    paid=["paidDay >= 10","paidDay < 20"]
    amount="amount - refunded"
    P=lambda *a,**kw:aggregate("Payment",*a,**kw)
    many=[link("Refund","r","id","charge")]
    for label,q in [
        ("환불액을 차감하지 않은 총결제액",P("amount",paid)),
        ("환불액의 부호 반전",P("amount + refunded",paid)),
        ("환불이 없는 결제만 합산",P(amount,paid+["refunded == 0"])),
        ("결제일을 무시한 순결제액",P(amount)),
        ("부분 환불과 조인한 원금 중복",P("amount - r_amount",paid,joins=many)),
        ("누적 환불액을 환불 행마다 중복 차감",P(amount,paid,joins=many)),
        ("누적 금액 대신 개별 환불액만 합산",P("r_amount",paid,joins=many)),
        ("두 합계를 더한 순결제액",dict(P("amount",paid),sum={"g":"amount","r":"refunded"},select={"v":"g + r"})),
    ]:
        yield add(label,net,q)
    returned=dict(goal="refundAmount",period=WINDOW)
    posted=["postedDay >= 10","postedDay < 20"]
    rjoins=[link("Payment","p","charge"),link("Order","o","p_bill")]
    R=lambda *a,**kw:aggregate("Refund","amount",*a,**kw)
    yield add("환불일 대신 원결제일 기준",returned,R(["p_paidDay >= 10","p_paidDay < 20"],joins=rjoins))
    yield add("최종 환불 완료된 주문만 포함",returned,R(posted+["o_status == 6"],joins=rjoins))
    yield add("환불액 대신 결제액 합계",returned,aggregate("Refund","p_amount",posted,joins=rjoins))
    yield add("고객이 아닌 결제별 환불 합계",dict(returned,by=["buyer"]),R(posted,["charge"]))
    yield add("특정 고객 환불 범위 생략",dict(returned,scope={"buyer":20}),R(posted))
    yield add("환불 기간 상한만 적용",returned,R(["postedDay < 20"]))
    free=dict(goal="freeStock",by=["product"])
    yield add("예약된 상품까지 가용 재고에 포함",free,aggregate("Stock","onHand",by=["id"]))
    yield add("예약량을 가용 재고에 더함",free,aggregate("Stock","onHand + reserved",by=["id"]))
    yield add("미예약 상품 제외",free,aggregate("Stock","onHand - reserved",["reserved > 0"],["id"]))
    yield add("판매량 대신 배송 건수",dict(goal="unitSales"),aggregate("Shipment",None))
    # Positive controls include semantic rewrites, redundant total joins,
    # alternate source order, safe HAVING, and a cross-grain equivalent result.
    for label,goal,q in [
        ("기본 배송 완료 매출",all_sales,O(shipped)),
        ("기존 지표 계약",all_sales,O(shipped,alias="shippedRevenue")),
        ("동치인 정수 상태 범위",all_sales,O(["status > 2","status < 4"])),
        ("이미 보장된 양수 조건 추가",all_sales,O(shipped+["qty >= 1"])),
        ("배송 주문마다 존재하는 결제에서 금액 조회",all_sales,aggregate("Order","p_amount",shipped,joins=pay_link)),
        ("기간 경계 동치 변환",sales,O(["19 >= shippedDay","shippedDay > 9","3 == status"])),
        ("주문액의 동치식",sales,aggregate("Order","total + total - total",base)),
        ("고객별 배송 매출",buyer,O(base,["customer"])),
        ("고객 키를 필수 참조에서 조회",buyer,O(base,["c_id"],[link("Customer","c","customer")])),
        ("항상 참인 HAVING",buyer,O(base,["customer"],having=["answer > 0"])),
        ("상품별 매출 열 이름 변경",product,O(base,["item"],select={"sku":"item","money":"answer + 0"})),
        ("범위 내 특정 상품",scoped,O(["1 == item"]+base)),
        ("접수 주문 수",count,C(order_period)),
        ("상태별 접수 주문 수",dict(count,by=["state"]),C(order_period,["status"])),
        ("환불액을 먼저 뺀 순결제",net,P("-refunded + amount",paid)),
        ("두 합계의 차이로 순결제 계산",net,dict(P("amount",paid),sum={"a":"amount","b":"refunded"},select={"net":"a - b"})),
        ("고객별 순결제액",dict(net,by=["buyer"]),P(amount,paid,["s_customer"],[link("Order","s","bill")])),
        ("기간 내 환불액",returned,R(posted)),
        ("전체 환불액",dict(goal="refundVolume"),R()),
        ("고객·상품별 환불 내역",dict(returned,by=["buyer","product"]),R(posted,["o_customer","o_item"],rjoins)),
        ("역순으로 작성한 환불 조인",dict(returned,by=["buyer"]),
            aggregate("Order","r_amount",["r_postedDay >= 10","r_postedDay < 20"],["customer"],
                      pay_link+[link("Refund","r","p_id","charge")])),
        ("상품별 실가용 재고",free,aggregate("Stock","onHand - reserved",by=["id"])),
        ("배송 기록으로 계산한 판매 수량",dict(goal="unitSales"),aggregate("Shipment","qty")),
        ("동일한 판매 수량을 주문 테이블만으로 계산",dict(goal="unitSales"),aggregate("Order","qty",shipped)),
    ]:
        yield add(label,goal,q,True)


def snapshot(db):
    return {table:{r["id"]:r for r in db.records(table)} for table in model["concepts"]}


def oracle(data, intent):
    """Independent definitions in Python, not the ontology lowering or solver."""
    goals=intent["goal"]
    orders=data["Order"]
    totals=Counter()
    def add(order,day,amount,state=None,product=None):
        dims={"buyer":order.get("customer"),"product":product or order.get("item"),
              "day":day,"state":state}
        if "period" in intent:
            start,end=intent["period"]
            if not start<=day<end:
                return
        if any(dims[k]!=v for k,v in intent.get("scope",{}).items()):
            return
        totals[tuple(dims[k] for k in intent.get("by",[]))]+=amount
    if goals in ("shippedRevenue","shippedSales","unitSales","ordersPlaced"):
        for o in orders.values():
            if goals=="ordersPlaced":
                add(o,o["orderedDay"],1,o["status"])
            elif o["status"]==3:
                add(o,o["shippedDay"],o["qty" if goals=="unitSales" else "total"])
    elif goals=="paymentNet":
        for k,p in data["Payment"].items():
            amount=p["amount"]-sum(r["amount"] for r in data["Refund"].values() if r["charge"]==k)
            add(orders[p["bill"]],p["paidDay"],amount)
    elif goals in ("refundAmount","refundVolume"):
        for r in data["Refund"].values():
            add(orders[data["Payment"][r["charge"]]["bill"]],r["postedDay"],r["amount"])
    elif goals=="freeStock":
        for k,item in data["Stock"].items():
            reserved=sum(o["qty"] for o in orders.values() if o["item"]==k and o["status"] in (1,2))
            add({},None,item["onHand"]-reserved,product=k)
    else:
        raise AssertionError(goals)
    return sorted([*k,v] for k,v in totals.items())


def execute(db, plan):
    result=db.run(plan,limit=10000)
    check(len(result["rows"])==result["count"],"truncated")
    return sorted(list(r.values()) for r in result["rows"])


def experiment():
    rows=list(corpus())
    with Database(ontology=model) as db:
        seed(db)
        data=snapshot(db)
        # The unrestricted DB has the same schema and exact same snapshot.
        # It checks types and executes even candidates blocked by business rules.
        with Database(db.describe()["schema"]) as plain:
            for t,records in data.items():
                plain.ingest(t,list(records.values()))
            for i,r in enumerate(rows):
                key=f"raw{i}"
                plain.prepare(key,r["candidate"])
                r["actual"]=execute(plain,key)
                r["expected"]=oracle(data,r["intent"])
                check((r["actual"]==r["expected"])==r["valid"],r["label"])
        # Preparation is blind to live data in both arms.
        with patch.object(db,"_data",None):
            for i,r in enumerate(rows):
                try:
                    db.prepare(f"legacy{i}",r["candidate"])
                except DBError as e:
                    r["legacy"]=e.error
                else:
                    r["legacy"]=None
                result=db.plan_intent(r["intent"],r["candidate"])
                r["status"]=result["status"]
                r["diagnosis"]=result.get("error")
                r["generated"]=db.prepare_intent(f"auto{i}",r["intent"])["query"]
                if r["status"]=="proved":
                    r["proof"]=db.prepare_intent(f"verified{i}",r["intent"],r["candidate"])["proof"]
                else:
                    check(r["generated"]==result["generated"],"repair changed")
        for i,r in enumerate(rows):
            if not r["legacy"]:
                check(execute(db,f"legacy{i}")==r["actual"],"legacy discrepancy")
            if r["status"]=="proved":
                check(execute(db,f"verified{i}")==r["expected"],"unsafe proved")
            r["repair"]=execute(db,f"auto{i}")
            check(r["repair"]==r["expected"],"mismatched repair")
        # Check the already registered plans after commits. The third snapshot
        # moves a payment across partial and final refund states.
        for j in (1,2):
            if j==1:
                db.run_action("ship",dict(oid=14,sku=1,sid=900,day=18))
                db.run_action("cancelPaid",dict(oid=15,sku=1))
                db.run_action("refundPart",dict(oid=9,pid=109,rid=9901,day=19,cash=30))
            else:
                db.run_action("refundFinal",dict(oid=9,pid=109,rid=9902,day=22,cash=160))
                db.run_action("discard",dict(oid=13))
            db.audit_workflow()
            data=snapshot(db)
            for i,r in enumerate(rows):
                exp=oracle(data,r["intent"])
                check(execute(db,f"auto{i}")==exp,"stale repair")
                if r["status"]=="proved":
                    check(execute(db,f"verified{i}")==exp,"stale verification")
                r.setdefault("after",[]).append(exp)
    return dict(cases=rows,python=platform.python_version(),z3=z3.get_version_string())


def summary(rows):
    bad=[x for x in rows if not x["valid"]]
    good=[x for x in rows if x["valid"]]
    return dict(invalid=len(bad),valid=len(good),old_caught=sum(bool(r["legacy"]) for r in bad),
                new_caught=sum(r["status"]=="rejected" for r in bad),
                unproved_bad=sum(r["status"]=="unproved" for r in bad),
                missed=sum(r["status"]=="proved" for r in bad),
                old_false=sum(bool(r["legacy"]) for r in good),
                new_false=sum(r["status"]!="proved" for r in good),
                generated=len(rows),distinct_goals=len({json.dumps(r["intent"],sort_keys=True) for r in rows}),
                generated_matches=sum(r["expected"]==r["repair"] for r in rows),
                verified_snapshots=sum(1+len(r["after"]) for r in rows))


def stable(data):
    return [{**{k:v for k,v in r.items() if k not in ("legacy","diagnosis")},
             "earlier":(r["legacy"] or {}).get("code"),
             "now":(r["diagnosis"] or {}).get("code"),
             "condition":(r["diagnosis"] or {}).get("condition")} for r in data["cases"]]


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--output",type=Path,default=OUTPUT)
    args=parser.parse_args()
    data=experiment()
    data["summary"]=summary(data["cases"])
    if args.check:
        original=json.loads(args.output.read_text())
        check(stable(data)==stable(original) and data["summary"]==original["summary"],"replay failed")
    else:
        args.output.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(data["summary"],indent=2))
