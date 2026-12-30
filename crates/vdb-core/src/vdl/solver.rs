//! One short-lived Z3 process per model. User strings never become SMT identifiers.
use super::expr::Term;
use crate::{Error, Result, Row, Storage};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, BufWriter, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::{env, path::PathBuf};

#[derive(Serialize, Deserialize, Clone)]
pub(super) struct Query {
    // Bound to the exact query, symbol names, order, and witness request.
    digest: [u8; 32],
    answer: Option<Row>,
}

enum Mode {
    Live,
    Replay(std::vec::IntoIter<Query>),
    // Only a candidate can fall back to Z3 on a miss. Reopening the original
    // model requires an exact, ordered match with the entire transcript.
    Preflight(HashMap<[u8; 32], Option<Row>>),
}

pub(super) struct Solver {
    vars: Vec<String>,
    live: Option<Process>,
    mode: Mode,
    pub reused: usize,
    pub static_goals: usize,
    pub reused_static: usize,
    pub log: Vec<Query>,
}

struct Process {
    child: Child,
    input: BufWriter<ChildStdin>,
    output: BufReader<ChildStdout>,
}

fn failure(e: impl std::fmt::Display) -> Error {
    Error::new("unproved", e)
}

impl Process {
    pub fn new() -> Result<Self> {
        let path = env::var_os("VDB_Z3")
            .map(PathBuf::from)
            .or_else(|| {
                env::current_exe()
                    .ok()
                    .map(|p| p.with_file_name(format!("z3{}", env::consts::EXE_SUFFIX)))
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
        };
        writeln!(s.input, "(set-option :timeout 2000)\n(set-logic QF_LIA)").map_err(failure)?;
        Ok(s)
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
    fn solve(
        &mut self,
        vars: &[String],
        facts: &[String],
        goal: Option<&str>,
        witness: bool,
    ) -> Result<Option<Row>> {
        let w = &mut self.input;
        let mut emit = || -> std::io::Result<()> {
            writeln!(w, "(push)")?;
            for i in 0..vars.len() {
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
                    for (i, var) in vars.iter().enumerate() {
                        writeln!(self.input, "(eval v{i} :completion true)").map_err(failure)?;
                        let raw = self.reply()?;
                        let num = if let Some(v) =
                            raw.strip_prefix("(- ").and_then(|v| v.strip_suffix(')'))
                        {
                            format!("-{v}")
                        } else {
                            raw
                        };
                        row.insert(var.clone(), num.parse().map_err(failure)?);
                    }
                }
                Some(row)
            }
            other => return Err(failure(other)),
        };
        writeln!(self.input, "(pop)").map_err(failure)?;
        Ok(result)
    }
}

impl Solver {
    pub fn new(replay: Option<Vec<Query>>) -> Self {
        Self::with_mode(match replay {
            Some(queries) => Mode::Replay(queries.into_iter()),
            None => Mode::Live,
        })
    }
    pub fn preflight(saved: &[Query]) -> Self {
        let cache = saved.iter().map(|q| (q.digest, q.answer.clone())).collect();
        Self::with_mode(Mode::Preflight(cache))
    }
    fn with_mode(mode: Mode) -> Self {
        Self {
            vars: vec![],
            live: None,
            mode,
            reused: 0,
            static_goals: 0,
            reused_static: 0,
            log: vec![],
        }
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

    pub fn check(
        &mut self,
        facts: &[String],
        goal: Option<&str>,
        witness: bool,
    ) -> Result<Option<Row>> {
        let input = serde_json::to_vec(&(&self.vars, facts, goal, witness)).storage()?;
        let digest = Sha256::digest(input).into();
        // The key covers the ordered variables, every assumption, the goal
        // and the witness flag. Never use a rule name as a solver cache key.
        let cached = match &mut self.mode {
            Mode::Replay(queries) => Some(
                queries
                    .next()
                    .filter(|q| q.digest == digest)
                    .ok_or_else(|| Error::new("proof", "solver transcript mismatch"))?
                    .answer,
            ),
            Mode::Preflight(previous) => previous.get(&digest).cloned(),
            Mode::Live => None,
        };
        let reused = cached.is_some();
        let answer = match cached {
            Some(answer) => {
                self.reused += 1;
                answer
            }
            None => {
                let process = match self.live.as_mut() {
                    Some(process) => process,
                    None => self.live.insert(Process::new()?),
                };
                process.solve(&self.vars, facts, goal, witness)?
            }
        };
        // Only the primary goal in Proof::decide requests a counterexample.
        // Auxiliary feasibility and guard-minimization queries count separately.
        if witness && goal.is_some() && answer.is_none() {
            self.static_goals += 1;
            self.reused_static += usize::from(reused);
        }
        self.log.push(Query {
            digest,
            answer: answer.clone(),
        });
        Ok(answer)
    }
    pub fn finish(self) -> Result<Vec<Query>> {
        if matches!(&self.mode,Mode::Replay(q) if q.len()!=0) {
            return Err(Error::new("proof", "unused solver transcript"));
        }
        Ok(self.log)
    }
    pub fn feasible(&mut self, facts: &[String], label: &str) -> Result<()> {
        if self.check(facts, None, false)?.is_none() {
            return Err(Error::new("empty_domain", label));
        }
        Ok(())
    }
}
impl Drop for Process {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
