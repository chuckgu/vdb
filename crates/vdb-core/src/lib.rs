//! VDB persistent integer table core. No Python runtime or external DB server.
#![forbid(unsafe_code)]

mod json;
mod schema;
mod store;
pub mod vdl;

pub use json::parse;
pub use schema::{Row, Schema, SumRule, TableSpec, TypeSpec};
use serde::Serialize;
use std::fmt::{self, Display};
pub use store::{Audit, Core, Mutation, Receipt, Snapshot, Transaction};

#[derive(Debug, Serialize)]
pub struct Error {
    pub code: &'static str,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub condition: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub counterexample: Option<Box<Row>>,
}

impl Error {
    pub fn new(code: &'static str, message: impl Display) -> Self {
        Self {
            code,
            message: message.to_string(),
            condition: None,
            counterexample: None,
        }
    }
}

impl Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}
impl std::error::Error for Error {}

pub type Result<T> = std::result::Result<T, Error>;

trait Storage<T> {
    fn storage(self) -> Result<T>;
}

impl<T, E: Display> Storage<T> for std::result::Result<T, E> {
    fn storage(self) -> Result<T> {
        self.map_err(|e| Error::new("storage", e))
    }
}
