# Maintaining portable releases

[Portable releases](https://github.com/chuckgu/vdb/actions/workflows/release.yml) runs on GitHub-hosted machines. Each entry in [targets.json](../.github/release/targets.json) pairs a runner with a Rust target, an upstream Z3 archive and its SHA-256 digest.

## Test a candidate

Select **Run workflow** on the candidate branch. Changes to release tooling on `main` also start a dry run. These runs upload temporary Actions artifacts only. Each native job builds with `Cargo.lock`, checks the solver download, extracts the package into a fresh directory and runs the CLI with an isolated `PATH` and no `VDB_Z3`. The inventory demo must reopen successfully. An attempt to restock under the shipping role must fail with `forbidden`. A return must commit exactly once and the independent audit must report revision 3.

To test one native bundle locally, install Rust stable with the matching target, Python 3.12+ and curl. Run this on an x86-64 Linux host or substitute the matching target name on another host.

```sh
python3 .github/release/package.py build linux-x86_64
```

The package and a digest for the collector appear in `dist/`. Python is used only during packaging. The Z3 wheel is a ZIP source for the executable and its Windows runtime dependencies. The script reads specific files without installing or importing the wheel.

## Publish a version

1. Update the `vdb-core` version in [Cargo.toml](../crates/vdb-core/Cargo.toml) and regenerate the corresponding lockfile entry. Review the [release notes](../.github/release/notes.md) and the [install guide](install.md).
2. Verify Rust checks and all native builds on the intended commit. Confirm it is on `main` and that the version is unused.
3. Push an annotated tag named `vX.Y.Z` matching the crate version. Only a tag push can publish. Manual runs of **Portable releases**, including those on tags, only build artifacts.
4. Check the release page for all six archives and `SHA256SUMS`. Download the archive for your system and follow the install guide.

Tag builds repeat Rust CI and every native smoke test. The publishing job alone receives write permission. It verifies each downloaded artifact against the corresponding builder digest before calling `gh release create --verify-tag`. For transient runner failures, rerun the failed jobs. If a code fix is needed, use a new version and tag. Check for an unpublished draft after an interrupted upload.

### Recover after a hosted runner outage

First retry the unallocated job. If GitHub still cannot assign a runner, maintainers can run **Recover a release after runner unavailability** from `main`. Provide the failed tag run ID and a successful `main` push run ID from **Portable releases** while all artifacts are still available.

Recovery requires the tag's Rust checks to pass and GitHub to confirm that each missing job never acquired a runner. A failed build or smoke test blocks recovery. Only missing platforms use the earlier artifacts. The earlier commit must be an ancestor of the tag and may differ only in `README.md`, `CONTRIBUTING.md` and Markdown files directly under `docs/`. The release notes link both runs and compare their commits. This operation publishes the release.

## Update Z3

Get the platform wheels for the same release from the [Z3 project](https://github.com/Z3Prover/z3/releases) and compare their checksums with [PyPI](https://pypi.org/project/z3-solver/). Review the license, executable layout, native dependencies and minimum OS versions. Update the target URLs and digests, `Z3_VERSION` in [package.py](../.github/release/package.py), [Z3-LICENSE.txt](../.github/release/Z3-LICENSE.txt) and the install guide. Run a dry build for every target before tagging.
