//! Four disjoint writers per phase, alternating the order of the two policies.
//! Each block starts with a fresh barrier; the databases live across phases.
use super::*;

const PHASES: [&str; 4] = ["hot_a", "hot_b", "spread", "return_a"];
const MODES: [&str; 2] = ["auto", "adaptive"];
const BLOCKS: usize = 8;

fn requests(domain: &str, agent: i64, phase: usize) -> Vec<Request> {
    let mut stream = Vec::new();
    for cycle in 0..64 {
        let g = 1
            + agent
            + match phase {
                0 | 3 => 0,
                1 => 8,
                _ => 32 + ((cycle * 37) % 64) * AGENTS,
            };
        let k = 2_000_000 + phase as i64 * 10000 + agent * 1000 + cycle;
        let mut add = |a, v| stream.push((a, row(v), (domain == "saas").then_some(g)));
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
                add(
                    "submit",
                    json!({"key":k,"employee":g,"start":100,"end":102}),
                );
                add("approve", json!({"key":k,"reviewer":g+1}));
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
                add("correctDate", json!({"key":g,"day":2-cycle%2}));
            }
            "logistics" => {
                add("ship", json!({"key":k,"sku":g,"qty":1}));
                add("returnGoods", json!({"key":k,"sku":g}));
                add("purge", json!({"key":k}));
                // An independent SKU receives repeated idempotent capacity settings.
                add("resize", json!({"sku":g+320,"capacity":101+cycle/32}));
            }
            "saas" => {
                add("upload", json!({"key":k,"folder":g,"title":100,"size":2}));
                add("rename", json!({"key":k,"title":101}));
                add("deleteFile", json!({"key":k}));
                add("resizePlan", json!({"key":g,"quota":501+cycle%2}));
            }
            _ => unreachable!(),
        }
    }
    stream
}

fn block(db: &Store, jobs: &[Vec<Request>], index: usize) -> Value {
    let barrier = Barrier::new(jobs.len() + 1);
    let (ns, results) = thread::scope(|scope| {
        let jobs: Vec<_> = jobs
            .iter()
            .map(|job| {
                let start = index * 32;
                let gate = &barrier;
                scope.spawn(move || {
                    let mut out = Vec::with_capacity(32);
                    gate.wait();
                    for (action, args, actor) in &job[start..start + 32] {
                        let (_, stats, ns) = db.run_profiled(action, args, *actor, None).unwrap();
                        out.push((stats, ns));
                    }
                    out
                })
            })
            .collect();
        let start = Instant::now();
        barrier.wait();
        let out: Vec<_> = jobs.into_iter().flat_map(|t| t.join().unwrap()).collect();
        (start.elapsed().as_nanos() as u64, out)
    });
    totals(ns, &results)
}

fn snapshot(db: &Store, path: &Path) -> Value {
    let (audit, facts, proofs) = db.measurements().unwrap();
    let p = db.proofs().unwrap();
    assert_eq!(p.revision, audit.revision);
    json!({"audit":audit,"facts_bytes":facts,"proof_bytes":proofs,
         "file_bytes":fs::metadata(path).unwrap().len(),"proofs":p})
}

fn experiment(dir: &Path, domain: &str, groups: i64, order: usize) -> Value {
    let paths = MODES.map(|name| dir.join(format!("{domain}-{name}.redb")));
    let mut stores = vec![];
    let mut initial = vec![];
    for (i, policy) in [ProofPolicy::Automatic, ProofPolicy::Adaptive]
        .into_iter()
        .enumerate()
    {
        let seed = opening(domain, groups, 8);
        let m = Model::compile(&source(domain)).unwrap();
        let start = Instant::now();
        let db = Store::create_with_policy(&paths[i], m, seed, policy).unwrap();
        let ns = start.elapsed().as_nanos() as u64;
        let mut s = snapshot(&db, &paths[i]);
        s["init_ns"] = json!(ns);
        println!(
            "{domain} {} loaded in {:.2}s, {} facts",
            MODES[i],
            ns as f64 / 1e9,
            s["proofs"]["certificates"]
        );
        initial.push(s);
        stores.push(db);
    }
    assert_eq!(initial[0]["audit"], initial[1]["audit"]);
    let mut phases = vec![];
    for (phase, name) in PHASES.iter().enumerate() {
        let jobs: Vec<_> = (0..AGENTS).map(|a| requests(domain, a, phase)).collect();
        let mut blocks = [vec![], vec![]];
        for i in 0..BLOCKS {
            let first = (order + phase + i) % 2;
            for j in [first, 1 - first] {
                blocks[j].push(block(&stores[j], &jobs, i));
            }
        }
        let snapshots = [
            snapshot(&stores[0], &paths[0]),
            snapshot(&stores[1], &paths[1]),
        ];
        assert_eq!(snapshots[0]["audit"], snapshots[1]["audit"]);
        assert_eq!(snapshots[0]["audit"]["revision"], 1 + (phase + 1) * 1024);
        println!(
            "{domain} {name} checked, active keys {}",
            snapshots[1]["proofs"]["certificates"]
        );
        phases.push(json!({"name":name,"blocks":blocks,"end":snapshots}));
    }
    drop(stores);
    let mut opened = vec![];
    for (i, path) in paths.iter().enumerate() {
        let out = worker(path, true, domain).output().unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        let file = path.with_extension("json");
        let s: Value = serde_json::from_slice(&fs::read(&file).unwrap()).unwrap();
        let last = &phases.last().unwrap()["end"][i];
        for field in ["revision", "sha256", "references", "rows"] {
            assert_eq!(last["audit"][field], s["audit"][field]);
        }
        let mut expected = last["proofs"].clone();
        expected["status"] = json!("reused");
        assert_eq!(expected, s["proofs"]);
        opened.push(s);
        fs::remove_file(file).unwrap();
        fs::remove_file(path).unwrap();
    }
    assert_eq!(opened[0]["audit"], opened[1]["audit"]);
    json!({"domain":domain,"agents":AGENTS,"groups":groups,"members":8,"modes":MODES,
        "initial":initial,"phases":phases,"opened":opened,"order":order})
}

#[test]
#[ignore = "run via bench_keys.py"]
fn scale() {
    let Some(dir) = env::var_os("VDB_KEYS_DIR") else {
        return;
    };
    let dir = Path::new(&dir);
    let groups = if env::var_os("VDB_KEYS_SMOKE").is_some() {
        640
    } else {
        125_000
    };
    for (i, d) in DOMAINS.iter().enumerate() {
        if env::var("VDB_KEYS_DOMAIN").is_ok_and(|only| only != *d) {
            continue;
        }
        let result = experiment(dir, d, groups, i % 2);
        fs::write(
            dir.join(format!("{d}.json")),
            serde_json::to_vec(&result).unwrap(),
        )
        .unwrap();
        println!("verified {d}, {} initial child rows", groups * 8)
    }
}

#[test]
#[ignore = "controlled process kills, run via bench_keys.py"]
fn recovery() {
    let Some(dir) = env::var_os("VDB_KEYS_DIR") else {
        return;
    };
    let dir = Path::new(&dir);
    let mut trials = Vec::new();
    for d in DOMAINS {
        let path = dir.join(format!("{d}-crash.redb"));
        let db = Store::create_with_policy(
            &path,
            Model::compile(&source(d)).unwrap(),
            opening(d, 640, 8),
            ProofPolicy::Adaptive,
        )
        .unwrap();
        // Warm the four groups used by the crash worker, including projections.
        let streams: Vec<_> = (0..AGENTS).map(|i| requests(d, i, 0)).collect();
        for b in 0..2 {
            block(&db, &streams, b);
        }
        let before = db.audit().unwrap();
        let count = db.proofs().unwrap().certificates;
        assert!(count > 0);
        drop(db);
        for phase in [1, 2] {
            let mut c = crash(&path, d, phase);
            if phase == 1 {
                assert_eq!(c["audit"], serde_json::to_value(&before).unwrap());
            } else {
                assert_eq!(c["audit"]["revision"], before.revision + 1);
            }
            c["initial_certificates"] = json!(count);
            trials.push(c);
        }
        fs::remove_file(path).unwrap();
    }
    fs::write(
        dir.join("crashes.json"),
        serde_json::to_vec(&trials).unwrap(),
    )
    .unwrap();
}
