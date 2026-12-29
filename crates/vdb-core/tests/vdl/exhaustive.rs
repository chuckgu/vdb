//! Finite oracles use plain integer arithmetic, never the VDL evaluator or proof graph.
use super::*;

fn stock_model(limit: i64) -> Value {
    json!({
        "version":1,
        "types":{"Units":["Item",0,3],"Amount":["Item",1,3]},
        "entities":{"Stock":{"free":"Units"}},
        "rules":{},
        "actions":{"take":{
            "params":{"key":"@Stock","qty":"Amount"},"rows":{"Stock":"key"},
            "require":{"enough":"Stock.free >= qty"},
            "write":{"Stock":{"update":{"free":"Stock.free - qty"}}},
            "ensure":{"left":format!("new.Stock.free <= {limit}")}
        }}
    })
}

#[test]
fn compiler_claims_and_witnesses_match_every_guarded_input() {
    // Every combination of a bounded source row and a well-typed request.
    for limit in 0..=3 {
        let violations: Vec<_> = (0..=3)
            .flat_map(|free| (1..=3).map(move |qty| (free, qty)))
            .filter(|&(free, qty)| free >= qty && free - qty > limit)
            .collect();
        let compiled = Model::compile(&stock_model(limit).to_string());
        if violations.is_empty() {
            let model = compiled.unwrap();
            let checks = &model.explain()["take"].checks;
            assert!(
                checks
                    .iter()
                    .any(|c| c.rule == "left" && c.stage == "static")
            );
            let range = checks.iter().find(|c| c.rule == "Stock.free").unwrap();
            assert_eq!(range.basis, Some("guarded"));
            assert_eq!(range.assumptions, ["enough"]);
        } else {
            let error = compiled.err().expect("accepted a false postcondition");
            assert_eq!(error.code, "unsafe_action");
            assert_eq!(error.condition.as_deref(), Some("left"));
            let witness = error.counterexample.unwrap();
            assert!(violations.contains(&(witness["Stock.free"], witness["qty"])));
        }
    }
}

#[test]
fn every_stock_transition_including_guard_failures() {
    for free in 0..=3 {
        for qty in 1..=3 {
            let file = Temp::new();
            let model = Model::compile(&stock_model(2).to_string()).unwrap();
            let seed = parse(&json!({"Stock":[{"id":1,"free":free}]}).to_string()).unwrap();
            let db = Store::create(&file.0, model, seed).unwrap();
            let before = db.audit().unwrap();
            let result = db.run("take", &row(json!({"key":1,"qty":qty})), None, None);
            let expected = if qty <= free {
                assert_eq!(result.unwrap().revision, 2);
                free - qty
            } else {
                let err = result.unwrap_err();
                assert_eq!(err.condition.as_deref(), Some("enough"));
                assert_eq!(before, db.audit().unwrap());
                free
            };
            assert_eq!(db.read("Stock", None).unwrap()[0]["free"], expected);
        }
    }
}

const GROUPS: &str = r#"{
    "version":1,
    "types":{"Units":["Item",0,2]},
    "entities":{"Bin":{"capacity":"Units"},"Item":{"bin":"@Bin","qty":"Units"}},
    "rules":{"fits":{"sum":"Item.qty","by":"bin","limit":"Bin.capacity"}},
    "actions":{"assign":{
        "params":{"key":"@Item","target":"@Bin","qty":"Units"},
        "rows":{"Item":"key"},
        "write":{"Item":{"update":{"bin":"target","qty":"qty"}}}
    }}
}"#;

// Two fixed bins of capacity two. Each of two items has six possible (bin, qty) pairs.
type State = [(i64, i64); 2];

fn fits(items: State) -> bool {
    (1..=2).all(|id| items.iter().filter(|p| p.0 == id).map(|p| p.1).sum::<i64>() <= 2)
}

fn items(state: State) -> Vec<Row> {
    state
        .iter()
        .enumerate()
        .map(|(i, &(bin, qty))| row(json!({"id":i+1,"bin":bin,"qty":qty})))
        .collect()
}

#[test]
fn all_two_item_states_and_reassignments() {
    let choices: Vec<_> = (1..=2)
        .flat_map(|bin| (0..=2).map(move |qty| (bin, qty)))
        .collect();
    for policy in [
        ProofPolicy::Automatic,
        ProofPolicy::All,
        ProofPolicy::Adaptive,
    ] {
        let (mut valid, mut invalid, mut allowed, mut denied) = (0, 0, 0, 0);
        for &a in &choices {
            for &b in &choices {
                let start = [a, b];
                let file = Temp::new();
                let seed = Seed::from([
                    (
                        "Bin".into(),
                        (1..=2)
                            .map(|id| row(json!({"id":id,"capacity":2})))
                            .collect(),
                    ),
                    ("Item".into(), items(start)),
                ]);
                let db = Store::create_with_policy(
                    &file.0,
                    Model::compile(GROUPS).unwrap(),
                    seed,
                    policy,
                );
                if !fits(start) {
                    let err = db.err().expect("overfull bin in seed");
                    assert_eq!(err.condition.as_deref(), Some("fits"));
                    assert!(!file.0.exists());
                    invalid += 1;
                    continue;
                }
                valid += 1;
                let db = db.unwrap();
                let mut before = db.audit().unwrap();
                for index in 0..2 {
                    let assign = |(target, qty): (i64, i64)| {
                        let args = row(json!({"key": index+1, "target":target, "qty":qty}));
                        db.run("assign", &args, None, None)
                    };
                    for &choice in &choices {
                        let mut next = start;
                        next[index] = choice;
                        let context = format!("{policy:?} {start:?} -> {next:?}");
                        let result = assign(choice);
                        if fits(next) {
                            assert_eq!(result.unwrap().revision, before.revision + 1, "{context}");
                            assert_eq!(db.read("Item", None).unwrap(), items(next), "{context}");
                            db.audit().unwrap();
                            // Restore through a verified commit so every choice starts at the
                            // same logical state while retaining the accumulated proof history.
                            assert_eq!(assign(start[index]).unwrap().revision, before.revision + 2);
                            before = db.audit().unwrap();
                            allowed += 1;
                        } else {
                            let err = result.expect_err(&context);
                            assert_eq!(err.condition.as_deref(), Some("fits"), "{context}");
                            assert_eq!(before, db.audit().unwrap(), "{context}");
                            denied += 1;
                        }
                        assert_eq!(db.read("Item", None).unwrap(), items(start), "{context}");
                    }
                }
                drop(db);
                assert_eq!(Store::open(&file.0).unwrap().audit().unwrap(), before);
            }
        }
        assert_eq!((valid, invalid), (30, 6));
        assert_eq!((allowed, denied), (308, 52));
    }
}
