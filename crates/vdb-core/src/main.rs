//! Standalone JSON Lines client. Each reply is flushed after the underlying operation.
#![forbid(unsafe_code)]
use serde::{Deserialize, Serialize, Serializer, ser::SerializeSeq};
use serde_json::json;
use std::env;
use std::io::{self, BufRead, Write};
use vdb_core::vdl::{Model, ProofPolicy, Store};
use vdb_core::{Core, Error, Mutation, Result, Row, Transaction, parse};

const USAGE: &str = "vdb init FILE SCHEMA.json | vdb open FILE | vdb audit FILE
vdb compile MODEL.json | vdb vdl-init FILE MODEL.json SEED.json [--all-proofs | --adaptive-proofs]
vdb vdl-open FILE [--actor ID] | vdb vdl-audit FILE | vdb vdl-proofs FILE [RULE GROUP]
vdl-open accepts JSON Lines with op = run, read, or explain.
open accepts JSON Lines on stdin. Commands: describe, get, records, scan, ingest,
txn, begin, stage, commit, rollback, audit. EOF abandons any uncommitted writes.";

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Request {
    Describe {},
    Audit {},
    Get {
        table: String,
        key: i64,
    },
    Records {
        table: String,
    },
    Scan {
        table: String,
        from: i64,
        through: i64,
        limit: usize,
    },
    Ingest {
        table: String,
        rows: Vec<Row>,
        expected_revision: Option<u64>,
    },
    Txn {
        changes: Vec<Mutation>,
        expected_revision: Option<u64>,
    },
    Begin {
        expected_revision: Option<u64>,
    },
    Stage {
        changes: Vec<Mutation>,
    },
    Commit {},
    Rollback {},
}

fn state_error() -> Error {
    Error::new("transaction", "invalid transaction state")
}

struct Fields<'a>(&'a [String], &'a [i64]);

impl Serialize for Fields<'_> {
    fn serialize<S: Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
        s.collect_map(self.0.iter().zip(self.1))
    }
}

fn output_error(e: serde_json::Error) -> Error {
    Error::new("output", e)
}

// Buffer one complete reply so a failed read cannot produce a partial JSON line.
// Serialize directly from the snapshot rather than materializing JSON trees.
fn range_reply(core: &Core, table: &str, bounds: Option<(i64, i64, usize)>) -> Result<Vec<u8>> {
    let view = core.snapshot()?;
    let mut out = br#"{"ok":true,"value":"#.to_vec();
    if bounds.is_some() {
        write!(&mut out, "{{\"revision\":{},\"rows\":", view.revision())
            .map_err(|e| Error::new("output", e))?;
    }
    let (from, through, limit) = bounds.unwrap_or((i64::MIN, i64::MAX, usize::MAX));
    let mut encoder = serde_json::Serializer::new(&mut out);
    let mut seq = encoder.serialize_seq(None).map_err(output_error)?;
    view.visit(table, from, through, limit, |names, values| {
        seq.serialize_element(&Fields(names, values))
            .map_err(output_error)
    })?;
    seq.end().map_err(output_error)?;
    if bounds.is_some() {
        out.push(b'}');
    }
    out.push(b'}');
    Ok(out)
}

fn reply(value: impl Serialize) -> Result<Vec<u8>> {
    #[derive(Serialize)]
    struct Reply<T> {
        ok: bool,
        value: T,
    }
    serde_json::to_vec(&Reply { ok: true, value }).map_err(output_error)
}

fn execute<'a>(
    core: &'a Core,
    pending: &mut Option<Transaction<'a>>,
    line: &str,
) -> Result<Vec<u8>> {
    let req = parse::<Request>(line)?;
    match req {
        Request::Describe {} => {
            reply(json!({"revision":core.snapshot()?.revision(),"schema":core.schema()}))
        }
        Request::Audit {} => reply(json!(core.snapshot()?.audit()?)),
        Request::Get { table, key } => {
            let view = core.snapshot()?;
            reply(json!({"revision":view.revision(),"row":view.get(&table,key)?}))
        }
        Request::Records { table } => range_reply(core, &table, None),
        Request::Scan {
            table,
            from,
            through,
            limit,
        } => range_reply(core, &table, Some((from, through, limit))),
        Request::Stage { changes } => {
            let n = pending.as_mut().ok_or_else(state_error)?.stage(changes)?;
            reply(json!({"staged":n}))
        }
        Request::Commit {} => reply(json!(pending.take().ok_or_else(state_error)?.commit()?)),
        Request::Rollback {} => {
            pending.take().ok_or_else(state_error)?.rollback()?;
            reply(json!({"status":"rolled_back"}))
        }
        _ if pending.is_some() => Err(state_error()),
        Request::Begin { expected_revision } => {
            *pending = Some(core.begin(expected_revision)?);
            reply(json!({"status":"begun"}))
        }
        Request::Ingest {
            table,
            rows,
            expected_revision,
        } => {
            let changes = rows.into_iter().map(|row| Mutation::Insert {
                table: table.clone(),
                row,
            });
            let receipt = core.apply(changes, expected_revision)?;
            reply(json!({"revision":receipt.revision,"rows":receipt.writes}))
        }
        Request::Txn {
            changes,
            expected_revision,
        } => reply(json!(core.apply(changes, expected_revision)?)),
    }
}

fn session(mut handle: impl FnMut(&str) -> Result<Vec<u8>>) -> Result<()> {
    let mut out = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let line = line.map_err(|e| Error::new("input", e))?;
        let reply = match handle(&line) {
            Ok(line) => line,
            Err(error) => {
                serde_json::to_vec(&json!({"ok":false,"error":error})).map_err(output_error)?
            }
        };
        out.write_all(&reply).map_err(|e| Error::new("output", e))?;
        out.write_all(b"\n")
            .and_then(|_| out.flush())
            .map_err(|e| Error::new("output", e))?;
    }
    Ok(())
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum VerifiedRequest {
    Run {
        action: String,
        args: Row,
        expected_revision: Option<u64>,
    },
    Read {
        table: String,
    },
    Explain {},
}
fn verified_session(db: Store, actor: Option<i64>) -> Result<()> {
    session(|line| match parse::<VerifiedRequest>(line)? {
        VerifiedRequest::Run {
            action,
            args,
            expected_revision,
        } => reply(db.run(&action, &args, actor, expected_revision)?),
        VerifiedRequest::Read { table } => reply(db.read(&table, actor)?),
        VerifiedRequest::Explain {} => reply(db.model().explain()),
    })
}

fn input(path: &str) -> Result<String> {
    std::fs::read_to_string(path).map_err(|e| Error::new("input", e))
}

fn run() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [cmd, file, path] if cmd == "init" => {
            let text = std::fs::read_to_string(path).map_err(|e| Error::new("input", e))?;
            let db = Core::create(file, parse(&text)?)?;
            println!("{}", json!({"ok":true,"value":db.snapshot()?.audit()?}));
        }
        [cmd, file] if cmd == "open" => {
            let core = Core::open(file)?;
            let mut pending = None;
            session(|line| {
                let result = execute(&core, &mut pending, line);
                if result.is_err() {
                    drop(pending.take());
                }
                result
            })?;
        }
        [cmd, path] if cmd == "compile" => {
            let model = Model::compile(&input(path)?)?;
            println!("{}", json!({"ok":true,"value":model.explain()}));
        }
        [cmd, file, path, seed, flags @ ..] if cmd == "vdl-init" => {
            let policy = match flags {
                [] => ProofPolicy::Automatic,
                [flag] if flag == "--all-proofs" => ProofPolicy::All,
                [flag] if flag == "--adaptive-proofs" => ProofPolicy::Adaptive,
                _ => return Err(Error::new("usage", USAGE)),
            };
            let model = Model::compile(&input(path)?)?;
            let db = Store::create_with_policy(file, model, parse(&input(seed)?)?, policy)?;
            println!("{}", json!({"ok":true,"value":db.audit()?}));
        }
        [cmd, file] if cmd == "vdl-open" => verified_session(Store::open(file)?, None)?,
        [cmd, file, flag, id] if cmd == "vdl-open" && flag == "--actor" => {
            let actor = id.parse().map_err(|e| Error::new("scope", e))?;
            verified_session(Store::open(file)?, Some(actor))?;
        }
        [cmd, file, rule, id] if cmd == "vdl-proofs" => {
            let group = id.parse().map_err(|e| Error::new("input", e))?;
            println!(
                "{}",
                json!({"ok":true,"value":Store::open(file)?.evidence(rule,group)?})
            );
        }
        [cmd, file] if cmd == "vdl-proofs" => println!(
            "{}",
            json!({"ok":true,"value":Store::open(file)?.proofs()?})
        ),
        [cmd, file] if cmd == "vdl-audit" => {
            println!("{}", json!({"ok":true,"value":Store::open(file)?.audit()?}))
        }
        [cmd, file] if cmd == "audit" => {
            println!(
                "{}",
                json!({"ok":true,"value":Core::open(file)?.snapshot()?.audit()?})
            );
        }
        [cmd] if cmd == "--help" || cmd == "-h" => println!("{USAGE}"),
        [cmd] if cmd == "--version" => println!("vdb {}", env!("CARGO_PKG_VERSION")),
        _ => return Err(Error::new("usage", USAGE)),
    }
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("{}", json!({"ok":false,"error":e}));
        std::process::exit(1);
    }
}
