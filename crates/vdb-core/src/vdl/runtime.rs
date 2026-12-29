//! Only the verified plans can publish writes. No solver or interpreter process
//! is needed after opening the file.
use super::*;
use crate::{Audit, Core, Mutation, Receipt, Row, Snapshot, Storage};
use std::{collections::BTreeSet, path::Path};

pub type Seed = BTreeMap<String, Vec<Row>>;
type Data = BTreeMap<String, BTreeMap<i64, Row>>;
type Edits = Named<(i64, Option<Row>)>;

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

fn validate(c: &Catalog, data: &Data) -> Result<()> {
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
    for (label, r) in &c.rules {
        let rows = &data[&r.table];
        let err = || failure("constraint", label);
        match &r.kind {
            Kind::Each => {
                for row in rows.values() {
                    if r.test.eval(&|k| row[k]) == 0 {
                        return Err(err());
                    }
                }
            }
            Kind::Pairs => {
                for (id, a) in rows {
                    for (j, b) in rows {
                        if id != j && !pair(r, a, b) {
                            return Err(err());
                        }
                    }
                }
            }
            Kind::Link { fk } => {
                for a in rows.values() {
                    if !pair(r, a, &data[&r.other][&a[fk]]) {
                        return Err(err());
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
                    if r.test.eval(&|k| row[k]) != 0 {
                        *sums.entry(row[fk]).or_default() += i128::from(row[amount]);
                    }
                }
                for (id, parent) in &data[&r.other] {
                    let n = sums.get(id).copied().unwrap_or(0);
                    let cap = i128::from(parent[limit]);
                    if n > cap || (*exact && n != cap) {
                        return Err(err());
                    }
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
    fn visit(&self, t: &str, mut f: impl FnMut(&dyn Fn(&str) -> i64) -> Result<()>) -> Result<()> {
        let changed = self.edits.get(t);
        self.view
            .visit(t, 1, i64::MAX, usize::MAX, |names, values| {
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
    fn check(&self, label: &str, r: &Rule) -> Result<()> {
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
                    self.visit(t, |b| {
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
                    self.visit(t, |child| {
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
                self.visit(t, |get| {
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
    core: Core,
    model: Model,
}
impl Store {
    pub fn create(path: impl AsRef<Path>, model: Model, mut seed: Seed) -> Result<Self> {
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
            Some(&model.source),
            changes,
        )?;
        Ok(Self { core, model })
    }
    pub fn open(path: impl AsRef<Path>) -> Result<Self> {
        let (core, text) = Core::load(path.as_ref(), true)?;
        let model = Model::compile(&text.ok_or_else(|| Error::new("integrity", "missing model"))?)?;
        if serde_json::to_vec(&model.schema).storage()?
            != serde_json::to_vec(core.schema()).storage()?
        {
            return Err(Error::new("integrity", "VDL schema mismatch"));
        }
        let db = Self { core, model };
        db.validate(&db.core.snapshot()?)?;
        Ok(db)
    }
    pub fn model(&self) -> &Model {
        &self.model
    }
    fn validate(&self, view: &Snapshot<'_>) -> Result<()> {
        let mut data = Data::new();
        for t in self.model.catalog.fields.keys() {
            let rows = view.scan(t, 1, i64::MAX, usize::MAX)?;
            data.insert(
                t.clone(),
                rows.into_iter().map(|row| (row["id"], row)).collect(),
            );
        }
        validate(&self.model.catalog, &data)
    }
    pub fn audit(&self) -> Result<Audit> {
        let view = self.core.snapshot()?;
        let mut report = view.audit()?;
        self.validate(&view)?;
        report.sum_rules += self
            .model
            .catalog
            .rules
            .values()
            .filter(|r| matches!(r.kind, Kind::Sum { .. }))
            .count();
        Ok(report)
    }
    fn context(&self, actor: Option<i64>) -> Result<()> {
        if !matches!(
            (&self.model.catalog.scope, actor),
            (None, None) | (Some(_), Some(1..))
        ) {
            return Err(Error::new("scope", "invalid host context"));
        }
        Ok(())
    }
    pub fn read(&self, table: &str, actor: Option<i64>) -> Result<Vec<Row>> {
        self.context(actor)?;
        let c = &self.model.catalog;
        c.columns(table)?;
        let mut rows = self.core.snapshot()?.scan(table, 1, i64::MAX, usize::MAX)?;
        if let Some(scope) = &c.scope {
            rows.retain(|r| Some(r[&scope.fields[table]]) == actor)
        }
        Ok(rows)
    }
    pub fn run(
        &self,
        action: &str,
        args: &Row,
        actor: Option<i64>,
        expected: Option<u64>,
    ) -> Result<Receipt> {
        self.context(actor)?;
        let c = &self.model.catalog;
        let plan = self
            .model
            .plans
            .get(action)
            .ok_or_else(|| Error::new("source", action))?;
        // Acquire redb's single writer BEFORE snapshotting the rows and checking guards.
        let mut tx = self.core.begin(expected)?;
        let view = self.core.snapshot()?;
        if args.len() != plan.params.len() {
            return Err(Error::new("shape", action));
        }
        for (k, typ) in &plan.params {
            let v = args.get(k).ok_or_else(|| Error::new("shape", k))?;
            let d = &c.types[typ];
            if !(d.min..=d.max).contains(v) {
                return Err(Error::new("input", k));
            }
        }
        let mut old = Named::new();
        for (t, k) in &plan.rows {
            match (view.get(t, args[k])?, plan.report.operations[t]) {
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
            None => args[name],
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
            let key = args[&plan.rows[t]];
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
        let image = Image {
            view: &view,
            edits: &edits,
            old: &old,
        };
        for key in &plan.residual {
            image.check(key, &c.rules[key])?
        }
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
        tx.commit()
    }
}
