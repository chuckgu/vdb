use serde_json::{Value, json};
use std::{
    fs,
    path::PathBuf,
    sync::{
        Barrier,
        atomic::{AtomicUsize, Ordering},
    },
    thread,
};
use vdb_core::{
    Core, Row, parse,
    vdl::{Caller, Model, ProofPolicy, Seed, Store},
};

fn caller(role: &str, id: i64, tenant: Option<i64>) -> Caller {
    Caller {
        id,
        role: role.into(),
        tenant,
    }
}

struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../target/test-files");
        fs::create_dir_all(&dir).unwrap();
        Self(dir.join(format!(
            "vdl-{}-{}.redb",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        )))
    }
    fn create_all(&self, d: &str) -> Store {
        Store::create_with_policy(
            &self.0,
            Model::compile(&input(d)).unwrap(),
            seed(d),
            ProofPolicy::All,
        )
        .unwrap()
    }
    fn create(&self, d: &str) -> Store {
        Store::create(&self.0, Model::compile(&input(d)).unwrap(), seed(d)).unwrap()
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}
fn input(d: &str) -> String {
    fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(format!("../../examples/domains/{d}.json")),
    )
    .unwrap()
}
fn spec(d: &str) -> Value {
    parse(&input(d)).unwrap()
}
fn seed(d: &str) -> Seed {
    parse(&input(&format!("{d}.seed"))).unwrap()
}
fn row(v: Value) -> Row {
    serde_json::from_value(v).unwrap()
}

#[test]
fn five_domain_declarations() {
    let mut counts = [0; 4];
    for (d, n) in [
        ("reservation", 14),
        ("hr", 17),
        ("health", 13),
        ("logistics", 13),
        ("saas", 15),
    ] {
        let m = Model::compile(&input(d)).unwrap();
        let plans = m.explain();
        let mut proven = 0;
        for check in plans.values().flat_map(|p| &p.checks) {
            match (check.kind, check.stage) {
                ("range", "static") => counts[2] += 1,
                ("range", "runtime") => counts[3] += 1,
                (_, "static") => {
                    counts[0] += 1;
                    proven += 1
                }
                (_, "runtime") => counts[1] += 1,
                _ => unreachable!(),
            }
            assert_eq!(check.stage == "runtime", check.counterexample.is_some());
            assert_eq!(
                check.basis == Some("guarded"),
                !check.assumptions.is_empty()
            );
        }
        assert_eq!(proven, n);
        if d == "reservation" {
            let checks = &plans["reserve"].checks;
            assert_eq!(
                checks
                    .iter()
                    .find(|c| c.rule == "capacity")
                    .unwrap()
                    .assumptions,
                ["fitsRoom"]
            );
        }
    }
    assert_eq!(counts, [72, 45, 42, 6]);
}

#[test]
fn rejection_before_storage() {
    let mut m = spec("hr");
    m["actions"]["approve"]["require"]["never"] = json!("reviewer == Leave.employee");
    assert_eq!(
        Model::compile(&m.to_string()).err().unwrap().code,
        "empty_domain"
    );
    let mut m = spec("reservation");
    m["actions"]["reserve"]["write"]["Booking"]["insert"]["room"] = json!("guest");
    assert_eq!(Model::compile(&m.to_string()).err().unwrap().code, "unit");
    for bad in [
        "abs(start)",
        "unknown",
        "start * 2",
        "start) (check-sat)",
        "True",
        "start.__class__",
    ] {
        m["actions"]["reserve"]["write"]["Booking"]["insert"]["room"] = json!(bad);
        assert!(Model::compile(&m.to_string()).is_err())
    }
    let mut m = spec("logistics");
    m["actions"]["ship"]["write"]["Stock"]["update"]["available"] = json!("Stock.available + qty");
    let e = Model::compile(&m.to_string()).err().unwrap();
    assert_eq!(e.code, "unsafe_action");
    assert_eq!(e.condition.as_deref(), Some("exactDebit"));
    assert!(e.counterexample.unwrap()["qty"] >= 1);
    assert!(Model::compile(r#"{"version":1,"version":2}"#).is_err());
}
#[test]
fn invalid_seed_never_published() {
    let temp = Temp::new();
    let mut opening = seed("saas");
    opening.get_mut("Document").unwrap().push(row(
        json!({"id":1,"folder":20,"tenant":1,"title":3,"size":5}),
    ));
    let e = Store::create(&temp.0, Model::compile(&input("saas")).unwrap(), opening)
        .err()
        .unwrap();
    assert_eq!(e.condition.as_deref(), Some("sameOwner"));
    assert!(!temp.0.exists());
}

#[test]
fn sealed_file_actor_and_restart() {
    let t = Temp::new();
    let db = t.create("saas");
    let mut args = row(json!({"key":1,"folder":10,"title":7,"size":50}));
    assert_eq!(
        db.run_as("upload", &args, &caller("editor", 1, None), None)
            .unwrap_err()
            .code,
        "scope"
    );
    args.insert("actor".into(), 1);
    assert_eq!(
        db.run_as("upload", &args, &caller("editor", 1, Some(2)), None)
            .unwrap_err()
            .code,
        "shape"
    );
    args.remove("actor");
    assert_eq!(
        db.run_as("upload", &args, &caller("editor", 1, Some(1)), Some(1))
            .unwrap()
            .revision,
        2
    );
    assert_eq!(
        db.run_as("upload", &args, &caller("editor", 1, Some(1)), Some(1))
            .unwrap_err()
            .code,
        "stale"
    );
    let before = db.audit().unwrap();
    drop(db);
    assert_eq!(Core::open(&t.0).err().unwrap().code, "format");
    let db = Store::open(&t.0).unwrap();
    assert!(db.read("Document", Some(2)).unwrap().is_empty());
    assert_eq!(db.read("Document", Some(1)).unwrap().len(), 1);
    assert_eq!(
        db.run_as(
            "deleteFile",
            &row(json!({"key":1})),
            &caller("editor", 1, Some(2)),
            None
        )
        .unwrap_err()
        .code,
        "scope"
    );
    assert_eq!(db.audit().unwrap(), before);
}

#[test]
fn unproved_group_delta_is_checked_atomically() {
    let mut m = spec("logistics");
    m["actions"]["ship"]["write"]["Shipment"]["insert"]["qty"] = json!("qty + 1");
    m["actions"]["ship"]
        .as_object_mut()
        .unwrap()
        .remove("ensure");
    let t = Temp::new();
    let db = Store::create(
        &t.0,
        Model::compile(&m.to_string()).unwrap(),
        seed("logistics"),
    )
    .unwrap();
    let before = db.audit().unwrap();
    let error = db
        .run_as(
            "ship",
            &row(json!({"key":1,"sku":1,"qty":4})),
            &caller("shipping", 1, None),
            None,
        )
        .unwrap_err();
    assert_eq!(error.condition.as_deref(), Some("dispatched"));
    assert_eq!(db.audit().unwrap(), before);
}

#[test]
fn joint_updates_include_unchanged_neighbours() {
    let mut m = spec("health");
    m["actions"]["correct"] = json!({
        "allow":["registrar"],
        "params":{"key":"@Visit","entry":"@Prescription","d":"Day"},
        "rows":{"Visit":"key","Prescription":"entry"},
        "write":{"Visit":{"update":{"day":"d"}},"Prescription":{"update":{"start":"d"}}}
    });
    let mut data = seed("health");
    for i in [1, 2] {
        data.get_mut("Prescription").unwrap().push(row(
            json!({"id":i,"visit":10,"patient":1,"drug":i,"start":8+i*2,"end":20,"active":1}),
        ));
    }
    let t = Temp::new();
    let db = Store::create(&t.0, Model::compile(&m.to_string()).unwrap(), data).unwrap();
    let run = |date| {
        db.run_as(
            "correct",
            &row(json!({"key":10,"entry":1,"d":date})),
            &caller("registrar", 1, None),
            None,
        )
    };
    assert_eq!(
        run(13).unwrap_err().condition.as_deref(),
        Some("afterVisit")
    );
    run(12).unwrap();
    assert_eq!(db.audit().unwrap().revision, 2);
}

#[test]
fn sum_checks_both_affected_groups() {
    let mut m = spec("hr");
    m["actions"]["reassign"] = json!({
        "allow":["hrAdmin"],
        "params":{"key":"@Leave","newId":"@Employee","cap":"Quota"},
        "rows":{"Leave":"key","Employee":"newId"},
        "write":{"Leave":{"update":{"employee":"newId"}},"Employee":{"update":{"quota":"cap"}}}
    });
    let mut data = seed("hr");
    data.get_mut("Leave").unwrap().push(row(
        json!({"id":1,"employee":1,"start":1,"end":8,"days":7,"status":1}),
    ));
    let t = Temp::new();
    let db = Store::create(&t.0, Model::compile(&m.to_string()).unwrap(), data).unwrap();
    let run = |cap| {
        db.run_as(
            "reassign",
            &row(json!({"key":1,"newId":2,"cap":cap})),
            &caller("hrAdmin", 1, None),
            None,
        )
    };
    assert_eq!(
        run(6).unwrap_err().condition.as_deref(),
        Some("withinQuota")
    );
    run(7).unwrap();
    assert_eq!(db.audit().unwrap().revision, 2);
}

#[test]
fn concurrent_writers_cannot_race_residual_checks() {
    for (domain, action, role, actor, expected) in [
        ("reservation", "reserve", "bookingAgent", None, 1),
        ("saas", "upload", "editor", Some(1), 4),
        ("logistics", "ship", "shipping", None, 5),
    ] {
        let t = Temp::new();
        let db = t.create(domain);
        let gate = Barrier::new(8);
        thread::scope(|scope| {
            let jobs: Vec<_> = (1..=8)
                .map(|key| {
                    let args = row(match domain {
                        "reservation" => {
                            json!({"key":key,"room":1,"guest":key,"start":1,"end":7,"party":1})
                        }
                        "saas" => json!({"key":key,"folder":10,"title":key,"size":25}),
                        _ => json!({"key":key,"sku":1,"qty":2}),
                    });
                    let (db, gate) = (&db, &gate);
                    scope.spawn(move || {
                        gate.wait();
                        db.run_as(action, &args, &caller(role, key, actor), None)
                    })
                })
                .collect();
            let mut ok = 0;
            for job in jobs {
                match job.join().unwrap() {
                    Ok(_) => ok += 1,
                    Err(e) => assert!(matches!(e.code, "constraint" | "guard")),
                }
            }
            assert_eq!(ok, expected)
        });
        drop(db);
        assert_eq!(
            Store::open(&t.0).unwrap().audit().unwrap().revision,
            1 + expected
        );
    }
}

#[test]
fn fresh_model_empty_bootstrap_and_boolean_logic() {
    let model=Model::compile(r#"{
       "version":1,"types":{"Celsius":["Temp",-80,80]},
       "entities":{"Probe":{"temp":"Celsius"}},
       "rules":{"operating":{"each":"Probe","assert":"not (temp < -20 or temp > 60) and temp != 42"}},
       "actions":{"add":{"params":{"key":"@Probe","n":"Celsius"},"rows":{"Probe":"key"},
          "write":{"Probe":{"insert":{"temp":"n"}}},"ensure":{"copy":"new.Probe.temp == n"}}}
    }"#).unwrap();
    let t = Temp::new();
    let db = Store::create(&t.0, model, parse(r#"{"Probe":[]}"#).unwrap()).unwrap();
    assert_eq!(db.audit().unwrap().revision, 1);
    for n in [-21, 42, 61] {
        assert_eq!(
            db.run("add", &row(json!({"key":1,"n":n})), None, None)
                .unwrap_err()
                .condition
                .as_deref(),
            Some("operating")
        );
    }
    assert_eq!(
        db.run("add", &row(json!({"key":1,"n":-20})), None, Some(1))
            .unwrap()
            .revision,
        2
    );
    drop(db);
    assert_eq!(
        Store::open(&t.0).unwrap().read("Probe", None).unwrap()[0]["temp"],
        -20
    );
}

#[test]
fn unavailable_solver_cannot_publish_a_database() {
    let t = Temp::new();
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../examples/domains");
    let output = std::process::Command::new(env!("CARGO_BIN_EXE_vdb"))
        .env("VDB_Z3", t.0.with_extension("missing"))
        .arg("vdl-init")
        .arg(&t.0)
        .arg(root.join("logistics.json"))
        .arg(root.join("logistics.seed.json"))
        .output()
        .unwrap();
    assert!(!output.status.success());
    let error: Value = serde_json::from_slice(&output.stderr).unwrap();
    assert_eq!(error["error"]["code"], "unproved");
    assert!(!t.0.exists());
}

#[test]
fn field_dependencies_survive_restart_and_propagate_to_parents() {
    let t = Temp::new();
    let db = t.create_all("saas");
    db.run_as(
        "upload",
        &row(json!({"key":1,"folder":10,"title":7,"size":50})),
        &caller("editor", 1, Some(1)),
        None,
    )
    .unwrap();
    let cap = db.evidence("storageQuota", 1).unwrap();
    assert_eq!(cap.sum.as_deref(), Some("50"));
    assert_eq!(cap.established_at, 2);
    db.run_as(
        "rename",
        &row(json!({"key":1,"title":8})),
        &caller("editor", 1, Some(1)),
        None,
    )
    .unwrap();
    let report = db.proofs().unwrap();
    assert_eq!(report.revision, 3);
    assert_eq!(report.last_commit.refreshed, 1);
    assert_eq!(report.last_commit.retained, report.certificates - 1);
    assert_eq!(report.last_commit.aggregate_reads, 0);
    let epoch = |n: &str| {
        report
            .derived
            .iter()
            .find(|x| x.name == n)
            .unwrap()
            .last_change
    };
    assert_eq!(epoch("entity.Tenant"), 2);
    assert_eq!(epoch("entity.Document"), 3);
    assert_eq!(epoch("invariants"), 3);
    assert_eq!(report.last_commit.derived_retained, 2);
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert_eq!(db.proofs().unwrap().status, "reused");
    assert_eq!(db.evidence("uniqueTitle", 10).unwrap().established_at, 3);
    assert_eq!(db.evidence("storageQuota", 1).unwrap().established_at, 2);
    assert_eq!(db.evidence("storageQuota", 2).unwrap().established_at, 1);
    let fail = db
        .run_as(
            "upload",
            &row(json!({"key":2,"folder":10,"title":9,"size":51})),
            &caller("editor", 1, Some(1)),
            None,
        )
        .unwrap_err();
    assert_eq!(fail.condition.as_deref(), Some("storageQuota"));
    assert_eq!(db.proofs().unwrap().last_commit, report.last_commit);
    db.run_as(
        "deleteFile",
        &row(json!({"key":1})),
        &caller("editor", 1, Some(1)),
        None,
    )
    .unwrap();
    assert!(db.evidence("uniqueTitle", 10).is_err());
    assert_eq!(
        db.evidence("storageQuota", 1).unwrap().sum.as_deref(),
        Some("0")
    );
    db.audit().unwrap();
}

#[test]
fn foreign_key_failure_rolls_back_the_proof_write() {
    let t = Temp::new();
    let db = t.create_all("health");
    let before = db.audit().unwrap();
    let error = db
        .run_as(
            "record",
            &row(json!({"key":31,"patient":99,"day":1})),
            &caller("registrar", 1, None),
            None,
        )
        .unwrap_err();
    assert_eq!(error.code, "reference");
    assert!(db.evidence("samePatient", 31).is_err());
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert_eq!(db.proofs().unwrap().status, "reused");
    assert_eq!(db.audit().unwrap(), before);
}

#[test]
fn a_non_disjunct_is_not_a_partition_proof() {
    let mut model = spec("saas");
    model["rules"]["uniqueTitle"]["assert"] = json!("a.folder != b.folder and a.title != b.title");
    let t = Temp::new();
    let db = Store::create_with_policy(
        &t.0,
        Model::compile(&model.to_string()).unwrap(),
        seed("saas"),
        ProofPolicy::All,
    )
    .unwrap();
    let upload = |key, actor, folder| {
        db.run_as(
            "upload",
            &row(json!({"key":key,"folder":folder,"title":2,"size":1})),
            &caller("editor", 1, Some(actor)),
            None,
        )
    };
    upload(1, 1, 10).unwrap();
    assert_eq!(
        upload(2, 2, 20).unwrap_err().condition.as_deref(),
        Some("uniqueTitle")
    );
    assert_eq!(db.evidence("uniqueTitle", 0).unwrap().input_rows, 1);
}

#[test]
fn cache_loss_and_wrong_transcript_require_safe_recovery() {
    use redb::{Database, ReadableTable, TableDefinition};
    const META: TableDefinition<&str, &[u8]> = TableDefinition::new("vdl.proofs.v1");
    const FACTS: TableDefinition<(u32, i64), &[u8]> = TableDefinition::new("vdl.facts.v1");
    let t = Temp::new();
    let db = t.create_all("logistics");
    db.run_as(
        "ship",
        &row(json!({"key":1,"sku":1,"qty":3})),
        &caller("shipping", 1, None),
        None,
    )
    .unwrap();
    let audit = db.audit().unwrap();
    drop(db);
    for test in 0..3 {
        {
            let file = Database::open(&t.0).unwrap();
            let tx = file.begin_write().unwrap();
            match test {
                0 => {
                    tx.open_table(FACTS).unwrap().remove((0, 1)).unwrap();
                }
                1 => {
                    let mut meta = tx.open_table(META).unwrap();
                    let mut bad = meta.get("manifest").unwrap().unwrap().value().to_vec();
                    bad[0] = b'[';
                    meta.insert("manifest", bad.as_slice()).unwrap();
                }
                _ => {
                    tx.delete_table(META).unwrap();
                    tx.delete_table(FACTS).unwrap();
                }
            }
            tx.commit().unwrap();
        }
        let db = Store::open(&t.0).unwrap();
        assert_eq!(db.proofs().unwrap().status, "rebuilt");
        assert_eq!(db.audit().unwrap(), audit);
        drop(db);
        let db = Store::open(&t.0).unwrap();
        assert_eq!(db.proofs().unwrap().status, "reused");
        assert_eq!(
            db.evidence("dispatched", 1).unwrap().sum.as_deref(),
            Some("3")
        );
    }
}

#[test]
fn out_of_band_row_change_at_the_same_revision_is_rejected() {
    use redb::{Database, ReadableTable, TableDefinition};
    const ROWS: TableDefinition<(u32, i64), &[u8]> = TableDefinition::new("vdb.rows.v1");
    let t = Temp::new();
    drop(t.create("logistics"));
    {
        let file = Database::open(&t.0).unwrap();
        let tx = file.begin_write().unwrap();
        {
            let mut rows = tx.open_table(ROWS).unwrap();
            let mut b = rows.get((1, 1)).unwrap().unwrap().value().to_vec();
            // Stock.capacity remains valid; only the sealed data stamp can catch this.
            b[8..16].copy_from_slice(&13_i64.to_le_bytes());
            rows.insert((1, 1), b.as_slice()).unwrap();
        }
        tx.commit().unwrap();
    }
    let err = Store::open(&t.0).err().unwrap();
    assert_eq!(err.code, "integrity");
    assert_eq!(err.message, "sealed rows changed");
}

#[test]
fn valid_transcript_can_reopen_without_solver() {
    let t = Temp::new();
    drop(t.create("reservation"));
    let cmd = std::process::Command::new(env!("CARGO_BIN_EXE_vdb"))
        .env("VDB_Z3", t.0.with_extension("missing"))
        .arg("vdl-proofs")
        .arg(&t.0)
        .output()
        .unwrap();
    assert!(cmd.status.success());
    let v: Value = serde_json::from_slice(&cmd.stdout).unwrap();
    assert_eq!(v["value"]["status"], "reused");
    assert_eq!(v["value"]["static_checks"], 23);
}

#[test]
fn overlapping_approvals_and_prescriptions_serialize_after_reopen() {
    for (domain, mixed) in [("hr", false), ("health", false), ("hr", true)] {
        let t = Temp::new();
        let db = if mixed {
            let employees = (1..=64)
                .map(|id| row(json!({"id":id,"quota":100})))
                .collect();
            let leaves = (1..=768)
                .map(|id| {
                    let employee = (id - 1) % 64 + 1;
                    row(json!({
                        "id": 1000 + id, "employee": employee,
                        "start": 10, "end": 11, "days": 1, "status": 0
                    }))
                })
                .collect();
            let data = Seed::from([("Employee".into(), employees), ("Leave".into(), leaves)]);
            Store::create(&t.0, Model::compile(&input(domain)).unwrap(), data).unwrap()
        } else {
            t.create(domain)
        };
        if domain == "hr" {
            for key in 1..=8 {
                db.run_as(
                    "submit",
                    &row(json!({"key":key,"start":50,"end":52})),
                    &caller("employee", 1, None),
                    None,
                )
                .unwrap();
            }
        }
        drop(db);
        let db = Store::open(&t.0).unwrap();
        if mixed {
            let report = db.proofs().unwrap();
            assert_eq!(report.window_commits, 8);
            for rule in report.rules {
                assert_eq!(
                    rule.persisted,
                    matches!(rule.rule.as_str(), "withinQuota" | "noOverlap")
                );
            }
        }
        let gate = Barrier::new(8);
        thread::scope(|scope| {
            let jobs: Vec<_> = (1..=8)
                .map(|key| {
                    let (db, gate) = (&db, &gate);
                    scope.spawn(move || {
                        gate.wait();
                        if domain == "hr" {
                            db.run_as(
                                "approve",
                                &row(json!({"key":key})),
                                &caller("manager", 2, None),
                                None,
                            )
                        } else {
                            db.run_as(
                                "prescribe",
                                &row(json!({"key":key,"visit":10,"drug":7,"start":11,"end":12})),
                                &caller("clinician", 1, None),
                                None,
                            )
                        }
                    })
                })
                .collect();
            let mut winners = 0;
            for job in jobs {
                match job.join().unwrap() {
                    Ok(_) => winners += 1,
                    Err(e) => assert_eq!(
                        e.condition.as_deref(),
                        Some(if domain == "hr" {
                            "noOverlap"
                        } else {
                            "noDuplicate"
                        })
                    ),
                }
            }
            assert_eq!(winners, 1);
        });
        drop(db);
        let db = Store::open(&t.0).unwrap();
        assert_eq!(db.proofs().unwrap().status, "reused");
        db.audit().unwrap();
        if domain == "hr" {
            let fact = db.evidence("withinQuota", 1).unwrap();
            assert_eq!(fact.persisted, mixed);
            assert_eq!(fact.sum.as_deref(), Some("2"));
            assert_eq!(db.proofs().unwrap().window_commits, 9);
        }
    }
}

#[test]
fn dropping_and_restoring_a_sum_is_atomic_even_on_rejection_and_restart() {
    let t = Temp::new();
    let m = Model::compile(
        r#"{
        "version":1, "types":{"Qty":["Unit",0,5000]},
        "entities":{"Account":{"cap":"Qty"},"Item":{"owner":"@Account","qty":"Qty"}},
        "rules":{"total":{"sum":"Item.qty","by":"owner","limit":"Account.cap"}},
        "actions":{
          "resize":{"params":{"key":"@Account","n":"Qty"},"rows":{"Account":"key"},
                    "write":{"Account":{"update":{"cap":"n"}}}},
          "discard":{"params":{"key":"@Item"},"rows":{"Item":"key"},
                     "write":{"Item":{"delete":true}}}
        }
    }"#,
    )
    .unwrap();
    let db = Store::create(
        &t.0,
        m,
        Seed::from([
            ("Account".into(), vec![row(json!({"id":1,"cap":2000}))]),
            (
                "Item".into(),
                (1..=1024)
                    .map(|id| row(json!({"id":id,"owner":1,"qty":1})))
                    .collect(),
            ),
        ]),
    )
    .unwrap();
    let resize = |db: &Store, n| db.run("resize", &row(json!({"key":1,"n":n})), None, None);
    assert!(db.evidence("total", 1).unwrap().persisted);
    for key in 1..=64 {
        db.run("discard", &row(json!({"key":key})), None, None)
            .unwrap();
    }
    for (i, saved) in [(0, true), (1, false)] {
        assert_eq!(
            resize(&db, 959).unwrap_err().condition.as_deref(),
            Some("total")
        );
        let report = db.proofs().unwrap();
        assert_eq!(report.revision, 65 + 64 * i);
        assert_eq!(report.window_commits, 64);
        assert_eq!(report.selection.unwrap().switches, i);
        assert_eq!(db.evidence("total", 1).unwrap().persisted, saved);
        resize(&db, 1999).unwrap();
        let report = db.proofs().unwrap();
        assert_eq!(report.window_commits, 1);
        assert_eq!(report.selection.unwrap().switches, i + 1);
        let fact = db.evidence("total", 1).unwrap();
        assert_eq!(fact.sum.as_deref(), Some("960"));
        assert_ne!(fact.persisted, saved);
        assert!(resize(&db, 959).is_err());
        if i == 0 {
            for j in 0..63 {
                resize(&db, 2000 - j % 2).unwrap();
            }
        }
    }
    let audit = db.audit().unwrap();
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert_eq!(db.audit().unwrap(), audit);
    assert_eq!(db.proofs().unwrap().selection.unwrap().switches, 2);
    assert_eq!(db.proofs().unwrap().status, "reused");
    assert_eq!(db.evidence("total", 1).unwrap().sum.as_deref(), Some("960"));
}

#[test]
fn changing_the_stored_plan_requires_revalidation() {
    use redb::{Database, ReadableTable, TableDefinition};
    const META: TableDefinition<&str, &[u8]> = TableDefinition::new("vdl.proofs.v1");
    let t = Temp::new();
    let db = t.create("logistics");
    assert_eq!(db.proofs().unwrap().certificates, 0);
    db.run_as(
        "ship",
        &row(json!({"key":1,"sku":1,"qty":3})),
        &caller("shipping", 1, None),
        None,
    )
    .unwrap();
    let audit = db.audit().unwrap();
    let fact = db.evidence("dispatched", 1).unwrap();
    assert!(!fact.persisted);
    assert_eq!(fact.sum.as_deref(), Some("3"));
    drop(db);
    {
        let file = Database::open(&t.0).unwrap();
        let tx = file.begin_write().unwrap();
        {
            let mut table = tx.open_table(META).unwrap();
            let mut plan: Value =
                serde_json::from_slice(table.get("selection").unwrap().unwrap().value()).unwrap();
            plan["rules"][0]["persist"] = json!(true);
            table
                .insert("selection", serde_json::to_vec(&plan).unwrap().as_slice())
                .unwrap();
        }
        tx.commit().unwrap();
    }
    let db = Store::open(&t.0).unwrap();
    let report = db.proofs().unwrap();
    assert_eq!(
        (report.policy, report.status, report.certificates),
        ("auto", "rebuilt", 0)
    );
    assert_eq!(db.audit().unwrap(), audit);
    drop(db);
    assert_eq!(
        Store::open(&t.0).unwrap().proofs().unwrap().status,
        "reused"
    );
}

#[test]
fn adaptive_each_distinguishes_rows_and_does_not_skip_a_changed_input() {
    let t = Temp::new();
    let db = Store::create_with_policy(
        &t.0,
        Model::compile(&input("logistics")).unwrap(),
        seed("logistics"),
        ProofPolicy::Adaptive,
    )
    .unwrap();
    let resize = |db: &Store, sku, capacity| {
        db.run_as(
            "resize",
            &row(json!({"sku":sku,"capacity":capacity})),
            &caller("warehouseAdmin", 1, None),
            None,
        )
    };
    for _ in 0..16 {
        resize(&db, 1, 12).unwrap();
    }
    let first = db.evidence("withinCapacity", 1).unwrap();
    assert!(first.persisted);
    assert!(first.established_at < first.revision);
    assert!(!db.evidence("withinCapacity", 2).unwrap().persisted);
    assert_eq!(db.proofs().unwrap().last_commit.key_hits, 1);
    let before = db.audit().unwrap();
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert_eq!(db.proofs().unwrap().policy, "adaptive");
    assert_eq!(
        resize(&db, 1, 9).unwrap_err().condition.as_deref(),
        Some("withinCapacity")
    );
    assert_eq!(db.audit().unwrap(), before);
    assert_eq!(
        db.evidence("withinCapacity", 1).unwrap().established_at,
        first.established_at
    );
    for _ in 0..160 {
        resize(&db, 2, 5).unwrap();
    }
    assert!(!db.evidence("withinCapacity", 1).unwrap().persisted);
    assert!(db.evidence("withinCapacity", 2).unwrap().persisted);
    assert!(resize(&db, 1, 9).is_err());
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert!(db.evidence("withinCapacity", 2).unwrap().persisted);
    assert!(!db.evidence("withinCapacity", 1).unwrap().persisted);
    db.audit().unwrap();
}

#[test]
fn adaptive_sums_cover_both_sides_of_group_moves_and_rollback() {
    let mut m = spec("hr");
    m["actions"]["reassign"] = json!({
        "allow":["hrAdmin"],
        "params":{"key":"@Leave","newId":"@Employee","cap":"Quota"},
        "rows":{"Leave":"key","Employee":"newId"},
        "write":{"Leave":{"update":{"employee":"newId"}},"Employee":{"update":{"quota":"cap"}}}
    });
    let mut data = seed("hr");
    data.insert(
        "Leave".into(),
        (1..=8)
            .map(|id| {
                row(json!({
                    "id":id,"employee":1,"start":id,"end":id+1,"days":1,"status":1
                }))
            })
            .collect(),
    );
    let t = Temp::new();
    let db = Store::create_with_policy(
        &t.0,
        Model::compile(&m.to_string()).unwrap(),
        data,
        ProofPolicy::Adaptive,
    )
    .unwrap();
    for j in 0..5 {
        db.run_as(
            "setQuota",
            &row(json!({"key":1,"days":11+j})),
            &caller("hrAdmin", 1, None),
            None,
        )
        .unwrap();
    }
    let change = |db: &Store, employee, cap| {
        db.run_as(
            "reassign",
            &row(json!({"key":1,"newId":employee,"cap":cap})),
            &caller("hrAdmin", 1, None),
            None,
        )
    };
    let total = |db: &Store, id| db.evidence("withinQuota", id).unwrap();
    assert!(total(&db, 1).persisted && !total(&db, 2).persisted);
    let before = db.audit().unwrap();
    assert_eq!(
        change(&db, 2, 0).unwrap_err().condition.as_deref(),
        Some("withinQuota")
    );
    assert_eq!(before, db.audit().unwrap());
    change(&db, 2, 1).unwrap();
    assert_eq!(total(&db, 1).sum.as_deref(), Some("7"));
    assert_eq!(total(&db, 2).sum.as_deref(), Some("1"));
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert_eq!(db.proofs().unwrap().status, "reused");
    assert!(change(&db, 1, 7).is_err());
    change(&db, 1, 8).unwrap();
    assert_eq!(total(&db, 1).sum.as_deref(), Some("8"));
    assert_eq!(total(&db, 2).sum.as_deref(), Some("0"));
    db.audit().unwrap();
}

#[test]
fn adaptive_projected_rows_follow_edits_deletes_and_group_moves() {
    let mut data = seed("saas");
    data.get_mut("Folder")
        .unwrap()
        .push(row(json!({"id":11,"tenant":1})));
    data.insert(
        "Document".into(),
        (1..=9)
            .map(|id| {
                row(json!({
                    "id":id,"tenant":1,"folder":if id==9{11}else{10},"size":1,"title":id
                }))
            })
            .collect(),
    );
    let t = Temp::new();
    let db = Store::create_with_policy(
        &t.0,
        Model::compile(&input("saas")).unwrap(),
        data,
        ProofPolicy::Adaptive,
    )
    .unwrap();
    let rename = |db: &Store, key, title| {
        db.run_as(
            "rename",
            &row(json!({"key":key,"title":title})),
            &caller("editor", 1, Some(1)),
            None,
        )
    };
    for title in 21..=27 {
        rename(&db, 1, title).unwrap();
    }
    assert!(db.evidence("uniqueTitle", 10).unwrap().persisted);
    assert!(!db.evidence("uniqueTitle", 11).unwrap().persisted);
    assert_eq!(
        rename(&db, 2, 27).unwrap_err().condition.as_deref(),
        Some("uniqueTitle")
    );
    db.run_as(
        "move",
        &row(json!({"key":1,"folder":11})),
        &caller("editor", 1, Some(1)),
        None,
    )
    .unwrap();
    rename(&db, 2, 27).unwrap();
    assert!(rename(&db, 9, 27).is_err());
    let audit = db.audit().unwrap();
    drop(db);
    let db = Store::open(&t.0).unwrap();
    assert_eq!(audit, db.audit().unwrap());
    assert!(rename(&db, 3, 27).is_err());
    db.run_as(
        "deleteFile",
        &row(json!({"key":2})),
        &caller("editor", 1, Some(1)),
        None,
    )
    .unwrap();
    rename(&db, 3, 27).unwrap();
    assert!(rename(&db, 4, 27).is_err());
    db.audit().unwrap();
}

#[test]
fn incomplete_sparse_facts_rebuild_from_data_and_concurrent_writers_obey_quota() {
    use redb::{Database, TableDefinition};
    const FACTS: TableDefinition<(u32, i64), &[u8]> = TableDefinition::new("vdl.facts.v1");
    let t = Temp::new();
    let mut data = seed("saas");
    data.insert(
        "Document".into(),
        (1..=8)
            .map(|id| {
                row(json!({
                    "id":id,"tenant":1,"folder":10,"title":id,"size":1
                }))
            })
            .collect(),
    );
    let db = Store::create_with_policy(
        &t.0,
        Model::compile(&input("saas")).unwrap(),
        data,
        ProofPolicy::Adaptive,
    )
    .unwrap();
    for quota in (9..=14).rev() {
        db.run_as(
            "resizePlan",
            &row(json!({"key":1,"quota":quota})),
            &caller("tenantAdmin", 1, Some(1)),
            None,
        )
        .unwrap();
    }
    assert!(db.evidence("storageQuota", 1).unwrap().persisted);
    let i = db
        .proofs()
        .unwrap()
        .rules
        .iter()
        .position(|r| r.rule == "storageQuota")
        .unwrap() as u32;
    drop(db);
    let db = Store::open(&t.0).unwrap();
    let barrier = Barrier::new(8);
    thread::scope(|scope| {
        let jobs: Vec<_> = (20..28)
            .map(|key| {
                let (b, db) = (&barrier, &db);
                scope.spawn(move || {
                    b.wait();
                    db.run_as(
                        "upload",
                        &row(json!({"key":key,"folder":10,"title":key,"size":1})),
                        &caller("editor", 1, Some(1)),
                        None,
                    )
                })
            })
            .collect();
        let mut accepted = 0;
        for j in jobs {
            match j.join().unwrap() {
                Ok(_) => accepted += 1,
                Err(e) => assert_eq!(e.condition.as_deref(), Some("storageQuota")),
            }
        }
        assert_eq!(accepted, 1);
    });
    let audit = db.audit().unwrap();
    assert_eq!(audit.revision, 8);
    assert!(db.evidence("storageQuota", 1).unwrap().persisted);
    drop(db);
    {
        let f = Database::open(&t.0).unwrap();
        let tx = f.begin_write().unwrap();
        assert!(
            tx.open_table(FACTS)
                .unwrap()
                .remove((i, 1))
                .unwrap()
                .is_some()
        );
        tx.commit().unwrap();
    }
    let db = Store::open(&t.0).unwrap();
    assert_eq!(db.proofs().unwrap().status, "rebuilt");
    assert_eq!(db.proofs().unwrap().policy, "adaptive");
    assert_eq!(db.audit().unwrap(), audit);
    assert_eq!(
        db.evidence("storageQuota", 1).unwrap().sum.as_deref(),
        Some("9")
    );
    assert!(
        db.run_as(
            "resizePlan",
            &row(json!({"key":1,"quota":8})),
            &caller("tenantAdmin", 1, Some(1)),
            None
        )
        .is_err()
    );
}

#[test]
fn installed_demo_needs_no_checkout_and_never_overwrites_the_database() {
    let t = Temp::new();
    let run = || {
        std::process::Command::new(env!("CARGO_BIN_EXE_vdb"))
            .current_dir(t.0.parent().unwrap())
            .arg("demo")
            .arg(&t.0)
            .output()
            .unwrap()
    };
    let ran = run();
    assert!(
        ran.status.success(),
        "{}",
        String::from_utf8_lossy(&ran.stderr)
    );
    let result: Value = serde_json::from_slice(&ran.stdout).unwrap();
    assert_eq!(
        result["value"],
        json!({"file":t.0,"shipped":4,"rejected":7,"condition":"inStock","available":6,"revision":2,"reopened":true})
    );
    let audit = Store::open(&t.0).unwrap().audit().unwrap();
    assert!(!run().status.success());
    assert_eq!(Store::open(&t.0).unwrap().audit().unwrap(), audit);
}

#[path = "vdl/access.rs"]
mod access;
#[path = "vdl/decisions.rs"]
mod decisions;
#[path = "vdl/exhaustive.rs"]
mod exhaustive;
#[path = "vdl/preflight.rs"]
mod preflight;
