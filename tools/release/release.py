"""Prepare one complete release in a private directory before making it visible."""

from __future__ import annotations

import base64
import datetime as dt
import fcntl
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

from seal import APPLE, BUNDLE, HERE, ROOT, require, run, verify

VERSION = re.compile(r"(?!0\.0\.0$)(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}")
WAIT = 1900
ARCHIVE = ROOT / "build/releases"


def output(*args: str | Path) -> str:
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def notarize(source: Path, target: Path) -> None:
    job = subprocess.run([APPLE, "submit", source], timeout=WAIT, text=True, stdout=subprocess.PIPE)
    result = json.loads(job.stdout or "{}")
    if job.returncode or result.get("status") != "Accepted":
        if re.fullmatch(r"[A-Fa-f0-9-]{36}", result.get("id", "")):
            run(APPLE, "log", result["id"])
        raise ValueError("Notarization did not finish with Accepted")
    run(APPLE, "staple", target)
    run(APPLE, "app" if target.suffix == ".app" else "image", target)


def disk_image(app: Path, image: Path, stage: Path) -> None:
    folder = stage / "image"
    folder.mkdir()
    run("ditto", app, folder / app.name)
    (folder / "Applications").symlink_to("/Applications")
    raw = stage / "raw.dmg"
    run("hdiutil", "makehybrid", "-hfs", "-hfs-volume-name", "Hypergravity", "-o", raw, folder)
    run("hdiutil", "convert", raw, "-format", "UDZO", "-o", image)
    run(APPLE, "sign", image)
    notarize(image, image)


def validate_keys(keys: dict[str, str]) -> None:
    require(set(keys) == {"active", "spare"}, "Both public keys are needed")
    raw = {base64.b64decode(value, validate=True) for value in keys.values()}
    require(len(raw) == 2 and all(len(key) == 32 and any(key) for key in raw), "Invalid public keys")


def history(check: Path, public: Path) -> list[dict]:
    lists = []
    for folder in ARCHIVE.iterdir():
        if not VERSION.fullmatch(folder.name) and not re.fullmatch(r"withdraw-[0-9]+", folder.name):
            continue
        signed = folder / "updates.json"
        # Retired keys may verify the historical copies only.
        keys = folder / ".public.json"
        facts = output(check, signed, keys if keys.exists() else public, "0", "1", "99", "arm64").split()
        require(facts[1] == folder.name or folder.name == "withdraw-" + facts[0], "Wrong archived version")
        lists.append(json.loads(base64.b64decode(json.loads(signed.read_bytes())["list"])))
    lists.sort(key=lambda entry: entry["number"])
    require(all(entry["number"] == i for i, entry in enumerate(lists, 1)), "Missing or repeated release number")
    return lists


def previous(check: Path, keys: Path, version: str, build: str) -> tuple[int, str]:
    require(not (ARCHIVE / version).exists(), "Version already exists")
    lists = history(check, keys)
    last = "1"
    for entry in lists:
        old = entry["release"]["build"]
        if tuple(map(int, old.split("."))) > tuple(map(int, last.split("."))):
            last = old
    require(tuple(map(int, last.split("."))) < tuple(map(int, build.split("."))), "Build not higher")
    return len(lists), last


def identity() -> tuple[str, str]:
    signer = output(APPLE, "identity")
    match = re.fullmatch(r"Developer ID Application: [^\n]+ \(([A-Z0-9]{10})\)", signer)
    require(match is not None, "Need exactly one Developer ID Application identity")
    return signer, match[1]


def preflight(withdraw: bool) -> None:
    errors = []

    def check(label: str, action: Callable[[], object]) -> None:
        try:
            action()
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            errors.append(label)

    def keys() -> None:
        public = json.loads((HERE / "public.json").read_bytes())
        validate_keys(public)
        require(output(APPLE, "key", "public", "active") == public["active"], "Wrong key")

    def destination() -> None:
        settings = json.loads((HERE / "news.json").read_bytes())
        require(re.fullmatch(r"https://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9_-]+)*/updates\.json", settings["url"]) is not None,
                "Wrong list address")
        if not withdraw:
            require(type(settings["previous"]) is int and isinstance(settings["notes"], dict)
                    and type(settings["important"]) is bool, "Incomplete release notes")

    def storage() -> None:
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=ARCHIVE):
            pass

    check("One Developer ID Application certificate with its private key", identity)
    if not withdraw:
        check("A working Hypergravity notary profile", lambda: output(APPLE, "profile"))
    check("Matching active Keychain key and both keys in public.json", keys)
    check("An HTTPS updates.json address and release settings in news.json", destination)
    check("Writable build/releases for the release history", storage)
    if errors:
        raise ValueError("Before release, check\n  " + "\n  ".join(errors))


def publish_files(final: Path, archive: Path, release: dict) -> None:
    image = archive.with_suffix(".dmg")
    with image.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    base = release["url"].rsplit("/", 1)[0]
    cask = final / "hypergravity.rb"
    cask.write_text(f"""cask "hypergravity" do
  version "{release['version']}"
  sha256 "{checksum}"

  url "{base}/Hypergravity-#{{version}}.dmg"
  name "Hypergravity"
  desc "Work with coding agents on Mac"
  homepage "https://{base.split('/')[2]}/"

  auto_updates true
  depends_on arch: :arm64
  depends_on macos: ">= :sonoma"

  app "Hypergravity.app"
  binary "#{{appdir}}/Hypergravity.app/Contents/Resources/bin/hyg"

  zap trash: "~/Library/Preferences/net.oovra.hypergravity.mac.plist"
end
""")
    run("/usr/bin/ruby", "--disable-gems", "-c", cask)
    notes = final / "notes.json"
    notes.write_text(json.dumps(release["notes"], ensure_ascii=False, indent=2) + "\n")
    require(json.loads(notes.read_bytes()) == release["notes"], "Wrong notes")
    checks = final / "SHA256SUMS"
    with checks.open("w") as sums:
        for path in (archive, image, notes, final / "updates.json"):
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if path == archive:
                require(digest == release["sha256"], "Archive changed")
            if path == image:
                require(digest == checksum, "Disk image changed")
            sums.write(f"{digest}  {path.name}\n")
    subprocess.run(["/usr/bin/shasum", "-a", "256", "-c", checks.name], cwd=final, check=True)


def build_app(version: str, build: str, stage: Path, config: Path, team: str) -> Path:
    # XcodeGen may rewrite tracked project files. Build exactly the committed tree.
    source = stage / "source"
    snapshot = stage / "source.tar"
    run("git", "-C", ROOT, "archive", "--output", snapshot, "HEAD")
    with tarfile.open(snapshot) as tar:
        tar.extractall(source, filter="data")
    env = dict(os.environ, RELEASE_TEAM=team, RELEASE_CONFIG=str(config),
               RELEASE_VERSION=version, RELEASE_BUILD=build, BUILD_DIR=str(stage / "build"))
    env.setdefault("ENGINES", str(ROOT / "mac/engines/build/ready"))
    env.setdefault("HYPERGRAVITY_VENDOR", str(ROOT / "vendor"))
    subprocess.run([source / "mac/make-app.sh"], check=True, env=env)
    app = stage / "build/Hypergravity.app"
    verify(app, version, build, team)
    submission = stage / "submission.zip"
    run("ditto", "-c", "-k", "--keepParent", app, submission)
    notarize(submission, app)
    final = stage / "publish"
    final.mkdir()
    archive = final / f"Hypergravity-{version}.zip"
    run("ditto", "-c", "-k", "--norsrc", "--keepParent", app, archive)
    disk_image(app, archive.with_suffix(".dmg"), stage)
    require(0 < archive.stat().st_size <= 4294967296, "Archive too large")
    return archive


def prepare(version: str, now: dt.datetime, stage: Path, spare: Path | None, withdraw: bool) -> None:
    public = HERE / "public.json"
    keys = json.loads(public.read_bytes())
    validate_keys(keys)
    settings = json.loads((HERE / "news.json").read_bytes())
    url = settings["url"]
    check = Path(os.environ["UPDATE_CHECK"])
    final = stage / "publish"
    build = now.strftime("%Y%m%d.%H%M")
    if withdraw:
        lists = history(check, public)
        number = len(lists)
        require(number >= 2 and lists[-1]["release"]["version"] == version, "Only the latest release can be withdrawn")
        require(not (ARCHIVE / f"withdraw-{number}").exists(), "Already withdrawn")
        release = lists[-2]["release"]
        require(sys.stdin.isatty(), "Withdraw from a terminal")
        answer = input(f"Withdraw {version} and offer {release['version']} again. Type {version} to confirm: ")
        require(answer == version, "Cancelled")
        destination = f"withdraw-{number + 1}"
        version, build = release["version"], release["build"]
        original = next(item["number"] for item in lists if item["release"]["version"] == version)
        archive = ARCHIVE / version / f"Hypergravity-{version}.zip"
        require(release["url"] == url.rsplit("/", 1)[0] + "/" + archive.name, "Wrong release URL")
        last = "1"
        final.mkdir()
    else:
        number, last = previous(check, public, version, build)
        require(settings["previous"] == number, "Restore the preceding release or check the previous number in news.json")
        destination = version
        original = number + 1
    left = []
    for folder in ARCHIVE.iterdir():
        if not VERSION.fullmatch(folder.name):
            continue
        known = json.loads((folder / ".public.json").read_bytes())
        if known["active"] != keys["active"] and (not spare or known["spare"] != keys["spare"]):
            left.append(folder.name)
    if left:
        message = f"Versions {', '.join(sorted(left))} cannot verify this list. Use --spare with their key."
        require(not withdraw and sys.stdin.isatty(), message)
        require(input(f"{message} Type {version} to leave them behind: ") == version, "Cancelled")
    os.environ["SIGN_ID"], team = identity()
    require(output(APPLE, "key", "public", "active") == keys["active"], "The active key does not match")
    if not withdraw:
        config = stage / "update.plist"
        config.write_bytes(plistlib.dumps({"HGUpdateURL": url, "HGUpdateKeys": keys, "HGUpdateNumber": original}))
        archive = build_app(version, build, stage, config, team)
        with archive.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        release = dict(version=version, build=build, macos="14.0", arch=["arm64"], notes=settings["notes"],
                   url=url.rsplit("/", 1)[0] + "/" + archive.name, size=archive.stat().st_size,
                   sha256=digest, important=settings["important"])
    if withdraw:
        with archive.open("rb") as file:
            require(hashlib.file_digest(file, "sha256").hexdigest() == release["sha256"], "Wrong previous archive")
    request = stage / "request.json"
    request.write_text(json.dumps(dict(kind="net.oovra.hypergravity.mac.updates", format=1,
                                       number=number + 1, made=now.strftime("%Y-%m-%dT%H:%M:%SZ"), release=release)))
    signed = final / "updates.json"
    (final / ".public.json").write_bytes(public.read_bytes())
    run(APPLE, "key", "sign", "active", public, request, signed, *([spare] if spare else []))
    result = output(check, signed, public, str(number), last, "14.0", "arm64")
    require(result == f"{number + 1} {version} {build}", "List mismatch")
    wrapper = json.loads(signed.read_bytes())
    require({item["key"] for item in wrapper["signatures"]} == (set(keys) if spare else {"active"}), "Missing signature")
    verified = json.loads(base64.b64decode(wrapper["list"]))
    require(verified == json.loads(request.read_bytes()) and verified["release"] == release, "Different signed release")
    with archive.open("rb") as file:
        require(hashlib.file_digest(file, "sha256").hexdigest() == release["sha256"] and archive.stat().st_size == release["size"], "Archive changed after signing")
    unpacked = stage / "unpacked"
    run(APPLE, "archive", check, signed, public, str(number), last, "14.0", "arm64", archive, unpacked, team)
    restored = unpacked / "Hypergravity.app"
    require(list(unpacked.iterdir()) == [restored], "Unexpected archive contents")
    verify(restored, version, build, team)
    require(os.access(restored / "Contents/Resources/bin/hyg", os.X_OK), "Missing hyg command")
    info = plistlib.loads((restored / "Contents/Info.plist").read_bytes())
    require(info["HGUpdateNumber"] == original, "Wrong initial list number")
    require(info["HGUpdateURL"] == url and info["HGUpdateKeys"] == keys, "Wrong update settings")
    run(APPLE, "requirement", restored, output(check, "requirement", team, BUNDLE))
    run(APPLE, "app", restored)
    require(not output("git", "status", "--porcelain"), "The checkout changed during the build")
    if withdraw:
        final.rename(ARCHIVE / destination)
        print(f"Upload {ARCHIVE / destination / 'updates.json'} to {url}")
        return
    publish_files(final, archive, release)
    stamp = stage / "Version.xcconfig"
    stamp.write_text(f"MARKETING_VERSION = {version}\nCURRENT_PROJECT_VERSION = {build}\n")
    stamp.replace(ROOT / "build/Version.xcconfig")
    final.rename(ARCHIVE / version)
    if os.environ["SIGN_ID"] == "Developer ID Application: Trial (ABCDEFGHIJ)":
        print("Offline trial verified.")
        return
    print(f"Upload {ARCHIVE / version} to {url.rsplit('/', 1)[0]}/ with updates.json last.")


def main(version: str, spare: Path | None = None, withdraw: bool = False) -> None:
    require(VERSION.fullmatch(version) is not None, "Use a version like 0.2.0 or 2.1.0")
    require(not output("git", "status", "--porcelain", "--untracked-files=normal"), "Commit your changes first")
    require(withdraw or not output("git", "tag", "--list", version, "v" + version), "Version already tagged")
    preflight(withdraw)
    with (ARCHIVE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(dir=ARCHIVE) as folder:
            prepare(version, dt.datetime.now(dt.timezone.utc), Path(folder), spare, withdraw)


if __name__ == "__main__":
    try:
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument("version")
        parser.add_argument("--spare", type=Path)
        parser.add_argument("--withdraw", action="store_true")
        args = parser.parse_args()
        main(args.version, args.spare, args.withdraw)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Release stopped. {error}")
