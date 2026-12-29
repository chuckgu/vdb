//! Simulate a killed client process before, after and during an inventory commit.
use super::*;

const PRODUCTS: usize = 1000;
fn sku(id: usize) -> usize {
    ((id - 1) * 37) % PRODUCTS + 1
}
fn qty(id: usize) -> usize {
    (id - 1) % 7 + 1
}

fn stock(id: usize, outbound: usize) -> Value {
    json!({"id":id,"initial":1000,"available":1000-outbound,"outbound":outbound,"capacity":1200})
}

fn seed(file: &Path) -> Cli {
    init(file, "../../examples/core/inventory.json");
    let mut db = Cli::open(file);
    let rows: Vec<_> = (1..=PRODUCTS).map(|id| stock(id, 0)).collect();
    db.ask(json!({"op":"ingest","table":"Stock","rows":rows}));
    db
}

fn dispatch(start: usize, count: usize) -> Vec<Value> {
    let mut edits = Vec::with_capacity(count * 2);
    for id in (start + 1)..=(start + count) {
        let n = qty(id) as i64;
        edits.push(json!({"op":"insert","table":"Shipment","row":{"id":id,"sku":sku(id),"qty":n}}));
        edits.push(json!({"op":"update","table":"Stock","key":sku(id),"add":{"available":-n,"outbound":n}}));
    }
    edits
}

// Reconstruct all rows from the committed prefix, independent of the engine's audit.
fn verify(db: &mut Cli, count: usize, revision: usize) -> Value {
    let shipments = db.ask(json!({"op":"records","table":"Shipment"}));
    let mut sums = [0; PRODUCTS];
    assert_eq!(shipments.as_array().unwrap().len(), count);
    for id in 1..=count {
        assert_eq!(
            shipments[id - 1],
            json!({"id":id,"sku":sku(id),"qty":qty(id)})
        );
        sums[sku(id) - 1] += qty(id);
    }
    let items = db.ask(json!({"op":"records","table":"Stock"}));
    assert_eq!(items.as_array().unwrap().len(), PRODUCTS);
    for (i, n) in sums.iter().enumerate() {
        assert_eq!(items[i], stock(i + 1, *n));
    }
    let audit = db.ask(json!({"op":"audit"}));
    assert_eq!(audit["revision"], revision);
    assert_eq!(audit["references"], count);
    audit
}

#[test]
#[ignore = "kill the CLI with a pending inventory transaction"]
fn bench_core_recovery() {
    let run = Run::start("core-recovery");
    let sample = run.dir.join("inventory.redb");
    let mut db = seed(&sample);
    db.ask(json!({"op":"txn","changes":dispatch(0,10000),"expected_revision":1}));
    let first = verify(&mut db, 10000, 2);
    db.finish();
    let mut reopened = Cli::open(&sample);
    assert_eq!(verify(&mut reopened, 10000, 2), first);
    reopened.finish();
    fs::remove_file(sample).unwrap();

    let path = run.dir.join("crash.redb");
    let mut db = seed(&path);
    let (mut rev, mut count) = (1, 0);
    let mut previous = verify(&mut db, count, rev);
    db.finish();
    let mut trials = Vec::new();
    let mut modes = [("before", 0), ("after", 0)].repeat(if run.full { 5 } else { 1 });
    let delays: &[u64] = if run.full {
        &[0, 50, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000]
    } else {
        &[0, 1000]
    };
    modes.extend(delays.iter().map(|&d| ("race", d)));
    for (mode, delay) in modes {
        let mut db = Cli::open(&path);
        db.ask(json!({"op":"begin","expected_revision":rev}));
        let staged = db.ask(json!({"op":"stage","changes":dispatch(count,500)}));
        assert_eq!(staged["staged"], 1000);
        assert_eq!(db.ask(json!({"op":"audit"})), previous);
        if mode == "after" {
            assert_eq!(db.ask(json!({"op":"commit"}))["revision"], rev + 1);
        } else if mode == "race" {
            db.send(b"{\"op\":\"commit\"}\n");
            thread::sleep(Duration::from_micros(delay));
        }
        db.kill();

        let mut db = Cli::open(&path);
        let current = db.ask(json!({"op":"describe"}))["revision"]
            .as_u64()
            .unwrap() as usize;
        assert!(current == rev || current == rev + 1);
        let committed = current == rev + 1;
        if mode != "race" {
            assert_eq!(committed, mode == "after");
        }
        if committed {
            count += 500;
            rev += 1;
        }
        let audit = verify(&mut db, count, rev);
        if !committed {
            assert_eq!(audit, previous);
        }
        previous = audit;
        db.finish();
        trials.push(json!({"mode":mode,"delay_us":delay,"committed":committed,"audit":previous}));
    }
    fs::remove_file(path).unwrap();
    fs::write(
        run.dir.join("crashes.json"),
        serde_json::to_vec_pretty(&json!({"example":first,"crashes":trials})).unwrap(),
    )
    .unwrap();
}
