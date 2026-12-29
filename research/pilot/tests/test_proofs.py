import json
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import z3

from bench_proofs import LABELS, QUERY, ROOT, SCHEMA, SESSION
from bench_transactions import PAY
from vdb import DBError, Database


class ProofTests(unittest.TestCase):
    def open(self, path=None, n=16):
        d = Database(SCHEMA, path)
        self.addCleanup(d.close)
        for call in SESSION[:n]:
            args = dict(call)
            getattr(d, args.pop("op"))(**args)
        d.prepare("edit", SESSION[18]["query"])
        return d

    def error(self, code, fn, *args, **kw):
        with self.assertRaises(DBError) as caught:
            fn(*args, **kw)
        self.assertEqual(code, caught.exception.error["code"], caught.exception.error)
        return caught.exception.error

    def test_supported_true_false_and_unchanged_fresh_values(self):
        d = self.open()
        d.prepare("show", QUERY, strict=True)
        self.assertEqual(d.run("show")["rows"], [{"margin": 300}])
        with patch("z3.Solver.check", side_effect=AssertionError):
            d.run("edit", {"v": 10210})
            graph = d.proof_graph()
            self.assertEqual(graph["last"]["visited"], 0)
            self.assertEqual(graph["nodes"]["covered"]["evidence_revision"], 3)
            self.assertEqual(d.run("show")["rows"], [{"margin": 210}])
            d.run("edit", {"v": 10150})
            g = d.proof_graph()
            self.assertEqual(g["last"]["affected"], ["extra", "guarded"])
            self.assertEqual(g["last"]["scalar"], 0)
            self.assertEqual(g["nodes"]["guarded"]["support"], ["books", "buffer"])
            self.assertEqual(g["nodes"]["extra"]["support"], ["books", "!cushion"])
            self.assertFalse(g["nodes"]["extra"]["value"])
            self.assertEqual(d.run("show", mode="checked")["rows"], [{"margin": 150}])

    def test_fallback_tracks_exact_column_until_support_returns(self):
        d = self.open()
        d.run("edit", {"v": 9999})
        g = d.proof_graph()
        self.assertEqual(g["nodes"]["covered"]["method"], "refutation")
        self.assertFalse(g["nodes"]["liquid"]["value"])
        # Loss of liquid's support does not imply zero cash.
        self.assertTrue(g["nodes"]["cashPositive"]["value"])
        self.assertEqual(g["nodes"]["cashPositive"]["method"], "scalar")
        d.run("edit", {"v": 0})
        self.assertFalse(d.proof_values(["cashPositive"])["values"]["cashPositive"])
        d.run("edit", {"v": 1})
        self.assertTrue(d.proof_values(["cashPositive"])["values"]["cashPositive"])
        d.run("edit", {"v": 10300})
        self.assertEqual(d.proof_graph()["nodes"]["cashPositive"]["method"], "implication")
        d.run("edit", {"v": 10400})
        self.assertEqual(d.proof_graph()["last"]["visited"], 0)

    def test_missing_support_retains_statement_with_unchanged_inputs(self):
        d = self.open()
        d.derive("fromBoth", "deposits >= 1", ["large", "cushion"])
        d.run("edit", {"v": 10150})
        node = d.proof_graph()["nodes"]["fromBoth"]
        self.assertEqual(node["method"], "unchanged_inputs")
        self.assertTrue(node["value"])
        self.assertEqual(node["support"], [])

    def test_false_when_registered_no_vacuity_and_later_recovery(self):
        d = self.open(n=8)
        d.run("edit", {"v": 9000})
        node = d.derive("pay", "cash > 0", ["cushion", "claimFloor"])
        self.assertEqual(node["method"], "scalar")
        self.assertTrue(node["value"])
        d.run("edit", {"v": 10200})
        self.assertEqual(d.proof_graph()["nodes"]["pay"]["method"], "implication")
        d.certify_total("opposite", SESSION[4]["sums"], "cash < claims")
        self.error("empty_domain", d.derive, "absurd", "cash > claims + 500",
                   ["floor", "opposite"])

    def test_counterexamples_alternatives_unknown_and_cycles(self):
        d = self.open()
        err = self.error("unproved", d.derive, "bad", "cash >= deposits + 1", ["covered"])
        self.assertLess(err["counterexample"]["cash"], err["counterexample"]["deposits"] + 1)
        self.error("unproved", d.derive, "bad", "cash >= deposits + 1",
                   ["extra"], alternatives=[["covered"]])
        self.error("source", d.derive, "missing", "cash >= 0", ["other"])
        self.error("cycle", d.derive, "loop", "cash >= 0", ["loop"])
        self.error("invalid", d.derive, "empty", "cash >= 0", [])
        self.error("invalid", d.derive, "repeat", "cash >= 0", ["floor", "floor"])
        self.error("exists", d.derive, "covered", "cash >= 0", ["extra"])
        self.error("exists", d.certify, "covered", "accounts", "balance >= 1")
        self.error("exists", d.certify_total, "covered", SESSION[4]["sums"], "cash > 0")
        with patch("z3.Solver.check", return_value=z3.unknown):
            with self.assertRaises(DBError):
                d.derive("unresolved", "cash >= deposits", ["covered"])
        self.assertEqual(d.describe()["proofs"], LABELS)

    def test_aliases_cannot_unify_by_name_or_unit_alone(self):
        d = self.open()
        d.certify_total("bogus", {"cash": {"table": "accounts", "expr": "balance"}}, "cash >= 1")
        self.error("concept", d.derive, "wrong", "cash > 0", ["bogus"])
        d.certify_total("ids", {"ids": {"table": "accounts", "expr": "id"}}, "ids > 0")
        self.error("unit", d.derive, "wrongUnit", "ids > cash", ["floor", "ids"])
        data = d.proof_graph()
        data["concepts"]["cash"]["table"] = "accounts"
        data["nodes"]["covered"]["support"].clear()
        data["nodes"]["covered"]["values"]["cash"] = 1
        current = d.proof_graph()
        self.assertEqual(current["concepts"]["cash"]["table"], "reserves")
        self.assertEqual(current["nodes"]["covered"]["support"], ["guarded"])
        self.assertEqual(current["nodes"]["covered"]["values"]["cash"], 10300)

    def test_publication_independent_of_parent_order_and_diamond(self):
        d = self.open()
        d.derive("left", "cash >= deposits", ["covered"])
        d.derive("right", "cash - deposits >= 0", ["covered"])
        d.derive("joint", "cash >= deposits", ["right", "left"])
        d.run("edit", {"v": 0})
        info = d.proof_graph()
        self.assertFalse(info["nodes"]["joint"]["value"])
        self.assertEqual(info["last"]["affected"].count("joint"), 1)
        self.assertEqual(info["nodes"]["joint"]["session"]["scalar"], 1)
        d.run("edit", {"v": 10000})
        self.assertTrue(d.proof_values(["joint"], mode="checked")["values"]["joint"])

    def test_rejection_and_stale_result_recovery(self):
        d = self.open()
        d.prepare("show", QUERY, strict=True)
        d.prepare("save", {"from": "@show", "into": "reserves",
                           "select": {"id": "10", "amount": "margin"}})
        d.prepare_transaction("pay", dict(PAY, requires_totals=["covered"]))
        d.run("show")
        d.run("edit", {"v": 9999})
        self.error("fact_false", d.run, "show")
        self.error("stale", d.run, "save")
        self.error("fact_false", d.transact, "pay", "id", 1, 2, 1)
        d.run("edit", {"v": 10000})
        self.assertEqual(d.transact("pay", "id", 1, 2, 1)["status"], "committed")
        self.assertEqual(d.proof_graph()["last"]["visited"], 0)

    def test_python_transfer_cannot_publish_after_losing_support(self):
        d = self.open()
        d.prepare_transaction("pay", dict(PAY, requires_totals=["covered"]))
        ready, go = threading.Event(), threading.Event()
        evaluate = d._evaluate

        def park(*args):
            r = evaluate(*args)
            ready.set()
            self.assertTrue(go.wait(5))
            return r

        with patch.object(d, "_evaluate", park), ThreadPoolExecutor(1) as pool:
            job = pool.submit(d.transact, "pay", "x", 1, 2, 5)
            try:
                self.assertTrue(ready.wait(5))
                d.run("edit", {"v": 9800})
            finally:
                go.set()
            self.error("fact_false", job.result, timeout=5)
        self.assertEqual(d.audit("accounts")["commits"], 0)

    def test_native_mirror_and_shared_reads_no_solver_no_scan(self):
        d = self.open()
        d.prepare_transaction("pay", dict(PAY, requires_totals=["covered"]))
        d.enable_commits("pay")
        with patch("z3.Solver.check", side_effect=AssertionError), \
             patch("vdb.totals.Total.scan", side_effect=AssertionError), \
             patch("vdb.proofs.Derived.evaluate", side_effect=AssertionError):
            d.transact("pay", "a", 1, 2, 90)
            with ThreadPoolExecutor(8) as pool:
                reads = list(pool.map(lambda _: d.proof_values(LABELS), range(16)))
            self.assertTrue(all(r == reads[0] and r["evaluations"] == 0 for r in reads))
            self.assertEqual(d.proof_graph()["last"]["visited"], 0)
            d.run("edit", {"v": 10150})
        d.run("edit", {"v": 9998})
        self.error("fact_false", d.transact, "pay", "b", 1, 2, 50)
        d.run("edit", {"v": 10300})
        d.transact("pay", "b", 1, 2, 50)
        self.assertEqual(d.audit("accounts")["commits"], 2)

    def test_failed_persistence_and_recompile_disk_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"graph.db"
            d = self.open(file)
            before = d.proof_graph()
            with patch("vdb.engine.os.replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    d.run("edit", {"v": 0})
                with self.assertRaises(OSError):
                    d.derive("other", "cash >= deposits", ["covered"])
            self.assertEqual(before, d.proof_graph())
            d.run("edit", {"v": 9998})
            expected = d.proof_values(LABELS)["values"]
            d.close()
            with Database(path=file) as restored:
                self.assertEqual(restored.proof_values(LABELS)["values"], expected)
                restored.prepare("edit", SESSION[18]["query"])
                restored.run("edit", {"v": 0})
                self.assertFalse(restored.proof_values(["cashPositive"])["values"]["cashPositive"])
            contents = file.read_text()
            for field, val in [("value", False), ("predicate", "deposits >= 10001"),
                               ("premises", ["large"])]:
                saved = json.loads(contents)
                saved["proofs"][0][field] = val
                file.write_text(json.dumps(saved))
                with self.assertRaises(DBError):
                    Database(path=file)

    def test_randomized_changes_all_controls_and_replayed_requests(self):
        rng = random.Random(884)
        d = self.open()
        d.prepare("adjust", {"from": "liabilities", "set": {"amount": "v"}, "params": {"v":"Money"}})
        d.prepare_transaction("free", PAY)
        for i in range(240):
            if i % 3 == 0:
                d.transact("free", str(i), 1, 2, 1)
                d.transact("free", str(i), 1, 2, 1)
            elif i % 3 == 1:
                d.run("edit", {"v": rng.choice([0, 9999, 10000, 10099, 10100, 10200, 11000])})
            else:
                d.run("adjust", {"v": rng.choice([0, 9999, 10000, 10001, 10500])})
            expected = d.proof_values(LABELS, mode="checked")["values"]
            self.assertEqual(expected, d.proof_values(LABELS, mode="cached")["values"])
            self.assertEqual(expected, d.proof_values(LABELS)["values"])
        self.assertEqual(d.audit("accounts")["commits"], 80)

    def test_agents_derive_from_existing_roots(self):
        d = self.open(n=8)
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(d.derive, f"node{i}", "cash >= deposits",
                                ["books", "floor"], agent=f"agent{i}") for i in range(4)]
        self.assertEqual({j.result()["agent"] for j in jobs}, {f"agent{i}" for i in range(4)})
        d.derive("decision", "cash - deposits >= 0", ["node0"], alternatives=[["node1"]])
        self.assertTrue(d.proof_values(["decision"])["values"]["decision"])

    def test_jsonld_keeps_signed_rule_bindings(self):
        d = self.open()
        d.run("edit", {"v": 9999})
        doc = d.proof_graph(format="jsonld")
        entries = {n["@id"]: n for n in doc["@graph"] if "@id" in n}
        cover = entries["_:fact_covered"]
        self.assertFalse(cover["truth"])
        rule = entries[cover["supportedBy"]["@id"]]
        self.assertFalse(rule["conclusionValue"])
        self.assertEqual(rule["requiresTrue"], [{"@id": "_:fact_books"}])
        self.assertEqual(rule["requiresFalse"], [{"@id": "_:fact_floor"}])
        self.assertEqual(entries["_:concept_cash"]["amount"]["@value"], "9999")
        self.assertNotIn("supportedBy", entries["_:fact_liquid"])
        self.error("invalid", d.proof_graph, "unknown")

    def test_example(self):
        run = subprocess.run([sys.executable, "-B", "-m", "vdb", "--schema", "examples/proofs.json"],
                             cwd=ROOT, input=(ROOT/"examples/proofs.jsonl").read_text(),
                             capture_output=True, text=True, check=True)
        results = [json.loads(x) for x in run.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in results))
        self.assertFalse(results[24]["value"]["values"]["covered"])
        self.assertTrue(results[-1]["value"]["replay_ok"])
