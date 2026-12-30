//! Compile a bounded, unit-checked integer expression language to positional operands.
use crate::{Error, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub type Row = BTreeMap<String, i64>;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct TypeSpec {
    pub unit: String,
    #[serde(default = "minimum")]
    pub min: i64,
    #[serde(default = "maximum")]
    pub max: i64,
}
fn minimum() -> i64 {
    i64::MIN
}
fn maximum() -> i64 {
    i64::MAX
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TableSpec {
    pub key: String,
    pub fields: BTreeMap<String, String>,
    #[serde(default)]
    pub checks: Vec<String>,
    #[serde(default)]
    pub references: BTreeMap<String, String>,
}

/// SUM(child.amount GROUP BY child.by) == parent.total. Missing groups mean zero.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SumRule {
    pub child: String,
    pub by: String,
    pub amount: String,
    pub parent: String,
    pub total: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Schema {
    pub types: BTreeMap<String, TypeSpec>,
    pub tables: BTreeMap<String, TableSpec>,
    #[serde(default)]
    pub sums: BTreeMap<String, SumRule>,
}

fn invalid(reason: impl std::fmt::Display) -> Error {
    Error::new("schema", reason)
}

fn identifier(s: &str) -> Result<()> {
    if !(1..=48).contains(&s.len())
        || !s.as_bytes()[0].is_ascii_alphabetic()
        || !s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    {
        return Err(invalid(format!("invalid identifier {s}")));
    }
    Ok(())
}

struct Linear {
    terms: Vec<(usize, i128)>,
    constant: i128,
}

impl Linear {
    fn eval(&self, row: &[i64]) -> i128 {
        self.terms
            .iter()
            .fold(self.constant, |n, (i, sign)| n + sign * i128::from(row[*i]))
    }
}

// At most 512 ASCII bytes of signed i64 terms, so intermediate sums fit i128.
struct Parser<'a> {
    rest: &'a str,
    table: &'a Layout,
    unit: Option<&'a str>,
}
impl Parser<'_> {
    fn token(&mut self, text: &str) -> bool {
        self.rest = self.rest.trim_start();
        if let Some(rem) = self.rest.strip_prefix(text) {
            self.rest = rem;
            true
        } else {
            false
        }
    }
    fn linear(&mut self, target: &mut Linear, mut sign: i128, depth: u8) -> Result<()> {
        if depth > 32 {
            return Err(invalid("expression nesting limit"));
        }
        let initial = sign;
        loop {
            if self.token("-") {
                sign = -sign;
            }
            if self.token("(") {
                self.linear(target, sign, depth + 1)?;
                if !self.token(")") {
                    return Err(invalid("missing closing parenthesis"));
                }
            } else {
                let n = self
                    .rest
                    .bytes()
                    .take_while(|c| c.is_ascii_alphanumeric() || *c == b'_')
                    .count();
                if n == 0 {
                    return Err(invalid("expected field or integer"));
                }
                let word = &self.rest[..n];
                self.rest = &self.rest[n..];
                if word.as_bytes()[0].is_ascii_digit() {
                    let value = word
                        .parse::<u64>()
                        .map_err(|_| invalid("invalid integer"))?;
                    if value > (1u64 << 63) {
                        return Err(invalid("literal out of range"));
                    }
                    target.constant += sign * i128::from(value);
                } else {
                    let col = self.table.index(word)?;
                    let u = self.table.types[col].unit.as_str();
                    if self.unit.is_some_and(|x| x != u) {
                        return Err(invalid("incompatible units in row check"));
                    }
                    self.unit = Some(u);
                    target.terms.push((col, sign));
                }
            }
            if self.token("+") {
                sign = initial;
            } else if self.token("-") {
                sign = -initial;
            } else {
                return Ok(());
            }
        }
    }
}

struct Predicate {
    source: String,
    difference: Linear,
    op: &'static str,
}
impl Predicate {
    fn compile(source: &str, table: &Layout) -> Result<Self> {
        if source.len() > 512 || !source.is_ascii() {
            return Err(invalid("invalid expression"));
        }
        let mut parser = Parser {
            rest: source,
            table,
            unit: None,
        };
        let mut difference = Linear {
            terms: vec![],
            constant: 0,
        };
        parser.linear(&mut difference, 1, 0)?;
        let op = ["<=", ">=", "==", "!=", "<", ">"]
            .into_iter()
            .find(|s| parser.token(s))
            .ok_or_else(|| invalid("expected comparison"))?;
        parser.linear(&mut difference, -1, 0)?;
        if !parser.rest.trim().is_empty() {
            return Err(invalid("trailing expression"));
        }
        Ok(Self {
            source: source.into(),
            difference,
            op,
        })
    }
    fn accepts(&self, row: &[i64]) -> bool {
        let v = self.difference.eval(row);
        match self.op {
            "<=" => v <= 0,
            ">=" => v >= 0,
            "==" => v == 0,
            "!=" => v != 0,
            "<" => v < 0,
            ">" => v > 0,
            _ => unreachable!(),
        }
    }
}

pub(crate) struct Layout {
    pub name: String,
    pub key: usize,
    pub refs: Vec<(usize, u32)>,
    pub names: Vec<String>,
    types: Vec<TypeSpec>,
    checks: Vec<Predicate>,
    pub sums: Vec<Contribution>,
}
pub(crate) struct Contribution {
    pub rule: usize,
    pub group: usize,
    pub value: usize,
    pub sign: i128,
}

impl Layout {
    pub fn index(&self, field: &str) -> Result<usize> {
        self.names
            .binary_search_by(|v| v.as_str().cmp(field))
            .map_err(|_| invalid(format!("unknown field {}.{field}", self.name)))
    }
    pub fn input(&self, mut raw: Row) -> Result<Vec<i64>> {
        if raw.len() != self.names.len() {
            return Err(Error::new("shape", "wrong field count"));
        }
        self.names
            .iter()
            .map(|k| {
                raw.remove(k)
                    .ok_or_else(|| Error::new("shape", format!("missing field {k}")))
            })
            .collect()
    }
    pub fn patch(&self, row: &mut [i64], set: Row, add: Row) -> Result<()> {
        if set.is_empty() && add.is_empty() || set.keys().any(|k| add.contains_key(k)) {
            return Err(Error::new("shape", "empty or overlapping patch"));
        }
        for (is_delta, changes) in [(false, set), (true, add)] {
            for (field, value) in changes {
                let i = self.index(&field)?;
                if i == self.key {
                    return Err(Error::new("immutable", "cannot change a primary key"));
                }
                row[i] = if is_delta {
                    row[i]
                        .checked_add(value)
                        .ok_or_else(|| Error::new("overflow", field))?
                } else {
                    value
                };
            }
        }
        Ok(())
    }
    pub fn validate(&self, row: &[i64]) -> Result<()> {
        for (i, d) in self.types.iter().enumerate() {
            if !(d.min..=d.max).contains(&row[i]) {
                return Err(Error::new(
                    "range",
                    format!(
                        "{}.{} outside [{},{}]",
                        self.name, self.names[i], d.min, d.max
                    ),
                ));
            }
        }
        for check in &self.checks {
            if !check.accepts(row) {
                return Err(Error::new(
                    "constraint",
                    format!("{}: {}", self.name, check.source),
                ));
            }
        }
        Ok(())
    }
    pub fn decode(&self, key: i64, bytes: &[u8]) -> Result<Vec<i64>> {
        if bytes.len() != 8 * self.names.len() {
            return Err(Error::new("integrity", "row size mismatch"));
        }
        let row: Vec<_> = bytes
            .as_chunks::<8>()
            .0
            .iter()
            .map(|v| i64::from_le_bytes(*v))
            .collect();
        if row[self.key] != key {
            return Err(Error::new("integrity", "row key mismatch"));
        }
        Ok(row)
    }
    pub fn output(&self, key: i64, bytes: &[u8]) -> Result<Row> {
        Ok(self
            .names
            .iter()
            .cloned()
            .zip(self.decode(key, bytes)?)
            .collect())
    }
}

pub(crate) struct Catalog {
    pub schema: Schema,
    pub tables: Vec<Layout>,
    pub labels: Vec<String>,
}
impl Catalog {
    pub fn id(&self, table: &str) -> Result<u32> {
        self.tables
            .binary_search_by(|l| l.name.as_str().cmp(table))
            .map(|i| i as u32)
            .map_err(|_| Error::new("table", format!("unknown table {table}")))
    }
}

impl Schema {
    pub(crate) fn compile(self) -> Result<Catalog> {
        if self.tables.is_empty() || self.tables.len() > 4096 {
            return Err(invalid("expected 1..4096 tables"));
        }
        for (k, d) in &self.types {
            identifier(k)?;
            identifier(&d.unit)?;
            if d.min > d.max {
                return Err(invalid("invalid interval"));
            }
        }
        let mut tables = Vec::new();
        for (name, t) in &self.tables {
            identifier(name)?;
            if t.fields.len() > 1024 {
                return Err(invalid("too many fields"));
            }
            let mut layout = Layout {
                name: name.clone(),
                key: 0,
                names: vec![],
                types: vec![],
                checks: vec![],
                refs: vec![],
                sums: vec![],
            };
            for (k, typ) in &t.fields {
                identifier(k)?;
                layout.names.push(k.clone());
                layout.types.push(
                    self.types
                        .get(typ)
                        .ok_or_else(|| invalid(format!("unknown type {typ}")))?
                        .clone(),
                );
            }
            layout.key = layout.index(&t.key)?;
            for text in &t.checks {
                layout.checks.push(Predicate::compile(text, &layout)?);
            }
            tables.push(layout);
        }
        let mut catalog = Catalog {
            schema: self,
            tables,
            labels: vec![],
        };
        let ids: BTreeMap<_, _> = catalog
            .tables
            .iter()
            .enumerate()
            .map(|(i, t)| (t.name.clone(), i))
            .collect();
        for (t, def) in &catalog.schema.tables {
            for (field, parent) in &def.references {
                let p = *ids
                    .get(parent)
                    .ok_or_else(|| invalid("unknown reference target"))?;
                let i = ids[t];
                let f = catalog.tables[i].index(field)?;
                if def.fields[field]
                    != catalog.schema.tables[parent].fields[&catalog.schema.tables[parent].key]
                {
                    return Err(invalid("reference type must match target key type"));
                }
                catalog.tables[i].refs.push((f, p as u32));
            }
        }
        for (label, r) in &catalog.schema.sums {
            identifier(label)?;
            let c = *ids
                .get(&r.child)
                .ok_or_else(|| invalid("unknown sum source"))?;
            let p = *ids
                .get(&r.parent)
                .ok_or_else(|| invalid("unknown sum target"))?;
            let group = catalog.tables[c].index(&r.by)?;
            let value = catalog.tables[c].index(&r.amount)?;
            let total = catalog.tables[p].index(&r.total)?;
            if !catalog.tables[c].refs.contains(&(group, p as u32))
                || catalog.tables[c].types[value].unit != catalog.tables[p].types[total].unit
            {
                return Err(invalid(
                    "sum requires matching units and a declared reference",
                ));
            }
            let rule = catalog.labels.len();
            catalog.labels.push(label.clone());
            catalog.tables[c].sums.push(Contribution {
                rule,
                group,
                value,
                sign: 1,
            });
            let pk = catalog.tables[p].key;
            catalog.tables[p].sums.push(Contribution {
                rule,
                group: pk,
                value: total,
                sign: -1,
            });
        }
        Ok(catalog)
    }
}
