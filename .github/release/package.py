"""Build and test native VDB archives. Run from the repository root with Python 3.12+."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile

HERE = Path(__file__).resolve().parent
TARGETS = json.loads((HERE / "targets.json").read_text())
VERSION = tomllib.loads(Path("crates/vdb-core/Cargo.toml").read_text())["package"]["version"]
Z3_VERSION = "4.16.0"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_name(name):
    return "vdb-" + name + (".zip" if name.startswith("windows-") else ".tar.gz")


def matrix():
    tag = "v" + VERSION
    require(re.fullmatch(r"v\d+\.\d+\.\d+", tag), "Expected a stable x.y.z package version")
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/tags/"):
        require(ref == f"refs/tags/{tag}", f"Expected tag {tag}, got {ref}")
    print(json.dumps({"include": [
        {"name": name, "runner": config["runner"], "target": config["target"]}
        for name, config in TARGETS.items()
    ]}))


def install_z3(config, directory):
    # Only take named native files from the upstream distribution. Never install the wheel.
    wheel = directory.parent / "solver.whl"
    subprocess.run([
        "curl", "--fail", "--silent", "--show-error", "--retry", "3", "--proto", "=https",
        "--output", wheel, config["url"],
    ], check=True)
    require(digest(wheel) == config["sha256"], "Unexpected Z3 archive digest")
    windows = "windows" in config["target"]
    exe = "z3.exe" if windows else "z3"
    with zipfile.ZipFile(wheel) as source:
        path = f"z3_solver-{Z3_VERSION}.0.data/data/bin/{exe}"
        (directory / exe).write_bytes(source.read(path))
        (directory / exe).chmod(0o755)
        if windows:
            # App-local MSVC dependencies of z3.exe, from the same pinned wheel.
            for dll in ["msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"]:
                (directory / dll).write_bytes(source.read("z3/lib/" + dll))


def notices(directory, metadata):
    directory.mkdir()
    shutil.copyfile(HERE / "Z3-LICENSE.txt", directory / f"Z3-{Z3_VERSION}.txt")
    sysroot = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
    docs = sysroot / "share/doc/rust"
    shutil.copyfile(docs / "COPYRIGHT-library.html", directory / "COPYRIGHT-library.html")
    shutil.copytree(docs / "licenses", directory / "rust")
    for package in metadata["packages"]:
        if not package["source"]:
            continue
        dest = directory / (package["name"] + "-" + package["version"])
        dest.mkdir()
        for path in Path(package["manifest_path"]).parent.iterdir():
            if path.is_file() and path.name.upper().startswith(("COPYING", "LICENSE", "NOTICE")):
                shutil.copyfile(path, dest / path.name)
        require(any(dest.iterdir()), f"Missing license for {dest.name}")


def smoke(directory, work):
    # Run the extracted executables from elsewhere, with no system solver on PATH.
    env = {**os.environ, "PATH": str(work)}
    env.pop("VDB_Z3", None)
    suffix = ".exe" if os.name == "nt" else ""

    def run(program, *args, stdin=""):
        return subprocess.run(
            [directory / (program + suffix), *args], cwd=work, env=env,
            input=stdin, text=True, stdout=subprocess.PIPE, check=True, timeout=60,
        ).stdout.strip()

    require(run("vdb", "--version") == f"vdb {VERSION}", "VDB version mismatch")
    require(run("z3", "--version").startswith(f"Z3 version {Z3_VERSION} "), "Z3 version mismatch")
    demo = json.loads(run("vdb", "demo", "shop.redb"))
    require(demo == {"ok": True, "value": {
        "file": "shop.redb", "shipped": 4, "rejected": 7, "condition": "inStock",
        "available": 6, "revision": 2, "reopened": True,
    }}, demo)
    request = '{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}\n'
    (work / "caller.json").write_text('{"id":1,"role":"shipping"}', encoding="utf-8")
    restock = '{"op":"run","action":"restock","args":{"sku":1,"qty":1}}\n'
    replies = run("vdb", "vdl-open", "shop.redb", "--caller-file", "caller.json",
                  stdin=restock + request * 2 + '{"op":"read","table":"Stock"}\n')
    denied, success, duplicate, stock = map(json.loads, replies.splitlines())
    require(not denied["ok"] and denied["error"]["code"] == "forbidden", denied)
    require(success["value"]["revision"] == 3, success)
    require(not duplicate["ok"] and duplicate["error"]["condition"] == "onlyOnce", duplicate)
    require(stock["value"][0]["available"] == 10, stock)
    audit = json.loads(run("vdb", "vdl-audit", "shop.redb"))
    require(audit["ok"] and audit["value"]["revision"] == 3, audit)
    print("Passed extracted demo, rejection, return, duplicate rejection and reopen audit")


def build(name, output):
    config = TARGETS[name]
    target = config["target"]
    metadata = json.loads(subprocess.check_output([
        "cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", target,
    ]))
    subprocess.run(["cargo", "build", "--release", "--locked", "--target", target,
                    "--bin", "vdb"], check=True)
    exe = "vdb.exe" if name.startswith("windows-") else "vdb"
    binary = Path(metadata["target_directory"]) / target / "release" / exe
    output.mkdir(parents=True, exist_ok=True)
    archive = output / archive_name(name)
    with tempfile.TemporaryDirectory(prefix="vdb package ") as tmp:
        base = Path(tmp).resolve()
        root = base / ("vdb-" + name)
        root.mkdir()
        shutil.copy(binary, root / exe)
        install_z3(config, root)
        notices(root / "licenses", metadata)
        shutil.copyfile("LICENSE", root / "LICENSE")
        shutil.copyfile(HERE / "README.txt", root / "README.txt")
        for part in ["core", "domains"]:
            for path in Path("examples", part).glob("*.json*"):
                if path.suffix in {".json", ".jsonl"}:
                    dest = root / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, dest)
        fmt = "zip" if archive.suffix == ".zip" else "gztar"
        shutil.make_archive(str(output / root.name), fmt, base, root.name)
        extracted = base / "fresh install"
        if fmt == "zip":
            with zipfile.ZipFile(archive) as package:
                package.extractall(extracted)
        else:
            with tarfile.open(archive) as package:
                package.extractall(extracted, filter="data")
        smoke(extracted / root.name, base)
    checksum = digest(archive)
    (output / (archive.name + ".sha256")).write_text(checksum, encoding="ascii")
    print(checksum, archive.name)


def collect(directory, output):
    # Each runner uploads into a distinct artifact. Reject incomplete or altered sets.
    checksums = []
    output.mkdir(parents=True, exist_ok=False)
    for name in TARGETS:
        archive = directory / ("vdb-" + name) / archive_name(name)
        checksum = digest(archive)
        require(checksum == archive.with_name(archive.name + ".sha256").read_text(),
                f"Wrong checksum for {archive}")
        shutil.copyfile(archive, output / archive.name)
        checksums.append(f"{checksum}  {archive.name}\n")
    (output / "SHA256SUMS").write_text("".join(checksums), encoding="ascii", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("matrix")
    builder = commands.add_parser("build")
    builder.add_argument("name", choices=TARGETS)
    builder.add_argument("--output", type=Path, default=Path("dist"))
    collector = commands.add_parser("collect")
    collector.add_argument("directory", type=Path)
    collector.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "matrix":
        matrix()
    elif args.command == "build":
        build(args.name, args.output)
    else:
        collect(args.directory, args.output)
