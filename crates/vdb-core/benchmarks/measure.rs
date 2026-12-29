//! Test-only matched controls. No user-facing option to disable verification.
use super::*;
use crate::Row;
use serde_json::json;
use std::{fs, path::Path, time::Instant};

const BLOCK: i64 = 64;
const COUNT: usize = 768;
const DOMAINS: [&str; 5] = ["reservation", "hr", "health", "logistics", "saas"];
fn workload(domain: &str) -> Vec<(&'static str, Row)> {
    let mut requests = Vec::new();
    let mut add = |name, args| requests.push((name, serde_json::from_value(args).unwrap()));
    for offset in (0..COUNT as i64).step_by(BLOCK as usize) {
        for i in 1..=BLOCK {
            let k = offset + i;
            match domain {
                "reservation" => add(
                    "reserve",
                    json!({"key":k,"room":1,"guest":i,"party":2,"start":i*10,"end":i*10+5}),
                ),
                "hr" => add("submit", json!({"key":k,"employee":1,"start":i,"end":i+1})),
                "health" => add(
                    "prescribe",
                    json!({"key":k,"visit":10,"drug":k,"start":10,"end":12}),
                ),
                "logistics" => {
                    add("ship", json!({"key":k,"sku":1,"qty":1}));
                    add("returnGoods", json!({"key":k,"sku":1}));
                }
                "saas" => add("upload", json!({"key":k,"folder":10,"title":i,"size":1})),
                _ => unreachable!(),
            }
        }
        for i in 1..=BLOCK {
            let k = offset + i;
            match domain {
                "reservation" => {
                    add("reschedule", json!({"key":k,"start":i*10+1}));
                    add("cancel", json!({"key":k}));
                    add("purge", json!({"key":k}));
                }
                "hr" => {
                    add("approve", json!({"key":k,"reviewer":2}));
                    add("withdraw", json!({"key":k}));
                    add("purge", json!({"key":k}));
                }
                "health" => {
                    add("extend", json!({"key":k,"end":15}));
                    add("stop", json!({"key":k}));
                }
                "logistics" => add("purge", json!({"key":k})),
                "saas" => {
                    add("rename", json!({"key":k,"title":100+i}));
                    add("deleteFile", json!({"key":k}));
                }
                _ => unreachable!(),
            }
        }
    }
    requests.truncate(COUNT);
    requests
}

fn configure(m: &mut Model, mode: &str) {
    for plan in m.plans.values_mut() {
        match mode {
            "verified" => (),
            "off" => {
                plan.pre.clear();
                plan.residual.clear();
                for patch in plan.edits.values_mut() {
                    for (_, runtime) in patch.values_mut() {
                        *runtime = false
                    }
                }
            }
            "recheck" => {
                // Keep the same preconditions and revisit all affected data invariants,
                // even if the compiler already proved their preservation.
                plan.residual = m
                    .catalog
                    .rules
                    .iter()
                    .filter(|(_, r)| {
                        plan.edits.contains_key(&r.table) || plan.edits.contains_key(&r.other)
                    })
                    .map(|(k, _)| k.clone())
                    .collect()
            }
            _ => unreachable!(),
        }
    }
}

#[test]
#[ignore = "compare compiled checks with both controls"]
fn bench_vdl() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../examples/domains");
    let run = run::Run::start("vdl");
    let output = run.dir;
    let mut results = vec![];
    let modes = ["off", "verified", "recheck"];
    let orders = [
        [0, 1, 2],
        [2, 1, 0],
        [1, 2, 0],
        [0, 2, 1],
        [2, 0, 1],
        [1, 0, 2],
    ];
    for domain in DOMAINS {
        let read =
            |ext: &str| fs::read_to_string(root.join(format!("{domain}{ext}.json"))).unwrap();
        let source = read("");
        let seed: Seed = parse(&read(".seed")).unwrap();
        let actor = (domain == "saas").then_some(1);
        let mut requests = workload(domain);
        if !run.full {
            requests.truncate(256);
        }
        let mut expected = None;
        let rounds = if run.full { 2 * orders.len() } else { 1 };
        for round in 0..rounds {
            let mut databases = vec![];
            for i in orders[round % orders.len()] {
                let mode = modes[i];
                let path = output.join(format!("{domain}-{round}-{mode}.redb"));
                let mut model = Model::compile(&source).unwrap();
                configure(&mut model, mode);
                let db = Store::create_mode(&path, model, seed.clone(), false).unwrap();
                databases.push((i, path, db));
            }
            databases.sort_by_key(|v| v.0);
            // Interleave controls in small blocks to share fluctuations in disk
            // latency. Every block sees all six permutations over six trials.
            let mut nanos = [0u64; 3];
            for (block, chunk) in requests.chunks(8).enumerate() {
                for i in orders[(round + block) % orders.len()] {
                    let db = &databases[i].2;
                    let start = Instant::now();
                    for (name, args) in chunk {
                        db.run(name, args, actor, None).unwrap();
                    }
                    nanos[i] += start.elapsed().as_nanos() as u64;
                }
            }
            for (i, path, db) in databases {
                let audit = db.audit().unwrap();
                assert_eq!(audit.revision, 1 + requests.len() as u64);
                assert_eq!(expected.get_or_insert(audit.sha256.clone()), &audit.sha256);
                results.push(json!({"domain":domain,"round":round+1,"block_size":8,"mode":modes[i],
                    "operations":requests.len(),"ns":nanos[i],"sha256":audit.sha256,"revision":audit.revision}));
                drop(db);
                fs::remove_file(path).unwrap();
            }
        }
        println!("measured {domain}");
    }
    fs::write(
        output.join("samples.json"),
        serde_json::to_vec(&results).unwrap(),
    )
    .unwrap()
}
