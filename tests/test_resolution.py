import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from examples.resolution import GAP, model, rows, proposals
from vdb import Database, DBError

ROOT = Path(__file__).resolve().parents[1]


def offer(agent, label, predicate, lo=None, hi=None, must=(), table=None, base=model):
    m = deepcopy(base)
    rule = {"assert":predicate}
    if table:
        rule["each"] = table
    m["invariants"][label] = rule
    p = dict(agent=agent, ontology=m, base_version=1)
    if lo is not None:
        p["objectives"] = {label:dict(min=lo, max=hi, must=list(must))}
    return p


def gap(agent, n, lo, hi, label="coverage", **kw):
    return offer(agent,label,f"{GAP} >= {n}",lo,hi,**kw)


def choices(res):
    return {k:v["chosen"] for k,v in res["resolution"]["settings"].items()}


class ResolutionTests(unittest.TestCase):
    def open(self, base=model):
        db=Database(ontology=base)
        self.addCleanup(db.close)
        db.seed(rows)
        return db

    def fails(self, code, fn, *a, **kw):
        with self.assertRaises(DBError) as ctx:
            fn(*a,**kw)
        self.assertEqual(ctx.exception.error["code"],code)

    def test_minimax_independent_of_order_and_no_mutable_aliases(self):
        db=self.open()
        q=proposals()
        original=deepcopy(q)
        p=db.plan_resolution(q,1)
        self.assertEqual(p["attempts"],[])
        self.assertEqual(choices(p), {"coverage":260})
        self.assertEqual(p["resolution"]["cost"],dict(worst=20,total=40))
        res=db.resolve_ontology(q[::-1],1)
        self.assertEqual(choices(p), choices(res))
        self.assertEqual(res["resolution"]["proved_goals"],2)
        self.assertEqual(res["work"]["sum_rows"],0)
        self.assertEqual(q,original)
        q[0]["objectives"]["coverage"]["must"].clear()
        res["resolution"]["settings"]["coverage"]["authors"]["risk"]["must"].clear()
        self.assertTrue(db.ontology_history()[-1]["objectives"]["coverage"]["risk"]["must"])
        self.fails("invariant",db.run,"edit_Reserve_amount",dict(targetId=1,newValue=10259))
        self.assertTrue(db.proof_values(["coverage"],"checked")["values"]["coverage"])

    def test_minimax_tie_breaks_match_bruteforce(self):
        db=self.open()
        for x,y,z in [(2,7,4),(6,1,4),(1,6,6)]:
            requests=[gap(str(i),v,0,10) for i,v in enumerate((x,y,z))]
            r=db.plan_resolution(requests,1)
            scores=[(max(abs(j-v) for v in (x,y,z)),sum(abs(j-v) for v in (x,y,z)),j)
                    for j in range(11)]
            self.assertEqual(choices(r)["coverage"],min(scores)[2])

    def test_fixed_coauthor_is_a_pin_and_remains_immutable(self):
        db=self.open()
        fixed = offer("fixed","coverage",GAP+" >= 254")
        r=db.plan_resolution(proposals()+[fixed],1)
        self.assertEqual(choices(r)["coverage"],254)
        fixed["ontology"]["invariants"]["coverage"]["assert"]=GAP+" >= 510"
        r=db.plan_resolution(proposals()+[fixed],1)
        self.assertEqual(r["selected"],[])
        self.assertFalse(db.plan_resolution([fixed, offer("other","coverage",GAP+" >= 300")],1)["selected"])

    def test_hard_goals_use_counterexample_not_a_single_satisfying_state(self):
        db=self.open()
        req=gap("purpose",100,0,500,must=["sum(Reserve.amount) >= sum(Account.balance) + 287"])
        p=db.plan_resolution([req],1)
        self.assertEqual(choices(p),dict(coverage=287))
        self.assertTrue(p["resolution"]["refinements"])
        bad=gap("no",100,0,200,must=[GAP+" >= 280"])
        p=db.resolve_ontology([bad],1)
        self.assertEqual(p["withheld"],["no"])
        self.assertEqual(p["conflicts"][0]["detail"]["code"],"no_solution")
        self.assertEqual(p["attempts"],[])

    def test_current_and_future_policy_are_separate(self):
        db=self.open()
        q=proposals()
        self.assertEqual(choices(db.resolve_ontology(q,1,dry_run=True))["coverage"],260)
        db.run("edit_Reserve_amount",dict(targetId=1,newValue=10250))
        self.assertEqual(choices(db.plan_resolution(q,1))["coverage"],260)
        result=db.resolve_ontology(q,1)
        self.assertEqual(choices(result)["coverage"],250)
        self.assertEqual(result["resolution"]["evidence"]["coverage"],250)
        self.assertEqual(result["selected"],["risk","treasury"])
        self.fails("stale_ontology",db.resolve_ontology,q,1)

    def test_no_feasible_live_setting_no_publication(self):
        db=self.open()
        db.run("edit_Reserve_amount",dict(targetId=1,newValue=10190))
        before=db.describe(),db.proof_graph()
        r=db.resolve_ontology(proposals(),1)
        self.assertFalse(r["applied"])
        self.assertEqual(r["selected"],[])
        self.assertTrue(all(x["phase"]=="data" for x in r["conflicts"]))
        self.assertEqual((db.describe(),db.proof_graph()),before)

    def test_impossible_negative_sum_is_not_an_optimization_witness(self):
        db=self.open()
        p=offer("caps","cap","-sum(Account.held) >= 20",0,30)
        self.assertEqual(choices(db.plan_resolution([p],1)),dict(cap=0))
        self.assertFalse(db.resolve_ontology([p],1)["applied"])

    def test_never_relax_prior_assertions_or_type_bounds(self):
        m=deepcopy(model)
        m["invariants"]["minimum"]={"assert":GAP+" >= 200"}
        db=self.open(m)
        r=db.plan_resolution([gap("p",50,0,300,label="minimum",base=m)],1)
        self.assertEqual(choices(r),{"minimum":200})
        self.assertTrue(r["resolution"]["refinements"])
        fixed=offer("decrease","minimum",GAP+" >= 10",base=m)
        r=db.resolve_ontology([fixed],1)
        self.assertFalse(r["applied"])
        self.assertEqual(r["conflicts"][0]["detail"]["code"],"lost_guarantee")
        weakened=deepcopy(m)
        weakened["concepts"]["Reserve"]["amount"]["min"]=-1
        r=db.plan_resolution([dict(agent="other",base_version=1,ontology=weakened)],1)
        self.assertFalse(r["selected"])

    def test_disjoint_ranges_do_not_choose_winners_or_split_proposal(self):
        db=self.open()
        a=gap("a",120,100,150)
        a["ontology"]["invariants"]["extra"]={"each":"Account","assert":"held <= 88"}
        b=gap("b",250,230,300)
        c=offer("c","survivor",GAP+" >= 50")
        for order in ((a,b,c),(c,b,a)):
            r=db.plan_resolution(list(order),1)
            self.assertEqual(r["selected"],["c"])
            self.assertNotIn("extra",r["candidate"]["invariants"])
            self.assertEqual(r["withheld"],["a","b"])
            self.assertEqual(r["conflicts"][0]["detail"]["intervals"]["coverage"],
                             dict(a=[100,150],b=[230,300]))

    def test_cross_label_conflict_and_brute_force_solution(self):
        db=self.open()
        low=gap("a",350,200,400,"low")
        high=offer("b","high",GAP+" <= 250",200,400)
        r=db.resolve_ontology([high,low],1)
        self.assertEqual(choices(r),dict(low=300,high=300))
        self.assertEqual(r["resolution"]["cost"],dict(worst=50,total=100))
        self.fails("invariant",db.run,"edit_Reserve_amount",dict(targetId=1,newValue=10301))

    def test_existing_rows_supply_exact_extremum_after_failure(self):
        db=self.open()
        group=[offer("a","limit","held <= 5",3,20,["held <= 15"],"Account"),
               offer("b","limit","held <= 7",3,20,["held <= 16"],"Account")]
        self.assertEqual(choices(db.plan_resolution(group,1)),dict(limit=6))
        result=db.resolve_ontology(group,1)
        self.assertEqual(choices(result),dict(limit=10))
        self.assertEqual(len(result["attempts"]),2)
        self.assertEqual(result["objective_rows"],2)
        self.assertEqual(db.transact("pay","x",1,2,500)["status"],"committed")
        self.assertEqual(db.audit("Account")["current_total"],10000)

    def test_new_sum_feedback(self):
        db=self.open()
        p=offer("a","hold","sum(Account.held) >= 50",5,100)
        r=db.resolve_ontology([p],1)
        self.assertEqual(choices(r),dict(hold=10))
        self.assertEqual(len(r["attempts"]),2)
        self.assertEqual(r["work"]["sum_rows"],4)
        self.assertTrue(db.proof_values(["hold"],"checked")["values"]["hold"])

    def test_expressions_roles_and_units_rejected(self):
        db=self.open()
        bad=[gap("bad1",240,250,260),gap("bad2",240,True,300),
             offer("bad3","price","held <= balance",5,10,table="Account"),
             offer("bad4","amount","held <= 20",0,100,["owner >= held"],"Account"),
             offer("bad5","validate","__import__('os').system('false') >= 3",1,5)]
        bad.append(gap("bad6",100,0,200))
        bad[-1]["ontology"]["invariants"]["coverage"]={"observe":GAP+" >= 100"}
        r=db.plan_resolution(bad,1)
        self.assertEqual(r["withheld"],[f"bad{i}" for i in range(1,7)])
        x=gap("risk",200,100,300)
        y=offer("other","coverage",GAP+" <= 200",100,300)
        self.assertEqual(db.plan_resolution([x,y],1)["selected"],[])

    def test_fail_closed_on_inconclusive_search(self):
        db=self.open()
        with patch("vdb.resolution.MAX_ROUNDS",0):
            r=db.resolve_ontology(proposals(),1)
            self.assertFalse(r["applied"])
            self.assertEqual(db.describe()["revision"],1)

    def test_racing_batches_share_one_version(self):
        db=self.open()
        ready=threading.Barrier(2,timeout=15)
        def worker(_):
            ready.wait()
            try:
                return db.resolve_ontology(proposals(),1)["applied"]
            except DBError as e:
                return e.error["code"]
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(worker,range(2)),[True,"stale_ontology"])

    def test_storage_rollback_history_and_revalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"db"
            with Database(ontology=model,path=path) as db:
                db.seed(rows)
                before=path.read_bytes()
                with patch("vdb.engine.os.replace",side_effect=OSError):
                    self.assertRaises(OSError,db.resolve_ontology,proposals(),1)
                self.assertEqual(path.read_bytes(),before)
                db.resolve_ontology(proposals(),1)
                db.transact("pay","x",1,2,250)
            with Database(path=path) as db:
                self.assertEqual(db.audit("Account")["commits"],1)
                self.assertEqual(db.ontology_history()[1]["objectives"]["coverage"]["risk"]["min"],220)
                self.fails("invariant",db.run,"edit_Reserve_amount",dict(targetId=1,newValue=10250))
            state=json.loads(path.read_text())
            state["epochs"][0]["next_resolution"]["coverage"]["risk"]["must"]=[GAP+" >= 270"]
            path.write_text(json.dumps(state))
            self.fails("objective",Database,path=path)

    def test_cli(self):
        calls=[dict(op="seed",data=rows)]+[dict(op=op,proposals=proposals(),expected_version=1)
                                           for op in ("plan_resolution","resolve_ontology")]
        out=subprocess.check_output([sys.executable,"-B","-m","vdb","--ontology","examples/ontology.json"],
                                    input="\n".join(map(json.dumps,calls)).encode(),cwd=ROOT)
        result=[json.loads(line)["value"] for line in out.splitlines()]
        self.assertEqual(choices(result[-1]),dict(coverage=260))
        self.assertEqual(result[-1]["version"],2)
