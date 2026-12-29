import json
import random
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from bench_transactions import PAY, ROOT, account
from vdb import Database, DBError

SCHEMA = json.loads((ROOT / 'examples/facts.json').read_text())
LIMIT = "balance - held >= 100"
SMALL = dict(PAY, amount_type="Small", using_facts={"src": ["liquid"]})
SELECT = {"from": "accounts", "select": {"id": "id", "free": "balance - held"}}
ELIGIBLE = dict(SELECT, where_facts=["liquid"])
ROWS = [account(1, 145, 10), account(2, 30), account(3, 180, 20)]


class FactTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(SCHEMA)
        self.addCleanup(self.db.close)

    def init(self):
        d = self.db
        d.ingest("accounts", ROWS)
        d.certify("liquid", "accounts", LIMIT)
        return d

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.error["code"], code, caught.exception.error)

    def test_query_guard_has_fallback_without_changing_membership(self):
        d = self.init()
        spec = dict(SELECT, using_facts=["liquid"], requires=["balance - held >= 25"])
        self.error("unproved", d.prepare, "strict", spec, strict=True)
        site = d.prepare("quote", spec)["sites"][0]
        self.assertTrue(site["sufficient"][0]["value"])
        checked = d.run("quote", mode="checked", profile=True)
        verified = d.run("quote", profile=True)
        self.assertEqual(verified["rows"], checked["rows"])
        self.assertEqual(verified["count"], 3)
        self.assertEqual(verified["profile"]["hits"], [1])
        self.assertEqual(verified["profile"]["facts"]["reused"], [2])
        self.assertEqual(checked["profile"]["hits"], [3])
        self.assertEqual(d.run("quote")["rows"], checked["rows"])
        d.prepare("fail", dict(spec, requires=["balance - held >= 60"]))
        for mode in ("verified", "checked"):
            self.error("violation", d.run, "fail", mode=mode)
        # A conditional fact cannot be exported to @result as an unconditional premise.
        self.error("unproved", d.prepare, "leak", {"from": "@quote", "requires": ["free >= 100"],
                                                   "select": {"id": "id"}}, strict=True)

    def test_negated_hint_and_postcondition(self):
        d = self.init()
        d.certify("poor", "accounts", "balance - held < 100")
        spec = dict(SELECT, using_facts=["poor"], ensures=["new_free >= 20"])
        site = d.prepare("q", spec)["sites"][0]
        self.assertFalse(site["sufficient"][0]["value"])
        out = d.run("q", profile=True)
        self.assertEqual(out["profile"]["facts"]["reused"], [2])
        self.assertEqual(out["profile"]["hits"], [1])

    def test_where_join_group_chain_and_write_output_evidence(self):
        d = self.init()
        d.certify("priced", "quotes", "net >= 20")
        d.prepare("q", ELIGIBLE, strict=True)
        out = d.prepare("save", {"from": "@q", "into": "quotes",
                                 "select": {"id": "id", "net": "free - 80", "tag": "1"}}, True)
        self.assertEqual(out['output_proofs'], {"priced": True})
        d.prepare("summary", {"from": "accounts", "where_facts": ["liquid"],
                              "join": [{"from": "quotes", "left": "id", "as": "q", "right": "id"}],
                              "sum": {"available": "balance - held"}, "group_by": ["q_tag"],
                              "requires": ["available >= 100"]}, strict=True)
        with patch.object(d._catalog.items["priced"], "test", side_effect=AssertionError), \
             patch.object(d._catalog.items["liquid"], "test", side_effect=AssertionError), \
             patch("z3.Solver.check", side_effect=AssertionError):
            d.run("q")
            d.run("save")
            r = d.run("summary", profile=True)
        self.assertEqual(r["rows"], [{"q_tag": 1, "available": 295}])
        self.assertEqual(r["profile"]["joins"][0]["probes"], 2)
        self.assertEqual(r["rows"], d.run("summary", mode="checked")["rows"])
        self.assertEqual(d.explain_fact("priced")["last"]["output"], 2)

    def test_snapshots_remain_immutable_and_old_write_is_blocked(self):
        d = self.init()
        d.prepare("q", ELIGIBLE)
        d.prepare("next", {"from": "@q", "select": {"id": "id", "net": "free - 80", "tag": "id"},
                           "into": "quotes"}, True)
        d.prepare("read", {"from": "@q", "select": {"id": "id"},
                           "requires": ["free >= 100"]}, True)
        d.prepare_transaction("pay", SMALL)
        d.run("q")
        d.transact("pay", "paid", 1, 2, 80)
        self.error("stale", d.run, "next")
        self.assertEqual([r["id"] for r in d.run("read")["rows"]], [1, 3])
        self.assertEqual([r["id"] for r in d.run("q")["rows"]], [2, 3])

    def test_dependent_direction_and_field_change_late_registration(self):
        d = self.db
        d.prepare("tag", {"from": "quotes", "set": {"tag": "2"}})
        d.prepare("add", {"from": "quotes", "set": {"net": "net + 20"}})
        d.certify("big", "quotes", "net >= 100")
        d.certify("legal", "quotes", "net >= 0")
        d.ingest("quotes", [{"id": k, "tag": 1, "net": x} for k, x in enumerate([1, 85, 110], 1)])
        self.assertEqual(d.explain_fact("legal")["last"]["schema"], 3)
        d.run("tag")
        self.assertEqual(d.explain_fact("big")["last"]["unchanged"], 3)
        self.assertEqual(d.explain_fact("big", 1)["evidence"]["revision"], 1)
        d.run("add")
        info = d.explain_fact("big")
        self.assertEqual([info["last"][k] for k in ("checked", "preserved", "gained")], [2, 1, 1])
        self.assertEqual(info["positive"], 2)
        d.prepare("reset", {"from": "quotes", "where": ["id == 3"], "set": {"net": "0"}})
        self.assertEqual(d.explain("reset")["output_proofs"], {"big": False})
        d.run("reset")
        self.assertEqual(d.explain_fact("big")["last"]["lost"], 1)
        self.assertEqual(d.explain_fact("big")["last"]["untouched"], 2)

    def test_simultaneous_rewrite_preserves_both_truth_values(self):
        d = self.db
        d.ingest("offers", [dict(id=1, gross=108, fee=9), dict(id=2, gross=110, fee=10)])
        d.certify("eligible", "offers", "gross - fee >= 100")
        plan = d.prepare("both", {"from": "offers", "params": {"delta": "Small"},
                                  "set": {"gross": "gross + delta", "fee": "fee + delta"}})
        self.assertEqual(plan["transition_proofs"], {"eligible": "equivalent"})
        with patch.object(d._catalog.items["eligible"], "test", side_effect=AssertionError):
            d.run("both", {"delta": 20})
        self.assertEqual(d.explain_fact("eligible")["last"]["equivalent"], 2)
        self.assertFalse(d.explain_fact("eligible", 1)["evidence"]["value"])
        self.assertTrue(d.explain_fact("eligible", 2)["evidence"]["value"])
        d.prepare("unequal", {"from": "offers", "set": {"gross": "gross + 2", "fee": "fee + 1"}})
        d.run("unequal")
        self.assertEqual(d.explain_fact("eligible")["last"]["gained"], 1)
        self.assertEqual(d.explain_fact("eligible")["last"]["equivalent"], 0)

    def test_transaction_guard_negative_fallback_and_replay(self):
        d = self.init()
        d.prepare_transaction("pay", SMALL)
        with patch("z3.Solver.check", side_effect=AssertionError):
            r = d.transact("pay", "1", 1, 2, 80)
            self.assertEqual(r["profile"]["facts"]["reused"][0], 1)
            self.assertEqual(r["profile"]["hits"][0], 0)
            changed = d.explain_fact("liquid")
            self.assertEqual([changed["last"][k] for k in ("gained", "lost")], [1, 1])
            replay = d.transact("pay", "1", 1, 2, 80)
            self.assertEqual(replay["status"], "replayed")
            reject = d.transact("pay", "2", 1, 3, 80)
            self.assertEqual(reject["status"], "rejected")
            self.assertEqual(reject["profile"]["hits"][0], 1)
            self.assertEqual(changed, d.explain_fact("liquid"))
            ok = d.transact("pay", "3", 1, 3, 30)
            self.assertEqual(ok["status"], "committed")
            self.assertEqual(ok["profile"]["hits"][0], 1)
            self.assertEqual(d.explain_fact("liquid")["last"]["preserved"], 2)
            self.assertEqual(d.audit("accounts")["current_total"], 355)

    def test_large_amount_or_wrong_role_cannot_discharge_guard(self):
        d = self.init()
        for plan, tx in (("big", dict(PAY, using_facts={"src": ["liquid"]})),
                         ("dest", dict(SMALL, using_facts={"dst": ["liquid"]}))):
            self.assertEqual(d.prepare_transaction(plan, tx)["sites"][0]["sufficient"], [])
            out = d.transact(plan, plan, 1 if plan == "big" else 2, 3, 200 if plan == "big" else 60)
            self.assertEqual(out["status"], "rejected")
            self.assertEqual(out["profile"]["hits"][0], 1)
        d.prepare_transaction("small", SMALL)
        self.error("input", d.transact, "small", "unsafe", 1, 3, 101)
        self.error("unproved", d.prepare_transaction, "unsafe", dict(SMALL, requires=[]))

    def test_optimistic_conflict_discards_previous_proof(self):
        d = self.init()
        d.prepare_transaction("pay", SMALL)
        original = d._evaluate
        started, release = Event(), Event()

        def pause(*args):
            result = original(*args)
            if not started.is_set():
                started.set()
                self.assertTrue(release.wait(5))
            return result

        with patch.object(d, "_evaluate", pause), ThreadPoolExecutor(2) as pool:
            slow = pool.submit(d.transact, "pay", "slow", 1, 2, 80, strategy="occ")
            self.assertTrue(started.wait(5))
            fast = d.transact("pay", "fast", 1, 3, 80, strategy="occ")
            release.set()
            result = slow.result(timeout=5)
        self.assertEqual((fast["status"], result["status"]), ("committed", "rejected"))
        profile = result["profile"]
        self.assertEqual((profile["attempts"], profile["hits"][0], profile["facts"]["reused"][0]),
                         (2, 1, 1))
        self.assertEqual(d.audit("accounts")["commits"], 1)

    def test_native_mirror_refresh(self):
        d = self.init()
        d.prepare_transaction("pay", SMALL)
        d.prepare("q", ELIGIBLE)
        layout = d.enable_commits("pay", partitions=2)
        self.assertEqual(layout["fact_policy"], "native_rechecks")
        d.transact_many("pay", [dict(request_id=str(i), source=1, destination=i, amount=80)
                                for i in (2, 3)])
        self.assertEqual([r["id"] for r in d.run("q")["rows"]], [2, 3])
        self.assertEqual(d.explain_fact("liquid")["last"]["touched"], 2)
        self.assertEqual(d.audit("accounts")["commits"], 1)

    def test_validation_errors_and_failed_batch_keep_old_evidence(self):
        d = self.init()
        self.error("exists", d.certify, "liquid", "accounts", "balance > 1")
        self.error("unit", d.certify, "bad", "accounts", "balance > id")
        self.error("expression", d.certify, "bad", "accounts", "abs(balance) > 1")
        self.error("source", d.prepare, "bad", dict(ELIGIBLE, where_facts=["invented"]))
        self.error("source", d.prepare, "bad", dict(ELIGIBLE, **{"from": "quotes"}))
        d.prepare("q", SELECT)
        self.error("source", d.prepare, "bad", dict(ELIGIBLE, **{"from": "@q"}))
        self.error("invalid", d.prepare, "bad", {"from": "accounts", "count": "n",
                                                 "using_facts": ["liquid"]})
        d.certify("high", "quotes", "net >= 100")
        quotes = [dict(id=1, net=120, tag=2), dict(id=2, net=10, tag=1)]
        d.ingest("quotes", quotes)
        old = d.explain_fact("high")
        d.prepare("decrease", {"from": "quotes", "set": {"net": "net - 30"}})
        self.error("violation", d.run, "decrease")
        self.error("duplicate", d.ingest, "quotes", [dict(id=3, tag=3, net=140), quotes[0]])
        self.assertEqual(d.explain_fact("high"), old)
        self.assertEqual(d.records("quotes"), quotes)

    def test_image_atomicity_reopen_and_forgery_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "facts.db"
            with Database(SCHEMA, file) as d:
                d.ingest("accounts", ROWS)
                d.certify("liquid", "accounts", LIMIT)
                d.prepare_transaction("pay", SMALL)
                old = d.explain_fact("liquid")
                before = file.read_bytes()
                with patch("vdb.engine.os.replace", side_effect=OSError):
                    with self.assertRaises(OSError):
                        d.transact("pay", "a", 1, 2, 80)
                    with self.assertRaises(OSError):
                        d.certify("extra", "accounts", "balance >= 0")
                self.assertEqual(d.explain_fact("liquid"), old)
                self.assertEqual(file.read_bytes(), before)
                self.assertEqual(d.describe()["facts"], ["liquid"])
                d.transact("pay", "a", 1, 2, 80)
            with Database(path=file) as d:
                info = d.explain_fact("liquid", 1)
                self.assertFalse(info["evidence"]["value"])
                self.assertEqual(info["session"]["checked"], 3)
                d.prepare_transaction("again", SMALL)
                self.assertEqual(d.transact("again", "b", 1, 2, 80)["status"], "rejected")
            img = json.loads(file.read_text())
            img["facts"]["liquid"]["entries"][0][1] = True
            file.write_text(json.dumps(img))
            self.error("storage", Database, path=file)

    def test_randomized_multicolumn_differential(self):
        d = self.db
        d.ingest("quotes", [dict(id=i, tag=i, net=i) for i in range(1, 21)])
        for label, pred in [("a", "tag - id >= 3"), ("b", "id == tag"), ("c", "net != 5"),
                            ("d", "net - net == 0"), ("e", "net < 10")]:
            d.certify(label, "quotes", pred)
            d.prepare(label, {"from": "quotes", "where_facts": [label], "select": {"id": "id"}})
        d.prepare("edit", {"from": "quotes", "params": {"who": "Account", "x": "Account", "y": "Money"},
                           "where": ["id == who"], "set": {"tag": "x", "net": "y"}})
        rng = random.Random(9001)
        for _ in range(200):
            d.run("edit", {"who": rng.randint(1, 20), "x": rng.randint(1, 20), "y": rng.randint(0, 20)})
            for label in "abcde":
                result = d.run(label)
                self.assertEqual(result, d.run(label, mode="checked"))
                self.assertEqual(result["count"], d.explain_fact(label)["positive"])

    def test_jsonl_example(self):
        out = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/facts.json"],
                             cwd=ROOT, input=(ROOT / "examples/facts.jsonl").read_text(), text=True,
                             capture_output=True, check=True)
        replies = [json.loads(line) for line in out.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in replies))
        self.assertEqual(replies[-1]["value"]["current_total"], 355)
