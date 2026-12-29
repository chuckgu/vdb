import json
from pathlib import Path
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from random import Random
from threading import Barrier
from unittest.mock import patch

import z3

from bench_domains import OUTPUT, experiment, stable
from examples.domain_cases import mutate
from examples.domains import ROOT, load
from vdl import DBError, Model, Store


class DeclarativeTests(unittest.TestCase):
    def store(self, domain, opening=None):
        spec, seed = load(domain)
        store = Store(Model(spec), seed if opening is None else opening)
        self.addCleanup(store.close)
        return store

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(DBError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.error["code"], code, caught.exception.error)
        return caught.exception.error

    def test_examples_are_reproducible_and_live_checks_solver_free(self):
        self.assertEqual(stable(experiment()), stable(json.loads(OUTPUT.read_text())))

    def test_compilation_uses_no_data_and_explains_live_premises(self):
        spec, _ = load("reservation")
        with patch("vdb.Database.__init__", side_effect=AssertionError("unexpected data access")):
            m = Model(spec)
        plan = m.explain()
        checks = {c["rule"]: c for c in plan["reserve"]["checks"]}
        self.assertEqual(checks["capacity"]["assumptions"], ["fitsRoom"])
        self.assertIn("peer.start", checks["noDoubleBooking"]["counterexample"])
        self.assertEqual(checks["maxDuration"]["stage"], "runtime")
        self.assertEqual(
            next(c["basis"] for c in plan["reschedule"]["checks"] if c["rule"] == "maxDuration"),
            "invariants",
        )
        plan["cancel"]["checks"].clear()
        self.assertTrue(m.explain()["cancel"]["checks"])

    def test_unknown_and_empty_action_cannot_prove_safety(self):
        spec, _ = load("hr")
        spec["actions"]["approve"]["require"]["impossible"] = "reviewer == Leave.employee"
        self.error("empty_domain", Model, spec)
        with patch.object(z3.Solver, "check", return_value=z3.unknown):
            self.assertIn(self.error("schema", Model, load("hr")[0])["solver_status"], ["unknown"])
        with patch("vdl.schema.solver") as solver:
            solver.return_value.check.return_value = z3.unknown
            self.error("unproved", Model, load("hr")[0])

    def test_bad_types_expressions_and_shapes(self):
        spec, _ = load("reservation")
        self.error("unit", Model, mutate(spec, "reserve.write.Booking.insert.start", "party"))
        self.error("shape", Model, mutate(spec, "cancel.write.Booking.update.id", "1"))
        self.error("schema", Model, mutate(spec, "reserve.require.chronology", "start < end"))
        for body in (
            "start.__class__",
            "x0",
            "unknown.field",
            "abs(start)",
            "__import__('os')",
            "start * 2",
            "True",
            "start if end else 1",
        ):
            with self.assertRaises(DBError):
                Model(mutate(spec, "reserve.write.Booking.insert.start", body))
        spec["rules"]["external"] = {"callback": "custom_check"}
        self.error("unsupported", Model, spec)

    def test_invalid_schema_and_contradiction(self):
        spec, _ = load("hr")
        spec["rules"]["backwards"] = {"each": "Leave", "assert": "start >= end"}
        self.error("empty_domain", Model, spec)
        spec, _ = load("hr")
        spec["rules"]["withinQuota"]["limit"] = "Employee.id"
        self.error("unit", Model, spec)
        spec, _ = load("saas")
        del spec["rules"]["isolation"]["scope"]["Document"]
        self.error("scope", Model, spec)

    def test_seed_checks_include_link_pairs_sums_and_row_predicates(self):
        s, o = load("reservation")
        r = dict(id=1, room=1, start=5, end=9, active=1, guest=1, party=2)
        for booking in ([r, dict(r, id=2)], [dict(r, party=10)], [dict(r, end=5)]):
            self.error("constraint", Store, Model(s), dict(o, Booking=booking))
        s, o = load("logistics")
        o["Stock"][0].update(available=9, outbound=1)
        self.error("constraint", Store, Model(s), o)
        s, o = load("saas")
        o["Document"] = [dict(id=1, tenant=1, folder=20, title=3, size=5)]
        self.error("constraint", Store, Model(s), o)

    def test_tenant_read_write_and_context_separation(self):
        db = self.store("saas")
        args = dict(key=1, folder=10, title=7, size=20)
        self.error("scope", db.read, "Tenant")
        self.error("scope", db.read, "Folder", actor=True)
        self.error("shape", db.run, "upload", dict(args, actor=2), actor=1)
        db.run("upload", args, actor=1)
        self.assertEqual(db.read("Document", actor=2), [])
        self.assertEqual(db.read("Folder", actor=1), [dict(id=10, tenant=1)])
        self.error("scope", db.run, "move", dict(key=1, folder=20), actor=1)
        self.error("scope", db.run, "deleteFile", dict(key=1), actor=2)
        self.assertEqual(db.read("Document", actor=1), [dict(args_to_row(args), tenant=1)])
        self.assertEqual(db.audit()["revision"], 2)

    def test_input_integrity_and_stale_revision(self):
        db = self.store("logistics")
        args = dict(key=1, sku=1, qty=3)
        self.error("input", db.run, "ship", dict(args, qty=True))
        self.error("missing", db.run, "ship", dict(args, sku=99))
        self.error("input", db.run, "ship", dict(args, qty=0))
        db.run("ship", args, expected_revision=1)
        self.error("stale", db.run, "ship", dict(args, key=2), expected_revision=1)
        self.error("duplicate", db.run, "ship", args)
        self.assertEqual(db.audit()["revision"], 2)

    def test_group_delta_and_atomic_two_table_rejection(self):
        s, o = load("logistics")
        # At the legal post-state of this action the stock row still balances,
        # but the shipment sum would be wrong by one unit.
        s = mutate(s, "ship.write.Shipment.insert.qty", "qty + 1")
        del s["actions"]["ship"]["ensure"]
        m = Model(s)
        self.assertIn("dispatched", m.plans["ship"].residual)
        with Store(m, o) as db:
            self.error("constraint", db.run, "ship", dict(key=9, sku=1, qty=4))
            self.assertEqual(db.read("Stock"), o["Stock"])
            self.assertFalse(db.read("Shipment"))
            self.assertEqual(db.audit()["revision"], 1)

    def test_parent_and_child_changed_together_and_key_moved(self):
        s, o = load("hr")
        s["actions"]["reassign"] = {
            "params": {"key": "@Leave", "newId": "@Employee", "cap": "Quota"},
            "rows": {"Leave": "key", "Employee": "newId"},
            "write": {
                "Leave": {"update": {"employee": "newId"}},
                "Employee": {"update": {"quota": "cap"}},
            },
        }
        o["Leave"] = [dict(id=3, employee=1, start=2, end=9, days=7, status=1)]
        with Store(Model(s), o) as db:
            self.error("constraint", db.run, "reassign", dict(key=3, newId=2, cap=6))
            db.run("reassign", dict(key=3, newId=2, cap=7))
            self.assertEqual(db.read("Leave")[0]["employee"], 2)
            db.audit()

    def test_joint_link_update_rechecks_unchanged_neighbours(self):
        s, o = load("health")
        s["actions"]["correct"] = {
            "params": {"key": "@Visit", "entry": "@Prescription", "d": "Day"},
            "rows": {"Visit": "key", "Prescription": "entry"},
            "write": {
                "Visit": {"update": {"day": "d"}},
                "Prescription": {"update": {"start": "d"}},
            },
        }
        r = dict(id=1, visit=10, patient=1, drug=7, start=10, end=20, active=1)
        o["Prescription"] = [r, dict(r, id=2, drug=8, start=12)]
        with Store(Model(s), o) as db:
            self.error("constraint", db.run, "correct", dict(key=10, entry=1, d=13))
            db.run("correct", dict(key=10, entry=1, d=12))
            self.assertEqual(db.audit()["revision"], 2)

    def test_competing_agents_serialize_residual_checks(self):
        for domain, action, args, actor, success in (
            (
                "reservation",
                "reserve",
                lambda i: dict(key=i, room=1, guest=i, start=1, end=7, party=1),
                None,
                1,
            ),
            ("saas", "upload", lambda i: dict(key=i, folder=10, title=i, size=25), 1, 4),
            ("logistics", "ship", lambda i: dict(key=i, sku=1, qty=2), None, 5),
        ):
            db = self.store(domain)
            barrier = Barrier(8)

            def submit(i, barrier=barrier, db=db, action=action, args=args, actor=actor):
                barrier.wait(timeout=10)
                try:
                    db.run(action, args(i), actor=actor)
                    return True
                except DBError as exc:
                    self.assertIn(exc.error["code"], ("constraint", "guard"))
                    return False

            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(submit, range(1, 9))), success)
            self.assertEqual(db.audit()["revision"], 1 + success)

    def test_random_calendar_against_direct_calendar(self):
        db = self.store("reservation")
        rng = Random(1234)
        expected = []
        for i in range(1, 301):
            start = rng.randint(0, 1050)
            candidate = dict(
                id=i,
                start=start,
                end=start + rng.randint(-5, 270),
                room=rng.randint(1, 2),
                guest=rng.randint(1, 5),
                party=rng.randint(1, 9),
                active=1,
            )
            c = candidate
            allowed = (
                0 < c["end"] - start <= 240
                and c["party"] <= ({1: 4, 2: 12}[c["room"]])
                and not any(
                    (r["room"] == c["room"] or r["guest"] == c["guest"])
                    and max(r["start"], start) < min(r["end"], c["end"])
                    for r in expected
                )
            )
            try:
                db.run(
                    "reserve",
                    dict(key=i, **{k: v for k, v in c.items() if k not in ("id", "active")}),
                )
                actual = True
            except DBError:
                actual = False
            self.assertEqual(actual, allowed, i)
            if allowed:
                expected.append(c)
        self.assertEqual(db.read("Booking"), expected)

    def test_sixth_domain_with_same_column_names(self):
        # A small library requires no model name, dispatch table or provider.
        spec = {
            "version": 1,
            "types": {"Code": ["Barcode", 1, 99]},
            "entities": {
                "Library": {},
                "Book": {"branch": "@Library", "code": "Code"},
                "Magazine": {"branch": "@Library", "code": "Code"},
            },
            "rules": {
                "number": {"pairs": "Book", "assert": "a.branch != b.branch or a.code != b.code"}
            },
            "actions": {
                "register": {
                    "params": {"key": "@Book", "b": "@Library", "x": "Code"},
                    "rows": {"Book": "key"},
                    "write": {"Book": {"insert": {"branch": "b", "code": "x"}}},
                }
            },
        }
        with Store(
            Model(spec), {"Library": [{"id": 1}, {"id": 2}], "Book": [], "Magazine": []}
        ) as db:
            db.run("register", dict(key=1, b=1, x=1))
            self.error("constraint", db.run, "register", dict(key=2, b=1, x=1))
            db.run("register", dict(key=2, b=2, x=1))
            self.assertEqual(db.audit()["rows"], 4)

    def test_cli_rejects_forged_actor_and_duplicate_keys(self):
        requests = [
            '{"read":"Folder","actor":2}',
            '{"read":"Tenant","read":"Folder"}',
            '{"read":"Folder"}',
        ]
        result = subprocess.check_output(
            [
                sys.executable,
                "-B",
                "-m",
                "vdl",
                str(ROOT / "saas.json"),
                "--seed",
                str(ROOT / "saas.seed.json"),
                "--actor",
                "1",
            ],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
            input="\n".join(requests),
        )
        a, b, c = map(json.loads, result.splitlines())
        self.assertFalse(a["ok"] or b["ok"])
        self.assertEqual(c["value"], [dict(id=10, tenant=1)])


def args_to_row(args):
    row = deepcopy(args)
    row["id"] = row.pop("key")
    return row


if __name__ == "__main__":
    unittest.main()
