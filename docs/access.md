# Caller identity and action permissions

The host authenticates the user or service, selects one active role and, for scoped models, fixes the tenant. VDB checks that context against the model stored in the database on every write. An agent can choose an action and its public arguments. It cannot select its role or supply a host-bound argument over JSON Lines.

**Use the [source build](install.md#build-from-source) for this feature.** The v0.1.0 archives predate these policies. Existing databases keep their original models. Create a new database with the reviewed model and a validated seed to enable a policy. Opening an older file does not retrofit grants.

## Try a denied write

Run these commands in a trusted checkout with `vdb` on your PATH. The two example files simulate claims that a host has already authenticated. Keep the files and command line under host control.

```sh
echo '{"id":7,"role":"shipping"}' > shipping.json
echo '{"id":8,"role":"receiving"}' > receiving.json
model=examples/domains/logistics
vdb check-call "$model.json" restock '{"sku":1,"qty":1}' --caller-file receiving.json
vdb vdl-init stock.redb "$model.json" "$model.seed.json"
vdb vdl-open stock.redb --caller-file shipping.json <<'JSONL'
{"op":"run","action":"restock","args":{"sku":1,"qty":1}}
{"op":"read","table":"Stock"}
JSONL
vdb vdl-open stock.redb --caller-file receiving.json <<'JSONL'
{"op":"run","action":"restock","args":{"sku":1,"qty":1},"expected_revision":1}
{"op":"read","table":"Stock"}
JSONL
```

The preflight reads only the model, claims and arguments. The shipping request fails with `forbidden`, leaving 10 available units. The receiving request commits revision 2 with 11 units. Try the preflight with `shipping.json` to see the denial without opening a database. A permitted request can still fail a capacity check.

## Declare the policy

- Declare unique, case-sensitive role names in `access.roles`. Every action then needs a nonempty `allow` list of declared roles. There is no implicit administrator role, inheritance or wildcard. Missing grants, duplicates, unknown roles and policy fields on an unprotected model fail compilation.
- To use an ID inside expressions, set `access.identity` to an entity reference such as `@Employee`. On each applicable action, `bind` names a typed symbol supplied from `Caller.id`. The action must load that entity via `rows` using the symbol. The compiler rejects a collision with `params` or an attempt to create the identity row. The database verifies that the row exists in the transaction snapshot.
- `vdb compile MODEL.json` reports each action's public `params`, `access.allow`, optional `access.binding`, proofs and remaining checks. A model without `access` has legacy write semantics. The Rust `run_as` API and `--caller-file` reject such models with `policy`. Legacy `Store::run` and `--actor` cannot authorize protected actions.

| Model | Example grants |
| --- | --- |
| [Reservation](../examples/domains/reservation.json) | `bookingAgent` reserves, reschedules and cancels. `venueAdmin` resizes and purges. |
| [HR](../examples/domains/hr.json) | `employee` submits and withdraws their own leave. `manager` approves another employee's leave. `hrAdmin` changes quotas and purges. |
| [Health](../examples/domains/health.json) | `registrar` and `clinician` record visits. The registrar corrects dates. The clinician prescribes, extends and stops prescriptions. |
| [Logistics](../examples/domains/logistics.json) | `shipping` ships and returns. `receiving` restocks. `warehouseAdmin` resizes and purges. |
| [SaaS](../examples/domains/saas.json) | `editor` and `tenantAdmin` create folders. The editor manages documents. Only the tenant administrator resizes the plan. Both require a tenant. |

## Prove who may approve

HR declares `"identity":"@Employee"` and binds `reviewer` to the caller on `approve`. A manager sends only `{"op":"run","action":"approve","args":{"key":1}}`. Even a matching `reviewer` argument is rejected. At execution, `independentReview` compares the authenticated ID with the applicant in the locked snapshot.

The compiler proves `separateReviewer` under that guard. The reviewer differs from the original applicant and the update preserves the applicant. Deleting the guard from the model makes compilation fail with an `unsafe_action` counterexample. It also proves that submission records the caller and that withdrawal preserves ownership under `ownLeave`. The [verification results](verification.md#caller-and-role-coverage) separate these proofs from checking a known role.

## Trust boundary

The CLI loads `--caller-file` once. A protected session requires a positive integer `id` and an exact `role`. A scoped session also requires a positive `tenant`, for example `{"id":47,"role":"editor","tenant":1}`. This tenant supplies VDL's `actor`. End the session and authenticate again when claims change. The [Rust API](embedding.md) accepts host claims per call.

VDB does not verify credentials, issue roles or check revocation. Anyone controlling the executable, database, model, host claims or CLI flags is trusted. Give untrusted agents only a mediated request channel and keep those resources out of reach. Grants cover named write actions. All valid session roles can use `read` within tenant scope and inspect `explain`. If a role should see fewer tables or rows, restrict those operations at the host boundary. Keep audit, proof inspection and seed import administrative.
