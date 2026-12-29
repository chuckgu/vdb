# Rust benchmarks

The workloads, process controls and report generator use Rust. Start in the repository root with [Rust and Z3](../../docs/install.md#build-from-source). Use a fresh output directory for each run. Each workload refuses to reuse its own existing subdirectory.

## Run the smoke suite

```sh
cargo test --workspace --locked
export VDB_BENCH_DIR="$PWD/target/bench-smoke"
cargo test --release --locked --workspace -- bench_ --ignored --test-threads=1 --nocapture
cargo run --release --locked --quiet --example bench-report -- "$VDB_BENCH_DIR"
```

The first command includes the [72 transactions, 10 invalid models and finite checks](../../docs/verification.md). The second Cargo command runs seven opt-in workloads sequentially. Separate threads still drive concurrent transactions inside the proof workloads. The last command validates the output and prints a Markdown report. CI uses the same smoke workload. For a single test, replace `bench_` with a filter such as `bench_keys`. Generating a combined report requires the complete suite.

## Run the full workloads

```sh
export VDB_BENCH_DIR="$PWD/target/bench-full"
VDB_BENCH_FULL=1 cargo test --release --locked --workspace -- bench_ --ignored --test-threads=1 --nocapture
cargo run --release --locked --quiet --example bench-report -- "$VDB_BENCH_DIR" > "$VDB_BENCH_DIR/report.md"
```

Full runs need substantial memory and disk space. The largest workload keeps two stores with one million child rows each plus parents and indexes. It builds and checks the five domains in sequence. Use the smoke workload to check a change on a laptop. Only the benchmark programs can disable selected VDL checks for timing controls. Synthetic caller claims are prepared before timing. All modes enforce role and input checks on each protected call, including the `off` control. Historical snapshots predate the [current permissions](../../docs/access.md).

| Workload | Smoke | Full | Files under the output directory |
| --- | --- | --- | --- |
| [CLI storage](../../crates/vdb-core/tests/benchmarks.rs) | 7 operations, 1 trial each | 5 trials each | `core/samples.json` |
| [Inventory recovery](../../crates/vdb-core/benchmarks/recovery.rs) | 4 kills | 20 kills | `core-recovery/crashes.json` |
| [VDL plans](../../crates/vdb-core/benchmarks/measure.rs) | 256 operations per mode, 1 round | 768 operations, 12 rounds | `vdl/samples.json` |
| [Proof reuse](../../crates/vdb-core/benchmarks/proof_bench.rs) | 768 child rows, 1 round | 8, 768 and 3,072 rows, 6 rounds | `proofs/measured.json` |
| [Rule selection](../../crates/vdb-core/benchmarks/proof_bench.rs) | Same sizes as proof reuse | Same sizes as proof reuse | `retention/measured.json` |
| [Access shifts](../../crates/vdb-core/benchmarks/keys.rs) | 5,120 child rows, 128 commits per phase | 1,000,000 child rows, 1,024 commits per phase | `keys/<domain>.json` |
| [Adaptive recovery](../../crates/vdb-core/benchmarks/keys.rs) | 10 kills | 10 kills | `key-recovery/crashes.json` |

Proof reuse and rule selection each include 10 more kills. A staged write must disappear after process termination. An acknowledged commit must survive. A kill racing the commit can yield either complete state. These checks simulate process exits on a working filesystem. They cannot establish power-loss behavior.

The [report generator](../../crates/vdb-core/benchmarks/report.rs) adds completed units and divides by total timed wall time. CLI throughput counts rows. Other workloads count commits. Verification time measures engine work per transaction and reopen time is the mean over the sampled files. Startup timing for the CLI includes process launch and the first response. Proof workers measure the store open call. Compare like workloads on the same host. Keep the raw JSON, machine details, Rust and Z3 versions and Git revision with published results.

## Historical measurements

These HTML and JSON snapshots document earlier experiments. Their Python comparisons and original aggregation methods are preserved at [pilot-archive](https://github.com/chuckgu/vdb/tree/pilot-archive/research/benchmarks). Current runs write separate files and leave these snapshots untouched.

| Study | Notes | Report | Data |
| --- | --- | --- | --- |
| Per-key storage | [Design and findings](KEYS.md) | [HTML](results/rust_keys.html) | [JSON](results/rust_keys.json) |
| Rule-level storage | [Design](RUST_RETENTION.md) | [HTML](results/rust_retention.html) | [JSON](results/rust_retention.json) |
| Proof graph | [Design](RUST_PROOFS.md) | [HTML](results/rust_proofs.html) | [JSON](results/rust_proofs.json) |
| VDL decisions | [Design](RUST_VDL.md) | [HTML](results/rust_vdl.html) | [JSON](results/rust_vdl.json) |
| Storage core | [Design](CORE.md) | [HTML](results/core.html) | [JSON](results/core.json) |
