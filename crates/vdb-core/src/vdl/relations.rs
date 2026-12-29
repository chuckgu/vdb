//! Induction over an arbitrary unaffected neighbour or an arbitrary group.
//! Only one key per entity can be modified by an operation.
use super::*;

type Old = Named<Env>;
type After = Named<Option<Env>>;
fn post<'a>(after: &'a After, t: &str) -> Option<&'a Env> {
    after.get(t)?.as_ref()
}
fn implies(assumptions: Vec<String>, goal: String) -> String {
    format!("(=> (and {}) {goal})", assumptions.join(" "))
}
impl Rule {
    pub(super) fn preservation(
        &self,
        c: &Catalog,
        s: &mut Solver,
        old: &Old,
        after: &After,
    ) -> Result<String> {
        let t = &self.table;
        let u = &self.other;
        match &self.kind {
            Kind::Each => unreachable!(),
            Kind::Pairs => {
                let Some(row) = post(after, t) else {
                    return Ok("true".into());
                };
                let peer = c.symbols(t, "peer", s)?;
                let mut facts = c.facts(t, &peer)?;
                facts.push(format!("(distinct {} {})", peer["id"].code, row["id"].code));
                let both = |x: &Env| -> Result<String> {
                    Ok(format!(
                        "(and {} {})",
                        self.pair(x, &peer)?,
                        self.pair(&peer, x)?
                    ))
                };
                if let Some(prev) = old.get(t) {
                    facts.push(both(prev)?)
                }
                Ok(implies(facts, both(row)?))
            }
            Kind::Link { fk } => {
                let linked = |child: &Env, parent: &Env| -> Result<String> {
                    Ok(format!(
                        "(=> (= {} {}) {})",
                        child[fk].code,
                        parent["id"].code,
                        self.pair(child, parent)?
                    ))
                };
                let mut goals = vec!["true".to_string()];
                if let (Some(child), Some(parent)) = (post(after, t), post(after, u)) {
                    goals.push(linked(child, parent)?);
                }
                for (changed, other) in [(t, u), (u, t)] {
                    let Some(row) = post(after, changed) else {
                        continue;
                    };
                    let peer = c.symbols(other, &format!("{other}.peer"), s)?;
                    let mut facts = c.facts(other, &peer)?;
                    let id = &peer["id"].code;
                    if let Some(next) = after.get(other) {
                        // The joint case above handles the other changed endpoint.
                        let touched = next.as_ref().unwrap_or_else(|| &old[other]);
                        facts.push(format!("(distinct {id} {})", touched["id"].code));
                    } else if let Some(known) = old.get(other) {
                        for (k, v) in &peer {
                            facts.push(format!(
                                "(=> (= {id} {}) (= {} {}))",
                                known["id"].code, v.code, known[k].code
                            ));
                        }
                    }
                    let edge = |x: &Env| {
                        if changed == t {
                            linked(x, &peer)
                        } else {
                            linked(&peer, x)
                        }
                    };
                    if let Some(prev) = old.get(changed) {
                        facts.push(edge(prev)?)
                    } else if changed == u {
                        // No unchanged child could reference a fresh parent key.
                        facts.push(format!("(distinct {} {})", peer[fk].code, row["id"].code))
                    }
                    goals.push(implies(facts, edge(row)?))
                }
                Ok(format!("(and {})", goals.join(" ")))
            }
            Kind::Sum {
                fk,
                amount,
                limit,
                exact,
            } => {
                let g = s.fresh("group".into(), String::new()).code;
                let contribution = |row: Option<&Env>| -> Result<String> {
                    let Some(r) = row else { return Ok("0".into()) };
                    Ok(format!(
                        "(ite (and (= {} {g}) {}) {} 0)",
                        r[fk].code,
                        self.test.bind(r, true)?.code,
                        r[amount].code
                    ))
                };
                let delta = if after.contains_key(t) {
                    format!(
                        "(- {} {})",
                        contribution(post(after, t))?,
                        contribution(old.get(t))?
                    )
                } else {
                    "0".into()
                };
                let allowance = if let Some(r) = post(after, u) {
                    let prev = old.get(u).map_or("0", |p| p[limit].code.as_str());
                    format!(
                        "(ite (= {g} {}) (- {} {prev}) 0)",
                        r["id"].code, r[limit].code
                    )
                } else {
                    "0".into()
                };
                let op = if *exact { "=" } else { "<=" };
                Ok(format!("({op} {delta} {allowance})"))
            }
        }
    }
}
