# How VDB verifies a write

VDB embeds [redb](https://github.com/cberner/redb) for transactional storage and calls a local Z3 process to compile a model. The verified interface exposes named actions, reads and an explanation of the compiled plan.

## From model to commit

1. **Compile.** The [compiler](../crates/vdb-core/src/vdl/compiler.rs) checks declared types and units, generates proof obligations and asks Z3 which conclusions follow from the model. A guard can discharge a later obligation only when the runtime enforces that guard. Unsupported or inconclusive proofs cannot authorize a write.
2. **Check the seed.** The [runtime](../crates/vdb-core/src/vdl/runtime.rs) checks ranges, references and every declared rule. A top-level disjunct such as `a.room != b.room` makes a pair from different rooms valid in either direction. A proven separator permits within-group comparisons. Other predicates may require a quadratic scan.
3. **Authorize the call.** The [policy checks](../crates/vdb-core/src/vdl/access.rs) validate the host caller, role, tenant context and public argument types before taking the writer. No stored proof or prior preflight can grant authority.
4. **Serialize writes.** The writer obtains the redb write transaction before reading the current snapshot. It checks the expected revision, row keys, identity references, tenant boundaries and preconditions. It evaluates all edits against the old rows, then checks the final image including both sides of a changed reference.
5. **Publish.** The [dependency graph](../crates/vdb-core/src/vdl/graph.rs) stages facts, versions and checksums in the same transaction as the rows and reference counts. In-memory indexes change after durable commit. A rejected transaction contributes no committed samples or effects.
6. **Reopen.** VDB checks storage integrity, row counts, references, schema and proof metadata. Solver answers are replayed only when the model, proof format and regenerated queries match. Invalid cache metadata triggers validation and reconstruction. A mismatch between sealed data and rows fails the open.

## What a stored proof means

A certificate records that a rule held for a row or group in this database. It includes an input count, the last establishment revision and, for sums, a signed 128-bit total. An unchanged certificate is reusable because updates that can affect it pass through the same writer. It is local evidence under the engine's trust assumptions. It cannot authenticate a file from an untrusted party.

The default policy chooses entire rules. The optional [adaptive policy](../crates/vdb-core/src/vdl/graph/adaptive.rs) keeps a complete in-memory mapping from group to member IDs and selects individual facts. Frequently checked pair and link groups can cache rows. A missing sum is reconstructed from the group's members. A group change invalidates the affected inputs on both sides. Cold rules are checked on reopen, and the administrative audit checks every rule. The [benchmark notes](../research/benchmarks/KEYS.md) explain the costs and measured limits.

## Trust and recovery

- Only open trusted database files and models. Use OS permissions and a trusted host to control local files, solver selection and actor IDs. Checksums detect inconsistencies under these assumptions. They are not signatures or access controls.
- A host serving multiple users must authenticate requests before assigning the [caller ID, active role and tenant](access.md). Do not expose administrative commands, raw files or an unrestricted shell to agents.
- The engine proves properties of declared actions. It cannot infer omitted business rules, business intent or external events such as a payment settling. The health example uses synthetic data and makes no clinical decisions.
- Keep versioned backups. Close the database before copying its file. Verify a restored copy with `vdb vdl-audit FILE`. Retain the original on any integrity failure. Avoid switching formats in place.
- This preview supports local files and one redb writer at a time. It does not implement replication, online schema migration, network authentication or encrypted storage. Benchmark results on a single machine cannot predict production service levels.
