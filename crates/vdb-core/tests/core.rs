use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::{
    Barrier,
    atomic::{AtomicUsize, Ordering},
};
use std::thread;
use vdb_core::{Core, Mutation, Schema, parse};

const STOCK: &str = include_str!("../../../examples/core/inventory.json");
const ACCOUNTS: &str = include_str!("../../../examples/schema.json");

struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        static N: AtomicUsize = AtomicUsize::new(0);
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../target/test-files");
        std::fs::create_dir_all(&dir).unwrap();
        Self(dir.join(format!(
            "{}-{}.redb",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        )))
    }
    fn create(&self, schema: &str) -> Core {
        Core::create(&self.0, parse(schema).unwrap()).unwrap()
    }
    fn open(&self) -> Core {
        Core::open(&self.0).unwrap()
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}
fn op(v: Value) -> Mutation {
    serde_json::from_value(v).unwrap()
}
fn put(key: i64, balance: i64) -> Mutation {
    op(json!({"op":"insert","table":"accounts","row":{"id":key,"balance":balance,"held":0}}))
}
fn bump(k: i64, x: i64) -> Mutation {
    op(json!({"op":"update","table":"accounts","key":k,"add":{"balance":x}}))
}
fn base(id: i64) -> Mutation {
    op(
        json!({"op":"insert","table":"Stock","row":{"id":id,"initial":100,"capacity":100,"available":100,"outbound":0}}),
    )
}
fn ship(id: i64, sku: i64, qty: i64) -> Mutation {
    op(json!({"op":"insert","table":"Shipment","row":{"id":id,"sku":sku,"qty":qty}}))
}
fn change(sku: i64, qty: i64) -> Mutation {
    op(json!({"op":"update","table":"Stock","key":sku,"add":{"available":-qty,"outbound":qty}}))
}
fn remove(table: &str, key: i64) -> Mutation {
    op(json!({"op":"delete","table":table,"key":key}))
}

#[test]
fn reopen_and_snapshot_isolation() {
    let path = Temp::new();
    let stored = {
        let db = path.create(ACCOUNTS);
        db.apply([put(1, 10)], Some(0)).unwrap();
        let before = db.snapshot().unwrap();
        db.apply([bump(1, 4)], Some(1)).unwrap();
        assert_eq!(before.revision(), 1);
        assert_eq!(before.get("accounts", 1).unwrap().unwrap()["balance"], 10);
        assert_eq!(
            db.snapshot().unwrap().get("accounts", 1).unwrap().unwrap()["balance"],
            14
        );
        db.snapshot().unwrap().audit().unwrap()
    };
    assert!(Core::create(&path.0, parse(ACCOUNTS).unwrap()).is_err());
    assert_eq!(stored, path.open().snapshot().unwrap().audit().unwrap());
}

#[test]
fn poison_rollback_and_failed_batches() {
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    let mut tx = db.begin(None).unwrap();
    tx.stage([put(1, 5)]).unwrap();
    assert!(db.snapshot().unwrap().get("accounts", 1).unwrap().is_none());
    assert_eq!(tx.stage([put(1, 8)]).unwrap_err().code, "duplicate");
    assert_eq!(tx.commit().unwrap_err().code, "aborted");
    let mut tx = db.begin(None).unwrap();
    tx.stage([put(2, 5)]).unwrap();
    tx.rollback().unwrap();
    assert_eq!(
        db.apply([put(2, 5), bump(2, -6)], None).unwrap_err().code,
        "range"
    );
    assert_eq!(
        db.apply([put(3, i64::MAX), bump(3, 1)], None)
            .unwrap_err()
            .code,
        "overflow"
    );
    assert_eq!(db.snapshot().unwrap().audit().unwrap().revision, 0);
    drop(db);
    assert_eq!(
        path.open().snapshot().unwrap().audit().unwrap().rows["accounts"],
        0
    );
}

#[test]
fn constraints_shape_and_key_protection() {
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    db.apply([put(1, 5)], None).unwrap();
    for (value, expected) in [
        (
            json!({"op":"update","table":"accounts","key":1,"set":{"held":6}}),
            "constraint",
        ),
        (
            json!({"op":"update","table":"accounts","key":1,"set":{"id":2}}),
            "immutable",
        ),
        (
            json!({"op":"update","table":"accounts","key":1,"set":{"held":1},"add":{"held":1}}),
            "shape",
        ),
        (
            json!({"op":"insert","table":"accounts","row":{"balance":5,"id":2}}),
            "shape",
        ),
    ] {
        assert_eq!(db.apply([op(value)], None).unwrap_err().code, expected);
    }
    assert_eq!(
        db.apply([remove("accounts", 2)], None).unwrap_err().code,
        "missing"
    );
    assert_eq!(
        db.apply([remove("accounts", 1)], Some(0)).unwrap_err().code,
        "stale"
    );
    assert_eq!(db.snapshot().unwrap().revision(), 1);
}

#[test]
fn final_image_fk_and_reverse_index() {
    let path = Temp::new();
    let mut spec: Schema = parse(STOCK).unwrap();
    spec.sums.clear();
    let db = Core::create(&path.0, spec).unwrap();
    assert_eq!(
        db.apply([ship(10, 1, 4)], None).unwrap_err().code,
        "reference"
    );
    db.apply([ship(10, 1, 4), base(1), base(2)], None).unwrap();
    assert_eq!(
        db.apply([remove("Stock", 1)], None).unwrap_err().code,
        "reference"
    );
    db.apply(
        [
            remove("Stock", 1),
            op(json!({"op":"update","table":"Shipment","key":10,"set":{"sku":2}})),
        ],
        None,
    )
    .unwrap();
    drop(db);
    let db = path.open();
    assert_eq!(db.snapshot().unwrap().audit().unwrap().references, 1);
    db.apply([remove("Stock", 2), remove("Shipment", 10)], None)
        .unwrap();
    assert_eq!(db.snapshot().unwrap().audit().unwrap().references, 0);
}

#[test]
fn keyed_sums_check_every_group_and_abort_atomically() {
    let path = Temp::new();
    let db = path.create(STOCK);
    db.apply([base(1), base(2)], None).unwrap();
    let first = db.snapshot().unwrap().audit().unwrap();
    // Global sum is right. It is still the wrong product.
    assert_eq!(
        db.apply([change(1, 3), ship(1, 2, 3)], None)
            .unwrap_err()
            .code,
        "sum"
    );
    assert_eq!(
        db.apply([change(1, 4), ship(1, 1, 3)], None)
            .unwrap_err()
            .code,
        "sum"
    );
    assert_eq!(db.snapshot().unwrap().audit().unwrap(), first);
    let mut tx = db.begin(Some(1)).unwrap();
    tx.stage([ship(1, 1, 3), ship(2, 1, 5)]).unwrap();
    tx.stage([change(1, 8)]).unwrap();
    tx.commit().unwrap();
    db.apply([change(1, -3), remove("Shipment", 1)], None)
        .unwrap();
    let stored = db.snapshot().unwrap().audit().unwrap();
    assert_eq!(stored.references, 1);
    drop(db);
    assert_eq!(path.open().snapshot().unwrap().audit().unwrap(), stored);
}

#[test]
fn one_writer_wins_on_same_expected_revision() {
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    db.apply([put(1, 0)], None).unwrap();
    let start = Barrier::new(8);
    thread::scope(|s| {
        let handles: Vec<_> = (0..8)
            .map(|_| {
                s.spawn(|| {
                    start.wait();
                    match db.apply([bump(1, 1)], Some(1)) {
                        Ok(_) => 1,
                        Err(e) => {
                            assert_eq!(e.code, "stale");
                            0
                        }
                    }
                })
            })
            .collect();
        assert_eq!(
            handles.into_iter().map(|h| h.join().unwrap()).sum::<i32>(),
            1
        );
    });
    assert_eq!(
        db.snapshot().unwrap().get("accounts", 1).unwrap().unwrap()["balance"],
        1
    );
}

#[test]
fn concurrent_deltas_have_no_lost_updates() {
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    db.apply([put(1, 0)], None).unwrap();
    thread::scope(|s| {
        for _ in 0..8 {
            s.spawn(|| {
                for _ in 0..20 {
                    db.apply([bump(1, 1)], None).unwrap();
                }
            });
        }
    });
    drop(db);
    let db = path.open();
    let snap = db.snapshot().unwrap();
    assert_eq!(snap.get("accounts", 1).unwrap().unwrap()["balance"], 160);
    assert_eq!(snap.revision(), 161);
}

#[test]
fn scan_inclusive_order_limit_and_table_boundaries() {
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    db.apply(
        [
            put(5, 0),
            put(1, 0),
            put(3, 0),
            put(4, 0),
            op(json!({"op":"insert","table":"payments","row":{"id":3,"paid":1,"refunded":0}})),
        ],
        None,
    )
    .unwrap();
    let snap = db.snapshot().unwrap();
    let scan = snap.scan("accounts", 2, 4, 10).unwrap();
    assert_eq!(scan.iter().map(|r| r["id"]).collect::<Vec<_>>(), [3, 4]);
    assert_eq!(snap.scan("accounts", 1, i64::MAX, 2).unwrap().len(), 2);
    assert!(snap.scan("accounts", 5, 4, 1).is_err());
}

#[test]
fn row_parser_units_wide_arithmetic_and_invalid_syntax() {
    let path = Temp::new();
    for expr in [
        "held < id",
        "held === balance",
        "abs(held) < 8",
        "id >= 0 and id < 4",
        "held <= balance extra",
        "1 == ((2)",
    ] {
        let spec = parse(&ACCOUNTS.replace("held <= balance", expr)).unwrap();
        assert!(Core::create(&path.0, spec).is_err());
        assert!(!path.0.exists());
    }
    let db =
        path.create(&ACCOUNTS.replace("held <= balance", "balance - (held - 1) == 1 + balance"));
    db.apply([put(1, i64::MAX)], None).unwrap();
    let bad = op(json!({"op":"update","table":"accounts","key":1,"set":{"held":1}}));
    assert_eq!(db.apply([bad], None).unwrap_err().code, "constraint");
}

#[test]
fn strict_json_and_unsupported_schemas() {
    assert!(parse::<Value>(r#"{"row":{"id":42,"id":41}}"#).is_err());
    assert!(parse::<Value>("1.0").is_err());
    assert!(parse::<Mutation>(r#"{"op":"insert","table":"t","row":{"id":true}}"#).is_err());
    assert!(parse::<Mutation>(r#"{"op":"delete","table":"t","key":1,"extra":1}"#).is_err());
    assert!(parse::<Schema>(&ACCOUNTS.replace("\"checks\"", "\"unrecognized\"")).is_err());
    let path = Temp::new();
    let mut schema: Schema = parse(STOCK).unwrap();
    schema.sums.get_mut("dispatched").unwrap().amount = "sku".into();
    assert!(Core::create(&path.0, schema).is_err());
}

#[test]
fn fail_closed_on_valid_storage_with_invalid_logical_row() {
    // Bypass the core in this fixture to exercise the independent open-time audit.
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    db.apply([put(1, 50)], None).unwrap();
    drop(db);
    {
        let raw = redb::Database::open(&path.0).unwrap();
        let tx = raw.begin_write().unwrap();
        let table = redb::TableDefinition::<(u32, i64), &[u8]>::new("vdb.rows.v1");
        // Alphabetical layout: balance, held, id.
        let bytes: Vec<_> = [1_i64, 5, 1].iter().flat_map(|n| n.to_le_bytes()).collect();
        tx.open_table(table)
            .unwrap()
            .insert((0, 1), bytes.as_slice())
            .unwrap();
        tx.commit().unwrap();
    }
    assert!(matches!(Core::open(&path.0),Err(e) if e.code=="constraint"));
}

fn cli(path: &Temp, requests: &[&str]) -> Vec<Value> {
    use std::io::Write;
    use std::process::{Command, Stdio};
    let mut child = Command::new(env!("CARGO_BIN_EXE_vdb"))
        .arg("open")
        .arg(&path.0)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = child.stdin.take().unwrap();
    for line in requests {
        writeln!(stdin, "{line}").unwrap();
    }
    drop(stdin);
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success());
    let replies: Vec<_> = String::from_utf8(output.stdout)
        .unwrap()
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
        .collect();
    assert_eq!(replies.len(), requests.len());
    replies
}

#[test]
fn malformed_session_cannot_commit_a_prefix_and_eof_aborts() {
    let path = Temp::new();
    drop(path.create(ACCOUNTS));
    let start = r#"{"op":"begin","expected_revision":0}"#;
    let stage = r#"{"op":"stage","changes":[{"op":"insert","table":"accounts","row":{"id":1,"balance":99,"held":1}}]}"#;
    let replies = cli(
        &path,
        &[
            start,
            stage,
            r#"{"op":"commit","op":"commit"}"#,
            r#"{"op":"commit"}"#,
            start,
            stage,
        ],
    );
    assert_eq!(replies[2]["error"]["code"], "invalid_json");
    assert_eq!(replies[3]["error"]["code"], "transaction");
    assert_eq!(replies[5]["value"]["staged"], 1);
    assert_eq!(path.open().snapshot().unwrap().revision(), 0);
}

#[test]
fn serialized_range_uses_exact_i64_keys_and_order() {
    let path = Temp::new();
    let db = path.create(ACCOUNTS);
    db.apply([put(i64::MAX, 7), put(1, i64::MAX)], None)
        .unwrap();
    drop(db);
    let replies = cli(
        &path,
        &[
            r#"{"op":"records","table":"accounts"}"#,
            r#"{"op":"scan","table":"accounts","from":2,"through":9223372036854775807,"limit":1}"#,
            r#"{"op":"scan","table":"accounts","from":3,"through":2,"limit":1}"#,
        ],
    );
    assert_eq!(replies[0]["value"][0]["balance"], i64::MAX);
    assert_eq!(replies[1]["value"]["rows"][0]["id"], i64::MAX);
    assert_eq!(replies[2]["error"]["code"], "range");
}
