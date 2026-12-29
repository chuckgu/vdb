# Rust benchmarks

These reports describe specific runs. The files in [results](results) include offline HTML and JSON. Download an HTML file and open it locally to use the controls. The engine compiles the [Rust measurement harnesses](rust) only for tests.

| Study | Notes | Report | Data |
| --- | --- | --- | --- |
| Per-key storage | [Design and findings](KEYS.md) | [HTML](results/rust_keys.html) | [JSON](results/rust_keys.json) |
| Rule-level storage | [Design](RUST_RETENTION.md) | [HTML](results/rust_retention.html) | [JSON](results/rust_retention.json) |
| Proof graph | [Design](RUST_PROOFS.md) | [HTML](results/rust_proofs.html) | [JSON](results/rust_proofs.json) |
| VDL parity | [Design](RUST_VDL.md) | [HTML](results/rust_vdl.html) | [JSON](results/rust_vdl.json) |
| Storage core | [Design](CORE.md) | [HTML](results/core.html) | [JSON](results/core.json) |

## Reproduce the large run

From the project root, install the [Rust tools and Z3](../../docs/install.md) and prepare the [optional Python environment](../README.md). Use the same version of Z3 for differential testing. These scripts overwrite the corresponding JSON and HTML outputs.

```sh
.venv/bin/python -B research/benchmarks/bench_keys.py
.venv/bin/python -B research/benchmarks/report_keys.py
```

The first command performs model parity checks, compares two policies, reopens files in separate processes and tests forced termination. It needs enough RAM to build million-row fixtures. For a smaller development run without rewriting the published report, use a fresh directory.

```sh
mkdir -p target/keys-smoke
VDB_KEYS_DIR="$PWD/target/keys-smoke" VDB_KEYS_SMOKE=1 \
  cargo test --release --locked --lib vdl::proof_bench::keys::scale -- --exact --ignored --nocapture
```

The production CLI, installation and standard Rust tests need none of the Python tooling.
