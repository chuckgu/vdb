"""Run python -m examples.schedule."""
from examples.resolution import model, rows, GAP
from vdb import Database, DBError

schedule = dict(id="quarter",plan="pay",stages=[
    dict(due=1,payments=[dict(kind="funding",source=2,destination=1,amount=500)]),
    dict(due=2,payments=[dict(kind="payroll",source=1,destination=2,amount=1600),
                         dict(kind="reserve",source=1,destination=2,amount=200)],
         reserves=[dict(account=2,minimum=1900)],requires=[GAP+" >= 250"])
])

if __name__ == "__main__":
    with Database(ontology=model) as db:
        db.seed(rows)
        for mode in ("gross","exact"):
            plan=db.plan_schedule(schedule,1,mode)
            print(mode,plan["rules"][0])
        db.install_schedule(schedule,1)
        print(db.transact("pay","spend",1,2,4690)["status"])
        print(db.transact("pay","extra",1,2,1)["status"])
        try:
            db.run("edit_Reserve_amount",dict(targetId=1,newValue=10249))
        except DBError as e:
            if e.error["code"]!="schedule_conflict":
                raise
            print("준비금 보호",e.error["condition"])
        for due in (1,2):
            print(db.settle_schedule("quarter",due))
        print(db.audit("Account"))
