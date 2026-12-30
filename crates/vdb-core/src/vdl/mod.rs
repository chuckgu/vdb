//! VDL 1. Compile closed, unit-typed declarations to verified redb operations.
mod access;
use access::{Access, Context, present};
pub use access::{Binding, Caller, Permission};
mod compiler;
mod expr;
mod graph;
mod preflight;
mod relations;
pub use preflight::{ActionImpact, Preflight, PreflightMode, Reuse, RuleImpact, Violation};
mod retention;
pub use retention::{Decision, ProofPolicy, Selection};
mod runtime;
pub use graph::{DerivedReport, Evidence, ProofReport, ProofStats, RuleReport};
mod solver;
pub use compiler::{Check, Report};
pub use runtime::{Seed, Store};

use crate::{Error, Result, Schema, TableSpec, TypeSpec, parse};
use compiler::Plan;
use expr::{Env, Expr, bounds, qualify};
use indexmap::IndexMap;
use serde::Deserialize;
use solver::Solver;
use std::collections::BTreeMap;
type Named<V> = IndexMap<String, V>;
type Names = Named<String>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Source<A = Action> {
    version: u32,
    types: Named<(String, i64, i64)>,
    entities: Named<Names>,
    rules: Named<RuleSpec>,
    #[serde(default, deserialize_with = "present")]
    access: Option<Access>,
    actions: Named<A>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Action {
    #[serde(default, deserialize_with = "present")]
    allow: Option<Vec<String>>,
    #[serde(default, deserialize_with = "present")]
    bind: Option<String>,
    params: Names,
    rows: Names,
    write: Named<Edit>,
    #[serde(default)]
    require: Names,
    #[serde(default)]
    ensure: Names,
}
#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Edit {
    Insert(Names),
    Update(Names),
    Delete(bool),
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
enum RuleSpec {
    Scope {
        scope: Names,
    },
    Each {
        each: String,
        assert: String,
    },
    Pairs {
        pairs: String,
        assert: String,
    },
    Link {
        link: String,
        assert: String,
    },
    Sum {
        sum: String,
        by: String,
        limit: String,
        #[serde(default = "always")]
        when: String,
        #[serde(default = "at_most")]
        compare: String,
    },
}
fn always() -> String {
    "1 == 1".into()
}
fn at_most() -> String {
    "<=".into()
}

#[derive(PartialEq, Eq)]
struct Scope {
    label: String,
    fields: Names,
    unit: String,
}
#[derive(PartialEq, Eq)]
enum Kind {
    Each,
    Pairs,
    Link {
        fk: String,
    },
    Sum {
        fk: String,
        amount: String,
        limit: String,
        exact: bool,
    },
}
#[derive(PartialEq, Eq)]
struct Rule {
    kind: Kind,
    table: String,
    other: String,
    test: Expr,
}
impl Rule {
    fn name(&self) -> &'static str {
        match self.kind {
            Kind::Each => "each",
            Kind::Pairs => "pairs",
            Kind::Link { .. } => "link",
            Kind::Sum { .. } => "sum",
        }
    }
    fn pair(&self, a: &Env, b: &Env) -> Result<String> {
        let mut env = qualify(a, "a");
        env.extend(qualify(b, "b"));
        Ok(self.test.bind(&env, true)?.code)
    }
}
struct Catalog {
    access: Option<Access>,
    types: Named<TypeSpec>,
    fields: Named<Names>,
    rules: Named<Rule>,
    scope: Option<Scope>,
}
pub struct Model {
    source: String,
    schema: Schema,
    catalog: Catalog,
    plans: Named<Plan>,
    transcript: Vec<solver::Query>,
}
fn schema(msg: impl std::fmt::Display) -> Error {
    Error::new("schema", msg)
}
fn name(k: &str) -> Result<()> {
    const RESERVED: &str = "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield";
    if !(1..=48).contains(&k.len())
        || !k.as_bytes()[0].is_ascii_alphabetic()
        || !k.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
        || RESERVED.split_ascii_whitespace().any(|word| word == k)
    {
        return Err(schema(format!("invalid name {k}")));
    }
    Ok(())
}
fn path(s: &str) -> Result<(&str, &str)> {
    s.split_once('.').ok_or_else(|| Error::new("field", s))
}

impl Catalog {
    fn domain(&self, typ: &str) -> Result<&TypeSpec> {
        self.types
            .get(typ)
            .ok_or_else(|| schema(format!("unknown type {typ}")))
    }
    fn columns(&self, table: &str) -> Result<&Names> {
        self.fields
            .get(table)
            .ok_or_else(|| schema(format!("unknown table {table}")))
    }
    fn column(&self, t: &str, k: &str) -> Result<&str> {
        self.columns(t)?
            .get(k)
            .map(String::as_str)
            .ok_or_else(|| Error::new("field", format!("{t}.{k}")))
    }
    fn symbols(&self, t: &str, prefix: &str, s: &mut Solver) -> Result<Env> {
        Ok(self
            .columns(t)?
            .iter()
            .map(|(k, d)| {
                (
                    k.clone(),
                    s.fresh(format!("{prefix}.{k}"), self.types[d].unit.clone()),
                )
            })
            .collect())
    }
    fn facts(&self, t: &str, row: &Env) -> Result<Vec<String>> {
        let mut facts = vec![];
        for (k, d) in self.columns(t)? {
            facts.push(bounds(&self.types[d], &row[k])?)
        }
        for r in self.rules.values() {
            if matches!(r.kind, Kind::Each) && r.table == t {
                facts.push(r.test.bind(row, true)?.code)
            }
        }
        Ok(facts)
    }
    fn add_rule(&mut self, label: String, spec: RuleSpec, s: &mut Solver) -> Result<()> {
        name(&label)?;
        let (kind, table, other, text) = match spec {
            RuleSpec::Scope { scope } => {
                if self.scope.is_some() || scope.len() != self.fields.len() {
                    return Err(Error::new("scope", "scope coverage"));
                }
                let mut actor = None;
                for (t, k) in &scope {
                    let d = self.column(t, k)?;
                    if !d.starts_with('@') || actor.is_some_and(|a| a != d) {
                        return Err(Error::new("scope", "identity type"));
                    }
                    actor = Some(d);
                }
                let unit = self
                    .domain(actor.ok_or_else(|| schema("no entities"))?)?
                    .unit
                    .clone();
                self.scope = Some(Scope {
                    label,
                    fields: scope,
                    unit,
                });
                return Ok(());
            }
            RuleSpec::Each { each, assert } => (Kind::Each, each, String::new(), assert),
            RuleSpec::Pairs { pairs, assert } => (Kind::Pairs, pairs.clone(), pairs, assert),
            RuleSpec::Link { link, assert } => {
                let (t, k) = path(&link)?;
                let parent = self
                    .column(t, k)?
                    .strip_prefix('@')
                    .filter(|p| *p != t)
                    .ok_or_else(|| schema("link target"))?;
                (Kind::Link { fk: k.into() }, t.into(), parent.into(), assert)
            }
            RuleSpec::Sum {
                sum,
                by,
                limit,
                when,
                compare,
            } => {
                let (t, x) = path(&sum)?;
                let (u, y) = path(&limit)?;
                if t == u || self.column(t, &by)? != format!("@{u}") {
                    return Err(schema("group reference"));
                }
                if self.types[self.column(t, x)?].unit != self.types[self.column(u, y)?].unit {
                    return Err(Error::new("unit", "sum mismatch"));
                }
                let exact = match compare.as_str() {
                    "==" => true,
                    "<=" => false,
                    _ => return Err(Error::new("unsupported", compare)),
                };
                (
                    Kind::Sum {
                        fk: by,
                        amount: x.into(),
                        limit: y.into(),
                        exact,
                    },
                    t.into(),
                    u.into(),
                    when,
                )
            }
        };
        let r = Rule {
            kind,
            table,
            other,
            test: Expr::parse(&text)?,
        };
        let a = self.symbols(&r.table, "a", s)?;
        if matches!(r.kind, Kind::Pairs | Kind::Link { .. }) {
            r.pair(&a, &self.symbols(&r.other, "b", s)?)?;
        } else {
            r.test.bind(&a, true)?;
        }
        s.restore(0);
        self.rules.insert(label, r);
        Ok(())
    }
    fn physical(&self) -> Result<Schema> {
        let mut out = Schema {
            types: BTreeMap::new(),
            tables: BTreeMap::new(),
            sums: BTreeMap::new(),
        };
        // Map logical types to unique legal catalog names, including @Entity.
        let mut names = Names::new();
        for (i, (k, d)) in self.types.iter().enumerate() {
            let alias = format!("D{i}");
            names.insert(k.clone(), alias.clone());
            out.types.insert(alias, d.clone());
        }
        for (t, cols) in &self.fields {
            let fields = cols
                .iter()
                .map(|(k, d)| (k.clone(), names[d].clone()))
                .collect();
            let references = cols
                .iter()
                .filter_map(|(k, d)| d.strip_prefix('@').map(|parent| (k.clone(), parent.into())))
                .collect();
            out.tables.insert(
                t.clone(),
                TableSpec {
                    key: "id".into(),
                    fields,
                    checks: vec![],
                    references,
                },
            );
        }
        out.clone().compile()?;
        Ok(out)
    }
}

impl<A> Source<A> {
    fn catalog(self, s: &mut Solver) -> Result<(Catalog, Schema, Named<A>)> {
        if self.version != 1 {
            return Err(Error::new("version", "expected VDL 1"));
        }
        let mut c = Catalog {
            access: self.access,
            types: Named::new(),
            fields: Named::new(),
            rules: Named::new(),
            scope: None,
        };
        for t in self.entities.keys() {
            name(t)?;
            c.types.insert(
                format!("@{t}"),
                TypeSpec {
                    unit: format!("{t}Id"),
                    min: 1,
                    max: i64::MAX,
                },
            );
        }
        for (k, (unit, min, max)) in self.types {
            name(&k)?;
            name(&unit)?;
            if min > max
                || unit
                    .strip_suffix("Id")
                    .is_some_and(|t| self.entities.contains_key(t))
            {
                return Err(schema(k));
            }
            c.types.insert(k, TypeSpec { unit, min, max });
        }
        for (table, attrs) in self.entities {
            let mut cols = Names::from([("id".into(), format!("@{table}"))]);
            // Match VDL's logical binding order, independent of redb column offsets.
            let mut plain = vec![];
            let mut refs = vec![];
            for (k, v) in attrs {
                name(&k)?;
                if k == "id" {
                    return Err(schema("implicit id"));
                }
                c.domain(&v)?;
                if v.starts_with('@') {
                    refs.push((k, v))
                } else {
                    plain.push((k, v))
                }
            }
            plain.sort();
            cols.extend(plain);
            cols.extend(refs);
            c.fields.insert(table, cols);
        }
        if let Some(access) = &c.access {
            access.validate(&c)?;
        }
        let schema = c.physical()?;
        for (label, r) in self.rules {
            c.add_rule(label, r, s)?
        }
        Ok((c, schema, self.actions))
    }
}

impl Model {
    pub fn compile(text: &str) -> Result<Self> {
        Self::build(text, None)
    }
    fn build(text: &str, replay: Option<Vec<solver::Query>>) -> Result<Self> {
        let src: Source = parse(text)?;
        if src.actions.is_empty() {
            return Err(schema("empty actions"));
        }
        let mut s = Solver::new(replay);
        let (c, schema, actions) = src.catalog(&mut s)?;
        for t in c.fields.keys() {
            let row = c.symbols(t, t, &mut s)?;
            s.feasible(&c.facts(t, &row)?, t)?;
            s.restore(0);
        }
        let mut plans = Named::new();
        for (label, action) in actions {
            name(&label)?;
            plans.insert(label.clone(), Plan::compile(&c, &mut s, &label, action)?);
            s.restore(0);
        }
        Ok(Self {
            source: text.into(),
            catalog: c,
            schema,
            plans,
            transcript: s.finish()?,
        })
    }
    pub fn explain(&self) -> IndexMap<&str, &Report> {
        self.plans
            .iter()
            .map(|(k, p)| (k.as_str(), &p.report))
            .collect()
    }
}

#[cfg(test)]
#[path = "../../benchmarks/measure.rs"]
mod measure;

#[cfg(test)]
#[path = "../../benchmarks/proof_bench.rs"]
mod proof_bench;

#[cfg(test)]
#[path = "../../benchmarks/run.rs"]
mod run;
