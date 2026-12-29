//! Check the complete set of Rust measurements before emitting a Markdown summary.
use serde_json::Value;
use std::{
    collections::{BTreeMap, BTreeSet},
    env, fs,
    path::Path,
};

fn load(root: &Path, name: &str) -> Value {
    let path = root.join(name);
    serde_json::from_slice(&fs::read(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display())))
        .unwrap()
}
fn rows(value: &Value) -> &[Value] {
    value.as_array().expect("missing samples")
}
fn n(value: &Value) -> u64 {
    value.as_u64().expect("expected non-negative measurement")
}
fn text(value: &Value) -> &str {
    value.as_str().expect("missing label")
}

#[derive(Default)]
struct Totals {
    count: u64,
    ns: u64,
    verify_ns: u64,
    opens: u64,
    open_ns: u64,
}
impl Totals {
    fn record(&mut self, run: &Value) {
        assert_eq!(
            n(&run["previous"]),
            n(&run["retained"]) + n(&run["refreshed"]) + n(&run["removed"])
        );
        self.count += n(&run["operations"]);
        self.ns += n(&run["wall_ns"]);
        self.verify_ns += n(&run["verify_ns"]);
    }
    fn reopen(&mut self, ns: &Value) {
        self.opens += 1;
        self.open_ns += n(ns);
    }
}
type Report = BTreeMap<(String, String, String), Totals>;

fn check_proofs(proofs: &Value, audit: &Value, mode: &str) {
    assert_eq!(proofs["revision"], audit["revision"]);
    assert_eq!(proofs["policy"], mode);
    let rules = rows(&proofs["rules"]);
    assert_eq!(
        rules.iter().map(|r| n(&r["certificates"])).sum::<u64>(),
        n(&proofs["certificates"])
    );
    if mode == "auto" {
        let plan = &proofs["selection"];
        assert_eq!(
            n(&plan["planned_at"]) + n(&proofs["window_commits"]),
            n(&audit["revision"])
        );
        let decisions = rows(&plan["rules"]);
        assert_eq!(decisions.len(), rules.len());
        for (rule, decision) in rules.iter().zip(decisions) {
            assert_eq!(rule["rule"], decision["rule"]);
            assert_eq!(rule["persisted"], decision["persist"]);
            assert!(rule["persisted"] == true || rule["certificates"] == 0);
        }
    }
}

const DOMAINS: [(&str, &str); 5] = [
    ("reservation", "Booking"),
    ("hr", "Leave"),
    ("health", "Prescription"),
    ("logistics", "Shipment"),
    ("saas", "Document"),
];

fn proof_runs(root: &Path, study: &str, full: bool, report: &mut Report) {
    let data = load(root, &format!("{study}/measured.json"));
    let rounds = if full { 6 } else { 1 };
    let modes = if study == "proofs" { 2 } else { 3 };
    let sizes = if full { 3 } else { 1 };
    assert_eq!(data["rounds"], rounds);
    let samples = rows(&data["samples"]);
    assert_eq!(samples.len(), 5 * sizes * modes * rounds);
    let mut audits = BTreeMap::new();
    for s in samples {
        let domain = text(&s["domain"]);
        let mode = text(&s["mode"]);
        let size = n(&s["groups"]) * n(&s["per_group"]);
        let restart = &s["restart"];
        let audit = &restart["audit"];
        assert_eq!(s["run"]["operations"], 512);
        assert_eq!(audit["revision"], 513);
        assert_eq!(*audits.entry((domain, size)).or_insert(audit), audit);
        if mode != "baseline" && mode != "none" {
            let proofs = &restart["proofs"];
            assert_eq!(proofs["status"], "reused");
            check_proofs(proofs, audit, if mode == "reuse" { "all" } else { mode });
            if mode == "auto" {
                assert_eq!(proofs["selection"]["observations"], 64);
            }
        }
        let t = report
            .entry((format!("{study} ({size} rows)"), domain.into(), mode.into()))
            .or_default();
        t.record(&s["run"]);
        t.reopen(&restart["open_ns"]);
    }
    let crashes = rows(&data["crashes"]);
    assert_eq!(crashes.len(), 10);
    for crash in crashes {
        let d = text(&crash["domain"]);
        match text(&crash["phase"]) {
            "staged" => assert_eq!(&crash["audit"], audits[&(d, 768)]),
            "committed" => assert_eq!(crash["audit"]["revision"], 514),
            _ => panic!("unknown crash phase"),
        }
    }
}

fn key_runs(root: &Path, full: bool, report: &mut Report) -> String {
    let mut storage = String::from(
        "\n## Final proof storage\n\n| Domain | Policy | Proof bytes | File bytes |\n|---|---|---:|---:|\n",
    );
    for (domain, child) in DOMAINS {
        let data = load(root, &format!("keys/{domain}.json"));
        let count = if full { 1_000_000 } else { 5120 };
        assert_eq!(data["domain"], domain);
        assert_eq!(data["initial"][0]["audit"]["rows"][child], count);
        assert_eq!(data["initial"][0]["audit"], data["initial"][1]["audit"]);
        let phases = rows(&data["phases"]);
        assert_eq!(phases.len(), 4);
        for (i, mode) in ["auto", "adaptive"].iter().enumerate() {
            let t = report
                .entry(("keys".into(), domain.into(), mode.to_string()))
                .or_default();
            for (j, p) in phases.iter().enumerate() {
                let state = &p["end"][i];
                assert_eq!(p["name"], ["hot_a", "hot_b", "spread", "return_a"][j]);
                assert_eq!(p["end"][0]["audit"], p["end"][1]["audit"]);
                let blocks = rows(&p["blocks"][i]);
                assert_eq!(blocks.len(), if full { 8 } else { 1 });
                for block in blocks {
                    assert_eq!(block["operations"], 128);
                    t.record(block);
                }
                assert_eq!(state["audit"]["revision"], 1 + t.count);
                let proofs = &state["proofs"];
                check_proofs(proofs, &state["audit"], mode);
                // Only a full phase has enough commits for untouched keys to expire.
                if full && i == 1 {
                    let keys: BTreeSet<_> = rows(&proofs["rules"])
                        .iter()
                        .flat_map(|rule| rows(&rule["sample_keys"]))
                        .map(n)
                        .collect();
                    let first =
                        if domain == "logistics" { 320 } else { 0 } + if j == 1 { 9 } else { 1 };
                    let expected = if j == 2 {
                        BTreeSet::new()
                    } else {
                        (first..first + 4).collect()
                    };
                    assert_eq!(keys, expected, "{domain} phase {j}");
                }
            }
            let end = &phases[3]["end"][i];
            let opened = &data["opened"][i];
            // Phase snapshots audit raw tables. Store::audit also counts logical VDL sums.
            let mut expected = end["audit"].clone();
            let logical_sums = u64::from(matches!(domain, "hr" | "logistics" | "saas"));
            expected["sum_rules"] = (n(&expected["sum_rules"]) + logical_sums).into();
            assert_eq!(opened["audit"], expected);
            t.reopen(&opened["open_ns"]);
            storage.push_str(&format!(
                "| {domain} | {mode} | {} | {} |\n",
                end["proof_bytes"], end["file_bytes"]
            ));
        }
    }
    storage
}

fn main() {
    let dir = env::args_os()
        .nth(1)
        .expect("pass the VDB_BENCH_DIR of a complete run");
    let root = Path::new(&dir);
    let metadata = load(root, "core/environment.json");
    let full = metadata["full"].as_bool().unwrap();
    for study in [
        "core-recovery",
        "vdl",
        "proofs",
        "retention",
        "keys",
        "key-recovery",
    ] {
        let m = load(root, &format!("{study}/environment.json"));
        assert_eq!(m["workload"], study);
        for field in ["full", "vdb", "arch", "os", "debug_assertions"] {
            assert_eq!(m[field], metadata[field], "mixed runs: {study} {field}");
        }
    }
    let mut report = Report::new();
    let core = load(root, "core/samples.json");
    assert_eq!(rows(&core).len(), if full { 35 } else { 7 });
    for s in rows(&core) {
        let t = report
            .entry((
                "CLI rows".into(),
                text(&s["workload"]).into(),
                "redb".into(),
            ))
            .or_default();
        t.count += n(&s["requests"]) * n(&s["batch"]);
        t.ns += n(&s["ns"]);
        t.reopen(&s["reopen_ns"]);
    }
    let vdl = load(root, "vdl/samples.json");
    assert_eq!(rows(&vdl).len(), if full { 180 } else { 15 });
    for s in rows(&vdl) {
        let t = report
            .entry((
                "VDL".into(),
                text(&s["domain"]).into(),
                text(&s["mode"]).into(),
            ))
            .or_default();
        t.count += n(&s["operations"]);
        t.ns += n(&s["ns"]);
    }
    for study in ["proofs", "retention"] {
        proof_runs(root, study, full, &mut report);
    }
    let storage = key_runs(root, full, &mut report);
    let core_crashes = rows(&load(root, "core-recovery/crashes.json")["crashes"]).len();
    assert_eq!(core_crashes, if full { 20 } else { 4 });
    assert_eq!(rows(&load(root, "key-recovery/crashes.json")).len(), 10);
    println!(
        "# VDB {} · {} · {} / {}\n",
        text(&metadata["vdb"]),
        if full { "full" } else { "smoke" },
        text(&metadata["os"]),
        text(&metadata["arch"])
    );
    println!(
        "{} forced exits checked. Rates use total units divided by total wall time. CLI units are rows. Other units are transactions. Reopen times are arithmetic means.\n",
        core_crashes + 30
    );
    println!("| Study | Workload | Mode | Units | Units/s | Verify µs/unit | Reopen ms |");
    println!("|---|---|---|---:|---:|---:|---:|");
    for ((study, d, m), t) in report {
        let verify = if t.verify_ns == 0 {
            "—".into()
        } else {
            format!("{:.2}", t.verify_ns as f64 / t.count as f64 / 1000.)
        };
        let open = if t.opens == 0 {
            "—".into()
        } else {
            format!("{:.2}", t.open_ns as f64 / t.opens as f64 / 1e6)
        };
        println!(
            "| {study} | {d} | {m} | {} | {:.0} | {verify} | {open} |",
            t.count,
            t.count as f64 * 1e9 / t.ns as f64
        );
    }
    print!("{storage}");
}
