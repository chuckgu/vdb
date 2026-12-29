"""Run python -m examples.commerce from the project root."""
import json
from copy import deepcopy
from pathlib import Path

from vdb import DBError, Database

model=json.loads(Path(__file__).with_name("commerce_ontology.json").read_text())


def opening(units=5,items=1):
    return {k:[] for k in model["concepts"]} | {
        "Customer":[dict(id=1)],
        "Stock":[dict(id=k,initial=units,onHand=units,reserved=0,sold=0) for k in range(1,items+1)]}


def candidate(action):
    rule=model["workflow"]["actions"][action]
    return deepcopy(dict(where=rule["requires"],effects=rule["effects"]))


fanout={"from":"Payment","join":[{"from":"Refund","as":"r","left":"id","right":"charge"}],
        "sum":{"gross":"amount"}}
revenue={"from":"Order","where":["status == 3"],"sum":{"shippedRevenue":"total"}}


if __name__=="__main__":
    with Database(ontology=model) as db:
        db.seed(opening())
        invalid=candidate("ship")
        invalid["where"][0]="Order_status >= 2"
        for attempt in (lambda: db.prepare_action("loose","ship",invalid),
                        lambda: db.prepare("doubleCount",fanout)):
            try:
                attempt()
            except DBError as e:
                print(e.error)
        safe=candidate("reserve")
        safe["where"][-1]="Stock_reserved + Order_qty <= Stock_onHand"
        db.prepare_action("hold","reserve",safe)
        db.run_action("place",dict(oid=1,sku=1,cid=1,units=2,quote=9000))
        db.run_action("hold",dict(oid=1,sku=1))
        db.run_action("pay",dict(oid=1,pid=10,cash=9000))
        db.run_action("ship",dict(oid=1,sku=1,sid=20))
        db.prepare("sales",revenue)
        print(db.run("sales"))
        print(db.records("Stock"))
        print(db.audit_workflow())
