# Testing the verification engine

Run from a checkout with [Rust and Z3](install.md#build-from-source). All checks below run in the normal Rust test suite and GitHub CI.

```sh
cargo test --workspace --locked
cargo test --locked --test vdl decisions::
cargo test --locked --test vdl exhaustive::
```

## Replay real workflows

[Ordered histories](../crates/vdb-core/tests/vdl/decisions.rs) use [fixed fixtures](../crates/vdb-core/tests/fixtures/decisions.json). They were checked against the [original hand-written cases](https://github.com/chuckgu/vdb/blob/pilot-archive/research/pilot/examples/domain_cases.py), the live pilot interpreter and the archived comparison before the pilot was retired. The expected rows after a successful action were captured from the reference interpreter. No test regenerates its expectation from the implementation under test.

| Model | Accepted | Rejected | Invalid models |
| --- | ---: | ---: | ---: |
| Reservations | 7 | 8 | 2 |
| Leave | 8 | 6 | 2 |
| Medical records | 7 | 7 | 2 |
| Inventory | 6 | 7 | 2 |
| SaaS | 8 | 8 | 2 |
| Total | 36 | 36 | 10 |

Each history starts from its [checked-in seed](../examples/domains). The test runs the same 72 requests under automatic, all and adaptive proof storage. It checks expected revisions, visible rows, errors and named conditions. A rejected write must preserve the previous audit. The final audit and visible rows for each actor must survive reopening. The ten separate model mutations cover nine unsafe actions with counterexamples and one unit mismatch. Multiple policies exercise the same cases.

When changing a rule, inspect the expected state by hand, record why any outcomes must change, and add a regression that fails without the fix. Keep the input, expected outcome and explanation together.

## Exhaust bounded state spaces

The [finite tests](../crates/vdb-core/tests/vdl/exhaustive.rs) compare the compiler and database with direct Rust arithmetic. The reference calculations use neither VDL expressions nor a solver.

| Model | Exhausted space | Checks |
| --- | --- | --- |
| Stock | 4 initial quantities × 3 positive requests | 6 debits, 6 guard failures, balances and rollback |
| Compiler | 4 candidate upper bounds over the same 12 inputs | Every valid bound must compile. A rejected bound must produce a concrete violating pair that satisfies the guard |
| Two bins | 2 items, each with 2 destinations and 3 possible quantities | 30 valid seeds, 6 invalid seeds, fixed capacity 2 per bin |
| Reassignment | 30 valid seeds × 2 selected items × 2 destinations × 3 quantities | 308 commits and 52 rejections per proof policy, plus restoration and reopen checks |

The bin test recalculates both group totals from the two candidate rows. After a successful move it returns the item through a second verified transaction so later trials also exercise updated proof histories. These restoration writes are excluded from the 360 cases. The checks exhaust these one-step transitions for fixed row identities and bounded inputs. They do not cover arbitrary programs, unbounded sequences or all thread schedules. See the [workloads and failure injection tests](../research/benchmarks/README.md) for separate concurrency and restart coverage.
