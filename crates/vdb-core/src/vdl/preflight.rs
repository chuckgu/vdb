//! Host-only inspection of a proposed VDL model. A report describes one
//! snapshot and cannot publish either the candidate or any of its proofs.
use super::*;
use crate::{Snapshot, Storage, store};
use graph::{Graph, Node};
use runtime::Data;
use serde::Serialize;
use serde_json::Value;
use std::{collections::BTreeSet, path::Path};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PreflightMode {
    Reuse,
    Full,
}

#[derive(Debug, Default, Serialize, PartialEq, Eq)]
pub struct Reuse {
    pub total: usize,
    pub reused: usize,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Violation {
    Range {
        table: String,
        key: i64,
        field: String,
        value: i64,
        min: i64,
        max: i64,
    },
    Each {
        table: String,
        key: i64,
    },
    Pairs {
        table: String,
        key: i64,
        peer: i64,
    },
    Link {
        table: String,
        key: i64,
        parent: String,
        parent_key: i64,
    },
    Sum {
        table: String,
        key: i64,
        total: String,
        compare: &'static str,
        limit: i64,
    },
}

#[derive(Debug, Serialize)]
pub struct RuleImpact {
    pub change: &'static str,
    pub groups: Reuse,
    pub violations: Vec<Violation>,
}

#[derive(Debug, Serialize)]
pub struct ActionImpact {
    pub state: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<Error>,
    pub new_runtime: Vec<String>,
    pub access_changed: bool,
    pub solver_queries: Reuse,
    pub static_goals: Reuse,
    /// Candidate runtime obligations and witnesses for affected actions.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub runtime: Vec<Check>,
}

#[derive(Debug, Serialize)]
pub struct Preflight {
    pub revision: u64,
    pub mode: PreflightMode,
    pub status: &'static str,
    pub access_changed: bool,
    pub scope_changed: bool,
    pub types_changed: bool,
    pub removed_rules: Vec<String>,
    pub model_errors: Vec<Error>,
    pub actions: Named<ActionImpact>,
    pub rules: Named<RuleImpact>,
    pub range_violations: Vec<Violation>,
    pub violations: usize,
    pub solver_queries: Reuse,
    pub static_goals: Reuse,
    pub groups: Reuse,
    pub stored_certificates: usize,
    pub cache_verified: bool,
}

impl Store {
    /// Administrative preflight against one immutable revision of an open store.
    pub fn preflight(&self, candidate: &str, mode: PreflightMode) -> Result<Preflight> {
        let view = self.core.snapshot()?;
        inspect(self.model(), &view, candidate, mode, true)
    }

    /// Inspect a closed database through redb's read-only interface. Neither a
    /// missing cache nor a failed proposal can trigger a repair or a write.
    pub fn preflight_file(
        path: impl AsRef<Path>,
        candidate: &str,
        mode: PreflightMode,
    ) -> Result<Preflight> {
        store::inspect_vdl(path.as_ref(), |text, schema, view| {
            let (model, replayed) = match graph::replay(text, view) {
                Ok(model) => (model, true),
                Err(e) if e.code == "proof" => (Model::compile(text)?, false),
                Err(e) => return Err(e),
            };
            if serde_json::to_vec(&model.schema).storage()?
                != serde_json::to_vec(schema).storage()?
            {
                return Err(Error::new("integrity", "VDL schema mismatch"));
            }
            inspect(&model, view, candidate, mode, replayed)
        })
    }
}

fn inspect(
    old: &Model,
    view: &Snapshot<'_>,
    candidate: &str,
    mode: PreflightMode,
    replayed: bool,
) -> Result<Preflight> {
    // Audit rows, ranges and foreign keys even when cached predicates qualify.
    view.audit()?;
    let data = Store::data(old, view)?;
    let graph = if replayed {
        match Graph::restore(old, &data, view, false) {
            Ok(graph) => Some(graph),
            Err(e) if e.code == "proof" => None,
            Err(e) => return Err(e),
        }
    } else {
        None
    };
    if graph.is_none() {
        runtime::validate(&old.catalog, &data)?;
    }
    let saved = graph.as_ref().filter(|_| mode == PreflightMode::Reuse);
    let mut solver = Solver::preflight(if saved.is_some() {
        &old.transcript
    } else {
        &[]
    });
    // Decode actions individually so a malformed one does not hide other failures.
    let source: Source<Value> = parse(candidate)?;
    let (catalog, _, actions) = source.catalog(&mut solver)?;
    let base = &old.catalog;
    if base.fields != catalog.fields
        || base
            .fields
            .values()
            .flat_map(|cols| cols.values())
            .any(|typ| base.types[typ].unit != catalog.types[typ].unit)
    {
        return Err(Error::new(
            "schema_change",
            "preflight requires unchanged entities, field types and units",
        ));
    }
    let mut errors = vec![];
    if actions.is_empty() {
        errors.push(schema("empty actions"));
    }
    for table in catalog.fields.keys() {
        let row = catalog.symbols(table, table, &mut solver)?;
        if let Err(e) = solver.feasible(&catalog.facts(table, &row)?, table) {
            if e.code != "empty_domain" {
                return Err(e);
            }
            errors.push(e);
        }
        solver.restore(0);
    }
    let mut rules = Named::new();
    let mut groups = Reuse::default();
    let ranges = check_ranges(base, &catalog, &data, mode);
    let mut violations = ranges.len();
    for (label, rule) in &catalog.rules {
        let result = check_data(base, label, rule, &data, saved)?;
        groups.total += result.groups.total;
        groups.reused += result.groups.reused;
        violations += result.violations.len();
        rules.insert(label.clone(), result);
    }
    let removed_rules: Vec<_> = base
        .rules
        .keys()
        .filter(|k| !catalog.rules.contains_key(*k))
        .cloned()
        .collect();
    let scope_changed = base.scope != catalog.scope;
    let types_changed = base.types != catalog.types;
    let impacts = check_actions(old, &catalog, actions, &mut solver)?;
    let access_changed =
        base.access != catalog.access || impacts.values().any(|a| a.access_changed);
    let status =
        if !errors.is_empty() || violations > 0 || impacts.values().any(|a| a.error.is_some()) {
            "blocked"
        } else if access_changed
            || scope_changed
            || types_changed
            || !removed_rules.is_empty()
            || impacts.values().any(|a| a.state != "unchanged")
        {
            "review"
        } else {
            "pass"
        };
    Ok(Preflight {
        revision: view.revision(),
        mode,
        status,
        access_changed,
        scope_changed,
        types_changed,
        model_errors: errors,
        actions: impacts,
        rules,
        removed_rules,
        range_violations: ranges,
        violations,
        groups,
        solver_queries: Reuse {
            total: solver.log.len(),
            reused: solver.reused,
        },
        static_goals: Reuse {
            total: solver.static_goals,
            reused: solver.reused_static,
        },
        stored_certificates: graph.as_ref().map_or(0, Graph::certificate_count),
        cache_verified: graph.is_some(),
    })
}

fn check_ranges(old: &Catalog, new: &Catalog, data: &Data, mode: PreflightMode) -> Vec<Violation> {
    let mut violations = vec![];
    for (t, cols) in &new.fields {
        for (k, typ) in cols {
            let d = &new.types[typ];
            if mode == PreflightMode::Reuse && old.types[typ] == *d {
                continue;
            }
            for (&key, row) in &data[t] {
                if !(d.min..=d.max).contains(&row[k]) {
                    violations.push(Violation::Range {
                        table: t.clone(),
                        key,
                        field: k.clone(),
                        value: row[k],
                        min: d.min,
                        max: d.max,
                    });
                }
            }
        }
    }
    violations
}

fn check_data(
    base: &Catalog,
    label: &str,
    rule: &Rule,
    data: &Data,
    saved: Option<&Graph>,
) -> Result<RuleImpact> {
    // Dependencies alone do not identify a predicate. Compare the complete
    // typed rule, then address its certificate by the OLD index and group.
    let (change, previous) = match base.rules.get_full(label) {
        Some((i, _, old)) if old == rule => ("unchanged", saved.map(|g| (g, i))),
        Some(_) => ("changed", None),
        None => ("added", None),
    };
    let proven = |key| previous.is_some_and(|(g, i)| g.has_fact(i, key));
    let mut groups = Reuse::default();
    let mut count = |key| {
        groups.total += 1;
        groups.reused += usize::from(proven(key));
    };
    match rule.kind {
        Kind::Each => data[&rule.table].keys().copied().for_each(count),
        Kind::Link { .. } | Kind::Sum { .. } => data[&rule.other].keys().copied().for_each(count),
        Kind::Pairs => {
            let node = Node::derive(label, rule);
            let mut seen = BTreeSet::new();
            for row in data[&rule.table].values() {
                let key = node.group(rule, &rule.table, row);
                if seen.insert(key) {
                    count(key)
                }
            }
        }
    }
    let mut violations = vec![];
    if groups.reused < groups.total {
        runtime::check_rule(label, rule, data, proven, |v| {
            violations.push(v);
            Ok(())
        })?;
    }
    Ok(RuleImpact {
        change,
        groups,
        violations,
    })
}

fn check_actions(
    old: &Model,
    catalog: &Catalog,
    actions: Named<Value>,
    solver: &mut Solver,
) -> Result<Named<ActionImpact>> {
    let installed: Source<Value> = parse(&old.source)?;
    let mut impacts = Named::new();
    for (label, value) in actions {
        let original = installed.actions.get(&label);
        let edited = original != Some(&value);
        let access_changed = ["allow", "bind"]
            .iter()
            .any(|&k| original.and_then(|a| a.get(k)) != value.get(k));
        let previous_queries = (solver.log.len(), solver.reused);
        let previous_goals = (solver.static_goals, solver.reused_static);
        let compile = || {
            name(&label)?;
            let action = serde_json::from_value(value).map_err(|e| Error::new("shape", e))?;
            Plan::compile(catalog, solver, &label, action)
        };
        let result = compile();
        solver.restore(0);
        let solver_queries = Reuse {
            total: solver.log.len() - previous_queries.0,
            reused: solver.reused - previous_queries.1,
        };
        let static_goals = Reuse {
            total: solver.static_goals - previous_goals.0,
            reused: solver.reused_static - previous_goals.1,
        };
        let impact = match result {
            Ok(plan) => {
                let before = old.plans.get(&label).map(|p| &p.report);
                let state = match before {
                    None => "added",
                    Some(prev) if edited || affected(&old.catalog, catalog, prev, &plan.report) => {
                        "changed"
                    }
                    _ => "unchanged",
                };
                let runtime: Vec<_> = plan
                    .report
                    .checks
                    .into_iter()
                    .filter(|c| state != "unchanged" && c.stage == "runtime")
                    .collect();
                let new_runtime = runtime
                    .iter()
                    .filter(|check| {
                        !before.is_some_and(|p| {
                            p.checks.iter().any(|c| {
                                c.kind == check.kind && c.rule == check.rule && c.stage == "runtime"
                            })
                        })
                    })
                    .map(|c| c.rule.clone())
                    .collect();
                ActionImpact {
                    state,
                    access_changed,
                    solver_queries,
                    static_goals,
                    error: None,
                    new_runtime,
                    runtime,
                }
            }
            Err(e) if matches!(e.code, "unproved" | "storage" | "proof") => return Err(e),
            Err(e) => ActionImpact {
                state: "broken",
                access_changed,
                solver_queries,
                static_goals,
                error: Some(e),
                new_runtime: vec![],
                runtime: vec![],
            },
        };
        impacts.insert(label, impact);
    }
    for label in old.plans.keys() {
        if !impacts.contains_key(label) {
            impacts.insert(
                label.clone(),
                ActionImpact {
                    state: "removed",
                    access_changed: old.plans[label].report.access.is_some(),
                    solver_queries: Reuse::default(),
                    static_goals: Reuse::default(),
                    error: None,
                    new_runtime: vec![],
                    runtime: vec![],
                },
            );
        }
    }
    Ok(impacts)
}

// Include changed predicates on read dependencies even if the plan still
// discharges the same number of checks. Witness values can vary between runs.
fn affected(old: &Catalog, new: &Catalog, prev: &Report, next: &Report) -> bool {
    old.scope != new.scope
        || old.access != new.access
        || next
            .params
            .values()
            .any(|typ| old.types.get(typ) != new.types.get(typ))
        || next.operations.keys().any(|t| {
            new.fields[t]
                .values()
                .any(|typ| old.types[typ] != new.types[typ])
        })
        || prev.checks.len() != next.checks.len()
        || prev.checks.iter().zip(&next.checks).any(|(a, b)| {
            (a.kind, &a.rule, a.stage, a.basis, &a.assumptions)
                != (b.kind, &b.rule, b.stage, b.basis, &b.assumptions)
                || old.rules.get(&a.rule) != new.rules.get(&b.rule)
        })
        || [old, new].iter().any(|c| {
            c.rules.iter().any(|(label, r)| {
                matches!(r.kind, Kind::Each)
                    && next.operations.contains_key(&r.table)
                    && old.rules.get(label) != new.rules.get(label)
            })
        })
}
