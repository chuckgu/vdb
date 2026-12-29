# Install VDB

## Download a portable build

[Choose a download](../README.md#try-it-in-a-minute) or open [GitHub Releases](https://github.com/chuckgu/vdb/releases/latest). Select the archive named `vdb-<system>-<cpu>` and download `SHA256SUMS` from the same release. GitHub's **Source code** downloads are for building from source.

| OS | Find your CPU | Build environment |
| --- | --- | --- |
| macOS | About This Mac shows Apple silicon (`arm64`) or Intel (`x86_64`) | macOS 15 or later |
| Linux | Run `uname -m`. Choose `arm64` for `aarch64` | Ubuntu 22.04 on x86-64 and 24.04 on ARM64, or compatible systems with glibc and libstdc++ |
| Windows | Settings → System → About → System type | 64-bit Windows, tested on Windows Server 2022 x64 and Windows 11 ARM64 |

The archives include the CLI, Z3 4.16.0, five model and seed pairs, storage examples and license notices. They need no Cargo, Python, system Z3 or network connection to run. For Alpine Linux or an older OS, see [building from source](#build-from-source).

### Check the download and run the demo

Compare the SHA-256 digest to the entry for your exact filename in `SHA256SUMS`. Stop if they differ. The checksum detects download errors. These builds have no VDB publisher signature or Apple notarization. macOS Gatekeeper or Windows SmartScreen may ask for confirmation. Verify the origin before opening either executable and follow your organization's security policy.

In macOS Terminal, for Apple silicon, run the following in the download directory. Substitute `x86_64` on Intel.

```sh
file=vdb-macos-arm64.tar.gz
grep -F "  $file" SHA256SUMS | shasum -a 256 --check &&
  tar -xzf "$file" &&
  cd "${file%.tar.gz}" &&
  ./vdb demo shop.redb
```

In Linux, use the corresponding filename for your CPU.

```sh
file=vdb-linux-x86_64.tar.gz
grep -F "  $file" SHA256SUMS | sha256sum --check &&
  tar -xzf "$file" &&
  cd "${file%.tar.gz}" &&
  ./vdb demo shop.redb
```

In Windows PowerShell, substitute `arm64` on ARM PCs.

```powershell
$file = 'vdb-windows-x86_64.zip'
$hash = (Get-FileHash $file -Algorithm SHA256).Hash
if ((Get-Content .\SHA256SUMS) -notcontains "$hash  $file") { throw 'Checksum mismatch' }
Expand-Archive -LiteralPath $file -DestinationPath .
Set-Location ([IO.Path]::GetFileNameWithoutExtension($file))
.\vdb.exe demo shop.redb
```

Expect `"available":6`, `"revision":2` and `"reopened":true`. The file now contains a real database. Keep the full directory together and use a new filename to repeat the demo.

### Return a shipment in PowerShell

The example below uses the v0.1.0 download. Run it in the folder where you created `shop.redb`. The first return restores ten units. The duplicate fails with `onlyOnce`. The audit reopens the DB and reports revision 3.

```powershell
@'
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"read","table":"Stock"}
'@ | .\vdb.exe vdl-open shop.redb
.\vdb.exe vdl-audit shop.redb
```

For a demo created with the current [source build](#build-from-source), first run `'{"id":7,"role":"shipping"}' | Set-Content -Encoding ascii shipping.json` and append `--caller-file shipping.json` to the `vdl-open` command. See [caller permissions](access.md) before exposing a session to an agent.

### Use VDB from other directories

Move the extracted directory to a permanent location only you can write to. Add that directory to your user `PATH` to run the [CLI examples](cli.md) as `vdb`. Save databases outside the install directory. To upgrade, extract into a new directory, check the demo, then update `PATH`. Back up any databases before removing the old folder.

VDB uses the executable specified by `VDB_Z3` first, then the adjacent `z3` or `z3.exe`, then `PATH`. Clear an old override to use the bundled solver. Only use trusted executables. Model compilation, the demo and rebuilding missing proofs need Z3. Storage-only operations can run without it.

## Build from source

Install [Rust with Cargo](https://rustup.rs/) (1.90 or later) and a native linker. Install Z3 using the package manager on your system.

```sh
# Debian / Ubuntu
sudo apt-get install build-essential z3

# macOS with Homebrew
brew install z3
```

Check `cargo --version` and `z3 --version`. Cargo installs the VDB binary alone. Set `VDB_Z3` to the absolute path of your Z3 executable if needed.

### Install from GitHub

```sh
cargo install --locked --git https://github.com/chuckgu/vdb.git vdb-core
vdb --version
vdb demo shop.redb
vdb vdl-audit shop.redb
```

The package name is `vdb-core`. The installed command is `vdb`. Add `$HOME/.cargo/bin` to your shell's PATH if the command cannot be found. For repeatable deployments, specify `--rev` followed by the full Git commit ID in the install command. Use `cargo uninstall vdb-core` to remove the executable. Your database files remain in place.

### Build from a checkout

```sh
git clone https://github.com/chuckgu/vdb.git
cd vdb
cargo install --locked --path crates/vdb-core
```

For a local build without installing, use `cargo build --locked --release --bin vdb` and run `./target/release/vdb`. When using a custom `CARGO_TARGET_DIR`, look in its `release` directory instead.

## Common problems

| Symptom | Check |
| --- | --- |
| `unproved` or failure to launch Z3 | Verify the solver path and executable permission. A timeout or unknown result also stops compilation. |
| `storage` on creation | Choose a new filename in a writable directory. The demo and init commands refuse to overwrite existing files. |
| `identity` or `forbidden` | Use a host-managed `--caller-file` for protected models and check the action's `access.allow` in the compile report. |
| `format` | Use `vdl-open` for a model database and `open` for a storage-only database. Older binaries cannot read the new adaptive format. |
| File already open | Close the other process. Share one Rust `Store` or use a single long-lived CLI session. |

The current version is a developer preview. Keep backups before changing versions. See [recovery and trust boundaries](architecture.md).
