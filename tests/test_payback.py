from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from bench_commits import SCHEMA, PAY, account, request
from bench_payback import review
from vdb import Database, DBError
from vdb.payback import Payback
from vdb.placement import compile_placement


def window(i, rate=1., wait=10_000):
    return dict(seen=i*1024, requests=1024, cross=round(rate*1024), wait_ns=wait*1024)


def move(duration=300_000):
    return dict(publication_ns=duration,feedback=dict(actual=dict(service_loss_ns=20_000)))


class PaybackTests(unittest.TestCase):
    def test_costs_influence_schedule_and_new_evidence_can_reverse_it(self):
        m = Payback(1024)
        w = [window(2),window(3)]
        self.assertEqual(m.evaluate([window(2)],4)["action"],"confirm_pattern")
        d = m.evaluate(w,4)
        self.assertEqual(d["action"],"plan")
        m.planned(26_000_000,100,20,True)
        expensive = m.evaluate(w,4)
        self.assertEqual(expensive["action"],"wait_for_savings")
        self.assertGreater(expensive["retry_windows"],1)
        self.assertEqual(expensive["plan_ns"],26_000_000)
        self.assertEqual(d["plan_samples"],0)
        for _ in range(9):
            m.planned(400_000,100,20,True)
        self.assertEqual(m.evaluate(w,4)["action"],"plan")
        m.published(move(30_000_000),{}, {},0.)
        self.assertEqual(m.evaluate(w,4)["action"],"wait_for_savings")
        self.assertEqual(m.evaluate(w,4)["move_ns"],30_020_000)
        self.assertEqual(m.evaluate([window(24)],4)["action"],"plan")

    def test_short_lifetimes_and_rejected_plans_lower_benefit(self):
        m = Payback(1024)
        for i in range(1,16):
            k = ((i-1)//3)*2
            m.window_closed(window(i),{"x":(i*1024,[("id",k,k+1,1)])})
        self.assertEqual(list(m.lifetimes),[3072]*4)
        d = m.evaluate([window(15)],5)
        self.assertEqual(d["age"],3072)
        self.assertLess(d["remaining"],2048)
        self.assertEqual(d["action"],"wait_for_savings")
        m.planned(300_000,100,5,False)
        self.assertLess(m.evaluate([window(15)],5)["fraction"], d["fraction"])
        self.assertEqual(m.move_samples,0)

    def test_realized_followup_and_wait_price(self):
        m = Payback(1024)
        a,b = {1:0,2:1}, {1:0,2:0}
        m.published(move(),b,a,.8)
        for i in (1,2):
            m.window_closed(window(i),{"x":(i*1024,[("id",1,2,1)])})
            self.assertEqual(m.followups,i-1)
        self.assertEqual(list(m.retention),[0])
        self.assertIsNone(m.pending)
        d = m.evaluate([window(3)],2)
        self.assertLess(d["retained"],1.)
        m.window_closed(window(4,0,9900),{})
        self.assertLess(m.evaluate([window(5)],2)["price_ns"],d["price_ns"])
        m.published(move(),a,b,.9)
        for i in (6,7):
            m.window_closed(window(i,0),{"x":(i*1024,[("id",1,2,1)])})
        self.assertEqual(list(m.retention),[0,1])
        m.published(dict(move(),reason="partial"),a,b,.4)
        self.assertEqual(m.move_samples,2)
        self.assertIsNone(m.pending)

    def test_quote_excludes_sunk_planning_cost_and_expired_traffic(self):
        m = Payback(1024)
        d = m.evaluate([window(3)],1)
        quote = dict(selected="staged",costs={"staged":dict(cost_ns=100_000)})
        d["plan_ns"] = 300_000_000
        self.assertTrue(m.approve(d,quote,.8,0))
        self.assertFalse(m.approve(d,quote,0.,0))
        self.assertFalse(m.approve(d,quote,.8,d["remaining"]+1))
        self.assertEqual(d["remaining_at_quote"],0)
        self.assertEqual(m.vetoes,2)

    def test_no_crossings_do_not_promise_a_finite_payback(self):
        d = Payback(1024).evaluate([window(3,0,5000)],4)
        self.assertIsNone(d["break_even"])
        self.assertEqual(d["action"],"wait_for_savings")
        self.assertEqual(d["savings_ns"],0)
        self.assertEqual(d["retry_windows"],4)

    def test_history_is_bounded(self):
        m = Payback(1024)
        for i in range(1,90):
            m.window_closed(window(i),{"a":(1024*i,[("x",i*2,i*2+1,1)])})
            m.evaluate([window(i)],8)
            m.planned(i,1,0,True)
            m.published(move(),{}, {},0)
        self.assertEqual((len(m.prices),len(m.lifetimes)),(24,24))
        self.assertEqual((len(m.plans),len(m.moves),len(m.decisions)),(9,9,64))

    def test_review_excludes_mixed_layout_and_empty_suffix(self):
        a,b,c = [[1,0],[2,1]],[[1,0],[2,0]],[[1,1],[2,0]]
        events = [dict(revision=2),dict(revision=5,steps=[dict(start_rev=3)]),dict(revision=7)]
        receipts = [dict(revision=i,source=1,destination=2) for i in range(2,8)]
        review(events,[(1,a),(2,b),(5,c),(7,b)],receipts)
        self.assertEqual([e["review"]["saved"] for e in events],[1,-2,0])
        self.assertEqual([e["review"]["unnecessary"] for e in events],[False,True,None])


class AutomaticTimingTests(unittest.TestCase):
    def ledger(self, enable=True):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay",PAY)
        db.ingest("accounts",[account(i,1000,i) for i in range(1,33)])
        if enable:
            db.enable_commits("pay",partitions=8,adaptive=True,window=32,
                              migration="auto",calibrate=True,timing="payback")
        return db

    @staticmethod
    def batch(name, n, dst=2):
        return [request((f"{name}-{i}",1,dst,1)) for i in range(n)]

    def test_option_and_certificates(self):
        db = self.ledger(False)
        opts = dict(adaptive=True,migration="auto",calibrate=True,timing="payback")
        for change in [dict(timing=True),dict(timing="always"),dict(calibrate=False),
                       dict(adaptive=False),dict(migration="parallel")]:
            with self.assertRaises(DBError):
                db.enable_commits("pay",**(opts|change))
        with patch.dict(db._transactions["pay"].parallel["migration"]["preserves"],status="unknown"):
            with self.assertRaises(DBError):
                db.enable_commits("pay",**opts)
        self.assertIsNone(db._native)

    def test_defer_skips_planner_and_history_is_copied(self):
        db = self.ledger()
        with patch("vdb.adaptive.compile_placement",side_effect=AssertionError):
            db.transact_many("pay",self.batch("a",128),agent="a")
        m = db.explain("pay")["adaptive"]
        self.assertEqual((m["epoch"],m["plans"],m["calibration"]["version"]),(0,0,0))
        self.assertEqual(m["payback"]["decisions"][-1]["action"],"wait_for_savings")
        m["payback"]["decisions"][0].clear()
        self.assertEqual(db.explain("pay")["adaptive"]["payback"]["decisions"][0]["at"],64)
        self.assertEqual(db.audit("accounts")["commits"],128)

    def test_approved_plan_uses_existing_publication_and_learns_once(self):
        db = self.ledger()
        with patch.object(Payback,"_price",return_value=30000), patch("z3.Solver.check",side_effect=AssertionError):
            db.transact_many("pay",self.batch("a",160),agent="agent")
        m = db.explain("pay")["adaptive"]
        self.assertEqual(m["epoch"],1)
        self.assertEqual(m["events"][0]["detected_after"],96)
        self.assertTrue(m["events"][0]["forecast"]["publish"])
        self.assertEqual(m["calibration"]["version"],1)
        self.assertEqual(m["payback"]["followups"],1)
        self.assertEqual(m["payback"]["observed_retention"],[1.])
        self.assertEqual(db.audit("accounts")["current_total"],32000)

    def test_peers_can_expire_a_plan_without_publishing_it(self):
        db = self.ledger()
        original = db._native.physical_slots()
        entered, release = Event(), Event()
        def pause(*args,**kwargs):
            entered.set()
            self.assertTrue(release.wait(15))
            return compile_placement(*args,**kwargs)
        with patch("vdb.adaptive.compile_placement",pause), patch.object(Payback,"_price",return_value=30000), \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(db.transact_many,"pay",self.batch("first",96))
            try:
                self.assertTrue(entered.wait(10))
                other = pool.submit(db.transact_many,"pay",self.batch("peer",320,3))
                self.assertEqual(other.result(10)["profile"]["committed"],320)
            finally:
                release.set()
            self.assertEqual(first.result(10)["profile"]["committed"],96)
        m = db.explain("pay")["adaptive"]
        self.assertEqual((m["plans"],m["epoch"],m["failures"]),(1,0,0))
        e, = m["events"]
        self.assertEqual(e["reason"],"deferred")
        self.assertNotIn("publication_ns",e)
        self.assertEqual(e["forecast"]["remaining_at_quote"],0)
        self.assertEqual(m["payback"]["plan_samples"],1)
        self.assertEqual(m["payback"]["move_samples"],0)
        self.assertEqual(m["calibration"]["version"],0)
        self.assertEqual(db._native.physical_slots(),original)
        self.assertEqual(db.audit("accounts")["commits"],416)
        self.assertEqual(db.transact("pay","first-0",1,2,1)["status"],"replayed")

    def test_concurrent_debits_cannot_overdraw_or_double_commit(self):
        db = self.ledger()
        start = Barrier(8,timeout=10)
        def send(i):
            batch = [request((f"{i}-{j}" if j%16 else f"shared-{j}",1,2,1)) for j in range(256)]
            start.wait()
            return db.transact_many("pay",batch,agent=str(i))["results"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = [r for group in pool.map(send,range(8)) for r in group]
        self.assertEqual(sum(r["status"]=="committed" for r in responses),999)
        self.assertGreaterEqual(sum(r["status"]=="replayed" for r in responses),7)
        self.assertEqual(db.records("accounts")[0]["balance"],1)
        self.assertEqual(db.audit("accounts")["current_total"],32000)


if __name__=="__main__":
    unittest.main()
