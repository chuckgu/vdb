import json
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from itertools import product
from pathlib import Path
from unittest.mock import patch

from examples.robust import model, rows, schedule, extra
from vdb import Database, DBError


class RobustTests(unittest.TestCase):
    def db(self,native=False):
        db=Database(ontology=model)
        self.addCleanup(db.close)
        db.seed(rows)
        if native:
            db.enable_commits("pay",partitions=4)
        return db

    def reject(self,method,*args,code=None):
        with self.assertRaises(DBError) as error:
            method(*args)
        if code:
            self.assertEqual(error.exception.error["code"],code)
        return error.exception.error

    def test_symbolic_no_rows_and_separate_admission(self):
        db=self.db()
        spec=deepcopy(schedule)
        spec["stages"][1]["payments"][0]["amount"]["max"]=5991
        with patch.object(db,"_data",None):
            plan=db.plan_schedule(spec,1,"robust")
        self.assertIn("arrival_prefix",plan["lemmas"])
        self.assertEqual(plan["rules"][0]["minimum_free"],{"1":5991,"2":1000})
        self.assertEqual(len(plan["rules"]),1)
        err=self.reject(db.install_schedule,spec,1,"robust",code="schedule_conflict")
        self.assertEqual((err["required"],err["available"]),(5991,5990))

    def test_independent_exhaustive_oracle(self):
        db=self.db()
        rng=random.Random(14)
        for i in range(36):
            # Two overlapping windows and two intervals. The oracle concretizes
            # every outcome, then executes its sorted transfers from zero.
            stages=[dict(due=d,payments=[],reserves=[dict(account=rng.randint(1,2),
                          minimum=rng.randint(0,8))]) for d in (1,2,3)]
            choices=[]
            for j,due in enumerate((1,2,1,2,3)):
                s=rng.randint(1,2)
                t=dict(source=s,destination=3-s,ref="v"+str(j))
                if j<2:
                    a=rng.randint(1,5)
                    last=rng.randint(due+1,3)
                    optional=bool(i & (1<<j))
                    t.update(kind="funding",amount=a,arrival=dict(latest=last,cancelable=optional))
                    choices.append([(d,s,a) for d in range(due,last+1)]+([(due,s,0)] if optional else []))
                elif j<4:
                    t.update(kind="payroll",amount=dict(min=1,max=3))
                    choices.append([(due,s,a) for a in range(1,4)])
                else:
                    del t["ref"]
                    t.update(kind="reserve",amount=2)
                    choices.append([(due,s,2)])
                stages[due-1]["payments"].append(t)
            worst=[0,0,0]
            for trace in product(*choices):
                wallet=[0,0,0]
                for d in (1,2,3):
                    # Stable order by original due, then insertion order.
                    for j in (0,2,1,3,4):
                        at,s,a=trace[j]
                        if at==d:
                            wallet[s]-=a
                            wallet[3-s]+=a
                            worst[s]=max(worst[s],-wallet[s])
                    r=stages[d-1]["reserves"][0]
                    k=r["account"]
                    worst[k]=max(worst[k],r["minimum"]-wallet[k])
            p=db.plan_schedule(dict(id="plan",plan="pay",stages=stages),1,"robust")
            self.assertEqual(p["rules"][0]["minimum_free"],
                             {str(k):v for k,v in enumerate(worst) if v})

    def test_monotone_observations_and_partial_delay(self):
        for native in (False,True):
            db=self.db(native)
            db.install_schedule(schedule,1,"robust")
            self.reject(db.settle_schedule,"march",1,code="unresolved")
            self.assertEqual(db.transact("pay","limit",1,2,4190)["status"],"committed")
            self.assertEqual(db.transact("pay","blocked",1,2,1)["condition"],"scheduled")
            update=db.observe_schedule("march",{"cash":{"earliest":2}},0,1)
            self.assertEqual(update["hold_delta"],0)
            db.settle_schedule("march",1)
            for bad in (1,4,True,{"earliest":2},None):
                self.reject(db.observe_schedule,"march",{"cash":bad},2,1)
            self.reject(db.observe_schedule,"march",{"cash":2,"wage":1801},2,1)
            self.assertEqual(db.schedule_status()["observations"],{"cash":{"earliest":2}})
            fixed=db.observe_schedule("march",{"cash":2,"wage":1400},2,1)
            self.assertEqual(fixed["rules"][0]["minimum_free"],{"1":900,"2":1000})
            self.reject(db.observe_schedule,"march",{"cash":"cancelled"},3,1)
            self.assertEqual(db.transact("pay","released",1,2,900)["status"],"committed")
            self.reject(db.settle_schedule,"march",2,2,code="stale_schedule")
            self.assertEqual(db.settle_schedule("march",2,3)["payments"],2)
            db.settle_schedule("march",3)
            self.assertTrue(db.audit("Account")["replay_ok"])

    def test_latest_guaranteed_before_or_after_payroll(self):
        db=self.db()
        spec=deepcopy(schedule)
        slot=spec["stages"][0]["payments"][0]["arrival"]
        slot["cancelable"]=False
        for latest,bound in ((2,1300),(3,1800)):
            slot["latest"]=latest
            self.assertEqual(db.plan_schedule(spec,1,"robust")["rules"][0]["minimum_free"]["1"],bound)
        db.install_schedule(spec,1,"robust")
        self.reject(db.observe_schedule,"march",{"cash":"cancelled"},0,1)
        result=db.observe_schedule("march",{"cash":{"earliest":3},"wage":1800},0,1)
        self.assertEqual(result["waiting"],{})
        for due,count in ((1,0),(2,1),(3,1)):
            self.assertEqual(db.settle_schedule("march",due)["payments"],count)

    def test_amendment_race_dry_run_rollback_and_policy(self):
        db=self.db(True)
        db.install_schedule(schedule,1,"robust")
        before=db.schedule_status()
        for args,code in (([dict(due=1,payments=[],reserves=[dict(account=1,minimum=6000)])],"schedule_conflict"),
                          ([schedule["stages"][1]],"schedule"),([],"schedule")):
            self.reject(db.add_obligations,"march",args,0,1,code=code)
        self.reject(db.add_obligations,"march",extra,0,2,code="stale_ontology")
        self.assertFalse(db.add_obligations("march",extra,0,1,dry_run=True)["applied"])
        self.assertEqual(db.schedule_status(),before)
        def attempt(_):
            try:
                return db.add_obligations("march",extra,0,1)["applied"]
            except DBError as e:
                return e.error["code"]
        with ThreadPoolExecutor(4) as pool:
            self.assertCountEqual(pool.map(attempt,range(4)),[True]+["stale_schedule"]*3)
        db.observe_schedule("march",{"cash":"cancelled"},1,1)
        db.evolve(deepcopy(model),1)
        self.assertEqual(db.schedule_status()["observations"],{"cash":"cancelled"})
        self.assertEqual(db.transact("pay","fail",1,2,3991)["condition"],"scheduled")
        db.settle_schedule("march",1)
        self.reject(db.add_obligations,"march",[dict(extra[0],due=1)],3,2)
        db.add_obligations("march",[dict(extra[0],due=5)],3,2)
        db.observe_schedule("march",{"wage":1800},4,2)
        for due in (2,3,5):
            db.settle_schedule("march",due)
        self.assertEqual(db.audit("Account")["commits"],3)

    def test_persistence_and_failure_atomicity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"ledger"
            with Database(ontology=model,path=path) as db:
                db.seed(rows)
                db.install_schedule(schedule,1,"robust")
                db.add_obligations("march",extra,0,1)
                db.observe_schedule("march",{"cash":{"earliest":2}},1,1)
                db.settle_schedule("march",1)
            with Database(path=path) as db:
                self.assertEqual(db.schedule_status()["generation"],3)
                self.assertEqual(db.settle_schedule("march",1)["status"],"replayed")
                before=path.read_bytes()
                with patch("vdb.engine.os.replace",side_effect=OSError):
                    self.assertRaises(OSError,db.observe_schedule,"march",{"cash":3},3,1)
                self.assertEqual(path.read_bytes(),before)
                db.observe_schedule("march",{"cash":3,"wage":1500},3,1)
                db.settle_schedule("march",2)
            with Database(path=path) as db:
                db.settle_schedule("march",3)
                self.assertEqual(db.audit("Account")["current_total"],10000)
            bad=json.loads(path.read_text())
            bad["schedule"]["observations"]["wage"]=1499
            path.write_text(json.dumps(bad))
            self.reject(Database,None,path,code="storage")
            bad["schedule"]["observations"].update(wage=1500,cash="cancelled")
            path.write_text(json.dumps(bad))
            self.reject(Database,None,path,code="storage")

    def test_shared_payer_at_worst_case(self):
        db=self.db(True)
        db.install_schedule(schedule,1,"robust")
        db.add_obligations("march",extra,0,1)
        gate=threading.Barrier(8,timeout=20)
        def spend(i):
            tasks=[dict(source=1,destination=2,amount=10,request_id=f"t{i}.{k}")
                   for k in range(100)]
            gate.wait()
            return db.transact_many("pay",tasks)["results"]
        with ThreadPoolExecutor(8) as pool:
            replies=[r for line in pool.map(spend,range(8)) for r in line]
        self.assertEqual(sum(r["status"]=="committed" for r in replies),399)
        self.assertEqual(sum(r.get("condition")=="scheduled" for r in replies),401)
        db.observe_schedule("march",{"cash":"cancelled","wage":1800},1,1)
        for due in (1,2,3):
            db.settle_schedule("march",due)
        audit=db.audit("Account")
        self.assertEqual((audit["current_total"],audit["minimum_balance_ever"]),(10000,10))

    def test_bad_specs_and_cli(self):
        db=self.db()
        for change in ({"source":1},{"amount":True},{"ref":None},{"ref":"wage"},
                       {"arrival":{"latest":4,"cancelable":False}},{"kind":"reserve"}):
            bad=deepcopy(schedule)
            bad["stages"][0]["payments"][0].update(change)
            self.reject(db.plan_schedule,bad,1,"robust")
        self.reject(db.plan_schedule,schedule,1)
        tasks=[dict(op="seed",data=rows),dict(op="install_schedule",schedule=schedule,
                expected_version=1,mode="robust"),dict(op="add_obligations",schedule_id="march",
                additions=extra,expected_generation=0,expected_version=1),dict(op="observe_schedule",
                schedule_id="march",observations={"cash":"cancelled"},expected_generation=1,expected_version=1)]
        out=subprocess.check_output([sys.executable,"-B","-m","vdb","--ontology","examples/ontology.json"],
                text=True,input="".join(json.dumps(t)+"\n" for t in tasks),cwd=Path(__file__).parents[1])
        for line in out.splitlines():
            self.assertTrue(json.loads(line)["ok"],line)


if __name__=="__main__":
    unittest.main()
