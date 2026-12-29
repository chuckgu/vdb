//! Compare the compiled interface with an independent, explicit grant matrix.
use super::*;

#[test]
fn five_domain_access_matrix() {
    let histories: Value = parse(include_str!("../fixtures/decisions.json")).unwrap();
    let mut totals = [0; 5];
    let mut conditional = 0;
    for (domain, grants, expected) in [
        (
            "reservation",
            &[
                ("bookingAgent", "reserve reschedule cancel"),
                ("venueAdmin", "resize purge"),
            ][..],
            [5, 5, 5, 23, 12],
        ),
        (
            "hr",
            &[
                ("employee", "submit withdraw"),
                ("manager", "approve"),
                ("hrAdmin", "setQuota purge"),
            ],
            [5, 5, 10, 24, 9],
        ),
        (
            "health",
            &[
                ("registrar", "record correctDate"),
                ("clinician", "record prescribe extend stop"),
            ],
            [5, 6, 4, 24, 8],
        ),
        (
            "logistics",
            &[
                ("shipping", "ship returnGoods"),
                ("receiving", "restock"),
                ("warehouseAdmin", "resize purge"),
            ],
            [5, 5, 10, 20, 11],
        ),
        (
            "saas",
            &[
                ("editor", "createFolder upload move rename deleteFile"),
                ("tenantAdmin", "createFolder resizePlan"),
            ],
            [6, 7, 5, 23, 11],
        ),
    ] {
        let model = Model::compile(&input(domain)).unwrap();
        let tenant = (domain == "saas").then_some(1);
        let mut counts = [0; 5];
        let mut requests = Vec::new();
        assert_eq!(model.roles().unwrap().len(), grants.len());
        for (action, report) in model.explain() {
            counts[0] += 1;
            for check in &report.checks {
                if check.basis == Some("guarded") {
                    conditional += 1;
                }
                counts[if check.stage == "static" { 3 } else { 4 }] += 1;
            }
            let case = histories[domain]["cases"]
                .as_array()
                .unwrap()
                .iter()
                .find(|c| c["action"] == action)
                .unwrap();
            let args = row(case["args"].clone());
            for &(role, actions) in grants {
                assert!(model.roles().unwrap().iter().any(|r| r == role));
                let user = caller(role, 2, tenant);
                let allowed = actions.split_whitespace().any(|a| a == action);
                let preflight = model.compile_call(action, &args, &user);
                if allowed {
                    preflight.unwrap();
                    counts[1] += 1;
                } else {
                    assert_eq!(
                        preflight.unwrap_err().code,
                        "forbidden",
                        "{domain}.{action} {role}"
                    );
                    counts[2] += 1;
                }
                requests.push((action.to_owned(), args.clone(), user, allowed));
            }
        }
        println!("{domain} [actions, allowed, denied, static, runtime] = {counts:?}");
        assert_eq!(counts, expected);
        for (n, c) in totals.iter_mut().zip(counts) {
            *n += c;
        }
        // Only now create the DB. A deliberately stale revision must remain
        // unobservable until the role has passed the same authorization test.
        let t = Temp::new();
        let db = Store::create(&t.0, model, seed(domain)).unwrap();
        let before = db.audit().unwrap();
        for (action, args, user, allowed) in requests {
            assert_eq!(
                db.run(&action, &args, tenant, None).unwrap_err().code,
                "identity"
            );
            let err = db.run_as(&action, &args, &user, Some(0)).unwrap_err();
            assert_eq!(
                err.code,
                if allowed { "stale" } else { "forbidden" },
                "{domain}.{action} {user:?}"
            );
        }
        assert_eq!(before, db.audit().unwrap());
    }
    assert_eq!(totals, [26, 28, 34, 114, 51]);
    assert_eq!(conditional, 14);
}

#[test]
fn reject_incomplete_ambiguous_and_untyped_policies() {
    for (path, change) in [
        ("/access/roles", json!([])),
        (
            "/access/roles",
            json!(["manager", "manager", "employee", "hrAdmin"]),
        ),
        (
            "/access/roles",
            json!(["employee", "manager", "hrAdmin", "*"]),
        ),
        ("/access/identity", json!("Day")),
        ("/access/identity", json!("@Unknown")),
        ("/access/identity", json!("@Leave")),
        ("/actions/approve/allow", json!([])),
        ("/actions/approve/allow", json!(["manager", "manager"])),
        ("/actions/approve/allow", json!(["managr"])),
        (
            "/actions/approve/params",
            json!({"key":"@Leave","reviewer":"@Employee"}),
        ),
        ("/actions/approve/rows", json!({"Leave":"key"})),
        (
            "/actions/approve/rows",
            json!({"Leave":"key","Employee":"key"}),
        ),
        (
            "/actions/approve/write/Employee",
            json!({"insert":{"quota":"0"}}),
        ),
    ] {
        let mut src = spec("hr");
        let (base, field) = path.rsplit_once('/').unwrap();
        src.pointer_mut(base).unwrap()[field] = change;
        assert_eq!(
            Model::compile(&src.to_string()).err().expect(path).code,
            "policy",
            "{path}"
        );
    }
    for path in ["/access", "/access/identity", "/actions/approve/allow"] {
        let mut src = spec("hr");
        *src.pointer_mut(path).unwrap() = Value::Null;
        assert!(Model::compile(&src.to_string()).is_err(), "{path}");
        let (base, field) = path.rsplit_once('/').unwrap();
        src.pointer_mut(base)
            .unwrap()
            .as_object_mut()
            .unwrap()
            .remove(field);
        assert_eq!(
            Model::compile(&src.to_string()).err().expect(path).code,
            "policy"
        );
    }
}

#[test]
fn compiler_rejects_a_missing_identity_guard_or_wrong_owner() {
    let model = Model::compile(&input("hr")).unwrap();
    let reports = model.explain();
    for (action, post, guard) in [
        ("approve", "separateReviewer", "independentReview"),
        ("withdraw", "withdrawByOwner", "ownLeave"),
    ] {
        let check = reports[action]
            .checks
            .iter()
            .find(|c| c.rule == post)
            .unwrap();
        assert_eq!(check.basis, Some("guarded"));
        assert_eq!(check.assumptions, [guard]);
        let mut src = spec("hr");
        src["actions"][action]["require"]
            .as_object_mut()
            .unwrap()
            .remove(guard);
        let err = Model::compile(&src.to_string()).err().unwrap();
        assert_eq!(err.code, "unsafe_action");
        assert_eq!(err.condition.as_deref(), Some(post));
        assert!(err.counterexample.is_some());
    }
    let mut src = spec("hr");
    let submit = &mut src["actions"]["submit"];
    submit["params"]["other"] = json!("@Employee");
    submit["write"]["Leave"]["insert"]["employee"] = json!("other");
    let err = Model::compile(&src.to_string()).err().unwrap();
    assert_eq!(err.code, "unsafe_action");
    assert_eq!(err.condition.as_deref(), Some("applicantIsCaller"));
}

#[test]
fn authenticated_review_uses_the_stored_applicant() {
    let t = Temp::new();
    let db = t.create_all("hr");
    let employee = caller("employee", 1, None);
    let manager = caller("manager", 2, None);
    let submit = row(json!({"key":5,"start":10,"end":12}));
    let mut forged = submit.clone();
    forged.insert("employee".into(), 2);
    assert_eq!(
        db.run_as("submit", &forged, &employee, None)
            .unwrap_err()
            .code,
        "shape"
    );
    db.run_as("submit", &submit, &employee, None).unwrap();
    assert_eq!(db.read("Leave", None).unwrap()[0]["employee"], 1);
    let before = db.audit().unwrap();
    drop(db);
    let db = Store::open(&t.0).unwrap();
    let key = row(json!({"key":5}));
    for args in [json!({"key":5,"reviewer":2}), json!({"reviewer":2})] {
        let forged = row(args);
        assert_eq!(
            db.model()
                .compile_call("approve", &forged, &manager)
                .unwrap_err()
                .code,
            "shape"
        );
        assert_eq!(
            db.run_as("approve", &forged, &manager, None)
                .unwrap_err()
                .code,
            "shape"
        );
    }
    for (id, role, code) in [
        (0, "manager", "identity"),
        (-1, "manager", "identity"),
        (3, "manager", "missing"),
        (2, "employee", "forbidden"),
        (2, "MANAGER", "forbidden"),
    ] {
        let user = caller(role, id, None);
        assert_eq!(
            db.run_as("approve", &key, &user, None).unwrap_err().code,
            code
        );
    }
    for (action, user, condition) in [
        ("approve", caller("manager", 1, None), "independentReview"),
        ("withdraw", caller("employee", 2, None), "ownLeave"),
    ] {
        db.model().compile_call(action, &key, &user).unwrap();
        let err = db.run_as(action, &key, &user, None).unwrap_err();
        assert_eq!(err.condition.as_deref(), Some(condition));
    }
    assert_eq!(db.audit().unwrap(), before);
    db.run_as("approve", &key, &manager, Some(before.revision))
        .unwrap();
    assert_eq!(db.read("Leave", None).unwrap()[0]["status"], 1);
    db.audit().unwrap();
}

#[test]
fn restock_does_not_inherit_authority_from_a_concurrent_writer_or_a_proof() {
    for policy in [
        ProofPolicy::Automatic,
        ProofPolicy::All,
        ProofPolicy::Adaptive,
    ] {
        let t = Temp::new();
        let db = Store::create_with_policy(
            &t.0,
            Model::compile(&input("logistics")).unwrap(),
            seed("logistics"),
            policy,
        )
        .unwrap();
        let args = row(json!({"sku":1,"qty":1}));
        let gate = Barrier::new(8);
        thread::scope(|scope| {
            for id in 1..=8 {
                let (db, args, gate) = (&db, &args, &gate);
                scope.spawn(move || {
                    let role = if id == 1 { "receiving" } else { "shipping" };
                    gate.wait();
                    let result = db.run_as("restock", args, &caller(role, id, None), None);
                    if id == 1 {
                        result.unwrap();
                    } else {
                        assert_eq!(result.unwrap_err().code, "forbidden");
                    }
                });
            }
        });
        let audit = db.audit().unwrap();
        assert_eq!(audit.revision, 2);
        drop(db);
        let db = Store::open(&t.0).unwrap();
        assert_eq!(db.read("Stock", None).unwrap()[0]["available"], 11);
        let denied = caller("warehouseAdmin", 1, None);
        assert_eq!(
            db.run_as("restock", &args, &denied, None).unwrap_err().code,
            "forbidden"
        );
        assert_eq!(db.audit().unwrap(), audit);
    }
}

#[test]
fn protected_sessions_cannot_silently_downgrade_to_legacy_models() {
    let mut spec = spec("logistics");
    spec.as_object_mut().unwrap().remove("access");
    for a in spec["actions"].as_object_mut().unwrap().values_mut() {
        a.as_object_mut().unwrap().remove("allow");
    }
    let model = Model::compile(&spec.to_string()).unwrap();
    let t = Temp::new();
    let db = Store::create(&t.0, model, seed("logistics")).unwrap();
    let args = row(json!({"sku":1,"qty":1}));
    assert_eq!(
        db.run_as("restock", &args, &caller("shipping", 1, None), None)
            .unwrap_err()
            .code,
        "policy"
    );
    assert_eq!(db.run("restock", &args, None, None).unwrap().revision, 2);
}

#[test]
fn cli_binds_one_host_identity_outside_json_lines() {
    use std::io::Write;
    use std::process::{Command, Stdio};

    let t = Temp::new();
    let claims = Temp::new();
    let model = Temp::new();
    fs::write(&model.0, input("hr")).unwrap();
    let cli = || Command::new(env!("CARGO_BIN_EXE_vdb"));
    let db = t.create("hr");
    db.run_as(
        "submit",
        &row(json!({"key":1,"start":10,"end":11})),
        &caller("employee", 1, None),
        None,
    )
    .unwrap();
    drop(db);
    let open = || {
        let mut proc = cli();
        proc.arg("vdl-open").arg(&t.0);
        proc
    };
    let expect_error = |output: std::process::Output, expected: &str| {
        assert!(!output.status.success());
        let err: Value = serde_json::from_slice(&output.stderr).unwrap();
        assert_eq!(err["error"]["code"], expected);
    };
    expect_error(open().output().unwrap(), "identity");
    expect_error(open().args(["--actor", "2"]).output().unwrap(), "identity");
    for (bad, error) in [
        (
            r#"{"id":2,"role":"manager","role":"employee"}"#,
            "invalid_json",
        ),
        (r#"{"id":2,"role":"manager","reviewer":1}"#, "shape"),
        (r#"{"id":2,"role":"manager","tenant":3}"#, "scope"),
        (r#"{"id":2,"role":"other"}"#, "forbidden"),
    ] {
        fs::write(&claims.0, bad).unwrap();
        expect_error(
            open().arg("--caller-file").arg(&claims.0).output().unwrap(),
            error,
        );
    }
    fs::write(&claims.0, r#"{"id":1,"role":"manager"}"#).unwrap();
    let check = |args: &str| {
        cli()
            .arg("check-call")
            .arg(&model.0)
            .arg("approve")
            .arg(args)
            .arg("--caller-file")
            .arg(&claims.0)
            .output()
            .unwrap()
    };
    expect_error(check(r#"{"key":1,"reviewer":2}"#), "shape");
    let checked = check(r#"{"key":1}"#);
    assert!(checked.status.success());
    let plan: Value = serde_json::from_slice(&checked.stdout).unwrap();
    assert_eq!(plan["value"]["params"], json!({"key":"@Leave"}));
    assert_eq!(
        plan["value"]["access"],
        json!({"allow":["manager"],"binding":{"name":"reviewer","identity":"@Employee"}})
    );
    let mut proc = open()
        .arg("--caller-file")
        .arg(&claims.0)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    proc.stdin
        .take()
        .unwrap()
        .write_all(
            br#"{"op":"run","action":"approve","args":{"key":1},"caller":{"id":2,"role":"manager"}}
{"op":"run","action":"approve","args":{"key":1},"role":"manager"}
{"op":"run","action":"approve","args":{"key":1,"reviewer":2}}
{"op":"run","action":"approve","args":{"key":1}}
{"op":"run","action":"setQuota","args":{"key":1,"days":30}}
{"op":"read","table":"Leave"}
"#,
        )
        .unwrap();
    let out = proc.wait_with_output().unwrap();
    assert!(out.status.success());
    let lines: Vec<Value> = String::from_utf8(out.stdout)
        .unwrap()
        .lines()
        .map(|l| parse(l).unwrap())
        .collect();
    assert_eq!(lines.len(), 6);
    for reply in &lines[..3] {
        assert_eq!(reply["error"]["code"], "shape");
    }
    assert_eq!(lines[3]["error"]["condition"], "independentReview");
    assert_eq!(lines[4]["error"]["code"], "forbidden");
    assert_eq!(lines[5]["value"][0]["status"], 0);
    assert_eq!(Store::open(&t.0).unwrap().audit().unwrap().revision, 2);
}

#[test]
fn tenant_and_caller_are_distinct_claims() {
    let t = Temp::new();
    let db = t.create("saas");
    let args = row(json!({"key":7,"folder":10,"title":7,"size":1}));
    for tenant in [None, Some(0), Some(-1)] {
        assert_eq!(
            db.model()
                .compile_call("upload", &args, &caller("editor", 2, tenant))
                .unwrap_err()
                .code,
            "scope"
        );
    }
    let other = caller("editor", 1, Some(2));
    db.model().compile_call("upload", &args, &other).unwrap();
    assert_eq!(
        db.run_as("upload", &args, &other, None).unwrap_err().code,
        "scope"
    );
    let owner = caller("editor", 2, Some(1));
    db.run_as("upload", &args, &owner, None).unwrap();
    assert_eq!(db.read_as("Document", &owner).unwrap()[0]["tenant"], 1);
    assert!(db.read_as("Document", &other).unwrap().is_empty());
}
