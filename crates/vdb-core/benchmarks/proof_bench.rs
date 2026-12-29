//! Matched workloads on a single redb writer shared by independent agents.
//! Child processes measure reopening and exercise two deterministic kill points.
use super::*;
use crate::Row;
use serde_json::{Value, json};
use std::{
    env, fs,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        Barrier,
        atomic::{AtomicU8, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

const AGENTS: i64 = 4;
fn settings(full: bool) -> (usize, &'static [(i64, i64)]) {
    if full {
        (6, &[(4, 2), (64, 12), (128, 24)])
    } else {
        (1, &[(64, 12)])
    }
}
const DOMAINS: [&str; 5] = ["reservation", "hr", "health", "logistics", "saas"];
static STOP: AtomicU8 = AtomicU8::new(0);

pub(super) fn stop_at(point: u8) {
    if STOP.load(Ordering::Relaxed) == point {
        let marker = env::var_os("PROOF_READY").unwrap();
        fs::write(marker, thread::current().name().unwrap()).unwrap();
        loop {
            thread::park()
        }
    }
}
fn source(domain: &str) -> String {
    fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join(format!("../../examples/domains/{domain}.json")),
    )
    .unwrap()
}
fn row(v: Value) -> Row {
    serde_json::from_value(v).unwrap()
}
fn opening(domain: &str, groups: i64, per: i64) -> Seed {
    let mut seed = Seed::new();
    let mut add = |name: &str, v| seed.entry(name.into()).or_default().push(row(v));
    for g in 1..=groups {
        match domain {
            "reservation" => add("Room", json!({"id":g,"seats":12})),
            "hr" => add("Employee", json!({"id":g,"quota":200})),
            "health" => {
                add("Patient", json!({"id":g}));
                add("Visit", json!({"id":g,"patient":g,"day":1}))
            }
            "logistics" => add(
                "Stock",
                json!({"id":g,"initial":100,"available":100-per,"outbound":per,"capacity":100}),
            ),
            "saas" => {
                add("Tenant", json!({"id":g,"quota":500}));
                add("Folder", json!({"id":g,"tenant":g}))
            }
            _ => unreachable!(),
        }
        for j in 1..=per {
            let id = (g - 1) * per + j;
            match domain {
                "reservation" => add(
                    "Booking",
                    json!({"id":id,"room":g,"guest":g,"party":1,"start":j*5,"end":j*5+3,"active":1}),
                ),
                "hr" => add(
                    "Leave",
                    json!({"id":id,"employee":g,"start":j,"end":j+1,"status":1,"days":1}),
                ),
                "health" => add(
                    "Prescription",
                    json!({"id":id,"visit":g,"patient":g,"drug":j,"start":3,"end":5,"active":1}),
                ),
                "logistics" => add("Shipment", json!({"id":id,"sku":g,"qty":1,"active":1})),
                "saas" => add(
                    "Document",
                    json!({"id":id,"folder":g,"tenant":g,"title":j,"size":1}),
                ),
                _ => unreachable!(),
            }
        }
    }
    seed
}
pub(super) type Request = (&'static str, Row, Caller);

// Build synthetic host sessions before starting the timed work. Permissions are
// enforced on every request, including the comparison and crash-replay paths.
pub(super) fn request(
    domain: &str,
    action: &'static str,
    args: Value,
    group: i64,
    reviewer: i64,
) -> Request {
    let role = match (domain, action) {
        ("reservation", "reserve" | "reschedule" | "cancel") => "bookingAgent",
        ("reservation", "purge") => "venueAdmin",
        ("hr", "submit" | "withdraw") => "employee",
        ("hr", "approve") => "manager",
        ("hr", "purge") => "hrAdmin",
        ("health", "prescribe" | "extend" | "stop") => "clinician",
        ("health", "correctDate") => "registrar",
        ("logistics", "ship" | "returnGoods") => "shipping",
        ("logistics", "purge" | "resize") => "warehouseAdmin",
        ("saas", "upload" | "rename" | "deleteFile") => "editor",
        ("saas", "resizePlan") => "tenantAdmin",
        _ => panic!("unexpected benchmark action {domain}.{action}"),
    };
    let caller = Caller {
        id: if action == "approve" { reviewer } else { group },
        role: role.into(),
        tenant: (domain == "saas").then_some(group),
    };
    (action, row(args), caller)
}

fn workload(domain: &str, agent: i64, groups: i64, start: i64) -> Vec<Request> {
    let mut ops = vec![];
    for j in 0..32 {
        let g = (agent + j * AGENTS) % groups + 1;
        let k = start + agent * 100 + j;
        let mut add = |a, v| ops.push(request(domain, a, v, g, g % groups + 1));
        match domain {
            "reservation" => {
                add(
                    "reserve",
                    json!({"key":k,"room":g,"guest":g,"party":2,"start":400,"end":410}),
                );
                add("reschedule", json!({"key":k,"start":420}));
                add("cancel", json!({"key":k}));
                add("purge", json!({"key":k}));
            }
            "hr" => {
                add("submit", json!({"key":k,"start":100,"end":102}));
                add("approve", json!({"key":k}));
                add("withdraw", json!({"key":k}));
                add("purge", json!({"key":k}));
            }
            "health" => {
                add(
                    "prescribe",
                    json!({"key":k,"visit":g,"drug":70,"start":20,"end":22}),
                );
                add("extend", json!({"key":k,"end":24}));
                add("stop", json!({"key":k}));
                add(
                    "correctDate",
                    json!({"key":g,"day":2-(j/(groups/AGENTS))%2}),
                );
            }
            "logistics" => {
                add("ship", json!({"key":k,"sku":g,"qty":1}));
                add("returnGoods", json!({"key":k,"sku":g}));
                add("purge", json!({"key":k}));
                add(
                    "resize",
                    json!({"sku":g,"capacity":101+(j/(groups/AGENTS))%2}),
                );
            }
            "saas" => {
                add("upload", json!({"key":k,"folder":g,"title":100,"size":2}));
                add("rename", json!({"key":k,"title":101}));
                add("deleteFile", json!({"key":k}));
                add(
                    "resizePlan",
                    json!({"key":g,"quota":501+(j/(groups/AGENTS))%2}),
                );
            }
            _ => unreachable!(),
        }
    }
    ops
}

fn concurrent(db: &Store, domain: &str, groups: i64) -> Value {
    let jobs: Vec<_> = (0..AGENTS)
        .map(|i| workload(domain, i, groups, 10000))
        .collect();
    let barrier = Barrier::new(AGENTS as usize + 1);
    let (wall, results) = thread::scope(|scope| {
        let threads: Vec<_> = jobs
            .iter()
            .map(|requests| {
                let barrier = &barrier;
                scope.spawn(move || {
                    barrier.wait();
                    let mut results = Vec::with_capacity(requests.len());
                    for (name, args, caller) in requests {
                        let (_, stats, ns) = db
                            .run_profiled(name, args, Context::Authenticated(caller), None)
                            .unwrap();
                        results.push((stats, ns))
                    }
                    results
                })
            })
            .collect();
        let start = Instant::now();
        barrier.wait();
        let all: Vec<_> = threads
            .into_iter()
            .flat_map(|t| t.join().unwrap())
            .collect();
        (start.elapsed().as_nanos() as u64, all)
    });
    totals(wall, &results)
}

fn totals(wall: u64, results: &[(ProofStats, u64)]) -> Value {
    let sum = |f: fn(&ProofStats) -> u64| results.iter().map(|(s, _)| f(s)).sum::<u64>();
    for (s, _) in results {
        assert_eq!(s.previous, s.retained + s.refreshed + s.removed)
    }
    json!({"wall_ns":wall,"operations":results.len(),"verify_ns":results.iter().map(|r|r.1).sum::<u64>(),
        "derived_previous":sum(|s|s.derived_previous),"derived_retained":sum(|s|s.derived_retained),
        "previous":sum(|s|s.previous),"retained":sum(|s|s.retained),
        "refreshed":sum(|s|s.refreshed),"created":sum(|s|s.created),"removed":sum(|s|s.removed),
        "candidate_rows":sum(|s|s.candidate_rows),"aggregate_reads":sum(|s|s.aggregate_reads),
        "key_hits":sum(|s|s.key_hits),"key_misses":sum(|s|s.key_misses),
        "expired":sum(|s|s.expired),"reconstructed_rows":sum(|s|s.reconstructed_rows),
        "residual_checks":sum(|s|s.residual_checks),"static_updates":sum(|s|s.static_updates)})
}

fn worker(file: &Path, graph: bool, domain: &str) -> Command {
    let mut command = Command::new(env::current_exe().unwrap());
    command
        .args(["--ignored", "--exact", "vdl::proof_bench::worker_entry"])
        .env("PROOF_FILE", file)
        .env("PROOF_DOMAIN", domain)
        .env("PROOF_MODE", if graph { "reuse" } else { "baseline" });
    command
}

#[test]
#[ignore = "spawned by experiment"]
fn worker_entry() {
    let Some(path) = env::var_os("PROOF_FILE") else {
        return;
    };
    let path = PathBuf::from(path);
    let domain = env::var("PROOF_DOMAIN").unwrap();
    let enabled = env::var("PROOF_MODE").unwrap() == "reuse";
    let start = Instant::now();
    let db = Store::open_mode(&path, enabled).unwrap();
    let open_ns = start.elapsed().as_nanos() as u64;
    if let Ok(phase) = env::var("PROOF_STOP") {
        STOP.store(phase.parse().unwrap(), Ordering::Relaxed);
        let barrier = Barrier::new(AGENTS as usize);
        thread::scope(|scope| {
            for i in 0..AGENTS {
                let (db, barrier) = (&db, &barrier);
                let (a, args, caller) = workload(&domain, i, 64, 50000).remove(0);
                thread::Builder::new()
                    .name(i.to_string())
                    .spawn_scoped(scope, move || {
                        barrier.wait();
                        db.run_as(a, &args, &caller, None).unwrap();
                    })
                    .unwrap();
            }
        });
        unreachable!()
    }
    let audit = db.audit().unwrap();
    let proofs = if enabled {
        let info = db.proofs().unwrap();
        assert_eq!(info.status, "reused");
        Some(info)
    } else {
        None
    };
    fs::write(
        path.with_extension("json"),
        serde_json::to_vec(&json!({"open_ns":open_ns,"audit":audit,"proofs":proofs})).unwrap(),
    )
    .unwrap();
}

fn crash(path: &Path, domain: &str, phase: u8) -> Value {
    let file = path.with_extension("kill");
    let marker = path.with_extension("ready");
    fs::copy(path, &file).unwrap();
    let mut child = worker(&file, true, domain)
        .env("PROOF_STOP", phase.to_string())
        .env("PROOF_READY", &marker)
        .stdout(Stdio::null())
        .spawn()
        .unwrap();
    let start = Instant::now();
    let agent = loop {
        if let Ok(text) = fs::read_to_string(&marker)
            && let Ok(i) = text.parse::<i64>()
        {
            break i;
        }
        assert!(
            child.try_wait().unwrap().is_none(),
            "crash worker died early"
        );
        if start.elapsed() > Duration::from_secs(30) {
            child.kill().unwrap();
            child.wait().unwrap();
            panic!("crash worker timed out")
        }
        thread::sleep(Duration::from_millis(2));
    };
    child.kill().unwrap();
    assert!(!child.wait().unwrap().success());
    let recovered = Store::open(&file).unwrap();
    assert_eq!(recovered.proofs().unwrap().status, "reused");
    let audit = recovered.audit().unwrap();
    // Recompute without proof reuse on a separate copy.
    let expected = path.with_extension("expected");
    fs::copy(path, &expected).unwrap();
    let oracle = Store::open_mode(&expected, false).unwrap();
    if phase == 2 {
        let (name, args, caller) = workload(domain, agent, 64, 50000).remove(0);
        oracle.run_as(name, &args, &caller, None).unwrap();
    }
    assert_eq!(audit, oracle.audit().unwrap());
    drop(oracle);
    drop(recovered);
    for f in [marker, file, expected] {
        fs::remove_file(f).unwrap()
    }
    json!({"domain":domain,"phase":if phase==1{"staged"}else{"committed"},"agent":agent,"audit":audit})
}

#[test]
#[ignore = "compare proof persistence with recomputation"]
fn bench_proofs() {
    let run = run::Run::start("proofs");
    let (rounds, sizes) = settings(run.full);
    let dir = run.dir;
    let mut samples = vec![];
    let mut crashes = vec![];
    for domain in DOMAINS {
        let text = source(domain);
        for &(groups, per) in sizes {
            let seed = opening(domain, groups, per);
            let mut expected = None;
            for round in 0..rounds {
                for enabled in [round % 2 == 0, round % 2 != 0] {
                    let file = dir.join("db.redb");
                    let m = Model::compile(&text).unwrap();
                    let db = Store::create_mode(&file, m, seed.clone(), enabled).unwrap();
                    let run = concurrent(&db, domain, groups);
                    drop(db);
                    let bytes = fs::metadata(&file).unwrap().len();
                    let out = worker(&file, enabled, domain).output().unwrap();
                    assert!(
                        out.status.success(),
                        "{} {}",
                        String::from_utf8_lossy(&out.stdout),
                        String::from_utf8_lossy(&out.stderr)
                    );
                    let result: Value =
                        serde_json::from_slice(&fs::read(file.with_extension("json")).unwrap())
                            .unwrap();
                    let audit = &result["audit"];
                    assert_eq!(audit["revision"], 513);
                    assert_eq!(&*expected.get_or_insert(audit.clone()), audit);
                    if round == 0 && enabled && groups == 64 {
                        for phase in [1, 2] {
                            crashes.push(crash(&file, domain, phase))
                        }
                    }
                    samples.push(json!({"domain":domain,"groups":groups,"per_group":per,"round":round+1,
                        "mode":if enabled{"reuse"}else{"baseline"},"bytes":bytes,"run":run,"restart":result}));
                    fs::remove_file(file).unwrap();
                }
            }
            println!("{domain}, {groups} groups validated");
        }
    }
    assert_eq!(crashes.len(), 2 * DOMAINS.len());
    fs::write(
        dir.join("measured.json"),
        serde_json::to_vec(
            &json!({"threads":AGENTS,"rounds":rounds,"samples":samples,"crashes":crashes}),
        )
        .unwrap(),
    )
    .unwrap()
}

// Same generated request streams as the previous benchmark. Interleave the
// three stores in blocks so they share periods of low/high disk latency.
const ORDERS: [[usize; 3]; 6] = [
    [0, 1, 2],
    [2, 1, 0],
    [1, 2, 0],
    [0, 2, 1],
    [2, 0, 1],
    [1, 0, 2],
];
const MODES: [&str; 3] = ["none", "all", "auto"];
fn matched(dbs: &[Store], domain: &str, groups: i64, round: usize) -> Vec<Value> {
    let jobs: Vec<_> = (0..AGENTS)
        .map(|i| workload(domain, i, groups, 10000))
        .collect();
    let mut runs = vec![Vec::new(); 3];
    let mut times = [0; 3];
    for (block, start) in (0..128).step_by(8).enumerate() {
        for index in ORDERS[(round + block) % ORDERS.len()] {
            let db = &dbs[index];
            let barrier = Barrier::new(AGENTS as usize + 1);
            thread::scope(|scope| {
                let gate = &barrier;
                let threads: Vec<_> = jobs
                    .iter()
                    .map(|requests| {
                        scope.spawn(move || {
                            let mut local = Vec::with_capacity(8);
                            gate.wait();
                            for (name, args, caller) in &requests[start..start + 8] {
                                let (_, stats, ns) = db
                                    .run_profiled(name, args, Context::Authenticated(caller), None)
                                    .unwrap();
                                local.push((stats, ns))
                            }
                            local
                        })
                    })
                    .collect();
                let clock = Instant::now();
                barrier.wait();
                for t in threads {
                    runs[index].extend(t.join().unwrap())
                }
                times[index] += clock.elapsed().as_nanos() as u64;
            });
        }
    }
    (0..3).map(|i| totals(times[i], &runs[i])).collect()
}

#[test]
#[ignore = "compare three proof policies"]
fn bench_retention() {
    let run = run::Run::start("retention");
    let (rounds, sizes) = settings(run.full);
    let dir = run.dir;
    let mut samples = vec![];
    let mut crashes = vec![];
    for &(groups, per) in sizes {
        for domain in DOMAINS {
            let text = source(domain);
            let seed = opening(domain, groups, per);
            let mut expected = None;
            for round in 0..rounds {
                let files = MODES.map(|m| dir.join(format!("{m}.redb")));
                let mut stores = vec![];
                for i in ORDERS[round % 6] {
                    let m = Model::compile(&text).unwrap();
                    let db = if i == 2 {
                        Store::create(&files[i], m, seed.clone())
                    } else {
                        Store::create_mode(&files[i], m, seed.clone(), i == 1)
                    }
                    .unwrap();
                    stores.push((i, db));
                }
                stores.sort_by_key(|(i, _)| *i);
                let stores: Vec<_> = stores.into_iter().map(|(_, db)| db).collect();
                let initial = stores[2].proofs().unwrap();
                let runs = matched(&stores, domain, groups, round);
                let last = stores[2].proofs().unwrap();
                drop(stores);
                for i in ORDERS[round % 6] {
                    let file = &files[i];
                    let bytes = fs::metadata(file).unwrap().len();
                    let out = worker(file, i != 0, domain).output().unwrap();
                    assert!(
                        out.status.success(),
                        "{} {}",
                        String::from_utf8_lossy(&out.stdout),
                        String::from_utf8_lossy(&out.stderr)
                    );
                    let result: Value =
                        serde_json::from_slice(&fs::read(file.with_extension("json")).unwrap())
                            .unwrap();
                    let audit = &result["audit"];
                    assert_eq!(audit["revision"], 513);
                    assert_eq!(&*expected.get_or_insert(audit.clone()), audit);
                    if i == 2 {
                        let mut before = serde_json::to_value(&last).unwrap();
                        before["status"] = json!("reused");
                        assert_eq!(before, result["proofs"]);
                        if round == 0 && groups == 64 {
                            for phase in [1, 2] {
                                crashes.push(crash(file, domain, phase))
                            }
                        }
                    }
                    samples.push(
                        json!({"domain":domain,"groups":groups,"per_group":per,"round":round+1,
                        "mode":MODES[i],"bytes":bytes,"run":runs[i],"restart":result,
                        "initial":if i==2{initial.selection.as_ref()}else{None}}),
                    );
                    fs::remove_file(file).unwrap();
                }
            }
            println!("validated {domain}, {} rows", groups * per);
            fs::write(
                dir.join("measured.json"),
                serde_json::to_vec(
                    &json!({"threads":AGENTS,"rounds":rounds,"samples":samples,"crashes":crashes}),
                )
                .unwrap(),
            )
            .unwrap();
        }
    }
    assert_eq!(crashes.len(), 2 * DOMAINS.len());
}

#[path = "keys.rs"]
mod keys;
