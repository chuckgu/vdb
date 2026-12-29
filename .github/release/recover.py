"""Recover a tag build only if GitHub never allocated a native runner."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from package import HERE, TARGETS, VERSION, collect, require

REPO = os.environ["GITHUB_REPOSITORY"]
TAG = f"v{VERSION}"


def api(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/{endpoint}"]))


def run_info(run_id, ref, conclusion):
    require(run_id.isdecimal(), "Expected a numeric run ID")
    run = api(f"actions/runs/{run_id}")
    require(
        run["head_repository"]["full_name"] == REPO
        and run["path"] == ".github/workflows/release.yml"
        and run["event"] == "push"
        and run["head_branch"] == ref
        and run["status"] == "completed"
        and run["conclusion"] == conclusion,
        f"Unexpected release run {run_id}",
    )
    return run


def verify(tag, preview):
    commit = tag["head_sha"]
    ancestor = preview["head_sha"]
    ref = subprocess.check_output(["git", "rev-parse", f"refs/tags/{TAG}^{{commit}}"], text=True)
    require(ref.strip() == commit, "Tag does not point to the tested commit")
    subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, commit], check=True)
    # The preview must match everything except top-level user documentation.
    changes = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", ancestor, commit], text=True
    )
    for path in filter(None, changes.split("\0")):
        doc = Path(path)
        allowed = path in ("README.md", "CONTRIBUTING.md") or (
            doc.parent == Path("docs") and doc.suffix == ".md"
        )
        require(allowed, f"Build inputs changed: {path}")
    subprocess.run(["git", "diff", "--exit-code", commit, "HEAD", "--",
                    ".github/release/package.py", ".github/release/targets.json"], check=True)

    jobs = {job["name"]: job for job in api(f"actions/runs/{tag['id']}/jobs?per_page=100")["jobs"]}
    for name in ["plan", "checks / test"]:
        require(jobs[name]["conclusion"] == "success", f"Failed check: {name}")
    require(jobs["publish"]["conclusion"] == "skipped", "Publish already attempted")
    missing = []
    for name in TARGETS:
        job = jobs[f"Test {name}"]
        if job["conclusion"] == "success":
            continue
        require(job["conclusion"] == "cancelled" and not job["runner_name"],
                f"Cannot substitute failed native test for {name}")
        annotations = api(f"check-runs/{job['id']}/annotations")
        require(any("job was not acquired by Runner" in a["message"] for a in annotations),
                f"No runner allocation failure for {name}")
        missing.append(name)
    require(missing, "No unallocated runners")
    return missing


def main():
    tag = run_info(os.environ["TAG_RUN"], TAG, "failure")
    preview = run_info(os.environ["PREVIEW_RUN"], "main", "success")
    missing = verify(tag, preview)
    with tempfile.TemporaryDirectory() as tmp:
        for name in TARGETS:
            source = preview if name in missing else tag
            artifact = f"vdb-{name}"
            subprocess.run(["gh", "run", "download", str(source["id"]), "--name", artifact,
                            "--dir", Path(tmp) / artifact], check=True)
        collect(Path(tmp), Path("dist"))
    compare = f"https://github.com/{REPO}/compare/{preview['head_sha']}...{tag['head_sha']}"
    notes = (HERE / "notes.md").read_text() + f"""
### Build provenance

GitHub did not allocate a runner for {", ".join(missing)} in the [tag build]({tag["html_url"]}).
Those packages passed the same native tests in the [main build]({preview["html_url"]}).
[Compare the commits]({compare}) to verify that all build inputs match.
The other packages come from the tag build.
"""
    Path("provenance.md").write_text(notes)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"tag={TAG}", file=output)


if __name__ == "__main__":
    main()
