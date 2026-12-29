# Runnable VDB models

Use the [current source build](../docs/install.md#build-from-source) for these [caller policies](../docs/access.md). Use a new filename for each model. Every directory path in these commands is relative to the repository root. The verified models work with the same Rust engine. The [catalog](domains/catalog.json) records historical coverage notes and is not an executable model.

```sh
name=logistics
vdb compile "examples/domains/$name.json"
vdb vdl-init "$name.redb" "examples/domains/$name.json" "examples/domains/$name.seed.json" --adaptive-proofs
echo '{"id":7,"role":"shipping"}' > shipping.json
vdb vdl-open "$name.redb" --caller-file shipping.json <<'JSONL'
{"op":"run","action":"ship","args":{"key":1,"sku":1,"qty":4}}
{"op":"read","table":"Stock"}
JSONL
vdb vdl-proofs "$name.redb" dispatched 1
vdb vdl-audit "$name.redb"
```

| Model | Initial data | First action to explore |
| --- | --- | --- |
| [Inventory](domains/logistics.json) | [Stock](domains/logistics.seed.json) | `ship` as `shipping` |
| [Reservations](domains/reservation.json) | [Rooms](domains/reservation.seed.json) | `reserve` as `bookingAgent` |
| [Leave requests](domains/hr.json) | [Employees](domains/hr.seed.json) | `submit` as `employee` |
| [Medical records](domains/health.json) | [Synthetic visits](domains/health.seed.json) | `prescribe` as `clinician` |
| [SaaS](domains/saas.json) | [Tenants and folders](domains/saas.seed.json) | `upload` as `editor` with `"tenant":1` |

For a smaller example written from scratch, see [the counter tutorial](../docs/model.md). For Rust, see [the inventory program](../crates/vdb-core/examples/inventory.rs). The [core](core) directory uses the separate storage-only commands.
