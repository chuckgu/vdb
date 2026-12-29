"""Static diagnostic corpus, mixed agent workload and forced snapshot races."""
from __future__ import annotations

import argparse
import json
import platform
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

import z3

from examples.commerce import model,opening,candidate,revenue,fanout
from vdb import Database, DBError
from vdb.workflow import Action

OUTPUT=Path(__file__).resolve().parent/"results/commerce.json"
AGENTS=8
ACTIONS=model["workflow"]["actions"]


def check(condition,message):
    if not condition:
        raise AssertionError(message)


def mutate(action,guard=None,update=None,omit=None):
    q=candidate(action)
    if guard:
        index,new=guard
        if new is None:
            q["where"].pop(index)
        else:
            q["where"][index]=new
    if update:
        table,key,new=update
        q["effects"][table]["set"][key]=new
    if omit:
        del q["effects"][omit]
    return q


def cases():
    # Each test is one distinct intent. Expected validity is independent of
    # whether its input contains enough information for a static diagnosis.
    for label,action,edit in [
        ("신규 주문을 배송 완료로 생성","place",dict(update=("Order","status","3"))),
        ("견적보다 높은 금액으로 주문","place",dict(update=("Order","total","quote + 1"))),
        ("다른 고객에게 주문 귀속","place",dict(update=("Order","customer","cid + 1"))),
        ("수량에 금액을 대입","place",dict(update=("Order","qty","quote"))),
        ("예약 가능 수량 확인 누락","reserve",dict(guard=(2,None))),
        ("다른 상품의 재고 예약","reserve",dict(guard=(1,None))),
        ("예약하면서 주문 수량까지 변경","reserve",dict(update=("Order","qty","1"))),
        ("재고 예약을 한 개 적게 기록","reserve",dict(update=("Stock","reserved","Stock_reserved + Order_qty - 1"))),
        ("결제액 일치 확인 누락","pay",dict(guard=(1,None))),
        ("미예약 주문도 결제","pay",dict(guard=(0,"Order_status <= 1"))),
        ("결제 내역 없이 결제 완료","pay",dict(omit="Payment")),
        ("예약 직후 미결제 배송 허용","ship",dict(guard=(0,"Order_status >= 1"))),
        ("배송 시 재고 차감 누락","ship",dict(omit="Stock")),
        ("배송 기록을 다른 주문과 연결","ship",dict(update=("Shipment","delivery","oid + 1"))),
        ("배송된 주문을 일반 취소","cancelPaid",dict(guard=(0,"Order_status == 3"))),
        ("예약 취소 후 재고 미복구","cancelReserved",dict(update=("Stock","reserved","Stock_reserved"))),
        ("결제 취소 시 환불 대기 생략","cancelPaid",dict(update=("Order","status","4"))),
        ("타 주문의 결제에 환불","refundPart",dict(guard=(1,None))),
        ("기존 환불을 무시한 한도 검사","refundPart",dict(guard=(2,"cash < Payment_amount"))),
        ("잔액을 남기고 환불 종료","refundFinal",dict(guard=(2,"Payment_refunded + cash <= Payment_amount"))),
        ("환불 이력 누락","refundFinal",dict(omit="Refund")),
        ("결제된 주문까지 삭제","discard",dict(guard=(0,None))),
    ]:
        yield label,False,action,mutate(action,**edit)
    for label,q in [
        ("부분환불 조인으로 결제액 중복",fanout),
        ("조인 후 결제액에서 각 환불액 차감",dict(fanout,sum={"net":"amount - r_amount"})),
        ("결제별 그룹 안에서 원금 중복",dict(fanout,group_by=["id"])),
        ("배송 매출에 취소 주문 포함",dict(revenue,where=["status >= 3"])),
        ("배송 매출에 미결제 주문 포함",dict(revenue,where=[])),
        ("배송 매출로 다른 열을 표시",dict(revenue,sum={"shippedRevenue":"qty"})),
        ("금액과 상품 수량 덧셈",{"from":"Order","select":{"x":"total + qty"}}),
        ("주문 번호와 결제 번호 조인",{"from":"Order","join":[{"from":"Payment","as":"p","left":"id","right":"id"}],"select":{"x":"total"}}),
        ("일반 UPDATE로 주문 강제 배송",{"from":"Order","set":{"status":"3"}}),
        # The requester's intended meaning is not encoded by this alias.
        ("배송 매출 의도지만 지표 이름 누락",{"from":"Order","sum":{"value":"total"}}),
    ]:
        yield label,False,None,q
    for action in ACTIONS:
        yield action,True,action,candidate(action)
    for label,action,edit in [
        ("이항한 예약 가능 조건","reserve",dict(guard=(2,"Order_qty + Stock_reserved <= Stock_onHand"))),
        ("결제 금액을 주문에서 복사","pay",dict(update=("Payment","amount","Order_total"))),
        ("잔액으로 최종 환불 검사","refundFinal",dict(guard=(2,"Payment_amount - Payment_refunded == cash"))),
        ("예약 감소의 동치식","cancelPaid",dict(update=("Stock","reserved","-Order_qty + Stock_reserved"))),
    ]:
        yield label,True,action,mutate(action,**edit)
    for label,q in [
        ("배송 완료 매출",revenue),
        ("동치 범위로 배송 매출 집계",dict(revenue,where=["status >= 3","status < 4"])),
        ("결제별 환불 합계",dict(fanout,group_by=["id"],sum={"refundedTotal":"r_amount"})),
        ("환불 한 건에 연결된 결제액",dict(fanout,where=["r_id == 1"])),
        ("상품별 수량 합계",{"from":"Order","sum":{"units":"qty"},"group_by":["item"]}),
        ("재고 조회",{"from":"Stock","select":{"available":"onHand - reserved"}}),
        # Requires the unique bill reference. Primary keys alone are insufficient.
        ("주문당 결제 한 건인 업무의 조인",{"from":"Order","join":[{"from":"Payment","as":"p","left":"id","right":"bill"}],"sum":{"paidOrders":"total"}}),
    ]:
        yield label,True,None,q


def place(oid,sku=1,cid=1,units=1,quote=100):
    return dict(oid=oid,sku=sku,cid=cid,units=units,quote=quote)


def dynamic_cases():
    return [
        ("중복 주문 번호","place",place(1)),
        ("존재하지 않는 고객","place",place(8,cid=9)),
        ("실재고 부족","reserve",dict(oid=3,sku=1)),
        ("요청 상품과 주문 불일치","reserve",dict(oid=3,sku=2)),
        ("실제 주문보다 적게 결제","pay",dict(oid=4,pid=9,cash=99)),
        ("이미 쓰인 결제 키","pay",dict(oid=4,pid=2,cash=100)),
        ("미결제 주문 배송","ship",dict(oid=4,sku=2,sid=9)),
        ("이미 배송한 주문 취소","cancelPaid",dict(oid=1,sku=1)),
        ("누적 환불 한도 초과","refundPart",dict(oid=2,pid=2,rid=9,cash=41)),
        ("다른 주문에 대한 환불","refundFinal",dict(oid=2,pid=1,rid=9,cash=40)),
        ("기존 주문이 있는 고객 삭제","deleteCustomer",dict(cid=1)),
        ("예약 이후 주문 삭제","discard",dict(oid=4)),
    ]


def diagnostics():
    results=[]
    with Database(ontology=model) as db:
        db.seed(opening(5,2))
        with patch.object(db,"_data",None):
            for i,(label,valid,action,q) in enumerate(cases()):
                plan=f"proposal{i}"
                row=dict(label=label,valid=valid,kind="transaction" if action else "query",
                         action=action,proposal=q)
                try:
                    if action:
                        db.prepare_action(plan,action,q)
                    else:
                        db.prepare(plan,q)
                except DBError as e:
                    row.update(stage="compile",error=e.error)
                else:
                    row.update(stage="accepted",plan=plan)
                results.append(row)
        for i in range(1,5):
            db.run_action("place",place(i,1 if i%2 else 2,units=[2,2,4,1][i-1]))
            if i!=3:
                db.run_action("reserve",dict(oid=i,sku=1 if i%2 else 2))
            if i<=2:
                db.run_action("pay",dict(oid=i,pid=i,cash=100))
        db.run_action("ship",dict(oid=1,sku=1,sid=1))
        db.run_action("cancelPaid",dict(oid=2,sku=2))
        db.run_action("refundPart",dict(oid=2,pid=2,rid=1,cash=60))
        for row in results:
            if row["stage"]=="accepted" and row["kind"]=="query":
                row["rows"]=db.run(row["plan"])["rows"]
        revision=db.describe()["revision"]
        for label,action,args in dynamic_cases():
            item=dict(label=label,valid=False,kind="invocation",action=action,proposal=args)
            try:
                db.run_action(action,args)
            except DBError as e:
                item.update(stage="runtime",error=e.error)
            else:
                item.update(stage="accepted")
            results.append(item)
        check(db.audit_workflow()["revision"]==revision,"unexpected mutation")
    return results


def mixed(count):
    """Eight clients, disjoint order keys, shared stock, current-snapshot reads."""
    with Database(ontology=model) as db:
        db.seed(opening(count*3,4))
        db.prepare("inventory",{"from":"Stock","select":{"id":"id","free":"onHand - reserved"}})
        db.prepare("sales",revenue)
        db.prepare("refunds",{"from":"Refund","sum":{"refundVolume":"amount"}})
        db.prepare_action("hold","reserve",mutate("reserve",guard=(2,"Order_qty <= Stock_onHand - Stock_reserved")))
        start=threading.Barrier(AGENTS,timeout=30)
        def client(agent):
            stats=Counter()
            def post(label,**args):
                for _ in range(200):
                    try:
                        db.run_action(label,args)
                    except DBError as e:
                        if e.error["code"]!="conflict":
                            raise
                        stats["retries"]+=1
                    else:
                        stats[label]+=1
                        return
                raise AssertionError("retry budget")
            start.wait()
            for j in range(count//AGENTS):
                oid=1+agent+j*AGENTS
                sku=1+(j+agent)%4
                state=j%5
                units=1+oid%3
                q=100+oid%97
                post("addCustomer",cid=oid+1)
                post("place",**place(oid,sku,oid+1,units,q))
                if state==0:
                    post("discard",oid=oid)
                    post("deleteCustomer",cid=oid+1)
                else:
                    post("hold",oid=oid,sku=sku)
                    if state==1:
                        post("cancelReserved",oid=oid,sku=sku)
                    else:
                        post("pay",oid=oid,pid=oid,cash=q)
                        if state==2:
                            post("cancelPaid",oid=oid,sku=sku)
                            post("refundPart",oid=oid,pid=oid,rid=2*oid,cash=50)
                            post("refundFinal",oid=oid,pid=oid,rid=2*oid+1,cash=q-50)
                        else:
                            post("ship",oid=oid,sku=sku,sid=oid)
                result=db.run("inventory")
                check(len(result["rows"])==4 and min(t["free"] for t in result["rows"])>=0,"dirty stock read")
                stats["reads"]+=1
            return stats
        t=perf_counter_ns()
        with ThreadPoolExecutor(AGENTS) as pool:
            counters=sum(pool.map(client,range(AGENTS)),Counter())
        elapsed=perf_counter_ns()-t
        audit=db.audit_workflow()
        rows={k:{x["id"]:x for x in db.records(k)} for k in model["concepts"]}
        expected=expected_data(count)
        check(rows==expected,"full row comparison")
        return dict(counters=dict(counters),elapsed_ns=elapsed,audit=audit,
                    table_sizes={k:len(v) for k,v in rows.items()},
                    stock=list(rows["Stock"].values()),revenue=db.run("sales")["rows"][0]["shippedRevenue"],
                    refunded=db.run("refunds")["rows"][0]["refundVolume"])


def expected_data(n):
    """Compute the final image directly from the requested outcomes, without plans."""
    out={k:{row["id"]:row for row in v} for k,v in opening(n*3,4).items()}
    for oid in range(1,n+1):
        j,agent=divmod(oid-1,AGENTS)
        sku=1+(j+agent)%4
        units=1+oid%3
        price=100+oid%97
        state=(None,4,6,3,3)[j%5]
        if state is None:
            continue
        out["Customer"][oid+1]=dict(id=oid+1)
        out["Order"][oid]=dict(id=oid,item=sku,customer=oid+1,qty=units,total=price,status=state)
        if state==4:
            continue
        out["Payment"][oid]=dict(id=oid,bill=oid,amount=price,refunded=price if state==6 else 0)
        if state==6:
            out["Refund"][2*oid]=dict(id=2*oid,charge=oid,amount=50)
            out["Refund"][2*oid+1]=dict(id=2*oid+1,charge=oid,amount=price-50)
        else:
            out["Shipment"][oid]=dict(id=oid,delivery=oid,qty=units)
            out["Stock"][sku]["sold"]+=units
            out["Stock"][sku]["onHand"]-=units
    return out


def races(rounds):
    """Release competing requests only after they have read the same snapshot."""
    result={}
    with ThreadPoolExecutor(AGENTS) as pool:
        for kind in ("lastUnit","shipOrCancel","lastRefund"):
            stats=Counter()
            with Database(ontology=model) as db:
                db.seed(opening(1,rounds))
                for i in range(1,rounds+1):
                    oid=i*AGENTS
                    if kind=="lastUnit":
                        for j in range(AGENTS):
                            db.run_action("place",place(oid+j,sku=i))
                        requests=[("reserve",dict(oid=oid+j,sku=i)) for j in range(AGENTS)]
                    else:
                        db.run_action("place",place(oid,sku=i))
                        db.run_action("reserve",dict(oid=oid,sku=i))
                        db.run_action("pay",dict(oid=oid,pid=i,cash=100))
                        if kind=="shipOrCancel":
                            requests=[("ship",dict(oid=oid,sku=i,sid=oid+j)) if j%2==i%2 else
                                      ("cancelPaid",dict(oid=oid,sku=i)) for j in range(AGENTS)]
                        else:
                            db.run_action("cancelPaid",dict(oid=oid,sku=i))
                            db.run_action("refundPart",dict(oid=oid,pid=i,rid=i,cash=40))
                            requests=[("refundFinal",dict(oid=oid,pid=i,rid=AGENTS*rounds+oid+j,
                                                         cash=60)) for j in range(AGENTS)]
                    gate=threading.Barrier(AGENTS,timeout=15)
                    original=Action.evaluate
                    def sync(op,*args):
                        out=original(op,*args)
                        gate.wait()
                        return out
                    def submit(task):
                        try:
                            return db.run_action(*task)["status"]
                        except DBError as e:
                            return e.error["code"]
                    with patch.object(Action,"evaluate",sync):
                        first=list(pool.map(submit,requests))
                    check(first.count("committed")==1 and first.count("conflict")==AGENTS-1,first)
                    for task,status in zip(requests,first):
                        stats[status]+=1
                        if status=="committed":
                            stats[task[0]]+=1
                        else:
                            check(submit(task)=="precondition","loser should now violate its guard")
                            stats["retry_blocked"]+=1
                audit=db.audit_workflow()
                result[kind]=dict(stats=stats,audit=audit)
    return result


def summarize(data):
    n,rounds=data["orders"],data["rounds"]
    check(n>=40 and n%(5*AGENTS)==0 and rounds>0 and data["agents"]==AGENTS,"configuration")
    experiment=data["mixed"]
    counts=experiment["counters"].copy()
    retries=counts.pop("retries",0)
    check(retries>=0 and experiment["elapsed_ns"]>0,"timing")
    unit=n//5
    check(counts==dict(addCustomer=n,place=n,discard=unit,deleteCustomer=unit,reads=n,
          hold=4*unit,cancelReserved=unit,pay=3*unit,cancelPaid=unit,refundPart=unit,
          refundFinal=unit,ship=2*unit),"CRUD mix")
    expected=expected_data(n)
    audit=experiment["audit"]
    check(experiment["table_sizes"]=={k:len(v) for k,v in expected.items()} and
          list(expected["Stock"].values())==experiment["stock"] and audit["rows"]==3*n+5 and
          audit["revision"]==5*n+1 and audit["groups"]==dict(reservationsByItem=4,salesByItem=4,
          paymentsByOrder=3*unit,shipmentsByOrder=2*unit,refundsByPayment=3*unit),"final image")
    amounts=[t["amount"] for t in expected["Payment"].values()]
    check(experiment["refunded"]==sum(t["amount"] for t in expected["Refund"].values())
          and experiment["revenue"]==sum(t["total"] for t in expected["Order"].values() if t["status"]==3)
          and sum(amounts)==experiment["revenue"]+experiment["refunded"],"payment audit")
    check(set(data["races"])=={"lastUnit","shipOrCancel","lastRefund"},"race scenarios")
    for kind,row in data["races"].items():
        stats=row["stats"]
        check(stats["committed"]==rounds and stats["conflict"]==stats["retry_blocked"]==rounds*(AGENTS-1)
              and row["audit"]["revision"]==1+rounds*{"lastUnit":9,"shipOrCancel":4,"lastRefund":6}[kind],
              "competing writes")
        check(sum(stats.get(k,0) for k in {"lastUnit":["reserve"],"shipOrCancel":["cancelPaid","ship"],
              "lastRefund":["refundFinal"]}[kind])==rounds,"winner")
    diagnostics=data["diagnostics"]
    check(len(diagnostics)==len(list(cases()))+len(dynamic_cases()),"corpus")
    totals=Counter()
    for row in diagnostics:
        if row["valid"]:
            totals["valid"]+=1
            totals["false_rejection"]+=int(row["stage"]!="accepted")
        else:
            totals["invalid"]+=1
            totals[row["stage"]]+=1
            totals[row["kind"]]+=1
    return dict(totals,writes=5*n,reads=n,committed_races=rounds*3,blocked_retries=rounds*3*(AGENTS-1),
                retries=retries,gross=sum(amounts))


def comparable(rows):
    return [(r["label"],r["kind"],r["action"],r["proposal"],r["valid"],r["stage"],
             r.get("error",{}).get("code"),r.get("rows")) for r in rows]


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--orders",type=int,default=40000)
    parser.add_argument("--rounds",type=int,default=100)
    parser.add_argument("--output",type=Path,default=OUTPUT)
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    if args.check:
        data=json.loads(args.output.read_text())
        check(data["summary"]==summarize(data),"invalid summary")
        check(comparable(data["diagnostics"])==comparable(diagnostics()),"diagnostics changed")
    else:
        check(args.orders>=40 and args.orders%(AGENTS*5)==0 and args.rounds>=1,"workload size")
        data=dict(orders=args.orders,rounds=args.rounds,agents=AGENTS,
                  python=platform.python_version(),z3=z3.get_version_string(),
                  diagnostics=diagnostics(),mixed=mixed(args.orders),races=races(args.rounds))
        data["summary"]=summarize(data)
        args.output.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(data["summary"],indent=2))
