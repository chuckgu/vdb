# VDB

**An embedded database that checks what an agent is allowed to change.**

[한국어](docs/README.ko.md) · [Install](docs/install.md) · [Write a model](docs/model.md) · [CLI](docs/cli.md) · [Contribute](CONTRIBUTING.md) · [MIT](LICENSE)

An inventory agent asks to ship seven units. There are six left. Where should that decision live when a second agent can change the same stock?

VDB lets you define a `ship` action once, alongside the data it protects. The compiler proves that the action conserves inventory and records a shipment for the exact amount debited. At commit time the database checks the available stock against the current state. A rejected request leaves both tables unchanged.

VDB runs locally as a Rust library or a JSON Lines CLI. The database, its model and reusable verification results live in one redb file.

## Try it in a minute

[Download a portable build](https://github.com/chuckgu/vdb/releases/latest) for your computer. It includes Z3 and five example models. No Rust, Python or separate Z3 installation is required.

| System | Intel or AMD (x86-64) | Apple silicon or ARM64 |
| --- | --- | --- |
| macOS 15+ | [vdb-macos-x86_64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-macos-x86_64.tar.gz) | [vdb-macos-arm64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-macos-arm64.tar.gz) |
| Linux | [vdb-linux-x86_64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-linux-x86_64.tar.gz) | [vdb-linux-arm64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-linux-arm64.tar.gz) |
| Windows | [vdb-windows-x86_64.zip](https://github.com/chuckgu/vdb/releases/latest/download/vdb-windows-x86_64.zip) | [vdb-windows-arm64.zip](https://github.com/chuckgu/vdb/releases/latest/download/vdb-windows-arm64.zip) |

[Check the download and system requirements](docs/install.md), extract the whole archive, then open a terminal in the folder containing both VDB and Z3.

```sh
# macOS or Linux
./vdb demo shop.redb
```

```powershell
# Windows PowerShell
.\vdb.exe demo shop.redb
```

The demo creates a real database, ships four of ten units, attempts to ship seven more, then closes and reopens the file.

```json
{"ok":true,"value":{"file":"shop.redb","shipped":4,"rejected":7,"condition":"inStock","available":6,"revision":2,"reopened":true}}
```

For the **v0.1.0 download**, return the shipment twice in a POSIX shell. [PowerShell instructions](docs/install.md#return-a-shipment-in-powershell) use the same requests.

```sh
./vdb vdl-open shop.redb <<'JSONL'
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"read","table":"Stock"}
JSONL
```

The first return restores the ten units. The second fails with `onlyOnce`. The session continues, so the final read shows what actually committed. Use a fresh filename to repeat the demo.

### Caller permissions on main

The [source build](docs/install.md#build-from-source) protects every action in the five examples. For a demo database created by this build, use the following command with the same JSON Lines. The host chooses the caller and controls the file.

```sh
echo '{"id":7,"role":"shipping"}' > shipping.json
vdb vdl-open shop.redb --caller-file shipping.json
```

The shipping role can return a shipment. Only the receiving role can restock. In the leave model a manager sends just the leave key. VDB binds the reviewer to the caller and rejects self-approval. [Try a denied call without opening a DB](docs/access.md) or [inspect all 62 role and action combinations](docs/verification.md#caller-and-role-coverage). Databases created with old models retain their original rules.

## What gets verified?

The [inventory model](examples/domains/logistics.json) includes this rule.

```json
{
  "conserved": {
    "each": "Stock",
    "assert": "initial == available + outbound"
  }
}
```

Run `./vdb compile examples/domains/logistics.json` from the extracted folder to inspect every action. For `ship`, the plan distinguishes three kinds of checks.

| Question | Where VDB answers it |
| --- | --- |
| Does the shipment debit the exact quantity it records? | Proved when the model is compiled |
| Can available stock become negative? | Proved safe assuming the named `inStock` guard passes |
| Does this SKU have enough stock right now? | Checked against the transaction snapshot |

A model compiles to a set of named actions. Applications supply typed arguments. The engine checks outstanding conditions, commits the data and proof updates atomically, and returns a revision or a named error. You can [inspect the evidence](docs/cli.md#inspect-a-database) and [audit the file](docs/architecture.md) independently.

## Start with a model

| Example | What it protects |
| --- | --- |
| [Reservations](examples/domains/reservation.json) | Room capacity and overlapping bookings |
| [Leave requests](examples/domains/hr.json) | Independent approval and employee quotas |
| [Medical records](examples/domains/health.json) | Patient identity and visit dates in synthetic records |
| [Inventory](examples/domains/logistics.json) | Stock conservation and duplicate returns |
| [Multi-tenant SaaS](examples/domains/saas.json) | Tenant boundaries, storage limits and unique titles |

[Each example has a seed file](examples/README.md). [Build your own model](docs/model.md) or [embed VDB in Rust](docs/embedding.md).

## Preview a rule change on main

What would break if every warehouse had to keep three units in reserve? [Run a read-only preflight](docs/preflight.md) to see which actions fail compilation, which checks must run at execution and which stored keys already violate the rule.

```sh
vdb vdl-preflight warehouse.redb proposed.json
```

The [five-domain comparison](docs/verification.md#rule-change-preflight) shows which solver results and row or group certificates carry over to a new model. The command reports the inspected revision and leaves the database unchanged.

## Where it fits today

VDB is an **early developer preview** for local, structured workflows. It supports bounded integers, references, group sums and named transactions. Multiple threads can share a store. redb serializes writes. The host authenticates callers and protects the file. Rules cover what you declare, and a valid action can still be the wrong action for a user's intent.

The current release has no SQL endpoint, network service or automatic schema migration. Read the [trust and recovery notes](docs/architecture.md) before using real data.

## Help build VDB

Bring a business rule that is hard to enforce across writes. A tiny model, two requests and an expected outcome make a useful first contribution. We also welcome counterexamples, better diagnostics and language bindings.

- [Choose a first task and run the tests](CONTRIBUTING.md)
- [Report a bug or propose a model](https://github.com/chuckgu/vdb/issues/new/choose)
- [See how 72 transactions, 10 invalid models and bounded state spaces are tested](docs/verification.md)
- [Run the Rust benchmarks](research/benchmarks/README.md)

Licensed under the [MIT License](LICENSE).
