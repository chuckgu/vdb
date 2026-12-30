# Preview a rule change

Run `vdb vdl-preflight FILE CANDIDATE.json` on a **closed** verified database. Supply a complete VDL model. The command opens redb read-only, checks all candidate actions and stored data, and reports which proofs it reused. It cannot install the model or repair the file. Use a [build from main](install.md#build-from-source). The v0.1.0 download predates this command.

## Try a safety stock rule

Run from the repository root. This example uses `jq` to edit two fields and select the interesting parts of the JSON output. You can also edit a copy of the model in a text editor.

```sh
model=examples/domains/logistics
vdb vdl-init warehouse.redb "$model.json" "$model.seed.json" --all-proofs
jq '.rules.reserveFloor = {"each":"Stock","assert":"available >= 3"}
    | .actions.ship.ensure.keepReserve = "new.Stock.available >= 3"' \
    "$model.json" > proposed.json
vdb vdl-preflight warehouse.redb proposed.json > preview.json
jq '.value | {revision,status,ship:.actions.ship.error,
    floor:.rules.reserveFloor,solver_queries,static_goals,groups}' preview.json
vdb vdl-preflight warehouse.redb proposed.json --full > full.json
vdb vdl-audit warehouse.redb
```

The report at revision 1 is `blocked` for two independent reasons.

- **Action.** The existing `inStock` guard permits shipping the entire stock. Z3 finds a counterexample to the proposed `keepReserve` postcondition. This is a hypothetical input and pre-state. A guard such as `Stock.available >= qty + 3` would prove the postcondition.
- **Stored data.** `Stock` key 2 has only two available units and violates `reserveFloor`. A stronger guard cannot repair that row. The original three rules still have six valid certificates. The two new row checks must run.

Try deleting just `keepReserve` from the proposal. A row rule by itself can become a runtime check on `ship`. VDB reports that check under `new_runtime`. The existing stock violation still blocks the model. Use a fresh file name if repeating initialization.

## Read the result

`ok: true` indicates that the command produced a report. Check `value.status` before making a decision. For example, `jq -e '.ok and .value.status == "pass"' preview.json` exits unsuccessfully for the example above.

| Status | Meaning |
| --- | --- |
| `blocked` | An entity has an empty domain, the action set is empty, an action cannot compile, or stored data violates the proposal |
| `review` | The checks passed, but an action was added, removed or affected, a rule was removed, or access, scope or types changed |
| `pass` | The checked snapshot satisfies the candidate with none of the review triggers above |

- `actions` distinguishes `broken`, `changed`, `added`, `removed` and `unchanged`. A broken action reports its first compiler error. Checking continues with other actions and data. Affected actions that compile show their runtime checks and witnesses. `new_runtime` identifies checks without a previous runtime check of the same kind and name. A stricter predicate can retain the same name.
- `rules` names the changed predicates. `violations` counts failed checks. One row may appear in several findings. An `each` finding identifies the row, `pairs` reports one failing orientation per unordered pair, `link` includes both endpoints, and `sum` gives the parent key, total as a decimal string, comparator and limit. `range_violations` lists field bounds and actual values.
- Scope and action grants govern future operations. The report flags changes to these policies. It cannot infer historical callers from stored rows, prove that permissions match organizational intent, or predict every future rejection.
- Preflight supports changed numeric bounds with stable entity names, columns, declared field types, references and units. Structural changes require a separate migration. Invalid JSON, an unusable catalog, storage errors and inconclusive solver results stop inspection with a nonzero exit and an error on stderr.

## What is reused

`--full` disables reuse for the candidate and repeats all candidate queries and data checks. Both paths audit the physical rows and references and inspect the installed model and evidence at one revision. A missing or damaged cache triggers read-only fallback to validation and fresh queries. An integrity failure such as a mismatch with sealed rows stops the check. Inspect `cache_verified` before interpreting zero hits.

| Counter | Unit of work |
| --- | --- |
| `solver_queries` | All candidate solver calls, including feasibility, counterexample search and guard minimization |
| `static_goals` | Successful primary proof goals, a subset of solver calls. Includes goals reached before a later failure in the same action |
| `groups` | One row for `each`, one partition for `pairs`, one parent for `link` or `sum`, including parents with no children |

Each counter reports `reused` and `total`. Query hits require the same ordered variables, assumptions, goal and witness request. The compiler still checks names, types and policy coverage. Group hits require an identical parsed rule with the same name and a verified certificate for that exact key at the inspected snapshot. Rule order may change. A modified predicate with identical input columns gets no old group certificates. Field ranges are checked separately. Automatic storage can choose to save no certificates on a small DB.

These are counts of work avoided. The same previous solver answer can serve multiple identical queries. A group can contain many rows. Preflight still reads the snapshot, constructs indexes and holds findings in memory. Pairwise checks can be quadratic within a group. Use the [five-domain comparison](verification.md#rule-change-preflight) to reproduce the measurements.

## Rust and concurrent writes

`Store::preflight_file(path, candidate, PreflightMode::Reuse)` is the offline API. A trusted host with an open store can call `store.preflight(candidate, PreflightMode::Full)` or `PreflightMode::Reuse` while writers commit. Data and certificates come from the same redb snapshot. A later revision needs its own check. Keep this operation administrative because it inspects all tenants and may expose keys, values and policy details. No report authorizes an action or a migration.
