//! cargo run --locked --example inventory -- example.redb
use vdb_core::vdl::{Caller, Model, Store};
use vdb_core::{Error, Result, Row, parse};

fn main() -> Result<()> {
    let path = std::env::args_os()
        .nth(1)
        .ok_or_else(|| Error::new("usage", "inventory FILE"))?;
    let model = Model::compile(include_str!("../../../examples/domains/logistics.json"))?;
    let caller = Caller {
        id: 1,
        role: "shipping".into(),
        tenant: None,
    };
    let seed = parse(include_str!(
        "../../../examples/domains/logistics.seed.json"
    ))?;
    let store = Store::create(&path, model, seed)?;
    let args = Row::from([("key".into(), 1), ("sku".into(), 1), ("qty".into(), 4)]);
    let receipt = store.run_as("ship", &args, &caller, Some(1))?;
    println!("Committed revision {}", receipt.revision);
    drop(store);
    let reopened = Store::open(path)?;
    println!("Audit {:?}", reopened.audit()?);
    Ok(())
}
