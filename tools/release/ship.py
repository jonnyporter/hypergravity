"""Build Apple software here. Only explicit release modes can publish."""
import argparse
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import publish
from desktop import ROOT, app_version, names, require
from publish import REPO, api, run
from set_version import number


def checked_call(*args, **kwargs):
    subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def apple_build(commit: str, packages: Path) -> None:
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "Run on an Apple silicon Mac")
    with tempfile.TemporaryDirectory(prefix="hypergravity-apple-") as tmp:
        checkout = Path(tmp) / "source"
        checked_call("git", "clone", "-q", "--no-local", str(ROOT), str(checkout))
        require(run("git", "-C", str(checkout), "rev-parse", "HEAD") == commit, "Checkout changed")
        env = os.environ.copy()
        for key in ("GITHUB_TOKEN", "GH_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
                    "VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        env.update(TMPDIR=tmp + "/", ENGINES=str(Path(env.get("ENGINES", ROOT / "mac/engines/build/ready")).resolve()))
        checked_call(str(checkout / "tools/release/apple-local.sh"), str(packages), env=env)


def matching_run(data: dict, commit: str) -> dict | None:
    for job in data["workflow_runs"]:
        if (job["head_sha"] == commit and job["head_branch"] == "main"
                and job["event"] in ("push", "workflow_dispatch")
                and job["head_repository"]["full_name"] == REPO):
            return job
    return None


def collect(commit: str, packages: Path, version: str) -> None:
    endpoint = f"repos/{REPO}/actions/workflows/release.yml/runs?branch=main&head_sha={commit}"
    for _ in range(200):
        job = matching_run(api(endpoint), commit)
        require(job is not None, "No release build for this commit. Run Prepare Windows and Linux release on main.")
        if job["status"] == "completed":
            break
        print("Waiting for", job["html_url"], flush=True)
        time.sleep(30)
    require(job["conclusion"] == "success", "Windows or Linux build incomplete. Check GitHub Actions.")
    download(int(job["id"]), packages, version)


def download(run_id: int, packages: Path, version: str) -> None:
    for platform_name, system in (("Windows", "windows"), ("Linux", "linux")):
        with tempfile.TemporaryDirectory(dir=packages.parent) as tmp:
            checked_call("gh", "run", "download", str(run_id), "-R", REPO,
                         "--name", "desktop-" + platform_name, "--dir", tmp)
            files = list(names(version)[system].values())
            publish.validate(Path(tmp), files)
            for name in files:
                (Path(tmp) / name).rename(packages / name)


def main(mode: str) -> None:
    version = app_version()
    number(version)
    commit = run("git", "rev-parse", "HEAD")
    require(not run("git", "status", "--porcelain"), "Commit or set aside changes before building")
    require(not os.environ.get("GITHUB_ACTIONS"), "Apple builds must run on your own Mac")
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "Use an Apple silicon Mac")
    checked_call(sys.executable,
                 "server/tests/source_privacy.py")
    if mode != "rehearse":
        require(run("git", "branch", "--show-current") == "main", "Release from main")
        require(number(version) > number(publish.latest()), "Already released or superseded")
        require(api(f"repos/{REPO}")["permissions"]["push"], "Sign in with repository write access")
        if mode == "push":
            checked_call("git", "push", f"https://github.com/{REPO}.git", "HEAD:refs/heads/main")
        require(publish.remote_head() == commit, "Push this exact commit to main before publishing")
    with tempfile.TemporaryDirectory(prefix="hypergravity-ship-") as tmp:
        packages = Path(tmp) / "packages"
        packages.mkdir()
        apple_build(commit, packages)
        publish.validate(packages, [f"Hypergravity-{version}-macos-arm64.dmg"])
        if mode == "rehearse":
            print(f"Verified Apple build {version} at {commit}. No push or publication.")
            return
        collect(commit, packages, version)
        require(run("git", "rev-parse", "HEAD") == commit, "Local commit changed")
        publish.stage(packages, version, commit)
        publish.publish(packages, version, commit)
        publish.verify(packages, version)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--push", action="store_true", help="Push main, build and publish a newer version")
    group.add_argument("--publish", action="store_true", help="Build and publish an already pushed main version")
    options = parser.parse_args()
    main("push" if options.push else "publish" if options.publish else "rehearse")
