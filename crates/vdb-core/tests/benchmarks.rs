//! Process-level benchmarks for the same CLI installed by Cargo.
#[path = "../benchmarks/run.rs"]
mod run;

use run::Run;
use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, ChildStdout, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

const VDB: &str = env!("CARGO_BIN_EXE_vdb");

fn init(file: &Path, schema: &str) {
    let status = Command::new(VDB)
        .arg("init")
        .arg(file)
        .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join(schema))
        .stdout(Stdio::null())
        .status()
        .unwrap();
    assert!(status.success());
}

struct Cli {
    child: Child,
    output: BufReader<ChildStdout>,
}

fn decode(line: &[u8]) -> Value {
    let mut reply: Value = serde_json::from_slice(line).unwrap();
    assert_eq!(reply["ok"], true, "{reply}");
    reply["value"].take()
}

impl Cli {
    fn open(file: &Path) -> Self {
        let mut child = Command::new(VDB)
            .arg("open")
            .arg(file)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let output = BufReader::new(child.stdout.take().unwrap());
        Self { child, output }
    }

    fn send(&mut self, data: &[u8]) {
        let input = self.child.stdin.as_mut().unwrap();
        input.write_all(data).unwrap();
        input.flush().unwrap();
    }

    fn exchange(&mut self, data: &[u8]) -> Vec<u8> {
        self.send(data);
        let mut line = vec![];
        assert!(
            self.output.read_until(b'\n', &mut line).unwrap() > 0,
            "vdb exited"
        );
        line
    }

    fn ask(&mut self, request: Value) -> Value {
        decode(&self.exchange(format!("{request}\n").as_bytes()))
    }

    fn finish(mut self) {
        drop(self.child.stdin.take());
        assert!(self.child.wait().unwrap().success());
    }

    fn kill(mut self) {
        self.child.kill().unwrap();
        assert!(!self.child.wait().unwrap().success());
    }
}

fn account(id: usize) -> Value {
    json!({"id":id, "balance":100000 + id*3, "held":id%41})
}

fn trial(file: &Path, name: &str, seed: usize, requests: usize, batch: usize) -> Value {
    init(file, "tests/fixtures/accounts.json");
    let mut db = Cli::open(file);
    let mut rows: Vec<_> = (1..=seed).map(account).collect();
    assert_eq!(db.ask(json!({"op":"describe"}))["revision"], 0);
    if seed > 0 {
        db.ask(json!({"op":"ingest","table":"accounts","rows":rows}));
    }

    let key = |j: usize| 1 + (j * 3137) % seed;
    let mut inputs = Vec::new();
    for j in 0..requests {
        let request = match name {
            "records" => json!({"op":"records","table":"accounts"}),
            "get" => json!({"op":"get","table":"accounts","key":key(j)}),
            "update" => {
                let old = &mut rows[key(j) - 1]["balance"];
                *old = json!(old.as_u64().unwrap() + 1);
                json!({"op":"txn","changes":[{"op":"update","table":"accounts","key":key(j),"add":{"balance":1}}]})
            }
            _ => {
                let start = rows.len();
                rows.extend((1..=batch).map(|i| account(start + i)));
                json!({"op":"ingest","table":"accounts","rows":&rows[start..]})
            }
        };
        inputs.push(format!("{request}\n"));
    }

    // Only the single-outstanding-request exchanges are timed.
    let start = Instant::now();
    let responses: Vec<_> = inputs.iter().map(|s| db.exchange(s.as_bytes())).collect();
    let ns = start.elapsed().as_nanos() as u64;
    let expected = Value::Array(rows);
    for (j, line) in responses.iter().enumerate() {
        let response = decode(line);
        match name {
            "records" => assert_eq!(response, expected),
            "get" => assert_eq!(response["row"], expected[key(j) - 1]),
            "update" => assert_eq!(response["writes"], 1),
            _ => assert_eq!(response["rows"], batch),
        }
    }
    let revision = usize::from(seed > 0)
        + if matches!(name, "records" | "get") {
            0
        } else {
            requests
        };
    let audit = db.ask(json!({"op":"audit"}));
    assert_eq!(audit["revision"], revision);
    assert_eq!(db.ask(json!({"op":"records","table":"accounts"})), expected);
    db.finish();
    let bytes = fs::metadata(file).unwrap().len();
    let start = Instant::now();
    let mut reopened = Cli::open(file);
    assert_eq!(reopened.ask(json!({"op":"describe"}))["revision"], revision);
    let reopen_ns = start.elapsed().as_nanos() as u64;
    assert_eq!(
        reopened.ask(json!({"op":"records","table":"accounts"})),
        expected
    );
    assert_eq!(reopened.ask(json!({"op":"audit"})), audit);
    reopened.finish();
    fs::remove_file(file).unwrap();
    json!({"workload":name,"seed":seed,"requests":requests,"batch":batch,"ns":ns,
        "rows_per_second":(requests*batch) as f64*1e9/ns as f64,
        "bytes":bytes,"reopen_ns":reopen_ns,"audit":audit})
}

#[test]
#[ignore = "measure CLI request and restart costs"]
fn bench_core() {
    let run = Run::start("core");
    let mut samples = Vec::new();
    for (name, seed, requests, batch) in [
        ("single", 0, 200, 1),
        ("append", 5000, 100, 1),
        ("batch", 0, 100, 100),
        ("bulk", 0, 1, 10000),
        ("update", 5000, 100, 1),
        ("get", 5000, 500, 1),
        ("records", 10000, 10, 10000),
    ] {
        let mut expected = None;
        for _ in 0..if run.full { 5 } else { 1 } {
            let result = trial(&run.dir.join("accounts.redb"), name, seed, requests, batch);
            assert_eq!(
                expected.get_or_insert(result["audit"].clone()),
                &result["audit"]
            );
            println!(
                "{name}: {:.0} rows/s",
                result["rows_per_second"].as_f64().unwrap()
            );
            samples.push(result);
        }
    }
    fs::write(
        run.dir.join("samples.json"),
        serde_json::to_vec_pretty(&samples).unwrap(),
    )
    .unwrap();
}

#[path = "../benchmarks/recovery.rs"]
mod recovery;
