"""Check a Mac release without signing, tagging or uploading it. Use Python 3.13."""

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import release
from release import ARCHIVE, HERE, ROOT, output, require, run

FEED = "https://hypergravity.oovra.net/mac/updates.json"
PUBLIC = HERE / "public.json"


def source(version: str) -> None:
    config = (ROOT / "Version.xcconfig").read_text()
    require(f"MARKETING_VERSION = {version}" in config.splitlines(), "Check MARKETING_VERSION")
    require(re.search(r"^CURRENT_PROJECT_VERSION = [0-9]+(?:\.[0-9]+){0,2}$", config, re.M), "Check the build number")
    project = tomllib.loads((ROOT / "server/pyproject.toml").read_text())
    require(project["project"]["version"] == version, "Check server/pyproject.toml")
    for name, prefix in [("server/hypergravity_server/__init__.py", "__version__ = "), ("relay/src/index.ts", "version: ")]:
        require(f'{prefix}"{version}"' in (ROOT / name).read_text(), f"Check {name}")
    for name in ("LICENSE", "NOTICE", "SECURITY.md", "CONTRIBUTING.md", f"docs/releases/{version}.md"):
        require((ROOT / name).read_text().strip(), f"Empty {name}")


def news() -> dict:
    settings = json.loads((HERE / "news.json").read_bytes())
    require(settings["url"] == FEED, "Check the production feed address")
    require(type(settings["previous"]) is int and settings["previous"] >= 0, "Check the previous list number")
    require(type(settings["important"]) is bool, "Check the important flag")
    notes = settings["notes"]
    require(isinstance(notes, dict) and notes.get("en"), "Supply English notes")
    for language, lines in notes.items():
        require(re.fullmatch(r"[A-Za-z0-9-]{1,35}", language) and isinstance(lines, list) and 1 <= len(lines) <= 12
                and all(isinstance(line, str) and line.strip() and line.isprintable() and len(line) <= 200
                        for line in lines), "Check note languages, count and length")
    return settings


def signing(version: str) -> None:
    require(not output("git", "tag", "--list", version, "v" + version), "Version already tagged")
    require(not (ARCHIVE / version).exists(), "Version already built")
    require(shutil.which("xcodegen"), "Install XcodeGen")
    python = output("uv", "python", "find", "--managed-python", "--offline", "--no-project", "3.13")
    run(HERE / "dependencies.sh", python)
    os.environ["RELEASE_KEY"] = output(HERE / "build.sh")
    release.preflight(withdraw=False)
    previous = news()["previous"]
    if previous or any(ARCHIVE.glob("*/updates.json")):
        run("swift", "build", "--package-path", "updater", "-c", "release", "--product", "update-check")
        require(len(release.history(checker(), PUBLIC)) == previous, "Restore the release history or fix previous")


def checker() -> Path:
    return Path(output("swift", "build", "--package-path", "updater", "-c", "release", "--show-bin-path")) / "update-check"


def checksums(folder: Path, version: str) -> None:
    expected = []
    for name in (f"Hypergravity-{version}.zip", f"Hypergravity-{version}.dmg", "notes.json", "updates.json"):
        file = folder / name
        require(file.is_file() and not file.is_symlink() and file.stat().st_size, f"Check {name}")
        with file.open("rb") as stream:
            expected.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {name}")
    sums = folder / "SHA256SUMS"
    require(not sums.is_symlink() and sums.read_text().splitlines() == expected, "Check SHA256SUMS and all four files")


def assets(version: str) -> None:
    settings = news()
    folder = ARCHIVE / version
    checksums(folder, version)
    require((folder / ".public.json").read_bytes() == PUBLIC.read_bytes(), "Check the archived public keys")
    archive = folder / f"Hypergravity-{version}.zip"
    signed = folder / "updates.json"
    previous = settings["previous"]
    _, team = release.identity()
    with tempfile.TemporaryDirectory() as temp:
        result = output(checker(), signed, PUBLIC, str(previous), "1", "14.0", "arm64", archive, Path(temp) / "app", team)
    item = json.loads(base64.b64decode(json.loads(signed.read_bytes())["list"]))["release"]
    require(result == f"{previous + 1} {version} {item['build']}", "Wrong release number or version")
    require(item["url"] == FEED.rsplit("/", 1)[0] + "/" + archive.name, "Wrong download URL")
    require(item["notes"] == settings["notes"] == json.loads((folder / "notes.json").read_bytes()), "Wrong notes")
    require(item["important"] == settings["important"], "Wrong important flag")
    image = archive.with_suffix(".dmg")
    run(release.APPLE, "team", image, team)
    run("xcrun", "stapler", "validate", image)
    run(release.APPLE, "image", image)


def check(name, action) -> bool:
    try:
        action()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        reason = f"Command returned {error.returncode}" if isinstance(error, subprocess.CalledProcessError) else error
        print(f"Failed: {name}. {reason}", file=sys.stderr)
        return False
    print(f"Passed: {name}", flush=True)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--signing", action="store_true", help="Check dependencies, Keychain and Apple notary access")
    phase.add_argument("--assets", action="store_true", help="Verify the finished files on the signing Mac")
    args = parser.parse_args()
    version = args.version
    if not release.VERSION.fullmatch(version) or not version.startswith("0."):
        parser.error("Use a version like 0.1.0")
    checks = [
        ("Version and project files", lambda: source(version)),
        ("Update settings", news),
        ("Tracked source privacy", lambda: run(sys.executable, "-B", ROOT / "server/tests/source_privacy.py")),
        ("Clean checkout", lambda: require(not output("git", "status", "--porcelain"), "Review git status")),
    ]
    if not all([check(name, action) for name, action in checks]):
        return 1
    if args.signing:
        return int(not check("Signing setup", lambda: signing(version)))
    if args.assets:
        return int(not check("Mac assets", lambda: assets(version)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
