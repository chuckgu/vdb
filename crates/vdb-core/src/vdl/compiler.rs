use super::*;
use crate::Row;
use serde::Serialize;

#[derive(Debug, Serialize)]
pub struct Report {
    pub params: Names,
    pub access: Option<Permission>,
    pub action: String,
    pub operations: IndexMap<String, &'static str>,
    pub checks: Vec<Check>,
    pub dynamic: Vec<&'static str>,
}
#[derive(Debug, Serialize)]
pub struct Check {
    pub rule: String,
    pub kind: &'static str,
    pub stage: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub basis: Option<&'static str>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub assumptions: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub counterexample: Option<Row>,
}
struct Proof<'a> {
    solver: &'a mut Solver,
    facts: Vec<String>,
    base: usize,
    guards: Vec<String>,
    checks: Vec<Check>,
}

impl Proof<'_> {
    // Only guards actually enforced by the executor can become assumptions.
    fn decide(
        &mut self,
        key: &str,
        kind: &'static str,
        goal: String,
        strict: bool,
    ) -> Result<bool> {
        let counterexample = self.solver.check(&self.facts, Some(&goal), true)?;
        let mut check = Check {
            rule: key.into(),
            kind,
            stage: "static",
            basis: None,
            assumptions: vec![],
            counterexample,
        };
        let runtime = check.counterexample.is_some();
        if runtime {
            if strict {
                let mut e = Error::new("unsafe_action", key);
                e.condition = Some(key.into());
                e.counterexample = check.counterexample.map(Box::new);
                return Err(e);
            }
            check.stage = "runtime";
            if !matches!(kind, "pairs" | "link" | "sum") {
                self.facts.push(goal);
                self.solver.feasible(&self.facts, key)?;
                self.guards.push(key.into());
            }
        } else if self.guards.is_empty()
            || self
                .solver
                .check(&self.facts[..self.base], Some(&goal), false)?
                .is_none()
        {
            check.basis = Some("invariants")
        } else {
            check.basis = Some("guarded");
            let mut keep: Vec<_> = (0..self.guards.len()).collect();
            for i in 0..self.guards.len() {
                let mut trial = self.facts[..self.base].to_vec();
                trial.extend(
                    keep.iter()
                        .filter(|&&j| j != i)
                        .map(|j| self.facts[self.base + j].clone()),
                );
                if self.solver.check(&trial, Some(&goal), false)?.is_none() {
                    keep.retain(|&j| j != i);
                }
            }
            check.assumptions = keep.into_iter().map(|j| self.guards[j].clone()).collect();
        }
        self.checks.push(check);
        Ok(runtime)
    }
}

pub(super) struct Plan {
    pub report: Report,
    pub rows: Names,
    pub pre: Vec<(String, Expr)>,
    pub edits: Named<Named<(Expr, bool)>>,
    pub residual: Vec<String>,
}
impl Plan {
    pub fn compile(c: &Catalog, s: &mut Solver, label: &str, a: Action) -> Result<Self> {
        if a.write.is_empty() || a.write.keys().any(|t| !a.rows.contains_key(t)) {
            return Err(Error::new("write_set", label));
        }
        for k in a.require.keys().chain(a.ensure.keys()) {
            name(k)?;
            if c.rules.contains_key(k)
                || c.scope.as_ref().is_some_and(|x| x.label == *k)
                || (a.require.contains_key(k) && a.ensure.contains_key(k))
            {
                return Err(schema(format!("ambiguous condition {k}")));
            }
        }
        let access = Permission::compile(c, label, &a)?;
        let binding = access.as_ref().and_then(|p| p.binding.as_ref());
        let mut env = Env::new();
        let mut facts = vec![];
        for (k, typ) in a
            .params
            .iter()
            .chain(binding.map(|b| (&b.name, &b.identity)))
        {
            name(k)?;
            if matches!(k.as_str(), "actor" | "new") || c.fields.contains_key(k) {
                return Err(schema(k));
            }
            let d = c.domain(typ)?;
            let v = s.fresh(k.clone(), d.unit.clone());
            facts.push(bounds(d, &v)?);
            env.insert(k.clone(), v);
        }
        if let Some(scope) = &c.scope {
            let v = s.fresh("actor".into(), scope.unit.clone());
            facts.push(format!("(<= 1 {} {})", v.code, i64::MAX));
            env.insert("actor".into(), v);
        }
        let mut old = Named::new();
        let mut operations = Named::new();
        for (t, key) in &a.rows {
            c.columns(t)?;
            let key_type = a
                .params
                .get(key)
                .or_else(|| binding.filter(|b| b.name == *key).map(|b| &b.identity));
            if key_type != Some(&format!("@{t}")) {
                return Err(Error::new("unit", key));
            }
            let mode = match a.write.get(t) {
                None => "read",
                Some(Edit::Insert(_)) => "insert",
                Some(Edit::Update(_)) => "update",
                Some(Edit::Delete(true)) => "delete",
                Some(Edit::Delete(false)) => return Err(Error::new("shape", t)),
            };
            operations.insert(t.clone(), mode);
            if mode != "insert" {
                let row = c.symbols(t, t, s)?;
                facts.extend(c.facts(t, &row)?);
                facts.push(format!("(= {} {})", row["id"].code, env[key].code));
                env.extend(qualify(&row, t));
                old.insert(t.clone(), row);
            }
        }
        s.feasible(&facts, label)?;
        let mut proof = Proof {
            solver: s,
            base: facts.len(),
            facts,
            guards: vec![],
            checks: vec![],
        };
        let mut pre = vec![];
        let mut tests = vec![];
        if let Some(scope) = &c.scope {
            for t in old.keys() {
                tests.push((
                    format!("{}.{t}.read", scope.label),
                    "scope",
                    format!("{t}.{} == actor", scope.fields[t]),
                ))
            }
        }
        tests.extend(a.require.into_iter().map(|(k, text)| (k, "require", text)));
        for (k, kind, text) in tests {
            let expr = Expr::parse(&text)?;
            if proof.decide(&k, kind, expr.bind(&env, true)?.code, false)? {
                pre.push((k, expr))
            }
        }
        // All RHS expressions see the same pre-state. Postconditions see all edits.
        let mut edits = Named::new();
        let mut after = Named::new();
        for (t, edit) in &a.write {
            let patch = match edit {
                Edit::Delete(_) => {
                    after.insert(t.clone(), None);
                    edits.insert(t.clone(), Named::new());
                    continue;
                }
                Edit::Insert(p) | Edit::Update(p) => p,
            };
            let cols = c.columns(t)?;
            if patch.keys().any(|k| k == "id" || !cols.contains_key(k))
                || (matches!(edit, Edit::Insert(_)) && patch.len() + 1 != cols.len())
            {
                return Err(Error::new("shape", t));
            }
            let mut row = Env::new();
            let mut outputs = Named::new();
            for (k, typ) in cols {
                let d = &c.types[typ];
                let mut v = if k == "id" {
                    env[&a.rows[t]].clone()
                } else if let Some(text) = patch.get(k) {
                    let expr = Expr::parse(text)?;
                    let value = expr.bind(&env, false)?;
                    let runtime =
                        proof.decide(&format!("{t}.{k}"), "range", bounds(d, &value)?, false)?;
                    outputs.insert(k.clone(), (expr, runtime));
                    value
                } else {
                    old[t][k].clone()
                };
                v.unit = d.unit.clone();
                row.insert(k.clone(), v);
            }
            edits.insert(t.clone(), outputs);
            after.insert(t.clone(), Some(row));
        }
        for (t, row) in &after {
            if let Some(row) = row {
                env.extend(qualify(row, &format!("new.{t}")));
                if let Some(scope) = &c.scope {
                    let goal = format!("(= {} {})", row[&scope.fields[t]].code, env["actor"].code);
                    proof.decide(&format!("{}.{t}.write", scope.label), "scope", goal, true)?;
                }
            }
        }
        for (k, text) in a.ensure {
            proof.decide(
                &k,
                "ensure",
                Expr::parse(&text)?.bind(&env, true)?.code,
                true,
            )?;
        }
        let mut residual = vec![];
        for (key, r) in &c.rules {
            if matches!(r.kind, Kind::Each)
                && let Some(Some(row)) = after.get(&r.table)
                && proof.decide(key, r.name(), r.test.bind(row, true)?.code, false)?
            {
                residual.push(key.clone())
            }
        }
        for (key, r) in &c.rules {
            if matches!(r.kind, Kind::Each)
                || !(after.contains_key(&r.table) || after.contains_key(&r.other))
            {
                continue;
            }
            let mark = proof.solver.mark();
            let goal = r.preservation(c, proof.solver, &old, &after)?;
            if proof.decide(key, r.name(), goal, false)? {
                residual.push(key.clone())
            }
            proof.solver.restore(mark);
        }
        let mut dynamic = vec!["argument types", "key presence", "foreign keys"];
        if access.is_some() {
            dynamic.push("host caller and allowed role");
        }
        if c.scope.is_some() {
            dynamic.push("tenant context");
        }
        let report = Report {
            params: a.params,
            access,
            action: label.into(),
            operations,
            checks: proof.checks,
            dynamic,
        };
        Ok(Self {
            report,
            rows: a.rows,
            pre,
            edits,
            residual,
        })
    }
}
