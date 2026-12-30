//! Shared synthetic data for proof benchmarks and policy preflight tests.
use super::{Seed, row};
use serde_json::json;

pub(super) fn opening(domain: &str, groups: i64, per: i64) -> Seed {
    let mut seed = Seed::new();
    let mut add = |name: &str, v| seed.entry(name.into()).or_default().push(row(v));
    for g in 1..=groups {
        match domain {
            "reservation" => add("Room", json!({"id":g,"seats":12})),
            "hr" => add("Employee", json!({"id":g,"quota":200})),
            "health" => {
                add("Patient", json!({"id":g}));
                add("Visit", json!({"id":g,"patient":g,"day":1}))
            }
            "logistics" => add(
                "Stock",
                json!({"id":g,"initial":100,"available":100-per,"outbound":per,"capacity":100}),
            ),
            "saas" => {
                add("Tenant", json!({"id":g,"quota":500}));
                add("Folder", json!({"id":g,"tenant":g}))
            }
            _ => unreachable!(),
        }
        for j in 1..=per {
            let id = (g - 1) * per + j;
            match domain {
                "reservation" => add(
                    "Booking",
                    json!({"id":id,"room":g,"guest":g,"party":1,"start":j*5,"end":j*5+3,"active":1}),
                ),
                "hr" => add(
                    "Leave",
                    json!({"id":id,"employee":g,"start":j,"end":j+1,"status":1,"days":1}),
                ),
                "health" => add(
                    "Prescription",
                    json!({"id":id,"visit":g,"patient":g,"drug":j,"start":3,"end":5,"active":1}),
                ),
                "logistics" => add("Shipment", json!({"id":id,"sku":g,"qty":1,"active":1})),
                "saas" => add(
                    "Document",
                    json!({"id":id,"folder":g,"tenant":g,"title":j,"size":1}),
                ),
                _ => unreachable!(),
            }
        }
    }
    seed
}
