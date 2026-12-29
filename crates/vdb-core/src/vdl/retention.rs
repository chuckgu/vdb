//! Admission of materialized VDL certificates. A cost decision can choose an
//! evaluation strategy, never whether the corresponding obligation must hold.
use super::{graph::Node, runtime::Data, *};
use crate::Snapshot;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Clone, Copy, Default, Debug, PartialEq, Eq)]
pub enum ProofPolicy {
    #[default]
    Automatic,
    /// Persist individual hot row/group facts. Cold groups use a complete
    /// in-memory routing index, reconstructed from the verified rows.
    Adaptive,
    All,
}

// Re-evaluate in bounded windows of successful writes. All costs are ns.
// Cold-start priors use the scan and write scales seen in the prior Rust runs.
// Actual checks and fact writes replace the corresponding priors as observed.
const WINDOW: u64 = 64;
const RESTART_INTERVAL: f64 = 4096.0;
const EXTRA_PAGE_NS: f64 = 16_000.0;

#[derive(Default, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub(super) struct Window {
    pub commits: u64,
    pub observations: Vec<Sample>,
}
#[derive(Default, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub(super) struct Sample {
    pub changes: u64,
    pub checks: u64,
    pub check_ns: u64,
    pub writes: u64,
    pub stage_ns: u64,
}

#[derive(Clone, Serialize, Deserialize, Debug)]
pub struct Decision {
    pub rule: String,
    pub persist: bool,
    pub rows: u64,
    pub group_estimate: u64,
    pub check_ppm: u64,
    pub change_ppm: u64,
    pub scan_ns: u64,
    pub indexed_ns: u64,
    pub update_ns: u64,
    pub estimated_bytes: u64,
    pub recompute_per_tx_ns: u64,
    pub materialize_per_tx_ns: u64,
    pub observed_checks: u64,
    pub observed_changes: u64,
    pub observed_writes: u64,
}
#[derive(Clone, Serialize, Deserialize, Debug)]
pub struct Selection {
    pub planned_at: u64,
    pub observations: u64,
    pub switches: u64,
    pub rules: Vec<Decision>,
}
impl Selection {
    pub(super) fn differs(&self, other: &Self) -> bool {
        self.rules
            .iter()
            .zip(&other.rules)
            .any(|(a, b)| a.persist != b.persist)
    }
}

fn prior(m: &Model, node: &Node, r: &Rule) -> (f64, f64) {
    let mut checks = 0;
    let mut changes = 0;
    for a in m.plans.values() {
        let changes_input = node.inputs.iter().any(|(t, fields)| {
            a.edits.get(t).is_some_and(|patch| {
                a.report.operations[t] != "update" || patch.keys().any(|k| fields.contains(k))
            })
        });
        if changes_input {
            changes += 1
        }
        let scans = match r.kind {
            Kind::Link { .. } => a.edits.contains_key(&r.other),
            Kind::Pairs => node.group_by.is_some(),
            Kind::Sum { .. } => true,
            Kind::Each => false,
        };
        if scans && a.residual.contains(&node.rule) {
            checks += 1
        }
    }
    let n = m.plans.len() as f64;
    (checks as f64 / n, changes as f64 / n)
}

fn estimate(
    node: &Node,
    r: &Rule,
    rows: u64,
    groups: u64,
    prior: (f64, f64),
    previous: Option<(&Decision, &Sample, u64)>,
) -> Decision {
    let n = rows as f64;
    let fanout = n / groups.max(1) as f64;
    let (per_row, base_index, open_work) = match r.kind {
        Kind::Each => (0., 150., 100. * n),
        Kind::Pairs => (310., 1200. * fanout, 40. * n * (n - 1.).max(0.)),
        Kind::Link { .. } => (160., 1050. * fanout, 180. * n),
        Kind::Sum { .. } => (150., 1300., 180. * n),
    };
    let mut scan = if matches!(r.kind, Kind::Each) {
        150.
    } else {
        1000. + per_row * n
    };
    let mut index = base_index + 600.;
    let mut stage = 4500.;
    let (mut checks, mut changes) = prior;
    let mut sample = Sample::default();
    let mut was_saved = false;
    if let Some((old, s, count)) = previous {
        was_saved = old.persist;
        sample = s.clone();
        // Small pseudo-count keeps a single atypical window from dominating.
        checks = (s.checks as f64 + 4. * prior.0) / (count as f64 + 4.);
        changes = (s.changes as f64 + 4. * prior.1) / (count as f64 + 4.);
        if s.checks > 0 {
            let observed = s.check_ns as f64 / s.checks as f64;
            let target = if old.persist { &mut index } else { &mut scan };
            *target = 0.25 * *target + 0.75 * observed.clamp(100., 1e9);
        }
        if s.writes > 0 {
            stage = (s.stage_ns as f64 / s.writes as f64).clamp(500., 100_000.)
        }
    }
    let update = stage + EXTRA_PAGE_NS;
    let bytes = groups.saturating_mul(72);
    let recompute = checks * scan + open_work / RESTART_INTERVAL;
    let materialize =
        checks * index + changes * update + (bytes as f64 * 8. + n * 120.) / RESTART_INTERVAL;
    // Require headroom on admission, and tolerate a small loss before eviction.
    let threshold = if was_saved { 0.8 } else { 1.25 };
    let persist = recompute > threshold * materialize + 500.;
    Decision {
        rule: node.rule.clone(),
        persist,
        rows,
        group_estimate: groups,
        check_ppm: (checks * 1e6).round() as u64,
        change_ppm: (changes * 1e6).round() as u64,
        scan_ns: scan.round() as u64,
        indexed_ns: index.round() as u64,
        update_ns: update.round() as u64,
        estimated_bytes: bytes,
        recompute_per_tx_ns: recompute.round() as u64,
        materialize_per_tx_ns: materialize.round() as u64,
        observed_checks: sample.checks,
        observed_changes: sample.changes,
        observed_writes: sample.writes,
    }
}
impl Model {
    pub(super) fn initial_selection(
        &self,
        nodes: &[Node],
        data: &Data,
        revision: u64,
    ) -> Selection {
        let rules = nodes
            .iter()
            .map(|node| {
                let r = &self.catalog.rules[&node.rule];
                let rows = &data[&r.table];
                let groups = match r.kind {
                    Kind::Each => rows.len(),
                    Kind::Pairs => rows
                        .values()
                        .map(|row| node.group(r, &r.table, row))
                        .collect::<BTreeSet<_>>()
                        .len(),
                    _ => data[&r.other].len(),
                };
                estimate(
                    node,
                    r,
                    rows.len() as u64,
                    groups as u64,
                    prior(self, node, r),
                    None,
                )
            })
            .collect();
        Selection {
            planned_at: revision,
            observations: 0,
            switches: 0,
            rules,
        }
    }
    pub(super) fn replan(
        &self,
        nodes: &[Node],
        plan: &Selection,
        w: &Window,
        view: &Snapshot<'_>,
    ) -> Result<Option<Selection>> {
        if w.commits < WINDOW {
            return Ok(None);
        }
        let mut rules = vec![];
        for (i, node) in nodes.iter().enumerate() {
            let r = &self.catalog.rules[&node.rule];
            let rows = view.row_count(&r.table)?;
            let old = &plan.rules[i];
            let groups = match r.kind {
                Kind::Each => rows,
                Kind::Pairs if node.group_by.is_none() => 1,
                Kind::Pairs if old.group_estimate == 0 && rows > 0 => {
                    (rows as f64).sqrt().ceil() as u64
                }
                Kind::Pairs => old.group_estimate.min(rows),
                _ => view.row_count(&r.other)?,
            };
            rules.push(estimate(
                node,
                r,
                rows,
                groups,
                prior(self, node, r),
                Some((old, &w.observations[i], w.commits)),
            ))
        }
        let mut next = Selection {
            planned_at: view.revision(),
            observations: w.commits,
            switches: plan.switches,
            rules,
        };
        if next.differs(plan) {
            next.switches += 1
        }
        Ok(Some(next))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn expected_gain_depends_on_read_rate_change_rate_and_write_time() {
        let c = Model::compile(include_str!("../../../../examples/domains/hr.json")).unwrap();
        let r = &c.catalog.rules["withinQuota"];
        let node = Node::derive("withinQuota", r);
        let old = estimate(&node, r, 400, 20, (0.5, 0.7), None);
        assert!(old.persist);
        let choose = |checks, changes, stage| {
            estimate(
                &node,
                r,
                400,
                20,
                (0.5, 0.7),
                Some((
                    &old,
                    &Sample {
                        checks,
                        changes,
                        check_ns: checks * 1000,
                        writes: changes,
                        stage_ns: changes * stage,
                    },
                    64,
                )),
            )
        };
        assert!(choose(16, 20, 4000).persist);
        assert!(!choose(1, 20, 4000).persist);
        assert!(!choose(16, 64, 6000).persist);
        assert!(!choose(16, 20, 90000).persist);
    }
}
