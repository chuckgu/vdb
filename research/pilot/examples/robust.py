"""Run python -m examples.robust."""
from examples.schedule import model, rows, GAP
from vdb import Database

schedule=dict(id="march",plan="pay",stages=[
    dict(due=1,payments=[dict(kind="funding",ref="cash",source=2,destination=1,
                                 amount=500,arrival=dict(latest=3,cancelable=True))]),
    dict(due=2,payments=[dict(kind="payroll",ref="wage",source=1,destination=2,
                                 amount=dict(min=1400,max=1800))],
         reserves=[dict(account=2,minimum=1900)],requires=[GAP+" >= 250"]),
    dict(due=3,payments=[])])
extra=[dict(due=2,payments=[dict(kind="reserve",source=1,destination=2,amount=200)])]

if __name__=="__main__":
    with Database(ontology=model) as db:
        db.seed(rows)
        db.install_schedule(schedule,1,"robust")
        print(db.add_obligations("march",extra,0,1)["rules"])
        db.observe_schedule("march",{"cash":{"earliest":2}},1,1)
        db.settle_schedule("march",1)
        print(db.observe_schedule("march",{"cash":"cancelled","wage":1500},3,1)["rules"])
        for due in (2,3):
            print(db.settle_schedule("march",due))
        print(db.audit("Account"))
