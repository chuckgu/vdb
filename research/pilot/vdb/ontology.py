"""Declarative business model -> schema, checked plans and a proof DAG."""
from __future__ import annotations

import ast
from copy import copy, deepcopy
from time import perf_counter_ns

import z3

from .compiler import Plan
from .model import MAX, Schema, Term, expression, keys, mapping, name, need, solver
from .totals import Totals
from .proofs import Graph
from .transactions import Transfer


def measure(source, schema, concepts, registry):
    """Lower only sum(Concept.property). Never execute input syntax."""
    need(type(source) is str and source.isascii() and 0 < len(source) <= 512,
         "Invalid aggregate condition", "expression")
    try:
        tree = ast.parse(source, mode="eval")
    except (ValueError, RecursionError, SyntaxError):
        need(False, "Invalid aggregate condition", "expression")
    need(sum(1 for _ in ast.walk(tree)) <= 96, "Condition too complex", "expression")
    refs = {}

    class Lower(ast.NodeTransformer):
        def visit_Call(self, node):
            need(isinstance(node.func, ast.Name) and node.func.id == "sum" and not node.keywords
                 and len(node.args) == 1 and isinstance(node.args[0], ast.Attribute)
                 and isinstance(node.args[0].value, ast.Name), "Expected sum(Concept.property)",
                 "expression")
            table, field = name(node.args[0].value.id), name(node.args[0].attr)
            need(table in concepts and field in concepts[table],
                 "Unknown property", "field", table=table, field=field)
            alias = name(table + "_" + field)
            ref = {"table": table, "expr": field}
            need(registry.setdefault(alias, ref) == ref, "Ambiguous measure name", "concept")
            refs[alias] = ref
            return ast.Name(id=alias, ctx=ast.Load())

        def visit_Name(self, node):
            need(False, "Only named sums may appear in an aggregate condition", "expression")

    body = ast.unparse(Lower().visit(tree))
    need(refs, "Missing sum", "expression")
    env = {k: Term(z3.Int(k), schema.tables[r["table"]].domains[r["expr"]].unit, "")
           for k, r in refs.items()}
    return body, refs, expression(body, env, True).expr


def supports(known, goal, formulas, refs):
    """Find a small sufficient set, then look for alternate paths without a parent."""
    def sufficient(labels):
        if not labels or not refs[goal].keys() <= set().union(*(refs[k] for k in labels)):
            return False
        s = solver([formulas[k] for k in labels])
        return s.check() == z3.sat and s.check(z3.Not(formulas[goal])) == z3.unsat

    def shrink(labels):
        if not sufficient(labels):
            return []
        for k in list(labels):
            smaller = [p for p in labels if p != k]
            if sufficient(smaller):
                labels = smaller
        return labels

    primary = shrink(list(known))
    if not primary:
        return []
    paths = [primary]
    for skip in primary:
        other = shrink([p for p in known if p != skip])
        if other and other not in paths:
            paths.append(other)
        if len(paths) == 4:
            break
    return paths


def preimage(source, role, balance, sign):
    """Weakest precondition of one row law under a simultaneous transfer."""
    class Replace(ast.NodeTransformer):
        def visit_Name(self, node):
            var = ast.Name(id=role + "_" + node.id, ctx=ast.Load())
            if node.id != balance:
                return var
            return ast.BinOp(var, sign, ast.Name(id="amount", ctx=ast.Load()))
    return ast.unparse(Replace().visit(ast.parse(source, mode="eval")))


class Declarations:
    """Typed front end shared by proposal checks and final code generation."""
    def __init__(self, source):
        self.source = deepcopy(source)
        keys(self.source, ["concepts", "relations", "invariants"])
        concepts = mapping(self.source["concepts"])
        relations = mapping(self.source["relations"])
        invariants = mapping(self.source["invariants"])
        self.links, self.moves, self.rows = {}, {}, {}
        tables, types = {}, {}
        self.spec = {"types": types, "tables": tables}
        for concept, attrs in sorted(concepts.items()):
            identifier = name(concept+"Id")
            need(identifier not in types, "Ambiguous identity type", "schema")
            types[identifier] = {"unit": identifier, "min": 1}
            fields = {"id": identifier}
            for key, domain in sorted(mapping(attrs).items()):
                need(key != "id", "The identity property is implicit", "schema")
                keys(domain, ["unit"], ["min", "max"])
                name(domain["unit"])
                typ = name("Property_" + concept + "_" + key)
                need(typ not in types, "Ambiguous type name", "schema")
                types[typ] = dict(domain)
                fields[key] = typ
            tables[concept] = dict(fields=fields, key="id", checks=[])
        # Entity IDs have nominal types distinct from measurement units.
        identities = {t+"Id" for t in tables}
        need(all(d["unit"] not in identities for k, d in types.items() if k not in identities),
             "A numeric property cannot use an identity unit", "unit")
        for label, link in sorted(relations.items()):
            need(type(link) is dict, "Expected a relation")
            kind = link.get("kind")
            if kind == "transfer":
                keys(link, ["kind", "of"])
                ref = link["of"]
                need(type(ref) is str and ref.count(".") == 1, "Expected Concept.property")
                table, field = ref.split(".")
                need(table in tables and field in concepts[table] and "ledger" not in tables[table],
                     "Expected one transferable property per ledger", "schema")
                d = concepts[table][field]
                need(d.get("min") == 0, "A transfer quantity needs a zero lower bound", "schema")
                tables[table]["ledger"] = {"balance": field, "total_limit": MAX}
                self.moves[label] = (table, field)
                typ = name("Amount_"+label)
                need(typ not in types, "Ambiguous transfer type")
                types[typ] = {"unit": d["unit"], "min": 1}
            else:
                keys(link, ["kind", "from", "to"])
                need(kind in ("many_to_one", "one_to_many"), "Unsupported relationship", "schema")
                child, parent = name(link["from"]), name(link["to"])
                if kind == "one_to_many":
                    child, parent = parent, child
                need(child in tables and parent in tables and label not in tables[child]["fields"],
                     "Invalid mandatory reference", "schema")
                tables[child]["fields"][label] = parent+"Id"
                self.links.setdefault(child, {})[label] = parent
        aggregate = {}
        for label, inv in sorted(invariants.items()):
            need(type(inv) is dict, "Expected an invariant")
            if "each" in inv:
                keys(inv, ["each", "assert"])
                table = name(inv["each"])
                need(table in tables, "Unknown concept", "schema")
                tables[table]["checks"].append(inv["assert"])
                self.rows[label] = dict(inv)
            else:
                need(set(inv) in ({"assert"}, {"observe"}), "Choose assert or observe")
                aggregate[label] = inv
        self.schema = Schema(self.spec)
        self.hard = [k for k, v in aggregate.items() if "assert" in v]
        self.conditions = aggregate
        self.measures = {}

    def aggregate_terms(self):
        conditions = self.conditions
        formulas, refs, predicates = {}, {}, {}
        need(len(conditions) <= 32, "At most 32 aggregate conditions per ontology")
        for k, spec in conditions.items():
            predicates[k], refs[k], formulas[k] = measure(
                next(iter(spec.values())), self.schema, self.source["concepts"], self.measures)
        bounds = []
        for alias, ref in self.measures.items():
            d = self.schema.tables[ref["table"]].domains[ref["expr"]]
            if d.lo >= 0:
                bounds.append(z3.Int(alias) >= 0)
            if d.hi <= 0:
                bounds.append(z3.Int(alias) <= 0)
        state = solver(bounds + [formulas[k] for k in self.hard]).check()
        need(state == z3.sat, "Inconsistent or inconclusive aggregate invariants",
             "empty_domain", solver_status=str(state))

        return predicates, refs, formulas


class Ontology(Declarations):
    def __init__(self, source):
        start = perf_counter_ns()
        if type(source) is dict and "workflow" in source:
            from .workflow import Workflow
            base=deepcopy(source)
            config=base.pop("workflow")
            super().__init__(base)
            need(not self.moves and not self.conditions,
                 "Workflow mode supports row laws, references and action contracts","schema")
            self.source["workflow"]=config
            self.roots,self.derived,self.transfers,self.edits={},{},{},{}
            self.workflow=Workflow(self,config)
            self.compile_ns=perf_counter_ns()-start
            return
        self.workflow=None
        super().__init__(source)
        self.roots, self.derived = {}, {}
        self._proofs(self.conditions, set(self.source["invariants"]))
        self.transfers, self.edits = {}, {}
        for label, (table, field) in self.moves.items():
            t = self.schema.tables[table]
            guards = []
            for role, sign in (("src", ast.Sub()), ("dst", ast.Add())):
                for rule in t.checks:
                    if any(isinstance(v, ast.Name) and v.id == field
                           for v in ast.walk(ast.parse(rule, mode="eval"))):
                        guards.append(preimage(rule, role, field, sign))
            guards += [f"src_{field} - amount >= 0",
                       f"dst_{field} + amount <= {t.domains[field].hi}"]
            self.transfers[label] = dict(table=table, amount_type="Amount_"+label,
                requires=guards, requires_totals=list(self.hard),
                set={"src_"+field: "src_"+field+" - amount",
                     "dst_"+field: "dst_"+field+" + amount"})
        for table, t in self.schema.tables.items():
            if t.balance:
                continue
            for field, typ in t.fields.items():
                if field == t.key:
                    continue
                plan = name(f"edit_{table}_{field}")
                need(plan not in self.transfers and plan not in self.edits,
                     "Conflicting generated plan name")
                key, value = "targetId", "newValue"
                while key in t.fields:
                    key = name(key+"_")
                while value in t.fields:
                    value = name(value+"_")
                self.edits[plan] = {"from": table, "params": {key: t.fields[t.key], value: typ},
                                    "where": [f"{t.key} == {key}"], "set": {field: value}}
        self.compile_ns = perf_counter_ns()-start

    def _proofs(self, conditions, reserved):
        predicates, refs, formulas = self.aggregate_terms()
        known = []
        # Keep the required basis independent of optional observations. Remove
        # redundant conditions, then restore them in reverse elimination order.
        for group in (self.hard, sorted(set(conditions)-set(self.hard))):
            remaining, removed = list(group), []
            for k in reversed(group):
                candidates = known + [p for p in remaining if p != k]
                if supports(candidates, k, formulas, refs):
                    remaining.remove(k)
                    removed.append(k)
            for k in remaining:
                self.roots[k] = dict(sums=refs[k], predicate=predicates[k])
            known += remaining
            for k in reversed(removed):
                paths = supports(known, k, formulas, refs)
                if paths:
                    self.derived[k] = dict(predicate=predicates[k], premises=paths[0],
                                           alternatives=paths[1:])
                else:  # A solver timeout can only add a real evaluation.
                    self.roots[k] = dict(sums=refs[k], predicate=predicates[k])
                known.append(k)

        # Expose additional useful statements without requiring names or proof
        # edges in the source. Apply each simple equality once to a comparison.
        seen = set(predicates.values())
        for label in self.hard:
            eq = ast.parse(predicates[label], mode="eval").body
            if not (isinstance(eq.ops[0], ast.Eq) and isinstance(eq.left, ast.Name)
                    and isinstance(eq.comparators[0], ast.Name)):
                continue
            a, b = eq.left.id, eq.comparators[0].id
            for k in sorted(conditions):
                if (a in refs[k]) == (b in refs[k]):
                    continue
                if solver([formulas[label], formulas[k]]).check() != z3.sat:
                    continue
                old, new = (a, b) if a in refs[k] else (b, a)
                tree = ast.parse(predicates[k], mode="eval")
                for v in ast.walk(tree):
                    if isinstance(v, ast.Name) and v.id == old:
                        v.id = new
                body = ast.unparse(tree)
                if body in seen:
                    continue
                generated = name(f"via_{label}_{k}")
                need(generated not in reserved, "Conflicting inferred condition", "exists")
                self.derived[generated] = dict(predicate=body, premises=[label, k], alternatives=[])
                reserved.add(generated)
                seen.add(body)

    def install(self, db, restore=False):
        """Compile executable proofs and operations without publishing partial metadata."""
        if not restore:
            db._totals = Totals(db, {})
            for k, spec in self.roots.items():
                db._totals.items[k] = db._totals.build(db, k, **spec)
            db._proofs = Graph(db, [])
            for k, spec in self.derived.items():
                node = db._proofs.build(db, k, agent="ontology", **spec)
                db._proofs.install(node)
        else:
            for k, spec in self.roots.items():
                root = db._totals.items.get(k)
                need(root and root.sums == spec["sums"] and root.predicate == spec["predicate"],
                     "Ontology root mismatch", "storage", fact=k)
            for k, spec in self.derived.items():
                node = db._proofs.nodes.get(k)
                need(node and node.spec() == dict(fact=k, agent="ontology", **spec),
                     "Ontology rule mismatch", "storage", fact=k)
        db._transactions = {k: Transfer(self.schema, spec, db._catalog.items, db._proofs.sources)
                            for k, spec in self.transfers.items()}
        db._plans = {k: Plan(self.schema, {}, spec, False, db._catalog.items, db._proofs.sources)
                     for k, spec in self.edits.items()}

    def initialize(self, db):
        """Bind compiled code to one new base image. No solver work on the data path."""
        # Copy both together to keep every derived binding attached to the
        # same roots. The empty graph remains available for a failed seed.
        totals, nodes = deepcopy((db._totals, db._proofs.nodes))
        cache = {}
        for root in totals.items.values():
            start = perf_counter_ns()
            root.initial_reads = 0
            for alias, ref in root.sums.items():
                if alias not in cache:
                    rows = db._data[ref["table"]]
                    cache[alias] = sum(map(root.functions[alias], rows.values()))
                    root.initial_reads += len(rows)
                root.values[alias] = cache[alias]
            root.truth = root.evaluate(root.values)
            root.last = dict(method="base", revision=db._rev)
            root.base_revision = db._rev
            root.build_ns = perf_counter_ns()-start
        db._totals = totals
        db._proofs = Graph(db, [])
        for node in nodes.values():
            node.initialize(db._proofs, db._rev)
            db._proofs.install(node)
        db._transactions = {k: copy(tx) for k, tx in db._transactions.items()}
        for tx in db._transactions.values():
            tx.totals = [db._proofs.sources[f.name] for f in tx.totals]

    def references(self, data, table, new, touched):
        checks = 0
        for field, target in self.links.get(table, {}).items():
            idx = list(self.schema.tables[table].fields).index(field)
            for key in touched:
                value = new[key][idx]
                need(value in data[target], "Missing referenced entity", "reference",
                     table=table, key=key, relation=field, target=target, value=value)
                checks += 1
        return checks

    def require(self, db, changes=None, proofs=None):
        """Check the proposed image, never the previous snapshot."""
        changes = changes or {}
        states = proofs[0] if proofs else {}
        violations = []
        for k in self.hard:
            if k in changes:
                truth = changes[k][1]
            elif k in states:
                truth = states[k].truth
            else:
                truth = db._proofs.sources[k].truth
            if not truth:
                violations.append(k)
        need(not violations, "Ontology assertion failed before publication",
             "invariant", violations=violations)

    def explain(self, db):
        tx = {}
        for k, compiled in db._transactions.items():
            if k in self.transfers:
                tx[k] = dict(transaction=compiled.spec, sites=compiled.sites,
                             native=compiled.parallel["native_rule"]["status"],
                             permissions=compiled.permissions)
        propagation = {}
        for label, root in self.roots.items():
            for alias, ref in root["sums"].items():
                path = ref["table"]+"."+ref["expr"]
                method = db._totals.items[label].rules[alias]
                propagation.setdefault(path, dict(method=method, roots=[]))["roots"].append(label)
        return deepcopy(dict(source=self.source, initialized=db._ready, schema=self.spec,
                    **(dict(actions={k:v.report for k,v in self.workflow.plans.items()})
                       if self.workflow else {}),
                    references=self.links, row_checks=self.rows, required=self.hard,
                    measures=self.measures, roots=self.roots, derived=self.derived,
                    propagation=propagation, children={k: sorted(v) for k,v in db._proofs.children.items()},
                    refutations={k: db._proofs.nodes[k].explain()["refutations"] for k in self.derived},
                    transfers=tx, edits=self.edits, compile_ns=self.compile_ns))
