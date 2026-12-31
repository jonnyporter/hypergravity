"""Gate and publish desktop releases. Only the publish subcommand can write to GitHub."""
import argparse
import http.client
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from desktop import ROOT, app_version, digest, names, require
from set_version import number

REPO = "jonnyporter/hypergravity"
SITE = "https://hypergravity.oovra.net"
API = f"repos/{REPO}/releases"
MAGIC = {".exe": b"MZ", ".msi": bytes.fromhex("d0cf11e0a1b11ae1"), ".zip": b"PK\x03\x04",
         ".AppImage": b"\x7fELF", ".deb": b"!<arch>\n", ".rpm": b"\xed\xab\xee\xdb"}


def run(*args: str) -> str:
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def api(endpoint: str, *args: str):
    return json.loads(run("gh", "api", endpoint, *args))


def latest() -> str:
    release = api(API + "/latest")
    require(not release["draft"] and not release["prerelease"], "Expected the latest stable release")
    return release["tag_name"]


def changed(old: str, current: str, live: str) -> bool:
    return number(current) > max(number(old), number(live))


def plan(version: str) -> None:
    mode = os.environ["MODE"]
    require(mode in ("push", "rehearse", "publish"), "Unknown release mode")
    if mode == "rehearse":
        build = True
    else:
        require(os.environ["GITHUB_REF"] == "refs/heads/main", "Only main can release")
        live = latest()
        if mode == "push":
            before = os.environ["BEFORE"]
            require(bool(re.fullmatch("[a-f0-9]{40}", before)), "Missing previous commit")
            config = run("git", "show", before + ":Version.xcconfig")
            old = re.search(r"^MARKETING_VERSION = (.+)$", config, re.MULTILINE)[1]
            require(number(version) >= number(old), "Version moved backwards")
            build = changed(old, version, live)
        else:
            build = number(version) > number(live)
        print(f"Live {live}, checkout {version}")
    print("Build and validate" if build else "No new version. Keeping the existing release.")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("build=" + str(build).lower(), file=output)


def package_names(version: str) -> list[str]:
    files = [n for group in names(version).values() for n in group.values()]
    return sorted(files + [f"Hypergravity-{version}-macos-arm64.dmg"])


def validate(folder: Path, expected: list[str]) -> None:
    require(sorted(p.name for p in folder.iterdir()) == sorted(expected), "Unexpected or missing files")
    for name in expected:
        path = folder / name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size > 0, f"Invalid {name}")


def checksums(folder: Path, files: list[str]) -> str:
    return "".join(f"{digest(folder / name)}  {name}\n" for name in files)


def stage(folder: Path, version: str) -> None:
    packages = package_names(version)
    validate(folder, packages)
    for name in packages:
        path = folder / name
        with path.open("rb") as file:
            if path.suffix == ".dmg":
                file.seek(-512, 2)
                require(file.read(4) == b"koly", "Expected a disk image")
            else:
                require(file.read(8).startswith(MAGIC[path.suffix]), f"Wrong file type for {name}")
    source = f"Hypergravity-{version}-source.tar.gz"
    run("git", "archive", "--format=tar.gz", f"--prefix=Hypergravity-{version}/",
        "-o", str(folder / source), "HEAD")
    for kind, files in (("desktop", packages), ("source", [source])):
        (folder / f"SHA256SUMS-{kind}.txt").write_text(checksums(folder, files), "utf-8")
    print(f"Validated seven packages and generated source and checksums for {version}")


def assets(folder: Path, version: str) -> dict:
    source = f"Hypergravity-{version}-source.tar.gz"
    packages = package_names(version)
    files = packages + [source, "SHA256SUMS-desktop.txt", "SHA256SUMS-source.txt"]
    validate(folder, files)
    for kind, group in (("desktop", packages), ("source", [source])):
        require((folder / f"SHA256SUMS-{kind}.txt").read_text("utf-8") == checksums(folder, group),
                f"{kind} checksum mismatch")
    return {name: ((folder / name).stat().st_size, "sha256:" + digest(folder / name)) for name in files}


def check_upload(release: dict, version: str, commit: str, expected: dict, draft: bool) -> None:
    require(release["name"] == release["tag_name"] == version and release["target_commitish"] == commit
            and release["draft"] is draft and not release["prerelease"], "Unexpected release identity")
    files = release["assets"]
    require(len(files) == len(expected) and all(a["state"] == "uploaded" for a in files)
            and {a["name"]: (a["size"], a["digest"]) for a in files} == expected,
            "GitHub assets differ from tested files")


def notes(version: str, commit: str) -> str:
    return f"""[Download Hypergravity for your computer]({SITE}/)

* Mac with Apple silicon: DMG
* Windows x64: setup EXE, MSI or portable ZIP
* Linux x64: AppImage, Debian or RPM

**These packages have no verified publisher signature.** The Mac app is ad hoc signed and
has not been notarized. Your system may warn or prevent installation. Check the download
against SHA256SUMS-desktop.txt. Updates require manual installation.

[Source commit](https://github.com/{REPO}/commit/{commit}) · [Installation instructions](https://github.com/{REPO}/blob/{version}/README.md)
"""


def guard(version: str) -> str:
    env = os.environ
    commit = run("git", "rev-parse", "HEAD")
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_SHA"] == commit
            and env["GITHUB_REF"] == "refs/heads/main"
            and env["GITHUB_EVENT_NAME"] in ("push", "workflow_dispatch"), "Expected a main build")
    require(number(version) > number(latest()), "A release already supersedes this build")
    require(not run("gh", "api", f"repos/{REPO}/git/matching-refs/tags/{version}",
                    "--jq", f'.[] | select(.ref=="refs/tags/{version}") | .ref'), "Tag already exists")
    return commit


def upload(endpoint: str, file: Path) -> None:
    connection = http.client.HTTPSConnection("uploads.github.com", timeout=300)
    try:
        with file.open("rb") as data:
            connection.request("POST", f"/{endpoint}/assets?name={file.name}", body=data, headers={
                "User-Agent": "Hypergravity-Release",
                "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                "Content-Type": "application/octet-stream",
                "Content-Length": str(file.stat().st_size),
            })
        response = connection.getresponse()
        require(response.status == 201, f"Upload failed for {file.name} (HTTP {response.status})")
    finally:
        connection.close()


def publish(folder: Path, version: str) -> None:
    expected = assets(folder, version)
    commit = guard(version)
    require(not run("gh", "api", "--paginate", API, "--jq",
                    f'.[] | select(.tag_name=="{version}" or .name=="{version}") | .id'),
            "Review the existing draft or release first")
    # Never delete or overwrite a failed upload. Leave it as an unpublished draft for review.
    draft = api(API, "-f", "tag_name=" + version, "-f", "target_commitish=" + commit,
                "-f", "name=" + version, "-f", "body=" + notes(version, commit), "-F", "draft=true",
                "-F", "generate_release_notes=true")
    endpoint = f"{API}/{int(draft['id'])}"
    for name in expected:
        print("Uploading", name, flush=True)
        upload(endpoint, folder / name)
    check_upload(api(endpoint), version, commit, expected, True)
    guard(version)
    published = api(endpoint, "-X", "PATCH", "-F", "draft=false", "-f", "make_latest=true")
    check_upload(published, version, commit, expected, False)
    print(published["html_url"])


def verify(folder: Path, version: str) -> None:
    for name, (_, checksum) in assets(folder, version).items():
        url = f"https://github.com/{REPO}/releases/download/{version}/{name}"
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / name
            run("curl", "--proto", "=https", "-fsSL", "--retry", "5", "--retry-all-errors",
                "--max-time", "300", "-o", str(file), url)
            require("sha256:" + digest(file) == checksum, f"Public download failed verification: {name}")
        print("Verified", name, flush=True)
    for attempt in range(20):
        try:
            with urllib.request.urlopen(SITE + "/api/release", timeout=10) as response:
                if json.load(response)["version"] == version:
                    print(f"The website offers Hypergravity {version}")
                    return
        except (OSError, KeyError, ValueError):
            pass
        time.sleep(15)
    raise RuntimeError("Published, but the website has not picked up this release. Check the endpoint.")


if __name__ == "__main__":
    commands = {"stage": stage, "publish": publish, "verify": verify}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", *commands])
    parser.add_argument("--folder", type=Path)
    args = parser.parse_args()
    version = app_version()
    number(version)
    if args.command == "plan":
        plan(version)
    elif args.folder:
        commands[args.command](args.folder.resolve(), version)
    else:
        parser.error("Supply --folder")
