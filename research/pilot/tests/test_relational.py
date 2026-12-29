import random
import unittest
from unittest.mock import patch

from bench_groups import BASE, CASES, SCHEMA, SESSION, SETTLE, TAG, compare_sql, dataset, execute, reference, setup
from vdb import Database, DBError
from vdb.model import MAX


class RelationalTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(SCHEMA)
        self.addCleanup(self.db.close)

    def sample(self):
        for op in SESSION[4:7]:
            self.db.ingest(op["table"], op["rows"])

    def error(self, code, func, *args, **kw):
        with self.assertRaises(DBError) as ctx:
            func(*args, **kw)
        self.assertEqual(ctx.exception.error["code"], code, ctx.exception.error)
        return ctx.exception.error

    def test_join_group_proofs_before_data_and_no_runtime_solver(self):
        d = self.db
        group = d.prepare("totals", BASE)
        self.assertEqual(group["types"]["revenue"]["range"], [5000, 10**15])
        self.assertEqual(group["types"]["lines"]["range"], [1, 10**6])
        self.assertEqual(group["aggregate"]["max_group_size"], 10**6)
        self.assertEqual([j["method"] for j in group["joins"]], ["primary", "primary"])
        d.prepare("settle", SETTLE, strict=True)
        self.assertNotIn("fail(", d.explain("settle")["kernels"]["verified"])
        self.sample()
        with patch("z3.Solver.check", side_effect=AssertionError), \
                patch("z3.Optimize.check", side_effect=AssertionError):
            out = d.run("totals", profile=True, limit=0)
            self.assertEqual(out["profile"]["aggregate"],
                             {"input_rows": 4, "members": 3, "groups": 2, "largest_group": 2})
            self.assertEqual(out["rows"], [])
            for mode, expected in [("verified", [0, 0]), ("checked", [2, 2])]:
                paid = d.run("settle", mode=mode, profile=True)
                self.assertEqual(paid["profile"]["hits"], expected)
                self.assertEqual(paid["rows"], [{"id": 1, "net": 20000}, {"id": 2, "net": 0}])

    def test_grouped_contracts_having_and_renaming(self):
        d = self.db
        plan = {**BASE, "having": ["lines >= 2"], "select": {"v": "revenue - fees"},
                "returns": {"v": "Money"}, "ensures": ["new_v >= 10000"]}
        info = d.prepare("q", plan, strict=True)
        self.assertEqual(info["types"]["v"]["range"][0], 10000)
        self.sample()
        r = d.run("q", profile=True)
        self.assertEqual(r["rows"], [{"v": 21000}])
        self.assertEqual(r["profile"]["having_groups"], 2)

    def test_inner_join_drops_missing_right_and_respects_bag_multiplicity(self):
        d = self.db
        self.sample()
        d.ingest("orders", [{"id": 5, "shop": 5, "gross": 10000}])
        d.ingest("tags", [{"id": 10, "shop": 1}, {"id": 11, "shop": 1}])
        d.prepare("totals", {**BASE, "join": BASE["join"] + [TAG]})
        r = d.run("totals", profile=True)
        self.assertEqual([j["matches"] for j in r["profile"]["joins"]], [4, 4, 4])
        self.assertEqual(r["rows"], [{"shop": 1, "s_reserve": 1000, "revenue": 50000,
                                      "fees": 8000, "lines": 4}])
        err = self.error("unproved", d.prepare, "settle", SETTLE, strict=True)
        self.assertEqual(err["condition"], "net : Money")
        self.assertEqual(err["witness_scope"], "abstract_constraints")

    def test_many_to_one_guard_and_group_before_join(self):
        d = self.db
        raw = {**BASE, "join": BASE["join"] + [{**TAG, "at_most_one": True}]}
        self.error("join_cardinality_unproved", d.prepare, "bad", raw)
        for k, q in setup("dedup")[1].items():
            d.prepare(k, q, strict=True)
        self.sample()
        d.ingest("tags", [{"id": 10, "shop": 1}, {"id": 11, "shop": 1}])
        self.error("missing_result", d.run, "totals")
        d.run("tagged")
        self.assertEqual(d.run("totals")["rows"][0]["revenue"], 25000)
        self.assertEqual(d.run("settle")["rows"], [{"id": 1, "net": 20000}])
        d.ingest("tags", [{"id": 12, "shop": 2}])
        self.error("stale", d.run, "totals")

    def test_self_join_alpha_renaming_and_distinct_rows(self):
        d = self.db
        self.sample()
        join = {"from": "orders", "as": "o", "left": "shop", "right": "shop"}
        q = {"from": "orders", "join": [join], "where": ["id != o_id"],
             "select": {"delta": "gross - o_gross"}}
        d.prepare("pairs", q)
        self.assertEqual(sorted(r["delta"] for r in d.run("pairs")["rows"]),
                         [-11000, -4500, 4500, 11000])
        self.error("unproved", d.prepare, "bad", dict(q, returns={"delta": "Money"}), True)

    def test_join_two_handles_and_staleness(self):
        d = self.db
        d.prepare("o", {"from": "orders", "select": {"key": "id", "merchant": "shop"}})
        d.prepare("s", {"from": "shops", "select": {"merchant": "id", "buffer": "reserve"}})
        join = {"from": "@s", "as": "s", "left": "merchant", "right": "merchant", "at_most_one": True}
        d.prepare("q", {"from": "@o", "join": [join], "select": {"buffer": "s_buffer"},
                        "returns": {"buffer": "Reserve"}}, strict=True)
        self.sample()
        d.run("o")
        d.run("s")
        self.assertEqual(d.run("q")["count"], 4)
        d.ingest("orders", [{"id": 5, "shop": 1, "gross": 2000}])
        d.run("o")
        self.error("stale", d.run, "q")

    def test_count_only_and_empty_global_group(self):
        d = self.db
        d.prepare("n", {"from": "orders", "count": "n"})
        d.prepare("total", {"from": "orders", "sum": {"n": "gross"}})
        d.prepare("g", BASE)
        for k in ("g", "n", "total"):
            self.assertEqual(d.run(k)["rows"], [])
        self.sample()
        self.assertEqual(d.run("n")["rows"], [{"n": 4}])
        self.assertEqual(d.run("total")["rows"], [{"n": 31500}])

    def test_strict_integer_lift_constants_and_nested_sum(self):
        d = self.db
        q = dict(BASE, where=["gross - r_fee > 4999"],
                 sum={"margin": "gross - r_fee - 5000", "other": "-r_fee + gross"})
        d.prepare("m", {**q, "returns": {"margin": "Money"}}, strict=True)
        # Nested sums must lift old affine constants as coefficients, not row values.
        d.prepare("m2", {"from": "@m", "sum": {"margin2": "margin", "n": "lines"},
                         "requires": ["margin2 >= 0"]}, strict=True)
        self.sample()
        d.run("m")
        self.assertEqual(d.run("m2")["rows"], [{"margin2": 11000, "n": 3}])

    def test_disequality_is_not_lifted_and_can_cancel(self):
        d = self.db
        q = {"from": "orders", "where": ["gross != 5"],
             "sum": {"delta": "gross - 5"}, "requires": ["delta != 0"]}
        self.error("unproved", d.prepare, "bad", q, strict=True)
        d.prepare("q", q)
        d.ingest("orders", [{"id": 1, "shop": 1, "gross": 4}, {"id": 2, "shop": 1, "gross": 6}])
        for mode in ("checked", "verified"):
            self.error("violation", d.run, "q", mode=mode)

    def test_exact_sum_outside_storage_range_and_atomic_failure(self):
        d = self.db
        d.ingest("payouts", [{"id": 1, "net": MAX}, {"id": 2, "net": 1}])
        raw = {"from": "payouts", "sum": {"total": "net"}}
        d.prepare("big", raw)
        self.assertEqual(d.run("big")["rows"], [{"total": MAX+1}])
        typed = dict(raw, returns={"total": "Money"})
        self.error("unproved", d.prepare, "strict", typed, True)
        d.prepare("test", typed)
        for mode in ("verified", "checked"):
            self.error("violation", d.run, "test", mode=mode)
        d.prepare("write", {"from": "@big", "into": "payouts",
                            "select": {"id": "3", "net": "total"}})
        self.error("violation", d.run, "write")
        self.assertEqual(len(d.records("payouts")), 2)

    def test_pk_group_size_bound_and_unmatched_query(self):
        d = self.db
        info = d.prepare("q", {"from": "orders", "group_by": ["id"], "count": "n"})
        self.assertEqual(info["types"]["n"]["range"], [1, 1])
        d.prepare("only", BASE)
        d.ingest("orders", [{"id": 1, "shop": 7, "gross": 12345}])
        self.assertEqual(d.run("only")["count"], 0)

    def test_parameter_in_where_sum_and_having(self):
        d = self.db
        d.prepare("q", {"from": "orders", "params": {"offset": "Reserve"},
                        "where": ["gross >= offset"], "sum": {"v": "gross - offset"},
                        "having": ["v >= offset"], "returns": {"v": "Money"}}, strict=True)
        self.sample()
        self.assertEqual(d.run("q", {"offset": 5000})["rows"], [{"v": 15500}])

    def test_shapes_units_and_illegal_updates(self):
        d = self.db
        for q, code in [
            (dict(BASE, join=[dict(BASE["join"][0], left="id")]), "unit"),
            (dict(BASE, join=BASE["join"] * 2), "field"),
            (dict(BASE, select={"x": "gross"}), "field"),
            (dict(BASE, sum={"shop": "gross"}), "field"),
            (dict(BASE, sum={"x": "gross + shop"}), "unit"),
            (dict(BASE, group_by=["shop", "shop"]), "field"),
            (dict(BASE, set={"gross": "100"}), "invalid"),
            (dict(BASE, having=["gross > 1"]), "field"),
            ({"from": "orders", "sum": {}}, "invalid"),
        ]:
            with self.subTest(q=q):
                self.error(code, d.prepare, "bad", q)

    def test_differential_random_bag_semantics(self):
        rng = random.Random(731)
        rows = dataset(23)
        for order in rows["orders"]:
            order["shop"] = rng.randrange(1, 27)  # some have no matching shop
            order["gross"] = rng.randint(5000, 30000)
        for tag in rows["tags"]:
            tag["shop"] = rng.randrange(1, 30)
        # One large line per shop keeps the payout valid even without the filter.
        for shop in rows["shops"]:
            rows["orders"].append({"id": len(rows["orders"])+1, "shop": shop["id"], "gross": 80000})
        for case in CASES:
            with self.subTest(case=case):
                expected = reference(rows, case)
                for mode in ("verified", "checked"):
                    _, outputs, _ = execute(case, rows, mode, True)
                    compare_sql(outputs, expected)


if __name__ == "__main__":
    unittest.main()
