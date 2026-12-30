# Testing the verification engine

Run from a checkout with [Rust and Z3](install.md#build-from-source). All checks below run in the normal Rust test suite and GitHub CI.

```sh
cargo test --workspace --locked
cargo test --locked --test vdl decisions::
cargo test --locked --test vdl exhaustive::
```

## Caller and role coverage

Run `cargo test --locked --test vdl access::five_domain_access_matrix -- --nocapture`. The [Rust test](../crates/vdb-core/tests/vdl/access.rs) checks every declared role against every action in its own domain, including actions shared by roles. The expected grants are hand-written independently of the model. One well-typed argument set per action comes from the ordered histories.

| Model | Actions | Role × action | Permitted | Denied | Static checks | Runtime checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reservations | 5 | 10 | 5 | 5 | 23 | 12 |
| HR | 5 | 15 | 5 | 10 | 24 | 9 |
| Health | 5 | 10 | 6 | 4 | 24 | 8 |
| Logistics | 5 | 15 | 5 | 10 | 20 | 11 |
| SaaS | 6 | 12 | 7 | 5 | 23 | 11 |
| Total | 26 | 62 | 28 | 34 | 114 | 51 |

1. **Model compilation** checks complete action coverage, role names and typed host bindings. Of 165 business and range obligations, 114 are proved (69.1%), including 72 of 117 business obligations and 42 of 48 ranges. Of those proofs, 100 follow from the model and 14 depend on named runtime guards. The earlier models had 111 static and 50 runtime checks. HR adds three proved postconditions and one runtime ownership guard.
2. **Call preflight** with known host claims classifies all 62 combinations before opening a database. The test then repeats each call with a stale revision. All 34 unauthorized calls must return `forbidden` before observing the revision. All 28 permitted calls reach `stale`. Permissions are separate from the 165 proof obligations.
3. **Execution** rechecks claims and arguments on each call. The 51 residual checks use live inputs or rows. Standard checks such as authentication by the host, key existence, references and revision conflicts are outside the proof count. A permitted role alone cannot guarantee a commit.

Additional tests remove HR guards, supply a different applicant, spoof JSON Lines claims and run eight simultaneous restock requests with only one authorized receiver. Each storage policy must produce one commit, preserve the resulting stock after reopen and deny a subsequent unauthorized call. See the [access policy and trust boundary](access.md).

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

The test `preflight_ordered_calls_without_storage` uses the same 72 inputs. All 36 successful transactions pass preflight. Among the 36 rejected transactions only one fails preflight, a SaaS `rename` with a missing tenant. The other 35 reach execution, including self-approval, quota failures and overlaps. Preflight checks host claims, role grants and input contracts. It leaves business guards to the executor, even if a particular guard could be evaluated from arguments alone. The role matrix above deliberately includes disallowed roles that the original histories never attempted.

Each history starts from its [checked-in seed](../examples/domains). The fixtures now supply trusted callers separately, moving the HR applicant and reviewer IDs out of request arguments. The original outcomes and snapshots are unchanged. The test runs all 72 cases under automatic, all and adaptive proof storage. It checks expected revisions, visible rows, errors and named conditions. A rejected write must preserve the previous audit. The final audit and visible rows for each actor must survive reopening. The ten separate model mutations cover nine unsafe actions with counterexamples and one unit mismatch. Multiple policies exercise the same cases.

When changing a rule, inspect the expected state by hand, record why any outcomes must change, and add a regression that fails without the fix. Keep the input, expected outcome and explanation together.

## Rule change preflight

Run `cargo test --locked --test vdl preflight:: -- --nocapture`. The [tests and five proposals](../crates/vdb-core/tests/vdl/preflight.rs) replay the 72 requests under each storage policy and check one proposed model per final snapshot. They compare affected actions, errors, guard transitions and exact data findings with `--full`. They also check hand-written expected keys and conditions. Solver witness values can differ.

Counts below are **reused / attempted** with all certificates stored. Each proposal changes a business rule or a numeric bound. Three also request a strict action guarantee through `ensure`. A failed guarantee blocks that action at compile time. A row rule alone can instead add a runtime check.

| Model and proposed change | Action impact | Stored data findings | Solver queries | Static goals | Groups |
| --- | --- | --- | ---: | ---: | ---: |
| Reservations, 45-minute limit and 90-minute room buffer | `reserve` fails `shortBooking` | Bookings 2 and 3 each last 60 minutes and the pair has a 60-minute gap | 18/64 | 7/22 | 6/9 |
| HR, pending leave also consumes quota | `submit` needs `withinQuota` at runtime | Employee 1 has 8 days against 5 | 67/76 | 21/24 | 5/7 |
| Health, prescription begins after visit day | `prescribe` fails `nextDay` | Prescription 3 starts on the date of visit 20 | 45/52 | 20/23 | 8/11 |
| Logistics, keep 3 units in stock | `ship` fails `keepReserve` | Stock 2 has 2 units | 7/76 | 1/20 | 6/8 |
| SaaS, maximum file size 64 | `upload` takes the narrower input type | Document 3 has size 100 | 14/76 | 4/23 | 7/7 |
| **Total** | **3 actions fail compilation** | **7 findings** | **151/344** | **53/112** | **32/42** |

Static goals count successful primary proofs reached before any failure. The 112 goals come from these proposals, including partial plans. They are a subset of 344 queries. Cached feasibility checks and counterexamples can also avoid solver calls. Unchanged expressions can need fresh proofs when the surrounding assumptions change.

The original full-storage snapshots had 40 certificates. The candidates reused 32 of them and required 42 row or group checks in total. That saves 76.2% of checks at this granularity. The automatic and adaptive policies stored zero group certificates for these short histories. Both still reused the same 151 solver answers. The tests cover partially cached groups separately by warming a single stock key and changing the order of the rules.

### Automatic storage on larger snapshots

The same proposals run on [synthetic seeds](../crates/vdb-core/benchmarks/datasets.rs) with 64 groups and 12 child rows per group in each domain. These are fresh stores before workload adaptation. Each report must agree with a full check.

| Domain | Stored before | Reused | Candidate groups |
| --- | ---: | ---: | ---: |
| Reservations | 192 | 128 | 1,728 |
| HR | 128 | 64 | 1,664 |
| Health | 128 | 64 | 960 |
| Logistics | 0 | 0 | 256 |
| SaaS | 128 | 128 | 192 |
| **Total** | **576** | **384** | **4,800** |

Automatic storage reused 66.7% of the available certificates, covering 8.0% of candidate groups. A cached group can eliminate many pair comparisons. Neither percentage estimates elapsed time. The [preflight guide](preflight.md) explains snapshot costs, status values and the read-only API.

## Exhaust bounded state spaces

The [finite tests](../crates/vdb-core/tests/vdl/exhaustive.rs) compare the compiler and database with direct Rust arithmetic. The reference calculations use neither VDL expressions nor a solver.

| Model | Exhausted space | Checks |
| --- | --- | --- |
| Stock | 4 initial quantities × 3 positive requests | 6 debits, 6 guard failures, balances and rollback |
| Compiler | 4 candidate upper bounds over the same 12 inputs | Every valid bound must compile. A rejected bound must produce a concrete violating pair that satisfies the guard |
| Two bins | 2 items, each with 2 destinations and 3 possible quantities | 30 valid seeds, 6 invalid seeds, fixed capacity 2 per bin |
| Reassignment | 30 valid seeds × 2 selected items × 2 destinations × 3 quantities | 308 commits and 52 rejections per proof policy, plus restoration and reopen checks |

The bin test recalculates both group totals from the two candidate rows. After a successful move it returns the item through a second verified transaction so later trials also exercise updated proof histories. These restoration writes are excluded from the 360 cases. The checks exhaust these one-step transitions for fixed row identities and bounded inputs. They do not cover arbitrary programs, unbounded sequences or all thread schedules. See the [workloads and failure injection tests](../research/benchmarks/README.md) for separate concurrency and restart coverage.
