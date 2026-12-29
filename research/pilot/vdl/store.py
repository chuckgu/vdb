"""In-memory execution on VDB. Check residual predicates in the publication lock."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy

from vdb import Database
from vdb.model import keys, name, need


class Store:
    def __init__(self, model, opening):
        self._m = model
        self._index = {t: {k: i for i, k in enumerate(ds)} for t, ds in model.domains.items()}
        self._db = Database(ontology=model.storage)
        try:
            keys(opening, list(model.domains))
            physical = {}
            for t, rows in opening.items():
                need(type(rows) is list, "Expected rows", "shape")
                physical[t] = []
                for row in rows:
                    keys(row, list(model.domains[t]))
                    physical[t].append({model.physical[t][k]: v for k, v in row.items()})
            self._db.seed(physical)
            self.audit()
        except BaseException:
            self._db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()

    def close(self):
        self._db.close()

    def _actor(self, actor):
        d = self._m.actor
        need(d.accepts(actor) if d else actor is None, "Invalid host context", "scope")

    def read(self, table, *, actor=None):
        db, m = self._db, self._m
        self._actor(actor)
        with db._mutex:
            db._live()
            m.table(table)
            return [
                dict(zip(m.domains[table], r, strict=True))
                for r in db._data[table].values()
                if not m.actor or r[self._index[table][m.scope[table]]] == actor
            ]

    def _check(self, label, bound, after):
        """Read the proposed final image, including edits to both endpoints."""
        data = self._db._data
        r, test = self._m.rules[label], self._m.tests[label]
        t, u = r.table, r.other
        ix = self._index[t]

        def rows(table):
            if table not in after:
                yield from data[table].items()
                return
            for key, row in data[table].items():
                if key != bound[table]:
                    yield key, row
            if after[table] is not None:
                yield bound[table], after[table]

        def lookup(table, key):
            if table in after and key == bound[table]:
                return after[table]
            return data[table].get(key)

        def require(ok):
            need(ok, "Integrity rule failed", "constraint", condition=label)

        if r.kind == "each":
            for _, row in rows(t):
                require(test(row))
        elif r.kind == "pairs":
            changed = rows(t) if not after else [(bound[t], after[t])] if after.get(t) else []
            for key, row in changed:
                for j, peer in rows(t):
                    if j != key:
                        require(test(row + peer) and test(peer + row))
        elif r.kind == "link":
            for k, row in rows(t):
                ref = row[ix[r.fk]]
                if after and not (
                    (t in after and bound[t] == k) or (u in after and bound[u] == ref)
                ):
                    continue
                parent = lookup(u, ref)
                if parent is not None:  # VDB enforces FK existence at publication.
                    require(test(row + parent))
        else:
            touched = set()
            if t in after:
                for row in (data[t].get(bound[t]), after[t]):
                    if row is not None:
                        touched.add(row[ix[r.fk]])
            if u in after:
                touched.add(bound[u])
            sums = Counter()
            for _, row in rows(t):
                key = row[ix[r.fk]]
                if (not after or key in touched) and test(row):
                    sums[key] += row[ix[r.amount]]
            for key in touched if after else data[u]:
                parent = lookup(u, key)
                if parent is not None:
                    limit = parent[self._index[u][r.limit]]
                    require(sums[key] == limit if r.exact else sums[key] <= limit)

    def run(self, action, args, *, actor=None, expected_revision=None):
        db, m = self._db, self._m
        self._actor(actor)
        need(name(action) in m.plans, "Unknown action", "source")
        plan = m.plans[action]
        with db._mutex:
            db._live()
            need(
                expected_revision is None
                or type(expected_revision) is int
                and expected_revision == db._rev,
                "Stale revision",
                "stale",
            )
            bound, snapshot, after = plan.execute(m, deepcopy(args), actor, db._data)
            for key in plan.residual:
                self._check(key, bound, after)
            return db._workflow.publish(db, bound, snapshot, after)

    def audit(self):
        db = self._db
        with db._mutex:
            result = db.audit_workflow()
            for label in self._m.rules:
                self._check(label, {}, {})
            return result
