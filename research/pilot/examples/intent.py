"""Run python -m examples.intent."""
from pathlib import Path
import json
from vdb import Database

model = json.loads(Path(__file__).with_name("intent_ontology.json").read_text())
sales = dict(goal="shippedSales", period=[10,20], by=["buyer"])
refunds = dict(goal="refundAmount", period=[10,20], by=["buyer","product"])
wrong_day = {"from":"Order", "sum":{"revenue":"total"}, "group_by":["customer"],
             "where":["status == 3","orderedDay >= 10","orderedDay < 20"]}


def seed(db):
    # Logical days. Boundary dates and split refunds are intentional.
    db.seed({k:[] for k in model["concepts"]} | {
        "Customer":[dict(id=k) for k in (10,20,30)],
        "Stock":[dict(id=k,initial=k*120,onHand=k*120,reserved=0,sold=0) for k in (1,2,3)]})
    # Each tuple gives customer, item, qty, quote, order date, final state,
    # payment date, dispatch date, and individual refunds (day, amount).
    events=[
        (10,1,2,200, 7,3, 8,10,[]),
        (10,2,1,130,10,3,11,12,[]),
        (20,1,3,390,12,3,14,19,[]),
        (30,2,1,110,18,3,18,20,[]),
        (10,3,1,120, 4,3, 6, 9,[]),
        (30,3,1,150,15,3,15,16,[]),
        (20,2,1,180,10,6,10, 0,[(11,60),(18,120)]),
        (10,1,1, 90, 7,5, 9, 0,[(10,20),(20,25)]),
        (20,1,2,240,11,5,12, 0,[(19,50)]),
        (30,1,1,140,14,6,16, 0,[(17,140)]),
        (10,2,2,260,10,4, 0, 0,[]),
        (20,1,2,210,19,1, 0, 0,[]),
        (20,2,1,160,11,0, 0, 0,[]),
        (30,1,3,330,12,2,14, 0,[]),
        (10,1,1, 80,20,2,20, 0,[]),
        (30,2,2,290, 2,6, 5, 0,[( 9,290)]),
    ]
    def post(action,**kw):
        db.run_action(action,kw)
    for oid,(cid,sku,qty,quote,ordered,state,paid,shipped,parts) in enumerate(events,1):
        post("place",oid=oid,sku=sku,cid=cid,units=qty,quote=quote,day=ordered)
        if state==0:
            continue
        post("reserve",oid=oid,sku=sku)
        if state==4:
            post("cancelReserved",oid=oid,sku=sku)
        if not paid:
            continue
        post("pay",oid=oid,pid=100+oid,day=paid,cash=quote)
        if shipped:
            post("ship",oid=oid,sku=sku,sid=200+oid,day=shipped)
        if parts:
            post("cancelPaid",oid=oid,sku=sku)
            for j,(day,amount) in enumerate(parts):
                last=state==6 and j==len(parts)-1
                post("refundFinal" if last else "refundPart",oid=oid,pid=100+oid,
                     rid=oid*100+j,day=day,cash=amount)
    db.audit_workflow()


if __name__=="__main__":
    with Database(ontology=model) as db:
        print(db.plan_intent(sales,wrong_day))
        print(db.prepare_intent("returnsByBuyer",refunds))
        db.prepare_intent("salesByBuyer",sales)
        seed(db)
        print(db.run("salesByBuyer"))
        print(db.run("returnsByBuyer"))
