//! Ordered histories and expected snapshots frozen from the pilot-archive reference.
use super::*;
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    action: String,
    caller: Caller,
    args: Row,
    code: String,
    result: String,
    revision: u64,
    visible: Option<Seed>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Invalid {
    path: String,
    value: String,
    error: String,
    condition: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Suite {
    cases: Vec<Case>,
    invalid: Vec<Invalid>,
}

fn fixtures() -> BTreeMap<String, Suite> {
    let all: BTreeMap<String, Suite> = parse(include_str!("../fixtures/decisions.json")).unwrap();
    assert_eq!(all.len(), 5);
    for (domain, count) in [
        ("reservation", 15),
        ("hr", 14),
        ("health", 14),
        ("logistics", 13),
        ("saas", 16),
    ] {
        assert_eq!(all[domain].cases.len(), count, "{domain}");
        assert_eq!(all[domain].invalid.len(), 2, "{domain}");
    }
    all
}

fn assert_visible(store: &Store, actor: Option<i64>, expected: &Seed, context: &str) {
    for (table, rows) in expected {
        assert_eq!(
            &store.read(table, actor).unwrap(),
            rows,
            "{context} {table}"
        );
    }
}

// Count a history once, independent of how many storage policies replay it.
// The reference outcome is checked against a live store in ordered_transactions.
#[test]
fn preflight_ordered_calls_without_storage() {
    let (mut accepted, mut early_rejections, mut live_rejections) = (0, 0, 0);
    for (domain, suite) in fixtures() {
        let model = Model::compile(&input(&domain)).unwrap();
        for case in suite.cases {
            match model.compile_call(&case.action, &case.args, &case.caller) {
                Ok(_) if case.code == "ok" => accepted += 1,
                Ok(_) => live_rejections += 1,
                Err(error) => {
                    assert_eq!((domain.as_str(), case.action.as_str()), ("saas", "rename"));
                    assert!(case.caller.tenant.is_none());
                    assert_eq!(error.code, "scope");
                    assert_eq!(case.code, error.code);
                    early_rejections += 1;
                }
            }
        }
    }
    assert_eq!((accepted, early_rejections, live_rejections), (36, 1, 35));
}

#[test]
fn ordered_transactions() {
    let suites = fixtures();
    for policy in [
        ProofPolicy::Automatic,
        ProofPolicy::All,
        ProofPolicy::Adaptive,
    ] {
        let mut accepted = 0;
        let mut rejected = 0;
        for (domain, suite) in &suites {
            let file = Temp::new();
            let store = Store::create_with_policy(
                &file.0,
                Model::compile(&input(domain)).unwrap(),
                seed(domain),
                policy,
            )
            .unwrap();
            let mut latest = BTreeMap::new();
            let mut before = store.audit().unwrap();
            for (index, case) in suite.cases.iter().enumerate() {
                let context = format!("{domain} {policy:?} #{} {}", index + 1, case.action);
                let result = store.run_as(
                    &case.action,
                    &case.args,
                    &case.caller,
                    Some(before.revision),
                );
                let after = store.audit().unwrap();
                assert_eq!(after.revision, case.revision, "{context}");
                if case.code == "ok" {
                    let receipt = result.unwrap_or_else(|error| panic!("{context}: {error}"));
                    assert_eq!(case.result, "ok", "{context}");
                    assert_eq!(receipt.revision, before.revision + 1, "{context}");
                    assert_eq!(receipt.revision, after.revision, "{context}");
                    let visible = case.visible.as_ref().expect("missing reference snapshot");
                    assert_visible(&store, case.caller.tenant, visible, &context);
                    latest.insert(case.caller.tenant, visible);
                    accepted += 1;
                } else {
                    let error = result.expect_err(&context);
                    assert_eq!(error.code, case.code, "{context}");
                    assert_eq!(
                        error.condition.as_deref().unwrap_or(error.code),
                        case.result,
                        "{context}"
                    );
                    assert_eq!(before, after, "rejected write changed data: {context}");
                    rejected += 1;
                }
                before = after;
            }
            drop(store);
            let reopened = Store::open(&file.0).unwrap();
            assert_eq!(reopened.audit().unwrap(), before, "{domain} {policy:?}");
            for (actor, visible) in latest {
                assert_visible(&reopened, actor, visible, domain);
            }
        }
        assert_eq!((accepted, rejected), (36, 36));
    }
}

#[test]
fn reject_ten_invalid_models() {
    let mut counts = (0, 0);
    for (domain, suite) in fixtures() {
        for change in suite.invalid {
            let mut model = spec(&domain);
            // Some mutations add an assignment to an existing update.
            let path = change.path.replace('.', "/");
            let (parent, field) = path.rsplit_once('/').unwrap();
            let update = model.pointer_mut(&format!("/actions/{parent}")).unwrap();
            update[field] = json!(change.value);
            let context = format!("{domain} {}", change.path);
            let fault = Model::compile(&model.to_string()).err().expect(&context);
            assert_eq!(fault.code, change.error, "{context}");
            assert_eq!(fault.condition, change.condition, "{context}");
            match fault.code {
                "unsafe_action" => {
                    assert!(fault.counterexample.is_some(), "{context}");
                    counts.0 += 1;
                }
                "unit" => counts.1 += 1,
                other => panic!("{context}: unexpected {other}"),
            }
        }
    }
    assert_eq!(counts, (9, 1));
}
