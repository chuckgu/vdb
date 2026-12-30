//! The same bounded AST drives unit checking, SMT emission and residual evaluation.
use crate::{Error, Result, TypeSpec};
use std::collections::BTreeMap;

#[derive(Clone, PartialEq, Eq)]
pub(super) enum Expr {
    Num(i128),
    Field(String),
    Unary(&'static str, Box<Expr>),
    Binary(&'static str, Box<Expr>, Box<Expr>),
}

#[derive(Clone)]
pub(super) struct Term {
    pub code: String,
    pub unit: String, // "" = untyped literal, "?" = predicate
}
pub(super) type Env = BTreeMap<String, Term>;

fn syntax() -> Error {
    Error::new("expression", "invalid VDL expression")
}
fn incompatible() -> Error {
    Error::new("unit", "incompatible operands")
}

struct Parser<'a> {
    rest: &'a str,
    nodes: usize,
}
impl Parser<'_> {
    fn take(&mut self, t: &str) -> bool {
        self.rest = self.rest.trim_start();
        if let Some(r) = self.rest.strip_prefix(t) {
            if t.as_bytes()[0].is_ascii_alphabetic()
                && r.starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
            {
                return false;
            }
            self.rest = r;
            return true;
        }
        false
    }
    fn parse(&mut self, min: u8, depth: u8) -> Result<Expr> {
        self.nodes += 1;
        if depth > 48 || self.nodes > 96 {
            return Err(syntax());
        }
        let mut a = if self.take("(") {
            let v = self.parse(0, depth + 1)?;
            if !self.take(")") {
                return Err(syntax());
            }
            v
        } else if self.take("-") {
            Expr::Unary("-", Box::new(self.parse(6, depth + 1)?))
        } else if min <= 3 && self.take("not") {
            Expr::Unary("not", Box::new(self.parse(3, depth + 1)?))
        } else {
            let n = self
                .rest
                .bytes()
                .take_while(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.'))
                .count();
            if n == 0 {
                return Err(syntax());
            }
            let (word, rest) = self.rest.split_at(n);
            self.rest = rest;
            if word.as_bytes()[0].is_ascii_digit() {
                let v = word.parse::<u64>().map_err(|_| syntax())?;
                if v > 1 << 63 || (v != 0 && word.starts_with('0')) {
                    return Err(syntax());
                }
                Expr::Num(v.into())
            } else {
                Expr::Field(word.into())
            }
        };
        let ops = [
            ("or", 1),
            ("and", 2),
            ("<=", 4),
            (">=", 4),
            ("==", 4),
            ("!=", 4),
            ("<", 4),
            (">", 4),
            ("+", 5),
            ("-", 5),
        ];
        while let Some(&(op, p)) = ops.iter().find(|(s, p)| *p >= min && self.take(s)) {
            let b = self.parse(p + 1, depth + 1)?;
            a = Expr::Binary(op, Box::new(a), Box::new(b))
        }
        Ok(a)
    }
}

impl Expr {
    pub fn parse(text: &str) -> Result<Self> {
        if !text.is_ascii() || text.len() > 512 {
            return Err(syntax());
        }
        let mut parser = Parser {
            rest: text,
            nodes: 0,
        };
        let expr = parser.parse(0, 0)?;
        if !parser.rest.trim().is_empty() {
            return Err(syntax());
        }
        Ok(expr)
    }
    pub fn bind(&self, env: &Env, predicate: bool) -> Result<Term> {
        let term = self.lower(env)?;
        if (term.unit == "?") != predicate {
            return Err(syntax());
        }
        Ok(term)
    }
    fn lower(&self, env: &Env) -> Result<Term> {
        Ok(match self {
            Self::Num(x) => Term {
                code: x.to_string(),
                unit: String::new(),
            },
            Self::Field(k) => env.get(k).ok_or_else(|| Error::new("field", k))?.clone(),
            Self::Unary(op, a) => {
                let a = a.bind(env, *op == "not")?;
                Term {
                    code: format!("({op} {})", a.code),
                    unit: a.unit,
                }
            }
            Self::Binary(op, a, b) => {
                let boolean = matches!(*op, "and" | "or");
                let a = a.bind(env, boolean)?;
                let b = b.bind(env, boolean)?;
                if !a.unit.is_empty() && !b.unit.is_empty() && a.unit != b.unit {
                    return Err(incompatible());
                }
                let unit = if matches!(*op, "+" | "-") {
                    if a.unit.is_empty() { b.unit } else { a.unit }
                } else {
                    "?".into()
                };
                let name = match *op {
                    "==" => "=",
                    "!=" => "distinct",
                    v => v,
                };
                Term {
                    code: format!("({name} {} {})", a.code, b.code),
                    unit,
                }
            }
        })
    }
    // At most 512 bytes of addition and subtraction of 64-bit inputs.
    pub fn eval(&self, get: &impl Fn(&str) -> i64) -> i128 {
        match self {
            Self::Num(n) => *n,
            Self::Field(k) => get(k).into(),
            Self::Unary("-", x) => -x.eval(get),
            Self::Unary(_, x) => i128::from(x.eval(get) == 0),
            Self::Binary(op, a, b) => {
                let x = a.eval(get);
                let y = || b.eval(get);
                i128::from(match *op {
                    "+" => return x + y(),
                    "-" => return x - y(),
                    "and" => x != 0 && y() != 0,
                    "or" => x != 0 || y() != 0,
                    "<" => x < y(),
                    ">" => x > y(),
                    "<=" => x <= y(),
                    ">=" => x >= y(),
                    "==" => x == y(),
                    "!=" => x != y(),
                    _ => unreachable!(),
                })
            }
        }
    }
}
pub(super) fn int(n: i64) -> String {
    if n < 0 {
        format!("(- {})", n.unsigned_abs())
    } else {
        n.to_string()
    }
}
pub(super) fn bounds(d: &TypeSpec, x: &Term) -> Result<String> {
    if !x.unit.is_empty() && d.unit != x.unit {
        return Err(incompatible());
    }
    Ok(format!("(<= {} {} {})", int(d.min), x.code, int(d.max)))
}
pub(super) fn qualify(env: &Env, prefix: &str) -> Env {
    env.iter()
        .map(|(k, v)| (format!("{prefix}.{k}"), v.clone()))
        .collect()
}
