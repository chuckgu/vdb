//! Policy and argument checks have no storage dependency. The host authenticates
//! the principal and chooses one active role before handing requests to VDB.
use super::*;
use crate::Row;
use serde::{Deserializer, Serialize};
use std::collections::BTreeSet;

/// Trusted session claims. Never deserialize these from an agent's action request.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Caller {
    pub id: i64,
    pub role: String,
    pub tenant: Option<i64>,
}

// Missing fields preserve legacy VDL. An explicit null must never turn off access checks.
pub(super) fn present<'de, D: Deserializer<'de>, T: Deserialize<'de>>(
    d: D,
) -> std::result::Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}

#[derive(Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub(super) struct Access {
    roles: Vec<String>,
    #[serde(default, deserialize_with = "present")]
    identity: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct Permission {
    pub allow: Vec<String>,
    /// The host supplies this symbol, which must select an existing identity row.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub binding: Option<Binding>,
}

#[derive(Debug, Serialize)]
pub struct Binding {
    pub name: String,
    pub identity: String,
}

fn policy(msg: impl std::fmt::Display) -> Error {
    Error::new("policy", msg)
}

fn validate_roles(roles: &[String]) -> Result<()> {
    let mut seen = BTreeSet::new();
    if roles.is_empty() {
        return Err(policy("empty role list"));
    }
    for role in roles {
        if name(role).is_err() || !seen.insert(role) {
            return Err(policy(format!("invalid or duplicate role {role}")));
        }
    }
    Ok(())
}

impl Access {
    pub(super) fn validate(&self, c: &Catalog) -> Result<()> {
        validate_roles(&self.roles)?;
        if let Some(typ) = &self.identity
            && !typ
                .strip_prefix('@')
                .is_some_and(|t| c.fields.contains_key(t))
        {
            return Err(policy("identity must reference an entity"));
        }
        Ok(())
    }
}

impl Permission {
    pub(super) fn compile(c: &Catalog, label: &str, a: &Action) -> Result<Option<Self>> {
        let Some(access) = &c.access else {
            if a.allow.is_some() || a.bind.is_some() {
                return Err(policy(format!("{label} needs an access declaration")));
            }
            return Ok(None);
        };
        let allow = a
            .allow
            .as_ref()
            .ok_or_else(|| policy(format!("missing allow on {label}")))?;
        validate_roles(allow)?;
        for role in allow {
            if !access.roles.contains(role) {
                return Err(policy(format!("unknown role {role} on {label}")));
            }
        }
        let binding = if let Some(alias) = &a.bind {
            let typ = access
                .identity
                .as_ref()
                .ok_or_else(|| policy("missing identity"))?;
            let table = &typ[1..]; // Validated by Access::validate.
            if a.params.contains_key(alias)
                || a.rows.get(table) != Some(alias)
                || matches!(a.write.get(table), Some(Edit::Insert(_)))
            {
                return Err(policy(format!(
                    "{label} must load {typ} from host binding {alias}"
                )));
            }
            Some(Binding {
                name: alias.clone(),
                identity: typ.clone(),
            })
        } else {
            None
        };
        Ok(Some(Self {
            allow: allow.clone(),
            binding,
        }))
    }
}

#[derive(Clone, Copy)]
pub(super) enum Context<'a> {
    Legacy(Option<i64>),
    Authenticated(&'a Caller),
}
impl Context<'_> {
    pub(super) fn tenant(self) -> Option<i64> {
        match self {
            Self::Legacy(actor) => actor,
            Self::Authenticated(caller) => caller.tenant,
        }
    }
}

impl Model {
    pub fn roles(&self) -> Option<&[String]> {
        self.catalog.access.as_ref().map(|a| a.roles.as_slice())
    }

    pub(super) fn scope(&self, tenant: Option<i64>) -> Result<()> {
        if !matches!(
            (&self.catalog.scope, tenant),
            (None, None) | (Some(_), Some(1..))
        ) {
            return Err(Error::new("scope", "invalid host context"));
        }
        Ok(())
    }

    /// Validate the host's claims against this model, including tenant scope.
    /// Fail closed when an application expecting authorization opens a legacy model.
    pub fn check_caller(&self, caller: &Caller) -> Result<()> {
        let roles = self
            .roles()
            .ok_or_else(|| policy("model has no access policy"))?;
        if caller.id <= 0 {
            return Err(Error::new("identity", "expected a positive caller id"));
        }
        if !roles.contains(&caller.role) {
            return Err(Error::new("forbidden", "unknown role"));
        }
        self.scope(caller.tenant)
    }

    /// Preflight a concrete call without a DB. The returned report grants no
    /// authority. Execution checks the caller again against the stored model.
    pub fn compile_call(&self, action: &str, args: &Row, caller: &Caller) -> Result<&Report> {
        self.prepare(action, args, Context::Authenticated(caller))
            .map(|plan| &plan.report)
    }

    pub(super) fn prepare(&self, action: &str, args: &Row, context: Context<'_>) -> Result<&Plan> {
        match context {
            Context::Authenticated(caller) => self.check_caller(caller)?,
            Context::Legacy(_) if self.catalog.access.is_some() => {
                return Err(Error::new("identity", "host caller required"));
            }
            Context::Legacy(actor) => self.scope(actor)?,
        }
        let plan = self
            .plans
            .get(action)
            .ok_or_else(|| Error::new("source", action))?;
        match (context, &plan.report.access) {
            (Context::Authenticated(caller), Some(permission))
                if permission.allow.contains(&caller.role) => {}
            (Context::Legacy(_), None) => {}
            _ => return Err(Error::new("forbidden", action)),
        }
        if args.len() != plan.report.params.len() {
            return Err(Error::new("shape", action));
        }
        for (k, typ) in &plan.report.params {
            let v = args.get(k).ok_or_else(|| Error::new("shape", k))?;
            let d = &self.catalog.types[typ];
            if !(d.min..=d.max).contains(v) {
                return Err(Error::new("input", k));
            }
        }
        Ok(plan)
    }
}
