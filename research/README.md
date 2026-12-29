# VDB verification research

The live implementation, tests and measurement tools are in [vdb-core](../crates/vdb-core). The [Rust benchmark guide](benchmarks/README.md) describes the current workloads and links to the original measurements. The [test guide](../docs/verification.md) explains the guarantees and limits of the finite checks.

## Archived pilot

The [pilot-archive tag](https://github.com/chuckgu/vdb/tree/pilot-archive) preserves the last complete Python reference, its original tests, the differential benchmark drivers, report generators and their shared inputs. It also includes the Rust regression tests that replaced the live comparison. To inspect or reproduce a historical run in a separate checkout, run the following from the repository root.

```sh
git fetch origin tag pilot-archive
git worktree add --detach ../vdb-pilot pilot-archive
```

Use the instructions in that checkout. The main branch needs no Python to build, test or benchmark the engine. Release packaging still uses Python on GitHub runners.

## Design notes for future policy changes

These ideas were explored in the pilot. The current Rust engine seals a model when creating the database and has no policy migration or merge command.

- [Policy evolution](https://github.com/chuckgu/vdb/blob/pilot-archive/research/pilot/EVOLUTION.md) separates logical implication from checking today's rows. An old invariant can justify a new one for every legal state. If implication fails, a new rule can still hold on this snapshot. Track the dependencies of reusable facts, validate the rest, and check whether future actions preserve the new rule before publishing it.
- [Proposal merging](https://github.com/chuckgu/vdb/blob/pilot-archive/research/pilot/MERGE.md) compares proposed edits against a common base version. Isolate conflicting proposals, compile the remaining combination and check it against current data. Recheck the base version before committing the definition and its evidence together.
