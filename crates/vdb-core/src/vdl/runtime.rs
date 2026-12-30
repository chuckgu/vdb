//! Only the verified plans can publish writes. No solver or interpreter process
//! is needed after opening the file.
use super::graph::{Changes, Graph};
use super::*;
use crate::{Audit, Core, Mutation, Receipt, Row, Snapshot, Storage};
use std::{cell::Cell, sync::Mutex, time::Instant};
use std::{collections::BTreeSet, path::Path};

pub type Seed = BTreeMap<String, Vec<Row>>;
pub(super) type Data = BTreeMap<String, BTreeMap<i64, Row>>;
pub(super) type Edits = Named<(i64, Option<Row>)>;

fn failure(code: &'static str, label: &str) -> Error {
    let mut e = Error::new(code, label);
    e.condition = Some(label.into());
    e
}
fn pair(r: &Rule, a: &Row, b: &Row) -> bool {
    r.test.eval(&|k| {
        if let Some(x) = k.strip_prefix("a.") {
            a[x]
        } else {
            b[&k[2..]]
        }
    }) != 0
}

pub(super) fn validate(c: &Catalog, data: &Data) -> Result<()> {
    validate_where(c, data, |_| true)
}
fn validate_where(c: &Catalog, data: &Data, check: impl Fn(usize) -> bool) -> Result<()> {
    validate_except(c, data, check, None)
}
fn validate_cold(c: &Catalog, data: &Data, graph: &Graph) -> Result<()> {
    validate_except(c, data, |_| true, Some(graph))
}
fn validate_except(
    c: &Catalog,
    data: &Data,
    check: impl Fn(usize) -> bool,
    saved: Option<&Graph>,
) -> Result<()> {
    for (t, cols) in &c.fields {
        for row in data[t].values() {
            for (k, d) in cols {
                if let Some(parent) = d.strip_prefix('@')
                    && !data[parent].contains_key(&row[k])
                {
                    return Err(Error::new("reference", format!("{t}.{k}")));
                }
            }
        }
    }
    for (i, (label, r)) in c.rules.iter().enumerate() {
        if !check(i) {
            continue;
        }
        let proven = |key| saved.is_some_and(|g| g.has_fact(i, key));
        check_rule(label, r, data, proven, |_| {
            Err(failure("constraint", label))
        })?;
    }
    Ok(())
}

// Normal validation stops at the first counterexample. Preflight collects all
// of them using the same grouping, expression evaluation and sum arithmetic.
pub(super) fn check_rule(
    label: &str,
    r: &Rule,
    data: &Data,
    proven: impl Fn(i64) -> bool,
    mut violation: impl FnMut(Violation) -> Result<()>,
) -> Result<()> {
    let rows = &data[&r.table];
    match &r.kind {
        Kind::Each => {
            for row in rows.values() {
                if !proven(row["id"]) && r.test.eval(&|k| row[k]) == 0 {
                    violation(Violation::Each {
                        table: r.table.clone(),
                        key: row["id"],
                    })?;
                }
            }
        }
        Kind::Pairs => {
            // Only a proven top-level separator permits skipping cross-group
            // pairs. Without one the node maps every row to the same group.
            let node = graph::Node::derive(label, r);
            let mut groups: BTreeMap<i64, Vec<&Row>> = BTreeMap::new();
            for a in rows.values() {
                let key = node.group(r, &r.table, a);
                if proven(key) {
                    continue;
                }
                let group = groups.entry(key).or_default();
                for b in group.iter() {
                    // Report one counterexample per unordered pair, in a failing orientation.
                    let (left, right) = if !pair(r, a, b) {
                        (a["id"], b["id"])
                    } else if !pair(r, b, a) {
                        (b["id"], a["id"])
                    } else {
                        continue;
                    };
                    violation(Violation::Pairs {
                        table: r.table.clone(),
                        key: left,
                        peer: right,
                    })?;
                }
                group.push(a);
            }
        }
        Kind::Link { fk } => {
            for a in rows.values() {
                if !proven(a[fk]) && !pair(r, a, &data[&r.other][&a[fk]]) {
                    violation(Violation::Link {
                        table: r.table.clone(),
                        key: a["id"],
                        parent: r.other.clone(),
                        parent_key: a[fk],
                    })?;
                }
            }
        }
        Kind::Sum {
            fk,
            amount,
            limit,
            exact,
        } => {
            let mut sums = BTreeMap::<i64, i128>::new();
            for row in rows.values() {
                if !proven(row[fk]) && r.test.eval(&|k| row[k]) != 0 {
                    *sums.entry(row[fk]).or_default() += i128::from(row[amount]);
                }
            }
            for (id, parent) in &data[&r.other] {
                if proven(*id) {
                    continue;
                }
                let n = sums.get(id).copied().unwrap_or(0);
                let cap = i128::from(parent[limit]);
                if n > cap || (*exact && n != cap) {
                    violation(Violation::Sum {
                        table: r.other.clone(),
                        key: *id,
                        total: n.to_string(),
                        limit: parent[limit],
                        compare: if *exact { "==" } else { "<=" },
                    })?;
                }
            }
        }
    }
    Ok(())
}

// Overlay both endpoints, including foreign-key changes and deletions.
// Only rows whose truth could change are compared.
struct Image<'a> {
    view: &'a Snapshot<'a>,
    edits: &'a Edits,
    old: &'a Named<Row>,
    candidates: Cell<u64>,
}
impl Image<'_> {
    fn lookup(&self, t: &str, id: i64) -> Result<Option<Row>> {
        if let Some((key, row)) = self.edits.get(t)
            && *key == id
        {
            return Ok(row.clone());
        }
        self.view.get(t, id)
    }
    fn visit(
        &self,
        t: &str,
        filter: Option<(&Graph, u32, i64)>,
        mut f: impl FnMut(&dyn Fn(&str) -> i64) -> Result<()>,
    ) -> Result<()> {
        let changed = self.edits.get(t);
        if let Some((graph, index, group)) = filter {
            for id in graph.members(index, group) {
                if changed.is_some_and(|(key, _)| *key == id) {
                    continue;
                }
                self.candidates.set(self.candidates.get() + 1);
                if let Some(row) = graph.projected(index, group, id) {
                    f(&|k| row[k])?;
                    continue;
                }
                let row = self
                    .view
                    .get(t, id)?
                    .ok_or_else(|| Error::new("integrity", "missing proof member"))?;
                f(&|k| row[k])?;
            }
            // The changed child is checked directly against the final parent.
            return Ok(());
        }
        self.view
            .visit(t, 1, i64::MAX, usize::MAX, |names, values| {
                self.candidates.set(self.candidates.get() + 1);
                let get = |k: &str| values[names.binary_search_by(|v| v.as_str().cmp(k)).unwrap()];
                if !changed.is_some_and(|(id, _)| *id == get("id")) {
                    f(&get)?
                }
                Ok(())
            })?;
        if let Some((_, Some(row))) = changed {
            f(&|k| row[k])?
        }
        Ok(())
    }
    fn check(&self, label: &str, r: &Rule, proof: Option<(&Graph, &Changes, u32)>) -> Result<()> {
        let t = &r.table;
        let u = &r.other;
        let row = self.edits.get(t).and_then(|(_, v)| v.as_ref());
        let require = |valid: bool| {
            if valid {
                Ok(())
            } else {
                Err(failure("constraint", label))
            }
        };
        match &r.kind {
            Kind::Each => {
                if let Some(a) = row
                    && r.test.eval(&|k| a[k]) == 0
                {
                    return Err(failure("guard", label));
                }
            }
            Kind::Pairs => {
                if let Some(a) = row {
                    self.visit(t, proof.map(|(g, _, i)| (g, i, g.grouping(i, r, a))), |b| {
                        if b("id") == a["id"] {
                            return Ok(());
                        }
                        for reverse in [false, true] {
                            require(
                                r.test.eval(&|k| {
                                    if k.starts_with("a.") != reverse {
                                        a[&k[2..]]
                                    } else {
                                        b(&k[2..])
                                    }
                                }) != 0,
                            )?
                        }
                        Ok(())
                    })?;
                }
            }
            Kind::Link { fk } => {
                if let Some(a) = row
                    && let Some(b) = self.lookup(u, a[fk])?
                {
                    require(pair(r, a, &b))?
                }
                if let Some((key, Some(parent))) = self.edits.get(u) {
                    self.visit(t, proof.map(|(g, _, i)| (g, i, *key)), |child| {
                        if child(fk) == *key {
                            require(
                                r.test.eval(&|k| {
                                    if let Some(field) = k.strip_prefix("a.") {
                                        child(field)
                                    } else {
                                        parent[&k[2..]]
                                    }
                                }) != 0,
                            )?
                        }
                        Ok(())
                    })?;
                }
                // Missing parents are rejected by the FK check at commit.
            }
            Kind::Sum {
                fk,
                amount,
                limit,
                exact,
            } => {
                if let Some((_, changes, index)) = proof {
                    for (key, total) in changes.sums(index) {
                        if let Some(parent) = self.lookup(u, key)? {
                            let cap = i128::from(parent[limit]);
                            require(if *exact { total == cap } else { total <= cap })?;
                        }
                    }
                    return Ok(());
                }
                let mut touched = BTreeSet::new();
                if self.edits.contains_key(t) {
                    for a in [self.old.get(t), row].into_iter().flatten() {
                        touched.insert(a[fk]);
                    }
                }
                if let Some((key, _)) = self.edits.get(u) {
                    touched.insert(*key);
                }
                let mut sums = BTreeMap::<i64, i128>::new();
                self.visit(t, None, |get| {
                    let key = get(fk);
                    if touched.contains(&key) && r.test.eval(&get) != 0 {
                        *sums.entry(key).or_default() += i128::from(get(amount))
                    }
                    Ok(())
                })?;
                for key in touched {
                    if let Some(parent) = self.lookup(u, key)? {
                        let n = sums.get(&key).copied().unwrap_or(0);
                        let cap = i128::from(parent[limit]);
                        require(if *exact { n == cap } else { n <= cap })?
                    }
                }
            }
        }
        Ok(())
    }
}

pub struct Store {
    pub(super) core: Core,
    model: Model,
    graph: Option<Mutex<Graph>>,
}
impl Store {
    pub fn create(path: impl AsRef<Path>, model: Model, seed: Seed) -> Result<Self> {
        Self::create_with_policy(path, model, seed, ProofPolicy::Automatic)
    }
    pub fn create_with_policy(
        path: impl AsRef<Path>,
        model: Model,
        seed: Seed,
        policy: ProofPolicy,
    ) -> Result<Self> {
        Self::initialize(path, model, seed, Some(policy))
    }
    #[cfg(test)]
    pub(super) fn create_mode(
        path: impl AsRef<Path>,
        model: Model,
        seed: Seed,
        persist: bool,
    ) -> Result<Self> {
        Self::initialize(path, model, seed, persist.then_some(ProofPolicy::All))
    }
    fn initialize(
        path: impl AsRef<Path>,
        model: Model,
        mut seed: Seed,
        policy: Option<ProofPolicy>,
    ) -> Result<Self> {
        let c = &model.catalog;
        if seed.len() != c.fields.len() {
            return Err(Error::new("shape", "seed tables"));
        }
        let mut data = Data::new();
        for (t, cols) in &c.fields {
            let mut entries = BTreeMap::new();
            for row in seed.remove(t).ok_or_else(|| Error::new("shape", t))? {
                if row.len() != cols.len() {
                    return Err(Error::new("shape", t));
                }
                for (k, typ) in cols {
                    let v = row.get(k).ok_or_else(|| Error::new("shape", k))?;
                    let d = &c.types[typ];
                    if !(d.min..=d.max).contains(v) {
                        return Err(Error::new("range", k));
                    }
                }
                if entries.insert(row["id"], row).is_some() {
                    return Err(Error::new("duplicate", t));
                }
            }
            data.insert(t.clone(), entries);
        }
        validate(c, &data)?;
        let graph = if let Some(policy) = policy {
            Some(Graph::build(&model, &data, 1, "created", policy)?)
        } else {
            None
        };
        let mut changes = vec![];
        for (table, rows) in data {
            changes.extend(rows.into_values().map(|row| Mutation::Insert {
                table: table.clone(),
                row,
            }));
        }
        let core = Core::initialize(
            path.as_ref(),
            model.schema.clone(),
            Some((&model.source, policy.unwrap_or(ProofPolicy::All))),
            changes,
            |tx| {
                if let Some(g) = &graph {
                    g.install(&model, tx)
                } else {
                    Ok(())
                }
            },
        )?;
        Ok(Self {
            core,
            model,
            graph: graph.map(Mutex::new),
        })
    }
    pub fn open(path: impl AsRef<Path>) -> Result<Self> {
        Self::open_mode(path, true)
    }
    pub(super) fn open_mode(path: impl AsRef<Path>, persist: bool) -> Result<Self> {
        let (core, text) = Core::load(path.as_ref(), true)?;
        let text = text.ok_or_else(|| Error::new("integrity", "missing model"))?;
        let view = core.snapshot()?;
        let cached = if persist {
            graph::replay(&text, &view).ok()
        } else {
            None
        };
        let reuse = cached.is_some();
        let model = match cached {
            Some(m) => m,
            None => Model::compile(&text)?,
        };
        if serde_json::to_vec(&model.schema).storage()?
            != serde_json::to_vec(core.schema()).storage()?
        {
            return Err(Error::new("integrity", "VDL schema mismatch"));
        }
        let data = Self::data(&model, &view)?;
        let restored = if reuse {
            match Graph::restore(&model, &data, &view, false) {
                Ok(g) => Some(g),
                Err(e) if e.code == "proof" => None,
                Err(e) => return Err(e),
            }
        } else {
            None
        };
        let graph = if let Some(g) = restored {
            if g.adaptive() {
                // Validate cold groups on reopen. A corrupt/missing entry
                // must never be interpreted as a proof.
                validate_cold(&model.catalog, &data, &g)?;
            } else if g.automatic() {
                validate_where(&model.catalog, &data, |i| !g.stored(i))?;
            }
            Some(g)
        } else {
            validate(&model.catalog, &data)?;
            if persist {
                let policy = if view.adaptive_proofs()? {
                    ProofPolicy::Adaptive
                } else if view.selective_proofs()? {
                    ProofPolicy::Automatic
                } else {
                    ProofPolicy::All
                };
                let g = Graph::build(&model, &data, view.revision(), "rebuilt", policy)?;
                let tx = core.begin(Some(view.revision()))?;
                g.install(&model, &tx.tx)?;
                tx.tx.commit().storage()?;
                Some(g)
            } else {
                None
            }
        };
        drop(view);
        Ok(Self {
            core,
            model,
            graph: graph.map(Mutex::new),
        })
    }
    pub fn model(&self) -> &Model {
        &self.model
    }
    /// Administrative summary. Contains global group counts; do not expose to tenants.
    pub fn proofs(&self) -> Result<ProofReport> {
        let g = self
            .graph
            .as_ref()
            .ok_or_else(|| Error::new("proof", "not installed"))?;
        Ok(g.lock()
            .map_err(|_| Error::new("proof", "reopen required"))?
            .report(&self.model))
    }
    /// Host-only inspection of a certified group in the latest committed revision.
    pub fn evidence(&self, rule: &str, group: i64) -> Result<Evidence> {
        let graph = self
            .graph
            .as_ref()
            .ok_or_else(|| Error::new("proof", "not installed"))?
            .lock()
            .map_err(|_| Error::new("proof", "reopen required"))?;
        let c = &self.model.catalog;
        let index = c
            .rules
            .get_index_of(rule)
            .ok_or_else(|| Error::new("proof", "unknown rule"))?;
        if graph.adaptive() && !graph.has_fact(index, group) {
            return graph.cold_evidence(c, &self.core.snapshot()?, index, group);
        }
        if graph.stored(index) {
            return graph.evidence(c, rule, group);
        }
        // No cache miss may be used as positive evidence.
        let view = self.core.snapshot()?;
        let data = Self::data(&self.model, &view)?;
        validate_where(c, &data, |i| i == index)?;
        let mut result = Graph::build(
            &self.model,
            &data,
            view.revision(),
            "on_demand",
            ProofPolicy::All,
        )?
        .evidence(c, rule, group)?;
        result.persisted = false;
        Ok(result)
    }
    pub(super) fn data(model: &Model, view: &Snapshot<'_>) -> Result<Data> {
        let mut data = Data::new();
        for t in model.catalog.fields.keys() {
            let rows = view.scan(t, 1, i64::MAX, usize::MAX)?;
            data.insert(
                t.clone(),
                rows.into_iter().map(|row| (row["id"], row)).collect(),
            );
        }
        Ok(data)
    }
    pub fn audit(&self) -> Result<Audit> {
        let view = self.core.snapshot()?;
        let mut report = view.audit()?;
        let data = Self::data(&self.model, &view)?;
        validate(&self.model.catalog, &data)?;
        if self.graph.is_some() {
            Graph::restore(&self.model, &data, &view, true)?;
        }
        report.sum_rules += self
            .model
            .catalog
            .rules
            .values()
            .filter(|r| matches!(r.kind, Kind::Sum { .. }))
            .count();
        Ok(report)
    }
    /// Check the host claims and apply the tenant filter. Action grants govern
    /// writes only. The host is responsible for table-level read permissions.
    pub fn read_as(&self, table: &str, caller: &Caller) -> Result<Vec<Row>> {
        self.model.check_caller(caller)?;
        self.read(table, caller.tenant)
    }
    /// Trusted host scan. Apply any application-specific read permissions before calling.
    pub fn read(&self, table: &str, actor: Option<i64>) -> Result<Vec<Row>> {
        self.model.scope(actor)?;
        let c = &self.model.catalog;
        c.columns(table)?;
        let mut rows = self.core.snapshot()?.scan(table, 1, i64::MAX, usize::MAX)?;
        if let Some(scope) = &c.scope {
            rows.retain(|r| Some(r[&scope.fields[table]]) == actor)
        }
        Ok(rows)
    }
    /// Run an action on a legacy model without an access policy.
    pub fn run(
        &self,
        action: &str,
        args: &Row,
        actor: Option<i64>,
        expected: Option<u64>,
    ) -> Result<Receipt> {
        self.run_profiled(action, args, Context::Legacy(actor), expected)
            .map(|x| x.0)
    }
    /// Run a protected action using the authenticated host's session claims.
    pub fn run_as(
        &self,
        action: &str,
        args: &Row,
        caller: &Caller,
        expected: Option<u64>,
    ) -> Result<Receipt> {
        self.run_profiled(action, args, Context::Authenticated(caller), expected)
            .map(|x| x.0)
    }
    pub(super) fn run_profiled(
        &self,
        action: &str,
        args: &Row,
        context: Context<'_>,
        expected: Option<u64>,
    ) -> Result<(Receipt, ProofStats, u64)> {
        let plan = self.model.prepare(action, args, context)?;
        let c = &self.model.catalog;
        let actor = context.tenant();
        let binding = plan.report.access.as_ref().and_then(|p| p.binding.as_ref());
        let arg = |key: &str| match (binding, context) {
            (Some(b), Context::Authenticated(caller)) if b.name == key => caller.id,
            _ => args[key],
        };
        // Acquire redb's single writer BEFORE snapshotting the rows and checking guards.
        let mut tx = self.core.begin(expected)?;
        let view = self.core.snapshot()?;
        let mut old = Named::new();
        for (t, k) in &plan.rows {
            match (view.get(t, arg(k))?, plan.report.operations[t]) {
                (None, "insert") => (),
                (Some(_), "insert") => return Err(Error::new("duplicate", t)),
                (None, _) => return Err(Error::new("missing", t)),
                (Some(r), _) => {
                    old.insert(t.clone(), r);
                }
            }
        }
        let get = |name: &str| match name.split_once('.') {
            Some((t, k)) => old[t][k],
            None if name == "actor" => actor.unwrap(),
            None => arg(name),
        };
        for (key, expr) in &plan.pre {
            if expr.eval(&get) == 0 {
                return Err(failure(
                    if key.ends_with(".read") {
                        "scope"
                    } else {
                        "guard"
                    },
                    key,
                ));
            }
        }
        let mut edits = Edits::new();
        for (t, patch) in &plan.edits {
            let key = arg(&plan.rows[t]);
            let mode = plan.report.operations[t];
            let next = if mode == "delete" {
                None
            } else {
                let mut row = old
                    .get(t)
                    .cloned()
                    .unwrap_or_else(|| Row::from([("id".into(), key)]));
                for (k, (expr, runtime)) in patch {
                    let n = expr.eval(&get);
                    if *runtime {
                        let d = &c.types[&c.fields[t][k]];
                        if !(i128::from(d.min)..=i128::from(d.max)).contains(&n) {
                            return Err(failure("guard", &format!("{t}.{k}")));
                        }
                    }
                    row.insert(
                        k.clone(),
                        i64::try_from(n).map_err(|_| Error::new("overflow", k))?,
                    );
                }
                Some(row)
            };
            edits.insert(t.clone(), (key, next));
        }
        let start = Instant::now();
        let image = Image {
            view: &view,
            edits: &edits,
            old: &old,
            candidates: Cell::new(0),
        };
        // redb serializes writers. Hold this lock until the matching in-memory
        // member index is published, including when a second writer is waiting.
        let mut graph = self
            .graph
            .as_ref()
            .map(|g| g.lock().map_err(|_| Error::new("proof", "reopen required")))
            .transpose()?;
        // Rebuild against the last committed image only. Neither a plan
        // change nor observations become visible if this request is rejected.
        let mut next = if let Some(g) = &graph {
            g.next_plan(&self.model, &view)?
        } else {
            None
        };
        let mut replacement = None;
        if let (Some(g), Some(p)) = (&graph, &next)
            && g.switches(p)
        {
            let data = Self::data(&self.model, &view)?;
            let new = Graph::materialize(
                &self.model,
                &data,
                view.revision(),
                "replanned",
                next.take(),
            )?;
            new.install(&self.model, &tx.tx)?;
            replacement = Some(new)
        }
        let active = replacement.as_ref().or(graph.as_deref());
        let mut pending = active
            .map(|g| g.propagate(c, &old, &edits, &view, plan, next))
            .transpose()?;
        let mut checks = 0;
        for key in &plan.residual {
            let index = c.rules.get_index_of(key).unwrap();
            let cached = active.filter(|g| g.stored(index));
            let proof = cached
                .zip(pending.as_ref())
                .map(|(g, p)| (g, p, index as u32));
            if proof.is_some_and(|(_, p, i)| !p.touches(i)) {
                continue;
            }
            let r = &c.rules[key];
            let timing = active.filter(|g| g.automatic()).map(|_| Instant::now());
            image.check(key, r, proof)?;
            if let (Some(clock), Some(delta)) = (timing, pending.as_mut()) {
                // Single parent lookups never benefit from a reverse index.
                if !matches!(r.kind, Kind::Link { .. }) || edits.contains_key(&r.other) {
                    delta.observe(index as u32, clock.elapsed().as_nanos() as u64)
                }
            }
            checks += 1;
        }
        let stats = if let (Some(g), Some(p)) = (active, &mut pending) {
            g.finish_adaptive(c, &view, &edits, p)?;
            g.stage(&tx.tx, p, plan, image.candidates.get(), checks)?
        } else {
            ProofStats {
                residual_checks: checks,
                candidate_rows: image.candidates.get(),
                ..Default::default()
            }
        };
        let elapsed = start.elapsed();
        drop(view);
        let changes = edits.into_iter().map(|(table, (key, row))| match row {
            None => Mutation::Delete { table, key },
            Some(row) if plan.report.operations[&table] == "insert" => {
                Mutation::Insert { table, row }
            }
            Some(mut set) => {
                set.remove("id");
                Mutation::Update {
                    table,
                    key,
                    set,
                    add: Row::new(),
                }
            }
        });
        tx.stage(changes)?;
        #[cfg(test)]
        super::proof_bench::stop_at(1);
        let receipt = tx.commit()?;
        #[cfg(test)]
        super::proof_bench::stop_at(2);
        let publish = Instant::now();
        if let (Some(g), Some(p)) = (&mut graph, pending) {
            if let Some(new) = replacement {
                **g = new;
            }
            g.publish(p)
        }
        Ok((
            receipt,
            stats,
            (elapsed + publish.elapsed()).as_nanos() as u64,
        ))
    }
}

#[cfg(test)]
impl Store {
    pub(super) fn measurements(&self) -> Result<(Audit, u64, u64)> {
        use redb::{ReadableTable, ReadableTableMetadata, TableDefinition};
        let view = self.core.snapshot()?;
        let facts = view
            .tx
            .open_table(TableDefinition::<(u32, i64), &[u8]>::new("vdl.facts.v1"))
            .storage()?
            .stats()
            .storage()?
            .stored_bytes();
        let root = view
            .tx
            .open_table(TableDefinition::<&str, &[u8]>::new("vdl.proofs.v1"))
            .storage()?
            .stats()
            .storage()?
            .stored_bytes();
        let meta = view.tx.open_table(crate::store::META).storage()?;
        let inline = meta
            .get("state.proofs")
            .storage()?
            .map_or(0, |v| v.value().len() as u64 + 12);
        Ok((view.audit()?, facts, facts + root + inline))
    }
}
