//! Local VDL proof store. The trust boundary is the redb file and this engine.
//! Input fields -> row/group certificates -> rule summaries -> database root.
//! The write transaction persists the root and changed certificates atomically.
use super::runtime::{Data, Edits};
use super::*;
use crate::{Row, Snapshot, Storage};
use redb::{ReadableTable, TableDefinition, WriteTransaction};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

type Key = (u32, i64);
type Stamp = [u8; 32];
const ROOT: TableDefinition<&str, &[u8]> = TableDefinition::new("vdl.proofs.v1");
const FACTS: TableDefinition<Key, &[u8]> = TableDefinition::new("vdl.facts.v1");
// Bump for any change in proof semantics. Query replay also binds exact formulas.
const ABI: &[u8] = b"VDL-1/proof-2/int64/lia";
fn invalid(msg: impl std::fmt::Display) -> Error {
    Error::new("proof", msg)
}
fn encode(x: &impl Serialize) -> Result<Vec<u8>> {
    serde_json::to_vec(x).storage()
}
fn decode<T: DeserializeOwned>(x: &[u8]) -> Result<T> {
    serde_json::from_slice(x).map_err(invalid)
}
fn stamp(parts: &[&[u8]]) -> Stamp {
    let mut digest = Sha256::new();
    for p in parts {
        digest.update((p.len() as u64).to_le_bytes());
        digest.update(p);
    }
    digest.finalize().into()
}
// Incremental, order-independent consistency checksums. Each leaf contains
// its unique key. These are not signatures against a malicious file owner.
fn toggle(root: &mut Stamp, leaf: Stamp) {
    for (byte, x) in root.iter_mut().zip(leaf) {
        *byte ^= x
    }
}
fn row_stamp(t: &str, row: &Row) -> Stamp {
    let mut h = Sha256::new();
    h.update(t.as_bytes());
    h.update([0]);
    for x in row.values() {
        h.update(x.to_le_bytes())
    }
    h.finalize().into()
}
fn cert_stamp((i, k): Key, bytes: &[u8]) -> Stamp {
    stamp(&[&i.to_le_bytes(), &k.to_le_bytes(), bytes])
}

#[derive(Default, Clone, Copy, Serialize, Deserialize, Debug, PartialEq, Eq)]
pub struct ProofStats {
    pub previous: u64,
    pub retained: u64,
    pub refreshed: u64,
    pub created: u64,
    pub removed: u64,
    pub static_updates: u64,
    pub residual_checks: u64,
    pub candidate_rows: u64,
    pub aggregate_reads: u64,
    pub derived_previous: u64,
    pub derived_retained: u64,
}
#[derive(Serialize)]
pub struct ProofReport {
    pub revision: u64,
    pub status: &'static str,
    pub certificates: u64,
    pub solver_queries: usize,
    pub static_checks: usize,
    pub last_commit: ProofStats,
    pub rules: Vec<RuleReport>,
    pub derived: Vec<DerivedReport>,
}
#[derive(Serialize)]
pub struct RuleReport {
    pub rule: String,
    pub kind: String,
    pub inputs: BTreeMap<String, BTreeSet<String>>,
    pub group_by: Option<String>,
    pub certificates: usize,
    pub last_change: u64,
    pub required_by: Vec<String>,
}

#[derive(Serialize)]
pub struct DerivedReport {
    pub name: String,
    pub requires: Vec<String>,
    pub last_change: u64,
}

#[derive(Serialize)]
pub struct Evidence {
    pub revision: u64,
    pub rule: String,
    pub group: i64,
    pub established_at: u64,
    pub input_rows: u64,
    // Preserve the entire signed i128 range in JSON clients.
    pub sum: Option<String>,
}

fn fields(expr: &Expr, names: &mut BTreeSet<String>) {
    match expr {
        Expr::Field(k) => {
            names.insert(k.clone());
        }
        Expr::Unary(_, a) => fields(a, names),
        Expr::Binary(_, a, b) => {
            fields(a, names);
            fields(b, names)
        }
        Expr::Num(_) => (),
    }
}
// A top-level OR disjunct a.k != b.k makes every cross-bucket pair
// unconditionally true in both directions. Never split inside AND or NOT.
fn separator(e: &Expr) -> Option<String> {
    match e {
        Expr::Binary("or", a, b) => separator(a).or_else(|| separator(b)),
        Expr::Binary("!=", a, b) => {
            if let (Expr::Field(x), Expr::Field(y)) = (&**a, &**b) {
                let (l, k) = x.split_once('.')?;
                let (r, j) = y.split_once('.')?;
                (k == j && l != r).then(|| k.to_string())
            } else {
                None
            }
        }
        _ => None,
    }
}
#[derive(Clone, Serialize, Deserialize, PartialEq, Eq)]
struct Node {
    rule: String,
    kind: String,
    inputs: BTreeMap<String, BTreeSet<String>>,
    group_by: Option<String>,
}
impl Node {
    fn derive(label: &str, r: &Rule) -> Self {
        let t = &r.table;
        let u = &r.other;
        let mut inputs = BTreeMap::from([(t.clone(), BTreeSet::from(["id".to_owned()]))]);
        let mut refs = BTreeSet::new();
        fields(&r.test, &mut refs);
        let group_by = match &r.kind {
            Kind::Each => Some("id".to_string()),
            Kind::Pairs => separator(&r.test),
            Kind::Link { fk } => Some(fk.clone()),
            Kind::Sum {
                fk, amount, limit, ..
            } => {
                refs.insert(amount.clone());
                inputs.entry(u.clone()).or_default().insert(limit.clone());
                Some(fk.clone())
            }
        };
        if let Some(k) = &group_by {
            refs.insert(k.clone());
        }
        if !u.is_empty() && u != t {
            inputs.entry(u.clone()).or_default().insert("id".into());
        }
        for k in refs {
            let (table, field) = if let Some(k) = k.strip_prefix("b.") {
                (u, k)
            } else {
                (t, k.strip_prefix("a.").unwrap_or(&k))
            };
            inputs
                .entry(table.clone())
                .or_default()
                .insert(field.into());
        }
        Self {
            rule: label.into(),
            kind: r.name().into(),
            inputs,
            group_by,
        }
    }
    fn group(&self, r: &Rule, t: &str, row: &Row) -> i64 {
        if t != r.table {
            row["id"]
        } else {
            self.group_by.as_ref().map_or(0, |k| row[k])
        }
    }
}

#[derive(Serialize, Deserialize, Clone, Copy, PartialEq, Eq, Default)]
struct Fact {
    // Version when this specific conclusion last acquired new inputs.
    since: u64,
    inputs: u64,
    total: i128,
}
#[derive(Default)]
struct Bucket {
    fact: Fact,
    // Reconstructed from verified data, never trusted from a separate file.
    members: BTreeSet<i64>,
}
#[derive(Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
struct Head {
    version: u64,
    count: u64,
    data: Stamp,
    certificates: Stamp,
    stats: ProofStats,
    // Leaf summaries first, followed by per-entity conjunctions and their root.
    epochs: Vec<u64>,
}
#[derive(Serialize, Deserialize)]
struct Manifest {
    nodes: Vec<Node>,
    queries: Vec<solver::Query>,
}

fn manifest_key(source: &str, body: &[u8]) -> Stamp {
    stamp(&[ABI, source.as_bytes(), body])
}
fn read_meta(view: &Snapshot<'_>, name: &str) -> Result<Vec<u8>> {
    let tab = view.tx.open_table(ROOT).map_err(invalid)?;
    let v = tab.get(name).storage()?.ok_or_else(|| invalid(name))?;
    Ok(v.value().to_vec())
}
pub(super) fn replay(source: &str, view: &Snapshot<'_>) -> Result<Model> {
    let bytes = read_meta(view, "manifest")?;
    let key = manifest_key(source, &bytes);
    if key.as_slice() != read_meta(view, "model")? {
        return Err(invalid("model changed"));
    }
    let m: Manifest = decode(&bytes)?;
    let model = Model::build(source, Some(m.queries))?;
    if nodes(&model.catalog) != m.nodes {
        return Err(invalid("dependencies changed"));
    }
    Ok(model)
}
fn nodes(c: &Catalog) -> Vec<Node> {
    c.rules.iter().map(|(k, r)| Node::derive(k, r)).collect()
}
fn contribution(r: &Rule, row: &Row) -> i128 {
    if let Kind::Sum { amount, .. } = &r.kind
        && r.test.eval(&|k| row[k]) != 0
    {
        i128::from(row[amount])
    } else {
        0
    }
}
fn indexed(r: &Rule) -> bool {
    matches!(r.kind, Kind::Pairs | Kind::Link { .. })
}

pub(super) struct Graph {
    nodes: Vec<Node>,
    by_table: BTreeMap<String, Vec<u32>>,
    buckets: BTreeMap<Key, Bucket>,
    head: Head,
    model_key: Stamp,
    status: &'static str,
}
impl Graph {
    fn skeleton(
        model: &Model,
        data: &Data,
        revision: u64,
        status: &'static str,
        calculate: bool,
    ) -> Result<Self> {
        let nodes = nodes(&model.catalog);
        let body = encode(&Manifest {
            nodes: nodes.clone(),
            queries: model.transcript.clone(),
        })?;
        let mut g = Self {
            nodes,
            by_table: BTreeMap::new(),
            buckets: BTreeMap::new(),
            head: Head {
                version: revision,
                ..Head::default()
            },
            model_key: manifest_key(&model.source, &body),
            status,
        };
        for (i, n) in g.nodes.iter().enumerate() {
            let r = &model.catalog.rules[&n.rule];
            for t in n.inputs.keys() {
                g.by_table.entry(t.clone()).or_default().push(i as u32);
                for (&id, row) in &data[t] {
                    let key = (i as u32, n.group(r, t, row));
                    let b = g.buckets.entry(key).or_default();
                    b.fact.inputs += 1;
                    b.fact.since = revision;
                    if *t == r.table {
                        if indexed(r) {
                            b.members.insert(id);
                        }
                        if calculate {
                            b.fact.total += contribution(r, row)
                        }
                    }
                }
            }
        }
        for (t, rows) in data {
            for row in rows.values() {
                toggle(&mut g.head.data, row_stamp(t, row))
            }
        }
        g.head.epochs = vec![revision; g.nodes.len() + g.by_table.len() + 1];
        g.head.count = g.buckets.len() as u64;
        Ok(g)
    }
    pub fn build(model: &Model, data: &Data, version: u64, status: &'static str) -> Result<Self> {
        let mut g = Self::skeleton(model, data, version, status, true)?;
        for (&key, b) in &g.buckets {
            toggle(&mut g.head.certificates, cert_stamp(key, &encode(&b.fact)?));
        }
        g.head.stats.created = g.head.count;
        Ok(g)
    }
    pub fn install(&self, model: &Model, tx: &WriteTransaction) -> Result<()> {
        let body = encode(&Manifest {
            nodes: self.nodes.clone(),
            queries: model.transcript.clone(),
        })?;
        tx.delete_table(FACTS).storage()?;
        let mut facts = tx.open_table(FACTS).storage()?;
        for (&key, b) in &self.buckets {
            facts.insert(key, encode(&b.fact)?.as_slice()).storage()?;
        }
        {
            let mut meta = tx.open_table(ROOT).storage()?;
            meta.insert("manifest", body.as_slice()).storage()?;
            meta.insert("model", self.model_key.as_slice()).storage()?;
        }
        self.persist_head(tx, &self.head)
    }
    fn persist_head(&self, tx: &WriteTransaction, h: &Head) -> Result<()> {
        let body = encode(h)?;
        let seal = stamp(&[&self.model_key, &body]);
        let mut meta = tx.open_table(ROOT).storage()?;
        meta.insert("head", body.as_slice()).storage()?;
        meta.insert("seal", seal.as_slice()).storage()?;
        Ok(())
    }
    pub fn restore(model: &Model, data: &Data, view: &Snapshot<'_>, audit: bool) -> Result<Self> {
        let mut g = Self::skeleton(model, data, view.revision(), "reused", audit)?;
        let body = read_meta(view, "head")?;
        if stamp(&[&g.model_key, &body]).as_slice() != read_meta(view, "seal")? {
            return Err(invalid("invalid head"));
        }
        let h: Head = decode(&body)?;
        if h.version != view.revision() {
            return Err(invalid("stale revision"));
        }
        if h.data != g.head.data {
            return Err(Error::new("integrity", "sealed rows changed"));
        }
        if h.epochs.len() != g.head.epochs.len()
            || h.epochs.iter().any(|e| *e == 0 || *e > h.version)
        {
            return Err(invalid("invalid dependency epochs"));
        }
        let mut derived = h.epochs.clone();
        g.derive(&mut derived);
        if derived != h.epochs {
            return Err(invalid("stale derived conclusion"));
        }
        if h.count != g.head.count {
            return Err(invalid("group count"));
        }
        let tab = view.tx.open_table(FACTS).map_err(invalid)?;
        let mut count = 0;
        let mut checksum = [0; 32];
        for item in tab.iter().storage()? {
            let (k, v) = item.storage()?;
            let b = g
                .buckets
                .get_mut(&k.value())
                .ok_or_else(|| invalid("unexpected group"))?;
            let f: Fact = decode(v.value())?;
            if f.inputs != b.fact.inputs
                || f.since == 0
                || f.since > h.epochs[k.value().0 as usize]
                || (audit && f.total != b.fact.total)
            {
                return Err(invalid("certificate disagrees with inputs"));
            }
            toggle(&mut checksum, cert_stamp(k.value(), v.value()));
            b.fact = f;
            count += 1;
        }
        if count != h.count || checksum != h.certificates {
            return Err(invalid("incomplete proof set"));
        }
        g.head = h;
        Ok(g)
    }
    // Topological AND propagation. A deletion also advances the rule epoch,
    // even when the deleted group was its last surviving certificate.
    fn derive(&self, epochs: &mut [u64]) {
        let start = self.nodes.len();
        for (i, inputs) in self.by_table.values().enumerate() {
            epochs[start + i] = inputs.iter().map(|id| epochs[*id as usize]).max().unwrap();
        }
        let end = epochs.len() - 1;
        if end > start {
            epochs[end] = *epochs[start..end].iter().max().unwrap()
        }
    }
    pub fn evidence(&self, c: &Catalog, rule: &str, group: i64) -> Result<Evidence> {
        let i = c
            .rules
            .get_index_of(rule)
            .ok_or_else(|| invalid("unknown rule"))?;
        let b = self
            .buckets
            .get(&(i as u32, group))
            .ok_or_else(|| invalid("unknown proof group"))?;
        Ok(Evidence {
            revision: self.head.version,
            rule: rule.into(),
            group,
            established_at: b.fact.since,
            input_rows: b.fact.inputs,
            sum: matches!(c.rules[rule].kind, Kind::Sum { .. }).then(|| b.fact.total.to_string()),
        })
    }
    pub fn report(&self, model: &Model) -> ProofReport {
        let rules = self
            .nodes
            .iter()
            .enumerate()
            .map(|(i, n)| {
                let groups = self
                    .buckets
                    .range((i as u32, i64::MIN)..=(i as u32, i64::MAX));
                let required_by = model
                    .plans
                    .iter()
                    .filter(|(_, p)| p.report.checks.iter().any(|c| c.rule == n.rule))
                    .map(|(k, _)| k.clone())
                    .collect();
                RuleReport {
                    rule: n.rule.clone(),
                    kind: n.kind.clone(),
                    inputs: n.inputs.clone(),
                    group_by: n.group_by.clone(),
                    certificates: groups.clone().count(),
                    last_change: self.head.epochs[i],
                    required_by,
                }
            })
            .collect();
        let mut derived: Vec<_> = self
            .by_table
            .iter()
            .enumerate()
            .map(|(i, (t, inputs))| DerivedReport {
                name: format!("entity.{t}"),
                requires: inputs
                    .iter()
                    .map(|j| self.nodes[*j as usize].rule.clone())
                    .collect(),
                last_change: self.head.epochs[self.nodes.len() + i],
            })
            .collect();
        derived.push(DerivedReport {
            name: "invariants".into(),
            requires: derived.iter().map(|x| x.name.clone()).collect(),
            last_change: *self.head.epochs.last().unwrap(),
        });
        ProofReport {
            derived,
            revision: self.head.version,
            status: self.status,
            certificates: self.head.count,
            solver_queries: model.transcript.len(),
            static_checks: model
                .plans
                .values()
                .flat_map(|p| &p.report.checks)
                .filter(|q| q.stage == "static")
                .count(),
            last_commit: self.head.stats,
            rules,
        }
    }
}

// At most one edited key per input table. Maintain a small overlay until
// redb confirms that rows, references, and proofs reached the same revision.
struct Change {
    fact: Fact,
    remove: Option<i64>,
    insert: Option<i64>,
}
pub(super) struct Changes {
    head: Head,
    dirty: BTreeMap<Key, Change>,
}
impl Changes {
    pub fn touches(&self, index: u32) -> bool {
        self.dirty
            .range((index, i64::MIN)..=(index, i64::MAX))
            .next()
            .is_some()
    }
    pub fn sums(&self, index: u32) -> impl Iterator<Item = (i64, i128)> + '_ {
        self.dirty
            .range((index, i64::MIN)..=(index, i64::MAX))
            .map(|(key, d)| (key.1, d.fact.total))
    }
}
impl Graph {
    pub fn members(&self, index: u32, group: i64) -> impl Iterator<Item = i64> + '_ {
        self.buckets
            .get(&(index, group))
            .into_iter()
            .flat_map(|b| b.members.iter().copied())
    }
    pub fn grouping(&self, index: u32, r: &Rule, row: &Row) -> i64 {
        self.nodes[index as usize].group(r, &r.table, row)
    }
    pub fn propagate(
        &self,
        c: &Catalog,
        old: &Named<Row>,
        edits: &Edits,
        version: u64,
    ) -> Result<Changes> {
        if self.head.version != version {
            return Err(invalid("snapshot changed"));
        }
        let mut head = self.head.clone();
        head.version = version
            .checked_add(1)
            .ok_or_else(|| invalid("revision overflow"))?;
        head.stats = ProofStats {
            previous: head.count,
            retained: head.count,
            ..Default::default()
        };
        let mut dirty = BTreeMap::new();
        for (t, (key, next)) in edits {
            let prev = old.get(t);
            for row in [prev, next.as_ref()].into_iter().flatten() {
                toggle(&mut head.data, row_stamp(t, row))
            }
            for &i in self.by_table.get(t).into_iter().flatten() {
                let node = &self.nodes[i as usize];
                if let (Some(a), Some(b)) = (prev, next)
                    && node.inputs[t].iter().all(|k| a[k] == b[k])
                {
                    continue;
                }
                let r = &c.rules[&node.rule];
                for (adding, row) in [(false, prev), (true, next.as_ref())] {
                    let Some(row) = row else { continue };
                    let id = (i, node.group(r, t, row));
                    let d = dirty.entry(id).or_insert_with(|| {
                        let fact = self.buckets.get(&id).map(|b| b.fact).unwrap_or_default();
                        if fact.inputs > 0 && matches!(r.kind, Kind::Sum { .. }) {
                            head.stats.aggregate_reads += 1
                        }
                        Change {
                            fact,
                            remove: None,
                            insert: None,
                        }
                    });
                    d.fact.since = head.version;
                    d.fact.inputs = if adding {
                        d.fact.inputs + 1
                    } else {
                        d.fact
                            .inputs
                            .checked_sub(1)
                            .ok_or_else(|| invalid("missing group"))?
                    };
                    if *t == r.table {
                        let amount = contribution(r, row);
                        if adding {
                            d.fact.total += amount;
                            if indexed(r) {
                                d.insert = Some(*key)
                            }
                        } else {
                            d.fact.total -= amount;
                            if indexed(r) {
                                d.remove = Some(*key)
                            }
                        }
                    }
                }
            }
        }
        Ok(Changes { head, dirty })
    }
    pub fn stage(
        &self,
        tx: &WriteTransaction,
        changes: &mut Changes,
        plan: &Plan,
        candidates: u64,
        checks: u64,
    ) -> Result<ProofStats> {
        let h = &mut changes.head;
        h.stats.candidate_rows = candidates;
        h.stats.residual_checks = checks;
        let mut table = tx.open_table(FACTS).storage()?;
        for (&key, d) in &changes.dirty {
            let existed = self.buckets.contains_key(&key);
            if existed {
                h.stats.retained -= 1;
                let old = table
                    .get(key)
                    .storage()?
                    .ok_or_else(|| invalid("missing persisted fact"))?;
                toggle(&mut h.certificates, cert_stamp(key, old.value()))
            }
            if d.fact.inputs == 0 {
                table.remove(key).storage()?;
                h.count -= 1;
                h.stats.removed += 1;
            } else {
                if existed {
                    h.stats.refreshed += 1
                } else {
                    h.stats.created += 1;
                    h.count += 1
                }
                if !plan.residual.contains(&self.nodes[key.0 as usize].rule) {
                    h.stats.static_updates += 1
                }
                let bytes = encode(&d.fact)?;
                toggle(&mut h.certificates, cert_stamp(key, &bytes));
                table.insert(key, bytes.as_slice()).storage()?;
            }
        }
        for &(rule, _) in changes.dirty.keys() {
            h.epochs[rule as usize] = h.version
        }
        self.derive(&mut h.epochs);
        let derived = &h.epochs[self.nodes.len()..];
        h.stats.derived_previous = derived.len() as u64;
        h.stats.derived_retained = derived.iter().filter(|e| **e < h.version).count() as u64;
        self.persist_head(tx, h)?;
        Ok(h.stats)
    }
    pub fn publish(&mut self, changes: Changes) {
        for (key, d) in changes.dirty {
            if d.fact.inputs == 0 {
                self.buckets.remove(&key);
                continue;
            }
            let b = self.buckets.entry(key).or_default();
            b.fact = d.fact;
            if let Some(k) = d.remove {
                b.members.remove(&k);
            }
            if let Some(k) = d.insert {
                b.members.insert(k);
            }
        }
        self.head = changes.head;
    }
}
