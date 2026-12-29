//! Per-key admission. Membership is a complete, volatile routing index; it
//! contains no truth values. Only FACTS records are reusable certificates.
//! All routes, projections and frequency samples change after redb commits.
use super::*;

const IDLE: u64 = 128;
const SWEEP: u64 = 32;
const MAX_PROJECTED: usize = 256;

#[derive(Default, Clone, Copy)]
struct Heat {
    last: u64,
    checks: u64,
    changes: u64,
}

impl Heat {
    fn sample(mut self, rev: u64, check: bool, changed: bool) -> Self {
        if rev.saturating_sub(self.last) > IDLE {
            self = Self::default();
        } else if self.checks.max(self.changes) >= 32 {
            self.checks /= 2;
            self.changes /= 2;
        }
        self.last = rev;
        self.checks += u64::from(check);
        self.changes += u64::from(changed);
        self
    }

    // Compare approximate ns over the key's recent accesses. For each, only
    // unchanged inputs can avoid a new evaluation. For pairs/links the gain
    // comes from not fetching projected rows from redb. Sums use exact deltas.
    fn admit(self, r: &Rule, members: usize, warm: bool) -> bool {
        if self.checks < if warm { 1 } else { 3 } {
            return false;
        }
        let n = members.min(1_000_000) as u64;
        let (saved, setup) = match r.kind {
            Kind::Each => (self.checks.saturating_sub(self.changes) * 350, 0),
            Kind::Sum { .. } => (self.checks * n * 1300, 500),
            _ if members > MAX_PROJECTED => return false,
            _ => (self.checks * n * 1200, n * 1200),
        };
        let cost = 2500 + 1800 * self.changes + if warm { 0 } else { setup };
        if warm {
            saved * 5 > cost * 3
        } else {
            saved > cost
        }
    }
}

#[derive(Default)]
pub(super) struct Adaptive {
    pub routes: BTreeMap<Key, BTreeSet<i64>>,
    pub projections: BTreeMap<Key, BTreeMap<i64, Row>>,
    heat: BTreeMap<Key, Heat>,
}
#[derive(Default)]
pub(super) struct Pending {
    pub unchanged: BTreeSet<Key>,
    pub check_unchanged: BTreeSet<u32>,
    pub demand: BTreeSet<Key>,
    updates: BTreeMap<Key, Update>,
}

#[derive(Default)]
struct Update {
    heat: Option<Heat>,
    remove: Option<i64>,
    insert: Option<i64>,
    // Full projection only on admission. Thereafter at most one row changes.
    fill: Option<BTreeMap<i64, Row>>,
    patch: Option<Row>,
    forget: bool,
}

fn child(view: &Snapshot<'_>, r: &Rule, id: i64) -> Result<Row> {
    view.get(&r.table, id)?
        .ok_or_else(|| invalid("missing group member"))
}

impl Adaptive {
    pub fn load(
        &self,
        view: &Snapshot<'_>,
        r: &Rule,
        key: Key,
        sum: bool,
        stats: &mut ProofStats,
    ) -> Result<Fact> {
        let members = self.routes.get(&key);
        let inputs = match r.kind {
            Kind::Each => u64::from(view.get(&r.table, key.1)?.is_some()),
            Kind::Pairs => members.map_or(0, BTreeSet::len) as u64,
            _ => {
                members.map_or(0, BTreeSet::len) as u64
                    + u64::from(view.get(&r.other, key.1)?.is_some())
            }
        };
        let mut total = 0;
        if sum && matches!(r.kind, Kind::Sum { .. }) {
            for &id in members.into_iter().flatten() {
                total += contribution(r, &child(view, r, id)?);
                stats.reconstructed_rows += 1;
            }
        }
        Ok(Fact {
            inputs,
            total,
            since: view.revision(),
        })
    }

    pub fn restore(&mut self, c: &Catalog, data: &Data, key: Key, rev: u64) -> Result<Fact> {
        let (_, r) = c
            .rules
            .get_index(key.0 as usize)
            .ok_or_else(|| invalid("bad rule ID"))?;
        let ids = self.routes.get(&key);
        let n = ids.map_or(0, BTreeSet::len);
        let inputs = match r.kind {
            Kind::Each => usize::from(data[&r.table].contains_key(&key.1)),
            Kind::Pairs => n,
            _ => n + usize::from(data[&r.other].contains_key(&key.1)),
        };
        if inputs == 0 || (indexed(r) && n > MAX_PROJECTED) {
            return Err(invalid("bad key"));
        }
        let mut total = 0;
        for &id in ids.into_iter().flatten() {
            let row = &data[&r.table][&id];
            total += contribution(r, row);
            if indexed(r) {
                self.projections
                    .entry(key)
                    .or_default()
                    .insert(id, row.clone());
            }
        }
        // The durable set, not a stale in-process counter, is authoritative.
        self.heat.insert(
            key,
            Heat {
                last: rev,
                checks: 12,
                changes: 0,
            },
        );
        Ok(Fact {
            inputs: inputs as u64,
            total,
            since: rev,
        })
    }

    pub fn publish(&mut self, p: Pending) {
        for (key, u) in p.updates {
            if let Some(h) = u.heat {
                self.heat.insert(key, h);
            } else {
                self.heat.remove(&key);
            }
            if u.remove != u.insert {
                if let Some(id) = u.remove
                    && let Some(ids) = self.routes.get_mut(&key)
                {
                    ids.remove(&id);
                    if ids.is_empty() {
                        self.routes.remove(&key);
                    }
                }
                if let Some(id) = u.insert {
                    self.routes.entry(key).or_default().insert(id);
                }
            }
            if u.forget {
                self.projections.remove(&key);
                continue;
            }
            if let Some(rows) = u.fill {
                self.projections.insert(key, rows);
            }
            if let Some(id) = u.remove
                && let Some(rows) = self.projections.get_mut(&key)
            {
                rows.remove(&id);
            }
            if let (Some(id), Some(row)) = (u.insert, u.patch) {
                self.projections.entry(key).or_default().insert(id, row);
            }
        }
    }
}

impl Graph {
    pub fn adaptive(&self) -> bool {
        self.keys.is_some()
    }
    pub fn has_fact(&self, i: usize, k: i64) -> bool {
        self.buckets.contains_key(&(i as u32, k))
    }
    pub fn projected(&self, i: u32, k: i64, id: i64) -> Option<&Row> {
        self.keys.as_ref()?.projections.get(&(i, k))?.get(&id)
    }
    pub fn cold_evidence(
        &self,
        c: &Catalog,
        view: &Snapshot<'_>,
        i: usize,
        group: i64,
    ) -> Result<Evidence> {
        if self.head.version != view.revision() {
            return Err(invalid("stale snapshot"));
        }
        let (name, r) = c
            .rules
            .get_index(i)
            .ok_or_else(|| invalid("unknown rule"))?;
        let a = self.keys.as_ref().ok_or_else(|| invalid("not adaptive"))?;
        let f = a.load(view, r, (i as u32, group), true, &mut ProofStats::default())?;
        if f.inputs == 0 {
            return Err(invalid("unknown proof group"));
        }
        // The entire committed state has passed the rules, including cold keys.
        Ok(Evidence {
            revision: view.revision(),
            rule: name.clone(),
            group,
            established_at: view.revision(),
            persisted: false,
            input_rows: f.inputs,
            sum: matches!(r.kind, Kind::Sum { .. }).then(|| f.total.to_string()),
        })
    }

    pub fn finish_adaptive(
        &self,
        c: &Catalog,
        view: &Snapshot<'_>,
        edits: &Edits,
        changes: &mut Changes,
    ) -> Result<()> {
        let (Some(a), Some(p)) = (&self.keys, &mut changes.keys) else {
            return Ok(());
        };
        let rev = changes.head.version;
        let stats = &mut changes.head.stats;
        let mut touched = std::mem::take(&mut changes.dirty);
        for &key in &p.unchanged {
            touched.insert(
                key,
                Change {
                    fact: Fact {
                        inputs: 1,
                        since: rev,
                        total: 0,
                    },
                    remove: None,
                    insert: None,
                },
            );
        }
        for (key, mut d) in touched {
            let r = &c.rules[&self.nodes[key.0 as usize].rule];
            let warm = self.buckets.contains_key(&key);
            let changed = !p.unchanged.contains(&key);
            let check = !changed || p.demand.contains(&key);
            if check {
                if warm {
                    stats.key_hits += 1;
                } else {
                    stats.key_misses += 1;
                }
            }
            let u = p.updates.entry(key).or_default();
            let heat = a
                .heat
                .get(&key)
                .copied()
                .unwrap_or_default()
                .sample(rev, check, changed);
            let mut members = a.routes.get(&key).map_or(0, BTreeSet::len);
            if !matches!(r.kind, Kind::Each) {
                u.remove = d.remove;
                u.insert = d.insert;
                members = (members + usize::from(d.insert.is_some()))
                    .checked_sub(usize::from(d.remove.is_some()))
                    .ok_or_else(|| invalid("bad membership"))?;
            }
            if d.fact.inputs > 0 && (heat.checks > 0 || warm) {
                u.heat = Some(heat);
            }
            // A cold sum skipped by static verification has no computed base.
            // It may only be admitted after a real group check.
            let keep = d.fact.inputs > 0 && (warm || check) && heat.admit(r, members, warm);
            if !keep {
                if warm {
                    u.forget = true;
                    d.fact.inputs = 0;
                    if u.heat.is_some() {
                        stats.expired += 1;
                    }
                    changes.dirty.insert(key, d);
                }
                continue;
            }
            if !changed && warm {
                continue;
            }
            if !changed {
                changes.head.epochs[key.0 as usize] = rev;
            }
            if indexed(r) {
                if !warm {
                    let mut rows = BTreeMap::new();
                    for id in self.members(key.0, key.1) {
                        if Some(id) != d.remove {
                            rows.insert(id, child(view, r, id)?);
                            stats.reconstructed_rows += 1;
                        }
                    }
                    u.fill = Some(rows);
                }
                if d.insert.is_some() {
                    u.patch = edits[&r.table].1.clone();
                }
            }
            changes.dirty.insert(key, d);
        }
        if rev.is_multiple_of(SWEEP) {
            for (&key, h) in &a.heat {
                if rev - h.last <= IDLE || p.updates.contains_key(&key) {
                    continue;
                }
                p.updates.insert(
                    key,
                    Update {
                        forget: true,
                        ..Update::default()
                    },
                );
                if self.buckets.contains_key(&key) {
                    changes.dirty.insert(
                        key,
                        Change {
                            fact: Fact::default(),
                            remove: None,
                            insert: None,
                        },
                    );
                    stats.expired += 1;
                }
            }
        }
        Ok(())
    }
}
