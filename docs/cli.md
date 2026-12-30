# CLI reference

Run `vdb --help` for the command list. Examples use a POSIX shell and the repository root. Use the [source build](install.md#build-from-source) for the current models and access checks. The v0.1.0 archives use the original models without caller policies. The embedded demo runs from any writable directory.

## Create a verified database

```sh
vdb demo demo.redb
vdb compile examples/domains/reservation.json
vdb vdl-init rooms.redb examples/domains/reservation.json examples/domains/reservation.seed.json
```

`demo [FILE]` defaults to `vdb-demo.redb`. It creates and audits an inventory example. `compile` emits a JSON plan keyed by action name. `vdl-init FILE MODEL SEED` compiles the model, validates the complete seed and creates a new file at revision 1. A seed is a JSON object mapping every entity name to an array of rows, including empty arrays.

| Creation option | What gets persisted |
| --- | --- |
| Default | The compiler selects entire rules and periodically reconsiders the selection |
| `--adaptive-proofs` | Individual rows or groups selected from actual transaction accesses |
| `--all-proofs` | All available row and group certificates |

The choice stays with the file. All three modes enforce the same declared rules. [Review the memory, disk and restart trade-offs](../research/benchmarks/KEYS.md).

## Send requests

```sh
echo '{"id":7,"role":"shipping"}' > shipping.json
vdb check-call examples/domains/logistics.json returnGoods '{"key":1,"sku":1}' --caller-file shipping.json
vdb vdl-open demo.redb --caller-file shipping.json <<'JSONL'
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1},"expected_revision":2}
{"op":"read","table":"Stock"}
{"op":"explain"}
JSONL
```

Each line receives one flushed JSON response. A request can fail while the session continues, so always inspect `ok`. Setup failures print a JSON error on stderr and exit with a nonzero status. Close stdin to end the session.

- `run` executes one named action atomically. An optional `expected_revision` prevents a write based on stale state. When you get `stale`, re-read the relevant state and decide whether the action is still appropriate.
- `read` returns the visible rows of a table. The current verified interface reads the full visible table, so avoid unbounded reads on large datasets.
- `explain` returns the model's compiled checks, including assumptions for conditional proofs.
- `check-call MODEL ACTION ARGS_JSON --caller-file FILE` validates a concrete request without opening a DB. Live guards still apply at execution.
- The host authenticates and fixes one caller per session. For [SaaS](../examples/domains/saas.json) supply a file such as `{"id":47,"role":"editor","tenant":1}`. The legacy `--actor` flag only applies to models without `access`. Never let an agent choose flags or edit the host file. See [caller permissions](access.md).

## Preview a rule change

Close the database, then run `vdb vdl-preflight FILE CANDIDATE.json`. Add `--full` to check the same candidate without proof reuse. Check `value.status` for `pass`, `review` or `blocked`. A successful inspection can report a blocked change. [Try the inventory proposal](preflight.md) to see a failing action, a stored row violation and proof reuse in one read-only report.

## Inspect a database

Close any existing session for this file first. These commands expose global information and belong on the trusted host.

```sh
vdb vdl-audit demo.redb
vdb vdl-proofs demo.redb
vdb vdl-proofs demo.redb dispatched 1
```

An audit recomputes rule validity and checks persisted facts, row counts, references and the data digest. A proof report includes the policy, revision, rule dependencies and last commit statistics. `sample_keys` shows up to 16 stored IDs per rule. A group ID means the row key for `each`, parent key for `sum` and `link`, or partition key for `pairs` (0 for an unsplit relation). For one key, inspect `persisted`, `established_at` and `input_rows`. An unstored fact is reconstructed on request. Sum values are strings to preserve 128-bit precision.

## Storage-only files

The separate `init FILE SCHEMA`, `open FILE` and `audit FILE` commands provide low-level storage with range, reference and aggregate checks. This interface cannot open a VDL file. The [inventory schema](../examples/core/inventory.json) and [JSON Lines session](../examples/core/inventory.jsonl) illustrate transactions. EOF rolls back uncommitted staged writes.
