import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from bench_commits import ROOT, PAY, SCHEMA, account, request
from vdb import Database, DBError
from vdb.migration import schedule
from vdb.native import U


class StagedTests(unittest.TestCase):
    def ledger(self, enable=True, parts=4, limit=1, n=16):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", [account(k, 1000, k) for k in range(1,n+1)])
        if enable:
            db.enable_commits("pay", partitions=parts, adaptive=True, window=32,
                              migration="staged", step_rows=limit)
        return db

    def test_symbolic_certificate_and_stale_copy_counterexample(self):
        db = self.ledger()
        proof = db.explain("pay")["parallel"]["migration"]
        self.assertEqual(proof["status"], "proved")
        for key in ("preserves", "disjoint_transfer", "disjoint_move"):
            self.assertEqual(proof[key]["status"], "proved")
        stale = proof["stale_copy"]
        self.assertEqual(stale["status"], "counterexample")
        v = stale["values"]
        self.assertEqual(v["copied"]-v["live"], v["amount"])
        self.assertGreater(v["amount"], 0)

    def test_fail_closed(self):
        db = self.ledger(False)
        for kwargs in ({"step_rows":0}, {"step_rows":True}, {"step_rows":4097},
                       {"partitions":1}, {"adaptive":False}, {"migration":"guess"}):
            with self.assertRaises(DBError):
                db.enable_commits("pay", **({"migration":"staged","adaptive":True}|kwargs))
        db._transactions["pay"].parallel["migration"]["status"] = "unknown"
        with self.assertRaises(DBError) as caught:
            db.enable_commits("pay", adaptive=True, migration="staged")
        self.assertEqual(caught.exception.error["code"], "unproved")
        self.assertIsNone(db._native)

    def test_disjoint_waves_and_physical_movement(self):
        db = self.ledger()
        store = db._native
        old = dict(store.layout["slots"])
        target = [[k, (a^1 if k<=8 else a)] for k,a in old.items()]
        steps = schedule(store.tx, old, target, 4, 1)
        seen = {}
        keys = []
        for wave,a,b,group in steps:
            footprint = seen.setdefault(wave,set())
            self.assertTrue(footprint.isdisjoint((a,b)))
            footprint.update((a,b))
            keys.extend(group)
        self.assertEqual(sorted(keys),list(range(1,9)))
        self.assertEqual(len(seen),4)
        before, after = (U*16)(), (U*16)()
        store.lib.vdb_positions(store.handle, before)
        with patch("z3.Solver.check", side_effect=AssertionError):
            result = store.relocate({"slots":target},0)
        self.assertEqual(result["moved"],8)
        store.lib.vdb_positions(store.handle, after)
        self.assertEqual(len(set(after)),16)
        for k,i in store.index.items():
            self.assertEqual(before[i]!=after[i],k<=8)
        with self.assertRaises(DBError):
            store.relocate({"slots":target},0)
        for bad in (target[:-1], target[1:]+target[1:2], [[k,0] for k in old], [[k,4] for k in old]):
            with self.assertRaises(DBError):
                schedule(store.tx,old,bad,4,1)

    def test_live_change_replay_and_trace(self):
        db = self.ledger()
        store = db._native
        packet = store.pack([request(("packed",1,4,919)),request(("held",1,4,1))])
        tasks = [request((str(k),1,2,1)) for k in range(80)]
        with patch("z3.Solver.check",side_effect=AssertionError):
            out = db.transact_many("pay",tasks,agent="alpha",trace=True)
        p = out["profile"]
        self.assertEqual((p["first_epoch"],p["last_epoch"],p["gate_blocks"]), (0,1,0))
        self.assertEqual(len(p["spans"]),p["groups"])
        move, = db.explain("pay")["adaptive"]["events"]
        self.assertEqual(move["pause_ns"],0)
        self.assertGreater(len(move["steps"]),1)
        for m in move["steps"]:
            self.assertEqual((m["count"],m["revision"],m["before"]),(1,65,m["after"]))
        res = store.unpack(packet,store.apply(db,packet))["results"]
        self.assertEqual([r["status"] for r in res],["committed","rejected"])
        self.assertEqual(res[0]["receipt"]["source_after"],1)
        self.assertEqual(db.transact("pay","0",1,2,1)["receipt"],out["results"][0]["receipt"])
        with self.assertRaises(DBError):
            db.transact("pay","0",1,3,1)
        self.assertEqual(db.audit("accounts")["commits"],81)

    def test_partial_publication_keeps_prefix_and_can_replan(self):
        # Initially P0 has one extra vacancy, allowing a standalone prefix.
        db = self.ledger(n=15)
        lib = db._native.lib
        original = lib.vdb_stages
        def publish_prefix(handle, epoch, keys, n, commands, count, done):
            self.assertEqual((count, commands[0].src, commands[0].dst), (2,1,0))
            self.assertEqual(original(handle,epoch,keys,1,commands,1,done),0)
            return 3
        original_map = dict(db._native.layout["slots"])
        target = [[k, a-1 if k<=2 else a] for k,a in original_map.items()]
        # Ensure a quiescent test of the same metadata update as observe().
        with patch.object(lib,"vdb_stages",publish_prefix):
            plan = {"slots":target}
            move = db._native.relocate(plan,0)
        self.assertEqual(move["reason"],"partial")
        self.assertEqual(move["moved"],1)
        db._native.layout = plan
        self.assertEqual(dict(db._native.physical_slots()),dict(plan["slots"]))
        plan = {"slots":target}
        other = db._native.relocate(plan,1)
        self.assertEqual(move["moved"]+other["moved"],2)
        db._native.layout = plan
        self.assertEqual(dict(db._native.physical_slots()),dict(target))

    def test_repeated_crossing_updates(self):
        db = self.ledger()
        for j in range(6):
            owners = dict(db.explain("pay")["placement"]["slots"])
            dst = next(k for k in sorted(owners) if owners[k]!=owners[1])
            tasks = [request((f"{j}-{i}",1,dst,1)) for i in range(128)]
            profile = db.transact_many("pay",tasks,agent="sender")["profile"]
            self.assertEqual(profile["last_epoch"], j+1)
            self.assertEqual(db.audit("accounts")["current_total"],16000)
        self.assertEqual(db.explain("pay")["adaptive"]["failures"],0)

    def test_overdraft_and_duplicate_under_contention(self):
        db = self.ledger()
        ready = threading.Barrier(8,timeout=10)
        def submit(i):
            tasks = [request((f"{i}-{j}" if j%16 else f"shared-{j}",1,2,1)) for j in range(256)]
            ready.wait()
            return db.transact_many("pay",tasks,agent=str(i))["results"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = [x for seq in pool.map(submit,range(8)) for x in seq]
        self.assertEqual(sum(r["status"]=="committed" for r in results),999)
        self.assertGreaterEqual(sum(r["status"]=="replayed" for r in results),7)
        self.assertEqual(db.audit("accounts")["current_total"],16000)
        self.assertEqual(db.records("accounts")[0]["balance"],1)
        self.assertEqual(db.explain("pay")["adaptive"]["epoch"],1)

    def test_cli(self):
        cli = subprocess.run([sys.executable,"-B","-m","vdb","--schema","examples/ledger.json"],
                             cwd=ROOT,input=(ROOT/"examples/staged.jsonl").read_text(),
                             capture_output=True,text=True,check=True)
        data = [json.loads(line)["value"] for line in cli.stdout.splitlines()]
        self.assertEqual(data[4]["adaptive"]["migration"],"staged")
        self.assertEqual(data[4]["adaptive"]["epoch"],1)
        self.assertEqual(data[5]["status"],"replayed")
        self.assertEqual(data[6]["commits"],80)


if __name__=="__main__":
    unittest.main()
