# VDB

**An embedded database that checks what an agent is allowed to change.**

[한국어](docs/README.ko.md) · [Install](docs/install.md) · [Write a model](docs/model.md) · [CLI](docs/cli.md) · [Contribute](CONTRIBUTING.md) · [MIT](LICENSE)

An inventory agent asks to ship seven units. There are six left. Where should that decision live when a second agent can change the same stock?

VDB lets you define a `ship` action once, alongside the data it protects. The compiler proves that the action conserves inventory and records a shipment for the exact amount debited. At commit time the database checks the available stock against the current state. A rejected request leaves both tables unchanged.

VDB runs locally as a Rust library or a JSON Lines CLI. The database, its model and reusable verification results live in one redb file.

## Try it in a minute

Install [Rust 1.90+](https://rustup.rs/) and [Z3](docs/install.md), then run the following in a directory where you can create a file.

```sh
cargo install --locked --git https://github.com/chuckgu/vdb.git vdb-core
vdb demo shop.redb
```

The demo creates a real database, ships four of ten units, attempts to ship seven more, then closes and reopens the file.

```json
{"ok":true,"value":{"file":"shop.redb","shipped":4,"rejected":7,"condition":"inStock","available":6,"revision":2,"reopened":true}}
```

Now act on the same data. Return the shipment, then try returning it a second time.

```sh
vdb vdl-open shop.redb <<'JSONL'
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"read","table":"Stock"}
JSONL
```

The first return restores the ten units. The second fails with `onlyOnce`. The session continues, so the final read shows what actually committed. Use a fresh filename to repeat the demo.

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

Run `vdb compile examples/domains/logistics.json` from a checkout to inspect every action. For `ship`, the plan distinguishes three kinds of checks.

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

## Where it fits today

VDB is an **early developer preview** for local, structured workflows. It supports bounded integers, references, group sums and named transactions. Multiple threads can share a store. redb serializes writes. The host authenticates callers and protects the file. Rules cover what you declare, and a valid action can still be the wrong action for a user's intent.

The current release has no SQL endpoint, network service or automatic schema migration. Read the [trust and recovery notes](docs/architecture.md) before using real data.

## Help build VDB

Bring a business rule that is hard to enforce across writes. A tiny model, two requests and an expected outcome make a useful first contribution. We also welcome counterexamples, better diagnostics and language bindings.

- [Choose a first task and run the tests](CONTRIBUTING.md)
- [Report a bug or propose a model](https://github.com/chuckgu/vdb/issues/new/choose)
- [Explore the design and measurements](research/README.md)

Licensed under the [MIT License](LICENSE).
