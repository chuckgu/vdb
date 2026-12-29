import ctypes as c
import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from bench_commits import ROOT, SCHEMA, PAY, account, request
from vdb import Database, DBError
from vdb.migration import choose, overlap, pressure, schedule
from vdb.native import Stage, U


class MigrationTests(unittest.TestCase):
    def ledger(self, mode="auto", n=32, p=8, limit=1):
        db = Database(SCHEMA)
        self.addCleanup(db.close)
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", [account(k, 1000, k) for k in range(1,n+1)])
        if mode:
            db.enable_commits("pay", partitions=p, adaptive=True, window=32,
                              migration=mode, step_rows=limit)
        return db

    def test_wrong_proof_or_config_never_authorizes(self):
        db = self.ledger(None)
        for options in ({"migration_workers":0},{"migration_workers":True},{"migration_workers":9},
                        {"adaptive":False},{"partitions":1}):
            with self.assertRaises(DBError):
                db.enable_commits("pay", **({"adaptive":True,"migration":"auto"}|options))
        proof = db._transactions["pay"].parallel["migration"]
        for k in ("disjoint_move","disjoint_transfer","preserves"):
            with patch.dict(proof[k],status="unknown"):
                for mode in ("parallel","auto"):
                    with self.assertRaises(DBError):
                        db.enable_commits("pay",adaptive=True,migration=mode)
        self.assertIsNone(db._native)

    def test_costs_include_traffic_and_legal_widths(self):
        db = self.ledger()
        tx = db._native.tx
        rows = 1024
        old = {k:k%8 for k in range(rows)}
        new = [(k,(k%8+k//8)%8) for k in old]
        small = schedule(tx,old,new,8,256)
        quiet = pressure(old,[[(1,9)]*64],0,100,0,8)
        busy = pressure(old,[[(1,9)]*64],20,100,500000,8)
        crossing = pressure(old,[[(1,2)]*64],20,100,500000,8)
        first,second = [choose(rows,small,4,x) for x in (quiet,busy)]
        self.assertEqual(first["selected"], "global")
        self.assertEqual(second["selected"],"staged")
        # Same measured wait, but now every operation needs both hot banks.
        third = choose(rows,small,4,crossing)
        self.assertGreater(third["costs"]["staged"]["cost_ns"],second["costs"]["staged"]["cost_ns"])
        self.assertEqual(third["selected"],"global")
        self.assertGreater(second["costs"]["global"]["cost_ns"],first["costs"]["global"]["cost_ns"])
        rows = 32768
        current = {k:k%8 for k in range(rows)}
        single = [(k,p^1 if p<2 else p) for k,p in current.items()]
        many = [(k,p^1) for k,p in current.items()]
        narrow = choose(rows,schedule(tx,current,single,8,256),4,quiet)
        self.assertEqual(narrow["selected"], "staged")
        self.assertNotIn("parallel", narrow["costs"])
        wide = schedule(tx,current,many,8,256)
        self.assertEqual(choose(rows,wide,4,quiet)["selected"], "parallel")
        self.assertNotIn("parallel",choose(rows,wide,1,quiet)["costs"])
        self.assertEqual(choose(rows,wide,2,quiet)["workers"],2)
        for info in (first,second,narrow,choose(rows,wide,4,quiet)):
            self.assertEqual(info["costs"][info["selected"]]["cost_ns"],
                             min(v["cost_ns"] for v in info["costs"].values()))

    def test_union_does_not_double_count(self):
        self.assertEqual(overlap([(2,8),(4,7),(5,10),(10,12),(19,19)]),(3,4,10))
        self.assertEqual(overlap([]),(0,0,0))

    def test_hybrid_sequence_no_recompilation_of_proofs(self):
        db = self.ledger(n=32,limit=1)
        store = db._native
        db.transact("pay","first",1,2,5)
        db.audit("accounts")
        # Exercise all three physical kernels on the same directory.
        with patch("z3.Solver.check",side_effect=AssertionError):
            for epoch,mode in enumerate(("global","parallel","staged","parallel","global")):
                old = dict(store.layout["slots"])
                target = {"slots":[[k,p^1] for k,p in old.items()]}
                with patch("vdb.native.choose", return_value={"selected":mode,"workers":3}):
                    event = store.relocate(target,epoch)
                self.assertEqual(event["strategy"],mode)
                self.assertEqual(event["generation"],epoch+1)
                store.layout = target
                store.monitor.epoch = epoch+1
                self.assertEqual(dict(store.physical_slots()),dict(target["slots"]))
                if mode != "global":
                    self.assertLessEqual(event["peak"], 3 if mode=="parallel" else 1)
                    self.assertTrue(all(0<=m["worker"]<3 for m in event["steps"]))
                    self.assertEqual(len(event["steps"]),32)
                    self.assertEqual(event["independent_commits"],0)
                self.assertEqual(db.transact("pay","first",1,2,5)["status"],"replayed")
                db.transact("pay",f"f{epoch}",1,3,1)
                self.assertEqual(db.audit("accounts")["current_total"],32000)
            self.assertEqual(db.records("accounts")[0]["balance"],990)

    def test_partial_wave_is_not_necessarily_a_prefix(self):
        db = self.ledger("parallel",n=14,p=4)
        store = db._native
        original = dict(store.layout["slots"])
        target = {"slots":[[k,{1:0,2:3}.get(k,p)] for k,p in original.items()]}
        def keep_second(handle, epoch, ids, n, commands, count, done, workers):
            self.assertEqual((count,commands[1].src,commands[1].dst),(2,2,3))
            key = c.cast(c.byref(ids,c.sizeof(U)),c.POINTER(U))
            cmd = c.cast(c.byref(commands,c.sizeof(Stage)),c.POINTER(Stage))
            self.assertEqual(store.lib.vdb_stages(handle,epoch,key,1,cmd,1,done),0)
            return 3
        with patch.object(store.lib,"vdb_parallel",keep_second):
            event = store.relocate(target,0)
        self.assertEqual((event["reason"],event["moved"]),("partial",1))
        store.layout = target
        self.assertEqual(dict(store.physical_slots()),original|{2:3})
        with self.assertRaises(DBError):
            store.relocate({"slots":list(original.items())},0)
        self.assertEqual(store.relocate({"slots":list(original.items())},1)["generation"],2)

    def test_live_compiler_selects_per_plan(self):
        db = self.ledger()
        with patch("z3.Solver.check", side_effect=AssertionError):
            for j in range(4):
                owners = dict(db.explain("pay")["placement"]["slots"])
                dst = next(k for k in sorted(owners) if owners[k]!=owners[1])
                tasks = [request((f"{j}-{i}",1,dst,1)) for i in range(128)]
                db.transact_many("pay",tasks,agent="a")
        monitor = db.explain("pay")["adaptive"]
        self.assertEqual(monitor["epoch"],4)
        self.assertFalse(monitor["failures"])
        for e in monitor["events"]:
            self.assertEqual(e["strategy"],e["decision"]["selected"])
            self.assertGreater(e["decision"]["observed"],0)
            self.assertGreater(e["publication_ns"],0)
        self.assertEqual(db.audit("accounts")["commits"],512)
        json.dumps(monitor)

    def test_saturated_shared_debits_and_idempotency(self):
        for mode in ("auto","parallel"):
            db = self.ledger(mode)
            start = threading.Barrier(8, timeout=10)
            def submit(i):
                tasks = [request((f"{i}-{j}" if j%16 else f"shared-{j}",1,2,1)) for j in range(256)]
                start.wait()
                return db.transact_many("pay",tasks,agent=str(i))["results"]
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = [r for group in pool.map(submit,range(8)) for r in group]
            self.assertEqual(sum(r["status"]=="committed" for r in results),999)
            self.assertGreaterEqual(sum(r["status"]=="replayed" for r in results),7)
            self.assertEqual(db.audit("accounts")["current_total"],32000)
            self.assertEqual(db.records("accounts")[0]["balance"],1)
            self.assertEqual(db.explain("pay")["adaptive"]["epoch"],1)

    def test_example(self):
        proc = subprocess.run([sys.executable,"-B","-m","vdb","--schema","examples/ledger.json"],
                              cwd=ROOT,input=(ROOT/"examples/migration.jsonl").read_text(),
                              capture_output=True,text=True,check=True)
        replies = [json.loads(line)["value"] for line in proc.stdout.splitlines()]
        event, = replies[4]["adaptive"]["events"]
        self.assertEqual(event["strategy"],event["decision"]["selected"])
        self.assertEqual(replies[5]["status"],"replayed")
        self.assertEqual(replies[6]["commits"],80)


if __name__ == "__main__":
    unittest.main()
