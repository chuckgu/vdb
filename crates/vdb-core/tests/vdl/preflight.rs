//! Compare the incremental report with a full pass and hand-written witnesses.
use super::*;
use vdb_core::vdl::{
    Preflight,
    PreflightMode::{Full, Reuse},
    Violation,
};

fn proposal(domain: &str) -> Value {
    let mut m = spec(domain);
    match domain {
        "reservation" => {
            m["rules"]["maxDuration"]["assert"] = json!("end - start <= 45");
            m["rules"]["noDoubleBooking"]["assert"] = json!(
                "a.room != b.room or a.active == 0 or b.active == 0 or a.end + 90 <= b.start or b.end + 90 <= a.start"
            );
            m["actions"]["reserve"]["ensure"]["shortBooking"] =
                json!("new.Booking.end - new.Booking.start <= 45");
        }
        "hr" => m["rules"]["withinQuota"]["when"] = json!("status != 2"),
        "health" => {
            m["rules"]["afterVisit"]["assert"] = json!("a.start > b.day");
            m["actions"]["prescribe"]["ensure"]["nextDay"] =
                json!("new.Prescription.start > Visit.day");
        }
        "logistics" => {
            m["rules"]["reserveFloor"] = json!({"each":"Stock","assert":"available >= 3"});
            m["actions"]["ship"]["ensure"]["keepReserve"] = json!("new.Stock.available >= 3");
        }
        "saas" => m["types"]["FileSize"][2] = json!(64),
        _ => unreachable!(),
    }
    m
}

// Z3 can pick different satisfying assignments after a different sequence of
// queries. Compare verdicts and presence of witnesses, not arbitrary values.
fn decisions(report: &Preflight) -> Value {
    let mut v = serde_json::to_value(report).unwrap();
    v.as_object_mut().unwrap().remove("mode");
    for key in ["groups", "static_goals", "solver_queries"] {
        v[key].as_object_mut().unwrap().remove("reused");
    }
    for r in v["rules"].as_object_mut().unwrap().values_mut() {
        r["groups"].as_object_mut().unwrap().remove("reused");
    }
    for a in v["actions"].as_object_mut().unwrap().values_mut() {
        for key in ["static_goals", "solver_queries"] {
            a[key].as_object_mut().unwrap().remove("reused");
        }
        if a.get("error")
            .is_some_and(|e| e.get("counterexample").is_some())
        {
            a["error"]["counterexample"] = json!(true);
        }
        if let Some(checks) = a.get_mut("runtime") {
            for c in checks.as_array_mut().unwrap() {
                assert!(c["counterexample"].is_object());
                c["counterexample"] = json!(true);
            }
        }
    }
    v
}

fn compare(db: &Store, model: &str) -> Preflight {
    let fast = db.preflight(model, Reuse).unwrap();
    let full = db.preflight(model, Full).unwrap();
    assert_eq!(decisions(&fast), decisions(&full));
    assert_eq!(
        (
            full.groups.reused,
            full.static_goals.reused,
            full.solver_queries.reused
        ),
        (0, 0, 0)
    );
    assert!(fast.groups.reused <= fast.stored_certificates);
    fast
}

#[test]
fn five_domain_changes() {
    let histories: Value = parse(include_str!("../fixtures/decisions.json")).unwrap();
    for policy in [
        ProofPolicy::All,
        ProofPolicy::Automatic,
        ProofPolicy::Adaptive,
    ] {
        for (domain, broken, count) in [
            ("reservation", Some(("reserve", "shortBooking")), 3),
            ("hr", None, 1),
            ("health", Some(("prescribe", "nextDay")), 1),
            ("logistics", Some(("ship", "keepReserve")), 1),
            ("saas", None, 1),
        ] {
            let t = Temp::new();
            let db = Store::create_with_policy(
                &t.0,
                Model::compile(&input(domain)).unwrap(),
                seed(domain),
                policy,
            )
            .unwrap();
            for case in histories[domain]["cases"].as_array().unwrap() {
                let who = serde_json::from_value(case["caller"].clone()).unwrap();
                let result = db.run_as(
                    case["action"].as_str().unwrap(),
                    &row(case["args"].clone()),
                    &who,
                    None,
                );
                assert_eq!(result.err().map_or("ok", |e| e.code), case["code"]);
            }
            let before = db.audit().unwrap();
            let saved = serde_json::to_value(db.proofs().unwrap()).unwrap();
            let candidate = proposal(domain).to_string();
            let r = compare(&db, &candidate);
            assert_eq!(r.status, "blocked");
            assert!(r.cache_verified);
            assert_eq!(r.revision, before.revision);
            assert_eq!(r.violations, count, "{domain} {r:?}");
            assert!(r.solver_queries.reused > 0);
            assert_eq!(
                r.actions.values().filter(|a| a.state == "broken").count(),
                usize::from(broken.is_some())
            );
            if let Some((action, condition)) = broken {
                let error = r.actions[action].error.as_ref().unwrap();
                assert_eq!(error.code, "unsafe_action");
                assert_eq!(error.condition.as_deref(), Some(condition));
                assert!(error.counterexample.is_some());
                assert_eq!(
                    Model::compile(&candidate).err().unwrap().condition,
                    error.condition
                );
            } else {
                Model::compile(&candidate).unwrap();
            }
            match domain {
                "reservation" => {
                    assert_eq!(
                        r.rules["maxDuration"].violations,
                        [2, 3].map(|key| Violation::Each {
                            table: "Booking".into(),
                            key
                        })
                    );
                    assert_eq!(
                        r.rules["noDoubleBooking"].violations,
                        [Violation::Pairs {
                            table: "Booking".into(),
                            key: 3,
                            peer: 2
                        }]
                    );
                }
                "hr" => {
                    assert_eq!(
                        r.rules["withinQuota"].violations,
                        [Violation::Sum {
                            table: "Employee".into(),
                            key: 1,
                            total: "8".into(),
                            compare: "<=",
                            limit: 5
                        }]
                    );
                    assert!(
                        r.actions["submit"]
                            .new_runtime
                            .contains(&"withinQuota".into())
                    );
                }
                "health" => assert_eq!(
                    r.rules["afterVisit"].violations,
                    [Violation::Link {
                        table: "Prescription".into(),
                        key: 3,
                        parent: "Visit".into(),
                        parent_key: 20
                    }]
                ),
                "logistics" => assert_eq!(
                    r.rules["reserveFloor"].violations,
                    [Violation::Each {
                        table: "Stock".into(),
                        key: 2
                    }]
                ),
                "saas" => assert_eq!(
                    r.range_violations,
                    [Violation::Range {
                        table: "Document".into(),
                        key: 3,
                        field: "size".into(),
                        value: 100,
                        min: 1,
                        max: 64
                    }]
                ),
                _ => unreachable!(),
            }
            for rule in r.rules.values() {
                if rule.change != "unchanged" {
                    assert_eq!(rule.groups.reused, 0);
                } else if policy == ProofPolicy::All {
                    assert_eq!(rule.groups.reused, rule.groups.total);
                }
            }
            println!(
                "{policy:?} {domain}: queries {}/{} static {}/{} groups {}/{} stored {} violations {}",
                r.solver_queries.reused,
                r.solver_queries.total,
                r.static_goals.reused,
                r.static_goals.total,
                r.groups.reused,
                r.groups.total,
                r.stored_certificates,
                r.violations
            );
            assert_eq!(before, db.audit().unwrap());
            assert_eq!(saved, serde_json::to_value(db.proofs().unwrap()).unwrap());
            drop(db);
            let bytes = fs::read(&t.0).unwrap();
            let offline = Store::preflight_file(&t.0, &candidate, Reuse).unwrap();
            assert_eq!(decisions(&r), decisions(&offline));
            assert_eq!(r.groups, offline.groups);
            assert_eq!(r.solver_queries, offline.solver_queries);
            assert!(bytes == fs::read(&t.0).unwrap());
            assert_eq!(before, Store::open(&t.0).unwrap().audit().unwrap());
        }
    }
}

#[test]
fn keep_all_action_errors_and_data_violations_separate() {
    let t = Temp::new();
    let db = t.create_all("logistics");
    let mut m = proposal("logistics");
    m["actions"]["restock"]["ensure"]["noOutflow"] = json!("new.Stock.outbound > Stock.outbound");
    m["actions"]["resize"]["params"] = json!(5);
    m["actions"]["purge"]["allow"] = json!(["typo"]);
    m["rules"]["withinCapacity"]["assert"] = json!("available + 4 <= capacity");
    let r = compare(&db, &m.to_string());
    assert_eq!(r.violations, 3);
    for (action, code) in [
        ("ship", "unsafe_action"),
        ("restock", "unsafe_action"),
        ("resize", "shape"),
        ("purge", "policy"),
    ] {
        let impact = &r.actions[action];
        assert_eq!(impact.state, "broken");
        assert_eq!(impact.error.as_ref().unwrap().code, code);
    }
    assert!(r.access_changed);
    assert_eq!(r.actions["returnGoods"].state, "changed");
    assert_eq!(r.rules["withinCapacity"].groups.reused, 0);

    let mut impossible = spec("logistics");
    impossible["rules"]["negative"] = json!({"each":"Stock","assert":"available < 0"});
    let r = compare(&db, &impossible.to_string());
    assert_eq!(r.model_errors[0].code, "empty_domain");
    assert_eq!(r.rules["negative"].violations.len(), 2);
    assert_eq!(r.status, "blocked");
}

#[test]
fn report_regressions_without_claiming_a_compile_failure() {
    let t = Temp::new();
    let db = t.create_all("logistics");
    let mut m = spec("logistics");
    m["rules"]["safetyStock"] = json!({"each":"Stock","assert":"available >= 2"});
    let r = compare(&db, &m.to_string());
    assert_eq!(r.status, "review");
    assert!(r.actions["ship"].error.is_none());
    assert!(
        r.actions["ship"]
            .new_runtime
            .contains(&"safetyStock".into())
    );
    assert!(
        r.actions["ship"]
            .runtime
            .iter()
            .any(|c| c.rule == "safetyStock" && c.counterexample.is_some())
    );
    assert_eq!(r.violations, 0);
    assert_eq!(r.rules["safetyStock"].groups.reused, 0);
    assert!(Model::compile(&m.to_string()).is_ok());

    let mut m = spec("logistics");
    m["actions"].as_object_mut().unwrap().remove("purge");
    m["actions"]["restock"]["allow"] = json!(["shipping"]);
    let r = compare(&db, &m.to_string());
    assert_eq!(r.status, "review");
    assert!(r.access_changed && r.actions["restock"].access_changed);
    assert_eq!(
        r.actions["restock"].solver_queries.reused,
        r.actions["restock"].solver_queries.total
    );
    assert_eq!(r.actions["purge"].state, "removed");
    // Revoking a premise invalidates the previous stock proofs even though
    // the arithmetic of restock itself has not changed.
    m["rules"].as_object_mut().unwrap().remove("withinCapacity");
    let r = compare(&db, &m.to_string());
    assert_eq!(r.actions["restock"].solver_queries.reused, 0);
    assert_eq!(r.removed_rules, ["withinCapacity"]);
    let issue = db.run_as(
        "restock",
        &row(json!({"sku":1,"qty":1})),
        &caller("shipping", 1, None),
        None,
    );
    assert_eq!(issue.unwrap_err().code, "forbidden");

    let mut m = spec("logistics");
    m["actions"] = json!({});
    let r = compare(&db, &m.to_string());
    assert_eq!(r.status, "blocked");
    assert!(r.actions.values().all(|a| a.state == "removed"));
    m = spec("logistics");
    m["entities"]["Stock"]["added"] = json!("Units");
    assert_eq!(
        db.preflight(&m.to_string(), Reuse).unwrap_err().code,
        "schema_change"
    );
    assert_eq!(
        db.preflight(r#"{"version":1,"version":1}"#, Reuse)
            .unwrap_err()
            .code,
        "invalid_json"
    );
}

#[test]
fn only_matching_certified_keys_survive_a_rule_reorder() {
    let t = Temp::new();
    let db = Store::create_with_policy(
        &t.0,
        Model::compile(&input("logistics")).unwrap(),
        seed("logistics"),
        ProofPolicy::Adaptive,
    )
    .unwrap();
    for _ in 0..16 {
        db.run_as(
            "resize",
            &row(json!({"sku":1,"capacity":12})),
            &caller("warehouseAdmin", 1, None),
            None,
        )
        .unwrap();
    }
    assert!(db.evidence("withinCapacity", 1).unwrap().persisted);
    assert!(!db.evidence("withinCapacity", 2).unwrap().persisted);
    let mut m = spec("logistics");
    let rules = m["rules"].as_object_mut().unwrap();
    let entry = rules.shift_remove("withinCapacity").unwrap();
    rules.insert("withinCapacity".into(), entry);
    let r = compare(&db, &m.to_string());
    assert_eq!(r.rules["withinCapacity"].groups.reused, 1);
    assert_eq!(r.rules["withinCapacity"].groups.total, 2);
    assert_eq!(r.rules["dispatched"].groups.reused, 0);
    m["rules"]["withinCapacity"]["assert"] = json!("available + 3 <= capacity");
    let r = compare(&db, &m.to_string());
    assert_eq!(r.rules["withinCapacity"].groups.reused, 0);
    assert_eq!(
        r.rules["withinCapacity"].violations,
        [Violation::Each {
            table: "Stock".into(),
            key: 1
        }]
    );
}

#[test]
fn preflight_cli_is_read_only_and_fails_closed_on_cache_misses() {
    use redb::{Database, TableDefinition};
    use std::process::Command;
    let t = Temp::new();
    drop(t.create_all("logistics"));
    let path = Temp::new();
    fs::write(&path.0, input("logistics")).unwrap();
    let cli = || {
        let mut c = Command::new(env!("CARGO_BIN_EXE_vdb"));
        c.arg("vdl-preflight").arg(&t.0).arg(&path.0);
        c
    };
    let original = fs::read(&t.0).unwrap();
    let unavailable = path.0.with_extension("missing-solver");
    let output = cli().env("VDB_Z3", &unavailable).output().unwrap();
    assert!(output.status.success());
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    let r = &result["value"];
    assert_eq!(r["status"], "pass");
    for k in ["groups", "static_goals", "solver_queries"] {
        assert_eq!(r[k]["total"], r[k]["reused"]);
        assert!(r[k]["total"].as_u64().unwrap() > 0);
    }
    assert!(
        !cli()
            .arg("--full")
            .env("VDB_Z3", &unavailable)
            .output()
            .unwrap()
            .status
            .success()
    );
    fs::write(&path.0, proposal("logistics").to_string()).unwrap();
    assert!(
        !cli()
            .env("VDB_Z3", &unavailable)
            .output()
            .unwrap()
            .status
            .success()
    );
    let output = cli().arg("--full").output().unwrap();
    assert!(output.status.success());
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(result["value"]["status"], "blocked");
    assert_eq!(
        result["value"]["actions"]["ship"]["error"]["condition"],
        "keepReserve"
    );
    assert_eq!(result["value"]["groups"]["reused"], 0);
    assert!(original == fs::read(&t.0).unwrap());

    const FACTS: TableDefinition<(u32, i64), &[u8]> = TableDefinition::new("vdl.facts.v1");
    const MANIFEST: TableDefinition<&str, &[u8]> = TableDefinition::new("vdl.proofs.v1");
    for remove_manifest in [false, true] {
        {
            let file = Database::open(&t.0).unwrap();
            let tx = file.begin_write().unwrap();
            if remove_manifest {
                tx.delete_table(MANIFEST).unwrap();
            } else {
                tx.open_table(FACTS).unwrap().remove((0, 1)).unwrap();
            }
            tx.commit().unwrap();
        }
        let damaged = fs::read(&t.0).unwrap();
        let r = Store::preflight_file(&t.0, &proposal("logistics").to_string(), Reuse).unwrap();
        assert!(!r.cache_verified);
        assert_eq!(r.groups.reused + r.solver_queries.reused, 0);
        assert_eq!(r.status, "blocked");
        assert_eq!(r.violations, 1);
        assert!(damaged == fs::read(&t.0).unwrap());
    }
}

#[test]
fn a_live_check_uses_one_revision_while_writers_commit() {
    let t = Temp::new();
    let db = t.create_all("logistics");
    let mut m = spec("logistics");
    m["rules"]["stocked"] = json!({"each":"Stock","assert":"available >= 10 or id == 2"});
    let candidate = m.to_string();
    let gate = Barrier::new(2);
    thread::scope(|s| {
        s.spawn(|| {
            let shipping = caller("shipping", 1, None);
            gate.wait();
            for key in 1..=16 {
                db.run_as(
                    "ship",
                    &row(json!({"key":key,"sku":1,"qty":1})),
                    &shipping,
                    None,
                )
                .unwrap();
                db.run_as(
                    "returnGoods",
                    &row(json!({"key":key,"sku":1})),
                    &shipping,
                    None,
                )
                .unwrap();
            }
        });
        gate.wait();
        for _ in 0..5 {
            let r = db.preflight(&candidate, Reuse).unwrap();
            assert!(r.cache_verified);
            assert_eq!(r.violations, usize::from(r.revision % 2 == 0));
        }
    });
    assert_eq!(db.audit().unwrap().revision, 33);
}

#[path = "../../benchmarks/datasets.rs"]
mod datasets;

#[test]
fn automatic_storage_on_larger_snapshots() {
    let mut total = 0;
    let mut reused = 0;
    for domain in ["reservation", "hr", "health", "logistics", "saas"] {
        let t = Temp::new();
        let db = Store::create(
            &t.0,
            Model::compile(&input(domain)).unwrap(),
            datasets::opening(domain, 64, 12),
        )
        .unwrap();
        let r = compare(&db, &proposal(domain).to_string());
        println!(
            "Automatic {domain}: groups {}/{} stored {}",
            r.groups.reused, r.groups.total, r.stored_certificates
        );
        total += r.groups.total;
        reused += r.groups.reused;
    }
    assert!(reused > 0 && reused < total);
}
