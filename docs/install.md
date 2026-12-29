# Install VDB

VDB ships as a single Rust executable named `vdb`. Use a trusted [Z3](https://github.com/Z3Prover/z3/releases) executable to compile verified models, run the embedded demo or rebuild missing model proofs. The storage-only commands work without Z3. The Rust build has no Python dependency.

## Get the prerequisites

Install [Rust with Cargo](https://rustup.rs/) (1.90 or later) and a native linker. Install Z3 using the package manager on your system.

```sh
# Debian / Ubuntu
sudo apt-get install build-essential z3

# macOS with Homebrew
brew install z3
```

Check `cargo --version` and `z3 --version`. The reference build used Z3 4.16.0. To use a specific binary, set `VDB_Z3` to its absolute path. Otherwise VDB looks for `z3` next to its own executable and then on `PATH`. Keep both locations trusted.

## Install from GitHub

```sh
cargo install --locked --git https://github.com/chuckgu/vdb.git vdb-core
vdb --version
vdb demo shop.redb
vdb vdl-audit shop.redb
```

The package name is `vdb-core`. The installed command is `vdb`. Add `$HOME/.cargo/bin` to your shell's PATH if the command cannot be found. For repeatable deployments, specify `--rev` followed by the full Git commit ID in the install command. Use `cargo uninstall vdb-core` to remove the executable. Your database files remain in place.

## Build from a checkout

```sh
git clone https://github.com/chuckgu/vdb.git
cd vdb
cargo install --locked --path crates/vdb-core
```

For a local build without installing, use `cargo build --locked --release --bin vdb` and run `./target/release/vdb`. When using a custom `CARGO_TARGET_DIR`, look in its `release` directory instead.

## Portable Linux builds

If you received the Linux x86-64 archive, extract it and run `./vdb --version` from the extracted directory. Run `./vdb demo shop.redb` to verify the included Z3 executable. Keep `vdb`, `z3` and the license notices together. The portable build needs glibc and libstdc++. It does not require Cargo or a running server.

## Common problems

| Symptom | Check |
| --- | --- |
| `unproved` or failure to launch Z3 | Verify the solver path and executable permission. A timeout or unknown result also stops compilation. |
| `storage` on creation | Choose a new filename in a writable directory. The demo and init commands refuse to overwrite existing files. |
| `format` | Use `vdl-open` for a model database and `open` for a storage-only database. Older binaries cannot read the new adaptive format. |
| File already open | Close the other process. Share one Rust `Store` or use a single long-lived CLI session. |

The current version is a developer preview. Keep backups before changing versions. See [recovery and trust boundaries](architecture.md).
