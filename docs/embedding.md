# Embed VDB in Rust

For the current developer preview, add a Git dependency to your application's `Cargo.toml`.

```toml
[dependencies]
vdb-core = { git = "https://github.com/chuckgu/vdb.git" }
```

Pin a reviewed commit with Cargo's `rev` option for reproducible builds. The crate is named `vdb_core` in Rust. See the [complete inventory example](../crates/vdb-core/examples/inventory.rs) or run it in a checkout.

```sh
cargo run --locked --release --example inventory -- example.redb
```

To execute an action against an existing file, pass a typed row and the revision on which the caller based its decision.

```rust
use vdb_core::{Result, Row};
use vdb_core::vdl::Store;

fn ship(store: &Store, revision: u64, shipment: i64, sku: i64, qty: i64) -> Result<u64> {
    let args = Row::from([
        ("key".into(), shipment),
        ("sku".into(), sku),
        ("qty".into(), qty),
    ]);
    let receipt = store.run("ship", &args, None, Some(revision))?;
    Ok(receipt.revision)
}
```

The third argument is the host-authenticated actor ID, or `None` for unscoped models. The fourth is an optional expected revision. Use `Arc<Store>` to share one handle across threads. A write returns a receipt only after commit. A failed guard includes the rule name in `Error.condition`.

`Store::create` uses rule-level storage. Choose `Store::create_with_policy(path, model, seed, ProofPolicy::Adaptive)` for per-key storage. `Store::open` reads the recorded policy. `Store::read` respects model scope. Keep `Store::audit`, `Store::proofs` and `Store::evidence` on the trusted administration side of the application.
