"""Prepare one synchronized release commit. This command never pushes or publishes."""
import re
import sys
from pathlib import Path

from desktop import ROOT, app_version, require


def number(version: str) -> tuple[int, ...]:
    require(bool(re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", version)),
            "Use three decimal numbers without prefixes or leading zeros")
    return tuple(map(int, version.split(".")))


def prepare(version: str) -> None:
    old = app_version()
    require(number(version) > number(old), f"Use a version newer than {old}")
    before: dict[Path, str] = {}
    after: dict[Path, str] = {}

    def update(name: str, prefix: str, count: int = 1) -> None:
        file = ROOT / name
        text = before[file] = file.read_text("utf-8")
        require(text.count(prefix + old + '"') >= count, f"Check {name}")
        after[file] = text.replace(prefix + old + '"', prefix + version + '"', count)

    config = ROOT / "Version.xcconfig"
    text = before[config] = config.read_text("utf-8")
    build = re.search(r"^CURRENT_PROJECT_VERSION = ([0-9.]+)$", text, re.MULTILINE)[1]
    prefix, _, last = build.rpartition(".")
    next_build = (prefix + "." if prefix else "") + str(int(last) + 1)
    after[config] = text.replace(f"MARKETING_VERSION = {old}", f"MARKETING_VERSION = {version}").replace(
        f"CURRENT_PROJECT_VERSION = {build}", f"CURRENT_PROJECT_VERSION = {next_build}")
    for folder in ("windows", "relay"):
        update(folder + "/package.json", '"version": "')
        update(folder + "/package-lock.json", '"version": "', 2)
    update("windows/src-tauri/tauri.conf.json", '"version": "')
    update("windows/src-tauri/Cargo.toml", 'version = "')
    update("windows/src-tauri/Cargo.lock", 'name = "hypergravity-windows"\nversion = "')
    update("server/pyproject.toml", 'version = "')
    update("server/uv.lock", 'name = "hypergravity-server"\nversion = "')
    update("server/hypergravity_server/__init__.py", '__version__ = "')
    update("relay/src/index.ts", 'version: "')
    try:
        for file, contents in after.items():
            file.write_text(contents, "utf-8")
        require(app_version() == version, "Incomplete version update")
    except BaseException:
        for file, contents in before.items():
            file.write_text(contents, "utf-8")
        raise
    print(f"Prepared Hypergravity {version}. Review the diff before committing.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 tools/release/set_version.py X.Y.Z")
    prepare(sys.argv[1])
