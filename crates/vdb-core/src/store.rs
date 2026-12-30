use crate::schema::{Catalog, Layout};
use crate::{Error, Result, Row, Schema, Storage};
use redb::{
    Database, Durability, ReadTransaction, ReadableDatabase, ReadableTable, ReadableTableMetadata,
    TableDefinition, WriteTransaction,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::{File, OpenOptions};
use std::path::Path;

type Key = (u32, i64);
pub(crate) const META: TableDefinition<&str, &[u8]> = TableDefinition::new("vdb.meta.v1");
const ROWS: TableDefinition<Key, &[u8]> = TableDefinition::new("vdb.rows.v1");
const REFS: TableDefinition<Key, u64> = TableDefinition::new("vdb.incoming.v1");
// Keep immutable schema + VDL text off the frequently rewritten state page.
// A distinct format tag also makes missing policy metadata recoverable and
// prevents older executables from silently replacing a selective plan.
const DEFINITION: TableDefinition<&str, &[u8]> = TableDefinition::new("vdb.definition.v1");
const ADAPTIVE: &[u8] = b"vdb-redb/1+vdl/1+keys/1";
const SELECTIVE: &[u8] = b"vdb-redb/1+vdl/1+selective/1";
const VERIFIED: &[u8] = b"vdb-redb/1+vdl/1";
const FORMAT: &[u8] = b"vdb-redb/1";

#[derive(Debug, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Mutation {
    Insert {
        table: String,
        row: Row,
    },
    Update {
        table: String,
        key: i64,
        #[serde(default)]
        set: Row,
        #[serde(default)]
        add: Row,
    },
    Delete {
        table: String,
        key: i64,
    },
}
impl Mutation {
    fn table(&self) -> &str {
        match self {
            Self::Insert { table, .. }
            | Self::Update { table, .. }
            | Self::Delete { table, .. } => table,
        }
    }
}

#[derive(Debug, Serialize)]
pub struct Receipt {
    pub revision: u64,
    pub writes: u64,
}
#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct Audit {
    pub revision: u64,
    pub rows: BTreeMap<String, u64>,
    pub references: u64,
    pub sum_rules: usize,
    pub sha256: String,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct State {
    revision: u64,
    counts: Vec<u64>,
}

pub struct Core {
    db: Database,
    catalog: Catalog,
}
pub struct Snapshot<'a> {
    pub(crate) tx: ReadTransaction,
    catalog: &'a Catalog,
    state: State,
}
pub struct Transaction<'a> {
    pub(crate) tx: WriteTransaction,
    catalog: &'a Catalog,
    state: State,
    writes: u64,
    failed: bool,
    delta: Delta,
}

#[derive(Default)]
struct Delta {
    incoming: BTreeMap<Key, i128>,
    sums: BTreeMap<(usize, i64), i128>,
}
impl Delta {
    fn track(&mut self, t: &Layout, row: &[i64], sign: i128) {
        for &(field, target) in &t.refs {
            *self.incoming.entry((target, row[field])).or_default() += sign;
        }
        for term in &t.sums {
            let value = i128::from(row[term.value]);
            *self.sums.entry((term.rule, row[term.group])).or_default() += sign * term.sign * value;
        }
    }
    fn verify(&self, catalog: &Catalog) -> Result<()> {
        for (&(rule, key), &diff) in &self.sums {
            if diff != 0 {
                return Err(Error::new(
                    "sum",
                    format!("{} group {key}: delta {diff}", catalog.labels[rule]),
                ));
            }
        }
        Ok(())
    }
}

fn meta(table: &impl ReadableTable<&'static str, &'static [u8]>, name: &str) -> Result<Vec<u8>> {
    table
        .get(name)
        .storage()?
        .map(|v| v.value().to_vec())
        .ok_or_else(|| Error::new("integrity", format!("missing {name}")))
}
fn state(
    table: &impl ReadableTable<&'static str, &'static [u8]>,
    catalog: &Catalog,
) -> Result<State> {
    let s: State = serde_json::from_slice(&meta(table, "state")?).storage()?;
    if s.counts.len() != catalog.tables.len() {
        return Err(Error::new("integrity", "wrong table count"));
    }
    Ok(s)
}

fn durable(db: &Database) -> Result<WriteTransaction> {
    let mut tx = db.begin_write().storage()?;
    tx.set_durability(Durability::Immediate).storage()?;
    Ok(tx)
}

fn definition(tx: &ReadTransaction, verified: bool) -> Result<(Catalog, Option<String>)> {
    let table = tx.open_table(META).storage()?;
    let table = match (verified, meta(&table, "format")?.as_slice()) {
        (true, SELECTIVE | ADAPTIVE) => tx.open_table(DEFINITION).storage()?,
        (true, VERIFIED) | (false, FORMAT) => table,
        _ => return Err(Error::new("format", "unsupported database")),
    };
    let schema: Schema = serde_json::from_slice(&meta(&table, "schema")?).storage()?;
    let source = if verified {
        Some(String::from_utf8(meta(&table, "vdl")?).storage()?)
    } else {
        None
    };
    Ok((schema.compile()?, source))
}

/// A closed file can be inspected without acquiring a writer or repairing metadata.
pub(crate) fn inspect_vdl<T>(
    path: &Path,
    inspect: impl FnOnce(&str, &Schema, &Snapshot<'_>) -> Result<T>,
) -> Result<T> {
    let db = redb::ReadOnlyDatabase::open(path).storage()?;
    let tx = db.begin_read().storage()?;
    let (catalog, source) = definition(&tx, true)?;
    let state = state(&tx.open_table(META).storage()?, &catalog)?;
    let view = Snapshot {
        tx,
        catalog: &catalog,
        state,
    };
    let source = source.ok_or_else(|| Error::new("integrity", "missing model"))?;
    inspect(&source, &catalog.schema, &view)
}

impl Core {
    /// Exclusive creation. Never replace an existing path, including an empty file.
    pub fn create(path: impl AsRef<Path>, schema: Schema) -> Result<Self> {
        Self::initialize(path.as_ref(), schema, None, vec![], |_| Ok(()))
    }

    pub(crate) fn initialize(
        path: &Path,
        schema: Schema,
        source: Option<(&str, crate::vdl::ProofPolicy)>,
        seed: Vec<Mutation>,
        initialize_proofs: impl FnOnce(&WriteTransaction) -> Result<()>,
    ) -> Result<Self> {
        let catalog = schema.compile()?;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .open(path)
            .storage()?;
        let db = Database::create(path).storage()?;
        let tx = durable(&db)?;
        {
            let mut meta = tx.open_table(META).storage()?;
            let schema = serde_json::to_vec(&catalog.schema).storage()?;
            let state = serde_json::to_vec(&State {
                // VDL bootstrap publishes revision 1 even with no initial records.
                revision: u64::from(source.is_some() && seed.is_empty()),
                counts: vec![0; catalog.tables.len()],
            })
            .storage()?;
            let format = match source {
                Some((_, crate::vdl::ProofPolicy::Adaptive)) => ADAPTIVE,
                Some((_, crate::vdl::ProofPolicy::Automatic)) => SELECTIVE,
                Some((_, crate::vdl::ProofPolicy::All)) => VERIFIED,
                None => FORMAT,
            };
            meta.insert("format", format).storage()?;
            {
                let mut definition;
                let table = if format == SELECTIVE || format == ADAPTIVE {
                    definition = tx.open_table(DEFINITION).storage()?;
                    &mut definition
                } else {
                    &mut meta
                };
                if let Some((model, _)) = source {
                    table.insert("vdl", model.as_bytes()).storage()?;
                }
                table.insert("schema", schema.as_slice()).storage()?;
            }
            meta.insert("state", state.as_slice()).storage()?;
            tx.open_table(ROWS).storage()?;
            tx.open_table(REFS).storage()?;
        }
        initialize_proofs(&tx)?;
        if seed.is_empty() {
            tx.commit().storage()?;
        } else {
            let state = State {
                revision: 0,
                counts: vec![0; catalog.tables.len()],
            };
            let mut init = Transaction {
                tx,
                catalog: &catalog,
                state,
                writes: 0,
                failed: false,
                delta: Delta::default(),
            };
            init.stage(seed)?;
            init.commit()?;
        }
        file.sync_all().storage()?;
        #[cfg(unix)]
        File::open(
            path.parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new(".")),
        )
        .storage()?
        .sync_all()
        .storage()?;
        Ok(Self { db, catalog })
    }

    /// Ask redb to verify physical integrity, then rebuild all logical facts.
    pub fn open(path: impl AsRef<Path>) -> Result<Self> {
        Ok(Self::load(path.as_ref(), false)?.0)
    }

    pub(crate) fn load(path: &Path, verified: bool) -> Result<(Self, Option<String>)> {
        let db = Database::builder()
            .set_check_integrity_on_open(true)
            .open(path)
            .storage()?;
        let (catalog, source) = definition(&db.begin_read().storage()?, verified)?;
        let core = Self { db, catalog };
        core.snapshot()?.audit()?;
        Ok((core, source))
    }
    pub fn schema(&self) -> &Schema {
        &self.catalog.schema
    }
    pub fn snapshot(&self) -> Result<Snapshot<'_>> {
        let tx = self.db.begin_read().storage()?;
        let state = state(&tx.open_table(META).storage()?, &self.catalog)?;
        Ok(Snapshot {
            tx,
            catalog: &self.catalog,
            state,
        })
    }
    pub fn begin(&self, expected: Option<u64>) -> Result<Transaction<'_>> {
        let tx = durable(&self.db)?;
        let state = state(&tx.open_table(META).storage()?, &self.catalog)?;
        if expected.is_some_and(|rev| rev != state.revision) {
            return Err(Error::new(
                "stale",
                format!("current revision {}", state.revision),
            ));
        }
        Ok(Transaction {
            tx,
            catalog: &self.catalog,
            state,
            writes: 0,
            failed: false,
            delta: Delta::default(),
        })
    }
    pub fn apply(
        &self,
        changes: impl IntoIterator<Item = Mutation>,
        expected: Option<u64>,
    ) -> Result<Receipt> {
        let mut batch = self.begin(expected)?;
        batch.stage(changes)?;
        batch.commit()
    }
}

impl Transaction<'_> {
    /// Staged rows are private to this transaction. A failed stage poisons the whole batch.
    pub fn stage(&mut self, changes: impl IntoIterator<Item = Mutation>) -> Result<u64> {
        if self.failed {
            return Err(Error::new("aborted", "transaction failed"));
        }
        self.failed = true;
        let mut rows = self.tx.open_table(ROWS).storage()?;
        for change in changes {
            let id = self.catalog.id(change.table())?;
            let t = &self.catalog.tables[id as usize];
            let mut prior = None;
            let (key, next) = match change {
                Mutation::Insert { row, .. } => {
                    let values = t.input(row)?;
                    let key = values[t.key];
                    if rows.get((id, key)).storage()?.is_some() {
                        return Err(Error::new("duplicate", format!("{}.{}", t.name, key)));
                    }
                    (key, Some(values))
                }
                Mutation::Update { key, .. } | Mutation::Delete { key, .. } => {
                    let value = rows
                        .get((id, key))
                        .storage()?
                        .ok_or_else(|| Error::new("missing", format!("{}.{}", t.name, key)))?;
                    let old = t.decode(key, value.value())?;
                    let next = if let Mutation::Update { set, add, .. } = change {
                        let mut new = old.clone();
                        t.patch(&mut new, set, add)?;
                        Some(new)
                    } else {
                        None
                    };
                    prior = Some(old);
                    (key, next)
                }
            };
            let count = &mut self.state.counts[id as usize];
            if let Some(old) = prior.as_ref() {
                self.delta.track(t, old, -1);
            }
            if let Some(values) = next {
                t.validate(&values)?;
                self.delta.track(t, &values, 1);
                let bytes: Vec<_> = values.iter().flat_map(|v| v.to_le_bytes()).collect();
                rows.insert((id, key), bytes.as_slice()).storage()?;
                if prior.is_none() {
                    *count += 1;
                }
            } else {
                // A deletion needs a reverse-reference check even when no child changed.
                self.delta.incoming.entry((id, key)).or_default();
                rows.remove((id, key)).storage()?;
                *count -= 1;
            }
            self.writes += 1;
        }
        self.failed = false;
        Ok(self.writes)
    }
    pub fn rollback(self) -> Result<()> {
        self.tx.abort().storage()
    }
    pub fn commit(mut self) -> Result<Receipt> {
        if self.failed || self.writes == 0 {
            return Err(Error::new("aborted", "empty or failed transaction"));
        }
        self.delta.verify(self.catalog)?;
        self.state.revision = self
            .state
            .revision
            .checked_add(1)
            .ok_or_else(|| Error::new("overflow", "revision"))?;
        {
            let rows = self.tx.open_table(ROWS).storage()?;
            let mut refs = self.tx.open_table(REFS).storage()?;
            for (key, diff) in self.delta.incoming {
                let before = refs.get(key).storage()?.map_or(0, |v| v.value());
                let count = u64::try_from(i128::from(before) + diff)
                    .map_err(|_| Error::new("integrity", "invalid reference count"))?;
                if count > 0 && rows.get(key).storage()?.is_none() {
                    return Err(Error::new(
                        "reference",
                        format!(
                            "missing {}.{}",
                            self.catalog.tables[key.0 as usize].name, key.1
                        ),
                    ));
                }
                if count == 0 {
                    refs.remove(key).storage()?;
                } else {
                    refs.insert(key, count).storage()?;
                }
            }
            let mut table = self.tx.open_table(META).storage()?;
            let bytes = serde_json::to_vec(&self.state).storage()?;
            table.insert("state", bytes.as_slice()).storage()?;
        }
        self.tx.commit().storage()?;
        Ok(Receipt {
            revision: self.state.revision,
            writes: self.writes,
        })
    }
}

impl Snapshot<'_> {
    pub(crate) fn adaptive_proofs(&self) -> Result<bool> {
        Ok(meta(&self.tx.open_table(META).storage()?, "format")? == ADAPTIVE)
    }
    pub(crate) fn selective_proofs(&self) -> Result<bool> {
        Ok(meta(&self.tx.open_table(META).storage()?, "format")? == SELECTIVE)
    }
    pub(crate) fn row_count(&self, table: &str) -> Result<u64> {
        Ok(self.state.counts[self.catalog.id(table)? as usize])
    }
    pub fn revision(&self) -> u64 {
        self.state.revision
    }
    pub fn get(&self, table: &str, key: i64) -> Result<Option<Row>> {
        let id = self.catalog.id(table)?;
        let rows = self.tx.open_table(ROWS).storage()?;
        let layout = &self.catalog.tables[id as usize];
        rows.get((id, key))
            .storage()?
            .map(|v| layout.output(key, v.value()))
            .transpose()
    }
    pub fn scan(&self, table: &str, from: i64, through: i64, limit: usize) -> Result<Vec<Row>> {
        let mut rows = Vec::new();
        self.visit(table, from, through, limit, |names, values| {
            rows.push(names.iter().cloned().zip(values.iter().copied()).collect());
            Ok(())
        })?;
        Ok(rows)
    }

    /// Iterate an inclusive key range without building a map or cloning column names per row.
    pub fn visit(
        &self,
        table: &str,
        from: i64,
        through: i64,
        limit: usize,
        mut visitor: impl FnMut(&[String], &[i64]) -> Result<()>,
    ) -> Result<()> {
        let id = self.catalog.id(table)?;
        if from > through {
            return Err(Error::new("range", "inverted scan bounds"));
        }
        let layout = &self.catalog.tables[id as usize];
        let rows = self.tx.open_table(ROWS).storage()?;
        for item in rows
            .range((id, from)..=(id, through))
            .storage()?
            .take(limit)
        {
            let (k, v) = item.storage()?;
            visitor(&layout.names, &layout.decode(k.value().1, v.value())?)?;
        }
        Ok(())
    }

    /// Independent full reconstruction. No stored counts are assumed correct.
    pub fn audit(&self) -> Result<Audit> {
        let rows = self.tx.open_table(ROWS).storage()?;
        let refs = self.tx.open_table(REFS).storage()?;
        let mut counts = vec![0u64; self.catalog.tables.len()];
        let mut facts = Delta::default();
        let mut hash = Sha256::new();
        hash.update(FORMAT);
        hash.update(serde_json::to_vec(&self.catalog.schema).storage()?);
        hash.update(self.state.revision.to_le_bytes());
        for entry in rows.iter().storage()? {
            let (k, v) = entry.storage()?;
            let (id, key) = k.value();
            let t = self
                .catalog
                .tables
                .get(id as usize)
                .ok_or_else(|| Error::new("integrity", "unknown table id"))?;
            let values = t.decode(key, v.value())?;
            t.validate(&values)?;
            facts.track(t, &values, 1);
            counts[id as usize] += 1;
            hash.update(id.to_le_bytes());
            hash.update(v.value());
        }
        facts.verify(self.catalog)?;
        if counts != self.state.counts || refs.len().storage()? != facts.incoming.len() as u64 {
            return Err(Error::new("integrity", "count or reverse index mismatch"));
        }
        let mut references = 0;
        for (key, n) in facts.incoming {
            if rows.get(key).storage()?.is_none()
                || refs.get(key).storage()?.map(|v| v.value()) != Some(n as u64)
            {
                return Err(Error::new("integrity", "inconsistent reference"));
            }
            references += n as u64;
        }
        Ok(Audit {
            revision: self.state.revision,
            rows: self
                .catalog
                .tables
                .iter()
                .map(|t| t.name.clone())
                .zip(counts)
                .collect(),
            references,
            sum_rules: self.catalog.labels.len(),
            sha256: format!("{:x}", hash.finalize()),
        })
    }
}
