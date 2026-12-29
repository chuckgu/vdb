//! One short-lived Z3 process per model. User strings never become SMT identifiers.
use super::expr::Term;
use crate::{Error, Result, Row};
use std::io::{BufRead, BufReader, BufWriter, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::{env, path::PathBuf};

pub(super) struct Solver {
    child: Child,
    input: BufWriter<ChildStdin>,
    output: BufReader<ChildStdout>,
    vars: Vec<String>,
}

fn failure(e: impl std::fmt::Display) -> Error {
    Error::new("unproved", e)
}

impl Solver {
    pub fn new() -> Result<Self> {
        let path = env::var_os("VDB_Z3")
            .map(PathBuf::from)
            .or_else(|| {
                env::current_exe()
                    .ok()
                    .map(|p| p.with_file_name("z3"))
                    .filter(|p| p.is_file())
            })
            .unwrap_or_else(|| PathBuf::from("z3"));
        let mut child = Command::new(path)
            .args(["-in", "-smt2"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| failure(format!("cannot start Z3 (set VDB_Z3): {e}")))?;
        let input = BufWriter::new(child.stdin.take().unwrap());
        let output = BufReader::new(child.stdout.take().unwrap());
        let mut s = Self {
            child,
            input,
            output,
            vars: vec![],
        };
        writeln!(s.input, "(set-option :timeout 2000)\n(set-logic QF_LIA)").map_err(failure)?;
        Ok(s)
    }
    pub fn fresh(&mut self, name: String, unit: String) -> Term {
        let code = format!("v{}", self.vars.len());
        self.vars.push(name);
        Term { code, unit }
    }
    pub fn mark(&self) -> usize {
        self.vars.len()
    }
    pub fn restore(&mut self, n: usize) {
        self.vars.truncate(n)
    }
    fn reply(&mut self) -> Result<String> {
        self.input.flush().map_err(failure)?;
        let mut line = String::new();
        if self.output.read_line(&mut line).map_err(failure)? == 0 {
            return Err(failure("Z3 closed stdout"));
        }
        Ok(line.trim().into())
    }
    // None iff UNSAT. An inconclusive answer cannot discharge a predicate.
    pub fn check(
        &mut self,
        facts: &[String],
        goal: Option<&str>,
        witness: bool,
    ) -> Result<Option<Row>> {
        let w = &mut self.input;
        let mut emit = || -> std::io::Result<()> {
            writeln!(w, "(push)")?;
            for i in 0..self.vars.len() {
                // Symbols are stored fields, inputs or group keys, never arithmetic
                // intermediates. An unused peer in a joint proof can otherwise
                // get an arbitrary non-representable model value.
                writeln!(w, "(declare-const v{i} Int)")?;
                writeln!(
                    w,
                    "(assert (<= (- 9223372036854775808) v{i} 9223372036854775807))"
                )?
            }
            for f in facts {
                writeln!(w, "(assert {f})")?
            }
            if let Some(g) = goal {
                writeln!(w, "(assert (not {g}))")?
            }
            writeln!(w, "(check-sat)")
        };
        emit().map_err(failure)?;
        let result = match self.reply()?.as_str() {
            "unsat" => None,
            "sat" => {
                let mut row = Row::new();
                if witness {
                    for i in 0..self.vars.len() {
                        writeln!(self.input, "(eval v{i} :completion true)").map_err(failure)?;
                        let raw = self.reply()?;
                        let num = if let Some(v) =
                            raw.strip_prefix("(- ").and_then(|v| v.strip_suffix(')'))
                        {
                            format!("-{v}")
                        } else {
                            raw
                        };
                        row.insert(self.vars[i].clone(), num.parse().map_err(failure)?);
                    }
                }
                Some(row)
            }
            other => return Err(failure(other)),
        };
        writeln!(self.input, "(pop)").map_err(failure)?;
        Ok(result)
    }
    pub fn feasible(&mut self, facts: &[String], label: &str) -> Result<()> {
        if self.check(facts, None, false)?.is_none() {
            return Err(Error::new("empty_domain", label));
        }
        Ok(())
    }
}
impl Drop for Solver {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
