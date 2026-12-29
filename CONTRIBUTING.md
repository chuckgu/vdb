# Contributing to VDB

We welcome small, reproducible contributions. You can improve an error message, add a business rule example or show us a transaction the engine should have rejected. English and Korean are both welcome in issues.

## First run

Install [Rust and Z3](docs/install.md#build-from-source), fork the repository, clone your fork and create a topic branch. From the repository root, run the following.

```sh
cargo run --locked --bin vdb -- demo first-run.redb
cargo test --locked --test vdl
```

The demo file is ignored by Git. Use a new filename for each run. The engine, tests, benchmarks and report generator use Rust. Only release packaging uses Python.

## Find a starting point

| Interested in | Start here | A useful first change |
| --- | --- | --- |
| Business models | [Examples](examples/domains) | Add a minimal valid case and one rejected action |
| Developer experience | [CLI](crates/vdb-core/src/main.rs) | Improve an actionable error and cover its JSON response |
| Verification | [Compiler](crates/vdb-core/src/vdl/compiler.rs) | Reduce a false rejection to a small model and a regression test |
| Storage | [Core tests](crates/vdb-core/tests/core.rs) | Exercise a failed write followed by a reopen |
| Proof reuse | [VDL tests](crates/vdb-core/tests/vdl.rs) | Test the same edit with a stored and unstored group |

For larger syntax or format changes, [open an issue](https://github.com/chuckgu/vdb/issues/new/choose) describing the use case and compatibility impact. A minimal input, command and expected output are especially helpful. Use synthetic data. Keep credentials and private records out of reports.

## Before submitting a pull request

```sh
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
```

- Explain the problem, the change and how you tested it. Keep unrelated generated reports out of product changes.
- For verification changes, name the assumption that justifies each skipped check. Include a case that violates it, a rollback check and a reopen check when persistence changes.
- For performance claims, give the baseline, workload, hardware or runtime limits and any regressions. Run the [Rust benchmark suite](research/benchmarks/README.md) and attach its report with the raw measurements.
- For CLI or API changes, update the relevant example and run it from a clean directory.

The [verification guide](docs/verification.md) explains how to extend the five domain histories and finite tests. Keep new regression cases independent of historical scripts.

For packaging changes, see [testing and publishing portable releases](docs/releases.md).

Contributions are distributed under the project's [MIT License](LICENSE).
