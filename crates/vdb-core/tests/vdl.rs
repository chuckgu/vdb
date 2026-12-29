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
    vdl::{Model, Seed, Store},
};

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
fn five_original_declarations() {
    let mut counts = [0; 4];
    for (d, n) in [
        ("reservation", 14),
        ("hr", 14),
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
    assert_eq!(counts, [69, 44, 42, 6]);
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
        db.run("upload", &args, None, None).unwrap_err().code,
        "scope"
    );
    args.insert("actor".into(), 1);
    assert_eq!(
        db.run("upload", &args, Some(2), None).unwrap_err().code,
        "shape"
    );
    args.remove("actor");
    assert_eq!(
        db.run("upload", &args, Some(1), Some(1)).unwrap().revision,
        2
    );
    assert_eq!(
        db.run("upload", &args, Some(1), Some(1)).unwrap_err().code,
        "stale"
    );
    let before = db.audit().unwrap();
    drop(db);
    assert_eq!(Core::open(&t.0).err().unwrap().code, "format");
    let db = Store::open(&t.0).unwrap();
    assert!(db.read("Document", Some(2)).unwrap().is_empty());
    assert_eq!(db.read("Document", Some(1)).unwrap().len(), 1);
    assert_eq!(
        db.run("deleteFile", &row(json!({"key":1})), Some(2), None)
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
        .run("ship", &row(json!({"key":1,"sku":1,"qty":4})), None, None)
        .unwrap_err();
    assert_eq!(error.condition.as_deref(), Some("dispatched"));
    assert_eq!(db.audit().unwrap(), before);
}

#[test]
fn joint_updates_include_unchanged_neighbours() {
    let mut m = spec("health");
    m["actions"]["correct"] = json!({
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
        db.run(
            "correct",
            &row(json!({"key":10,"entry":1,"d":date})),
            None,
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
        db.run(
            "reassign",
            &row(json!({"key":1,"newId":2,"cap":cap})),
            None,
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
    for (domain, action, actor, expected) in [
        ("reservation", "reserve", None, 1),
        ("saas", "upload", Some(1), 4),
        ("logistics", "ship", None, 5),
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
                        db.run(action, &args, actor, None)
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
