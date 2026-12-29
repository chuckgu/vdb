import json
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import z3
from examples.schedule import GAP, model, rows, schedule
from vdb import Database, DBError
from vdb.schedule import prove

ROOT=Path(__file__).resolve().parents[1]


def op(s,d,a):
    return dict(kind="payroll",source=s,destination=d,amount=a)


def simple(*payments):
    return dict(id="plan",plan="pay",stages=[dict(due=1,payments=list(payments))])


class ScheduleTests(unittest.TestCase):
    def db(self,native=False):
        db=Database(ontology=model)
        self.addCleanup(db.close)
        db.seed(rows)
        if native:
            self.assertEqual(db.enable_commits("pay")["engine"],"native")
        return db

    def error(self,code,method,*args,**kw):
        with self.assertRaises(DBError) as c:
            method(*args,**kw)
        self.assertEqual(c.exception.error["code"],code,c.exception.error)

    def test_planning_is_conditional_and_no_row_access(self):
        db=self.db()
        with patch.object(db,"_data",None):
            exact=db.plan_schedule(schedule,1)
            gross=db.plan_schedule(schedule,1,mode="gross")
        self.assertEqual(exact["rules"][0]["minimum_free"],{"1":1300,"2":600})
        self.assertEqual(gross["rules"][0]["minimum_free"],{"1":1800,"2":2400})
        self.assertEqual(exact["rules"][1]["minimum_free"],{"1":1800,"2":100})
        self.assertIn("weakest_precondition",exact["lemmas"])
        self.assertNotIn("weakest_precondition",gross["lemmas"])
        impossible=simple(op(1,2,5991))
        self.assertTrue(db.plan_schedule(impossible,1))
        self.error("schedule_conflict",db.install_schedule,impossible,1)
        self.assertIsNone(db.schedule_status())
        self.assertEqual(db.describe()["revision"],1)

    def test_exact_iff_exhaustive_prefix_oracle(self):
        db=self.db()
        gen=random.Random(701)
        for _ in range(20):
            stages=[dict(due=i,payments=[op(s,3-s,gen.randint(1,3))
                       for s in gen.choices([1,2],k=3)],
                       reserves=[dict(account=2,minimum=gen.randint(1,5))]) for i in (1,2)]
            p=db.plan_schedule(dict(id="x",plan="pay",stages=stages),1)
            for pos in (0,1):
                floor=p["rules"][pos]["minimum_free"]
                for x in range(15):
                    for y in range(15):
                        values=[0,x,y]
                        possible=True
                        for stage in stages[pos:]:
                            for move in stage["payments"]:
                                values[move["source"]]-=move["amount"]
                                values[move["destination"]]+=move["amount"]
                                possible &= min(values)>=0
                            possible &= values[2]>=stage["reserves"][0]["minimum"]
                        self.assertEqual(possible,x>=floor.get("1",0) and y>=floor.get("2",0))

    def test_future_credit_cannot_cover_earlier_debit(self):
        db=self.db()
        earlier=simple(op(1,2,6000),op(2,1,6000))
        self.error("schedule_conflict",db.install_schedule,earlier,1)
        self.assertEqual(db.plan_schedule(earlier,1)["rules"][0]["minimum_free"],{"1":6000})
        earlier["stages"][0]["payments"].reverse()
        self.assertEqual(db.plan_schedule(earlier,1)["rules"][0]["minimum_free"],{"2":6000})

    def test_boundaries_release_and_duplicate(self):
        for native in (False,True):
            db=self.db(native)
            plan=deepcopy(schedule)
            out=db.install_schedule(plan,1)
            plan["stages"][0]["payments"][0]["amount"]=1
            out["rules"][0]["minimum_free"].clear()
            self.assertEqual(db.transact("pay","x",1,2,4690)["status"],"committed")
            self.assertEqual(db.transact("pay","x",1,2,4690)["status"],"replayed")
            self.assertEqual(db.transact("pay","one",1,2,1)["condition"],"scheduled")
            self.error("schedule",db.settle_schedule,"quarter",2)
            self.error("schedule",db.install_schedule,schedule,1)
            self.error("input",db.transact,"pay","@due/quarter/1/0",2,1,500)
            a=db.settle_schedule("quarter",1)
            self.assertEqual(a["revision"],db.settle_schedule("quarter",1)["revision"])
            self.assertEqual(db.transact("pay","one",1,2,1)["condition"],"scheduled")
            db.settle_schedule("quarter",2)
            self.assertEqual(db.settle_schedule("quarter",2)["status"],"replayed")
            self.assertEqual(db.transact("pay","release",2,1,1900)["status"],"committed")
            self.assertTrue(db.audit("Account")["replay_ok"])
            self.assertEqual(db.schedule_status()["rules"],[])

    def test_aggregate_guard_covers_all_updates_then_expires(self):
        db=self.db()
        db.install_schedule(schedule,1)
        for due in (1,2):
            db.run("edit_Reserve_amount",dict(targetId=1,newValue=10250))
            prior=db.describe()["revision"]
            self.error("schedule_conflict",db.run,"edit_Reserve_amount",dict(targetId=1,newValue=10249))
            self.assertEqual(db.describe()["revision"],prior)
            db.settle_schedule("quarter",due)
        db.run("edit_Reserve_amount",dict(targetId=1,newValue=10249))
        self.assertTrue(db.proof_values(["books"],"checked")["values"]["books"])

    def test_checkpoints_and_early_release(self):
        db=self.db()
        monthly=dict(id="period",plan="pay",stages=[
            dict(due=1,payments=[],requires=[GAP+" >= 300"],reserves=[dict(account=1,minimum=5000)]),
            dict(due=3,payments=[op(1,2,3000)],requires=[GAP+" >= 150"])])
        db.install_schedule(monthly,1)
        self.assertEqual(db.transact("pay","one",1,2,1000)["condition"],"scheduled")
        self.error("schedule_conflict",db.run,"edit_Reserve_amount",dict(targetId=1,newValue=10200))
        db.settle_schedule("period",1)
        db.run("edit_Reserve_amount",dict(targetId=1,newValue=10200))
        self.assertEqual(db.transact("pay","one",1,2,1000)["status"],"committed")
        db.settle_schedule("period",3)
        self.assertEqual(db.audit("Account")["commits"],2)

    def test_policy_revalidation_and_live_synthesis(self):
        db=self.db(True)
        db.install_schedule(simple(op(1,2,5850)),1)
        m=deepcopy(model)
        m["invariants"]["available"]["assert"]="balance - held >= 300"
        self.error("schedule_conflict",db.evolve,m,1)
        self.assertEqual(db.ontology_plan()["version"],1)
        req=dict(agent="risk",base_version=1,ontology=m,objectives={
            "available":dict(min=80,max=350,must=["balance - held >= 100"])})
        r=db.resolve_ontology([req],1)
        self.assertTrue(r["applied"])
        self.assertEqual(r["resolution"]["settings"]["available"]["chosen"],140)
        self.assertEqual(db.transact("pay","x",1,2,1)["condition"],"scheduled")
        db.settle_schedule("plan",1)
        self.assertEqual(db.audit("Account")["minimum_balance_ever"],150)

    def test_restore_mid_program_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"ledger"
            with Database(ontology=model,path=path) as db:
                db.seed(rows)
                db.install_schedule(schedule,1)
                db.settle_schedule("quarter",1)
                db.evolve(deepcopy(model),1)
            with Database(path=path) as db:
                self.assertEqual(db.schedule_status()["next_due"],2)
                self.assertEqual(db.settle_schedule("quarter",1)["status"],"replayed")
                self.assertEqual(db.transact("pay","blocked",1,2,4691)["condition"],"scheduled")
                prior=path.read_bytes()
                with patch("vdb.engine.os.replace",side_effect=OSError):
                    self.assertRaises(OSError,db.settle_schedule,"quarter",2)
                self.assertEqual(path.read_bytes(),prior)
                self.assertEqual(db.schedule_status()["next_due"],2)
                db.settle_schedule("quarter",2)
            with Database(path=path) as db:
                self.assertEqual(db.audit("Account")["commits"],3)
                self.assertIsNone(db.schedule_status()["next_due"])
            image=json.loads(path.read_text())
            image["schedule"]["stamps"].pop()
            path.write_text(json.dumps(image))
            self.error("storage",Database,path=path)

    def test_native_install_before_enable_shared_source_and_drain(self):
        db=self.db()
        db.install_schedule(schedule,1)
        db.enable_commits("pay",partitions=8)
        store=db._native
        gate=threading.Barrier(9,timeout=25)
        apply,sync=store.lib.vdb_apply,store.sync
        release=threading.Event()
        def pause(*args):
            gate.wait()
            self.assertTrue(release.wait(25))
            return apply(*args)
        def drain(*args):
            release.set()
            return sync(*args)
        def worker(i):
            return db.transact_many("pay",[dict(request_id=f"{i}-{j}",source=1,
                                                destination=2,amount=1) for j in range(720)])
        with patch.object(store.lib,"vdb_apply",pause),patch.object(store,"sync",drain),ThreadPoolExecutor(8) as pool:
            jobs=[pool.submit(worker,i) for i in range(8)]
            gate.wait()
            db.settle_schedule("quarter",1)
            results=[r for job in jobs for r in job.result()["results"]]
        self.assertEqual(sum(r["status"]=="committed" for r in results),4690)
        self.assertEqual(sum(r.get("condition")=="scheduled" for r in results),1070)
        db.settle_schedule("quarter",2)
        self.assertEqual(db.audit("Account")["commits"],4693)

    def test_bad_programs_and_unproved_never_activate(self):
        db=self.db()
        for p in (simple(op(1,1,1)),simple(op(1,2,True)),simple(op(4,2,3)),simple(),
                  dict(id="x",plan="pay",stages=[dict(due=1,payments=[],requires=["sum(Account.held) >= 0"])])):
            with self.assertRaises(DBError):
                db.install_schedule(p,1)
        self.error("stale_ontology",db.install_schedule,schedule,3)
        self.error("schedule",db.install_schedule,schedule,1,mode="unchecked")
        self.assertIsNone(db.schedule_status())
        prove.cache_clear()
        with patch("vdb.schedule.solver") as mock:
            mock.return_value.check.return_value=z3.unknown
            self.error("unproved",db.install_schedule,schedule,1)
        self.assertIsNone(db.schedule_status())

    def test_cli(self):
        commands=[dict(op="seed",data=rows),dict(op="plan_schedule",schedule=schedule,expected_version=1),
                  dict(op="install_schedule",schedule=schedule,expected_version=1),
                  dict(op="settle_schedule",schedule_id="quarter",due=1),dict(op="schedule_status")]
        output=subprocess.check_output([sys.executable,"-B","-m","vdb","--ontology","examples/ontology.json"],
                                      input="\n".join(map(json.dumps,commands)).encode(),cwd=ROOT)
        r=json.loads(output.splitlines()[-1])["value"]
        self.assertEqual(r["next_due"],2)
