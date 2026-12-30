# Model a write in VDL

A VDL 1 model is a JSON document. Start with a rule you want every committed state to satisfy, then list the actions that may change that state.

This minimal example uses legacy VDL without caller restrictions. For an agent-facing model, [declare roles and bind the caller](access.md).

Save the following model as `counter.json`. The counter can increase up to its configured limit.

```json
{
  "version": 1,
  "types": {
    "Count": ["Item", 0, 1000],
    "Step": ["Item", 1, 1000]
  },
  "entities": {"Counter": {"used": "Count", "limit": "Count"}},
  "rules": {
    "withinLimit": {"each": "Counter", "assert": "used <= limit"}
  },
  "actions": {
    "take": {
      "params": {"key": "@Counter", "amount": "Step"},
      "rows": {"Counter": "key"},
      "require": {"fits": "Counter.used + amount <= Counter.limit"},
      "write": {"Counter": {"update": {"used": "Counter.used + amount"}}},
      "ensure": {"exact": "new.Counter.used == Counter.used + amount"}
    }
  }
}
```

Run these commands beside the model.

```sh
echo '{"Counter":[{"id":1,"used":0,"limit":5}]}' > counter.seed.json
vdb compile counter.json
vdb vdl-init counter.redb counter.json counter.seed.json
vdb vdl-open counter.redb <<'JSONL'
{"op":"run","action":"take","args":{"key":1,"amount":4}}
{"op":"run","action":"take","args":{"key":1,"amount":2}}
{"op":"read","table":"Counter"}
JSONL
```

Expect one accepted request, one `fits` rejection and a final `used` value of 4. Try changing the update to `Counter.used + amount + 1` and compiling again. The compiler must establish the declared `exact` postcondition before installing an action.

## Model vocabulary

- `types` gives each bounded integer a unit and inclusive minimum and maximum. A quantity in days cannot be added to a byte count. Entities have an implicit positive `id`. Use `@Entity` for typed keys and references.
- `access.roles` defines the available roles. Each protected action lists permitted roles in `allow`. With `access.identity`, an action can `bind` a typed symbol to the host caller ID.
- `rows` maps an entity to the parameter or bound identity naming the row to read or write. An action can edit one row per named entity. It can change multiple entities in the same transaction.
- `require` names preconditions. `write` describes an insert, update or deletion. Expressions refer to the original rows. An `ensure` condition can mention `new.Entity.field`.
- Rules constrain the seed and future commits. Expressions support integer arithmetic in the supported linear fragment, comparisons and boolean operators. The compiler rejects unknown fields, incompatible units and unsupported expressions.

| Form | Use it for | Example |
| --- | --- | --- |
| `each` | One row | [Inventory conservation](../examples/domains/logistics.json) |
| `pairs` | Distinct rows of one entity, in both orders | [Overlapping bookings](../examples/domains/reservation.json) |
| `link` | A child and its referenced parent | [Visit and patient consistency](../examples/domains/health.json) |
| `sum` | Conditional grouped totals against a parent field | [Approved leave quota](../examples/domains/hr.json) |
| `scope` | Host-bound isolation across tables | [Tenant identity](../examples/domains/saas.json) |

## Read the plan

A `static` check with `basis: invariants` follows from the model and action. A `guarded` result depends on every condition in `assumptions`. A `runtime` check needs the actual request or data. Its counterexample illustrates why the compiler cannot generally assume it. An actual request can still succeed.

The model is stored in the database. Editing the source JSON does not migrate existing files. [Run a read-only preflight](preflight.md) against a proposed model to find affected actions and existing violations. Use a fresh file and test both positive and negative cases before putting a new model into service.
