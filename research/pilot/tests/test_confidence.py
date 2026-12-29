"""Deterministic controller checks, plus real concurrent transfers."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

from bench_commits import Database, SCHEMA, PAY, account, request
from vdb import DBError
from vdb.confidence import Confidence

OLD = {1:0,2:1,3:0}
NEW = {1:0,2:0,3:1}


def window(i, cross=32, epoch=0):
    return dict(seen=i*32, requests=32, epoch=epoch, cross=cross, wait_ns=320)


def complete(policy, i, dst, epoch=0):
    w = window(i,epoch=epoch)
    policy.window_closed(w, {"a":(w["seen"],[("req",1,dst,1)])})


def vote(policy,i,slots=OLD):
    return policy.evaluate([window(i-1),window(i)],1,slots=slots)


class ConfidenceTests(unittest.TestCase):
    def test_score_only_after_two_fresh_windows_on_frozen_incumbent(self):
        m = Confidence(32)
        old = OLD.copy()
        d = vote(m,2,old)
        self.assertEqual((d["proposal"],d["action"],d["reason"]),("confirm_pattern","plan","cold"))
        self.assertEqual(d["confidence"],.5)
        self.assertEqual((m.deferrals,m.overrides),(0,1))
        old.update(NEW)
        complete(m,3,2,1)
        self.assertEqual((m.settled,len(m.probes)),(0,1))
        # OLD has 1 and 3 together. The current directory puts them apart.
        complete(m,4,3,1)
        self.assertEqual(m.settled,1)
        self.assertTrue(m.outcomes[-1]["correct"])
        self.assertEqual(m.outcomes[-1]["cross"],0)
        self.assertEqual(d["support"],0)
        self.assertEqual(d["confidence"],.5)
        following = vote(m,5)
        self.assertAlmostEqual(following["confidence"],2/3)
        self.assertEqual(following["action"],"wait_for_savings")
        self.assertEqual(following["retry_windows"],1)
        self.assertEqual(following["reason"],"trusted")

    def test_disagreement_revokes_deferral_and_later_relearns(self):
        m = Confidence(32)
        def evidence(i,dst):
            d = vote(m,i)
            complete(m,i+1,dst)
            complete(m,i+2,dst)
            return d["fallback"]
        self.assertTrue(evidence(2,3))
        self.assertFalse(evidence(5,2))
        self.assertTrue(evidence(8,3))
        self.assertTrue(evidence(11,3))
        self.assertFalse(evidence(14,3))
        for i in range(17,80,3):
            evidence(i,2)
        d = vote(m,81)
        self.assertTrue(d["fallback"])
        self.assertEqual((d["support"],d["rebounds"]),(6,0))

    def test_distinguishes_local_and_unproven_generations(self):
        m = Confidence(32)
        m.history["other"].extend([True]*5)
        for i in [1,2]:
            m.window_closed(window(i,cross=0),{})
        d = vote(m,4)
        self.assertEqual((d["context"],d["reason"]),("local","cold"))
        e = m.evaluate([window(5,epoch=1)],1,slots=NEW)
        self.assertEqual((e["context"],e["reason"]),("other","trusted"))

    def test_tiny_tail_excludes_accesses_from_older_batches(self):
        m = Confidence(32)
        vote(m,2)
        complete(m,3,2)
        tail = [("old",1,2,1)]*23+[("new",1,3,1)]
        m.window_closed(window(4), {"a":(128,tail)}, {"a":1})
        self.assertEqual((m.outcomes[0]["sample"],m.outcomes[0]["cross"]),(1,0))

    def test_no_signal_or_cancelled_attempt_does_not_train(self):
        m = Confidence(32)
        d = m.evaluate([window(2,cross=0)],3,slots=OLD)
        self.assertEqual(d["reason"],"no_cross_signal")
        self.assertFalse(m.probes)
        cancelled = vote(m,3)
        m.cancel(cancelled["at"])
        complete(m,4,2)
        complete(m,5,2)
        self.assertEqual(m.settled,0)

    def test_when_planning_is_proposed_score_is_complementary(self):
        m = Confidence(32)
        m.history["other"].extend([False]*4+[True])
        with patch.object(m,"_price",return_value=30000):
            d = vote(m,5)
        self.assertEqual(d["proposal"],"plan")
        self.assertAlmostEqual(d["confidence"],5/7)
        self.assertFalse(d["fallback"])

    def test_veto_requires_observed_accuracy_for_selected_strategy(self):
        m = Confidence(32)
        def approve(cost):
            d = dict(fallback=False,remaining=50,retained=1,agents=1,price_ns=10)
            chosen = dict(selected="staged",costs={"staged":dict(cost_ns=cost)})
            accepted = m.approve(d,chosen,1.,0)
            self.assertEqual(accepted,d["publish"])
            return d
        self.assertTrue(approve(600)["publish"])
        def observe(mode,error,reason=None):
            event = dict(quote_ns=100,publication_ns=300,strategy=mode,reason=reason,
                         feedback=dict(actual=dict(service_loss_ns=10),abs_error_ns=error))
            m.published(event,OLD,NEW,0.)
        observe("global",10)
        observe("staged",5,"partial")
        observe("staged",20)
        self.assertEqual(approve(600)["quote_samples"],1)
        observe("staged",110)
        self.assertEqual(approve(600)["quote_rule"],"uncertain")
        self.assertTrue(approve(610)["publish"])
        self.assertFalse(approve(611)["publish"])
        self.assertEqual(m.vetoes,1)
        f = dict(fallback=True)
        self.assertTrue(m.approve(f,{},0,1024))
        self.assertEqual(f["quote_rule"],"eager")

    def test_overlapping_probes_and_bounded_logs(self):
        m = Confidence(32)
        for i in range(1,92):
            complete(m,i,2 if i%2 else 3)
            vote(m,i)
            self.assertLessEqual(len(m.probes),2)
        self.assertEqual((len(m.decisions),len(m.outcomes),m.settled),(64,64,89))
        self.assertEqual(len(m.history["other"]),6)


class ConfidenceIntegrationTests(unittest.TestCase):
    def ledger(self,enable=True):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay",PAY)
        db.ingest("accounts",[account(k,1000,k) for k in range(1,33)])
        if enable:
            db.enable_commits("pay",adaptive=True,migration="auto",calibrate=True,
                              timing="confidence",window=32)
        return db

    def test_only_certified_calibrated_mode(self):
        db = self.ledger(False)
        config = dict(adaptive=True,migration="auto",calibrate=True,timing="confidence")
        for change in [dict(calibrate=False),dict(migration="staged"),dict(adaptive=False)]:
            with self.assertRaises(DBError):
                db.enable_commits("pay",**(config|change))
        with patch.dict(db._transactions["pay"].parallel["migration"]["preserves"],status="unknown"):
            with self.assertRaises(DBError):
                db.enable_commits("pay",**config)
        self.assertIsNone(db._native)

    def test_cold_start_uses_eager_and_observations_are_isolated(self):
        db = self.ledger()
        tasks = [request((str(i),1,2,1)) for i in range(128)]
        with patch("z3.Solver.check",side_effect=AssertionError):
            db.transact_many("pay",tasks,agent="a")
        state = db.explain("pay")["adaptive"]
        self.assertEqual(state["timing"],"confidence")
        e, = state["events"]
        self.assertEqual(e["detected_after"],64)
        self.assertEqual(e["forecast"]["quote_rule"],"eager")
        self.assertEqual(state["calibration"]["version"],1)
        cf = state["payback"]["confidence"]
        self.assertEqual((cf["settled"],cf["fallbacks"],cf["overrides"]),(1,1,1))
        cf["history"]["other"].clear()
        cf["outcomes"][0].clear()
        again = db.explain("pay")["adaptive"]["payback"]["confidence"]
        self.assertEqual(again["history"]["other"],[False])
        self.assertEqual(again["outcomes"][0]["resolved"],128)
        self.assertEqual(db.transact("pay","0",1,2,1)["status"],"replayed")
        self.assertEqual(db.audit("accounts")["current_total"],32000)

    def test_failed_migration_has_no_outcome_or_cost_label(self):
        db = self.ledger()
        tasks = [request((str(i),1,2,1)) for i in range(160)]
        with patch.object(db._native,"relocate",side_effect=DBError("migration","cancel")):
            db.transact_many("pay",tasks)
        m = db.explain("pay")["adaptive"]
        c = m["payback"]["confidence"]
        self.assertEqual((m["failures"],m["epoch"],c["pending"],c["settled"]),(1,0,0,0))
        self.assertEqual(sum(map(len,c["cost_errors_ns"].values())),0)
        self.assertEqual(db.audit("accounts")["commits"],160)

    def test_racing_debits_and_idempotency_with_fallback(self):
        db = self.ledger()
        start = Barrier(8,timeout=15)
        def send(i):
            batch = [request((f"{i}-{j}" if j%16 else f"dup-{j}",1,2,1)) for j in range(256)]
            start.wait()
            return db.transact_many("pay",batch,agent=str(i))["results"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = [r for group in pool.map(send,range(8)) for r in group]
        self.assertEqual(sum(r["status"]=="committed" for r in results),999)
        self.assertGreaterEqual(sum(r["status"]=="replayed" for r in results),7)
        self.assertEqual(db.records("accounts")[0]["balance"],1)
        self.assertEqual(db.audit("accounts")["current_total"],32000)
        self.assertGreaterEqual(db.explain("pay")["adaptive"]["payback"]["confidence"]["fallbacks"],1)


if __name__=="__main__":
    unittest.main()
