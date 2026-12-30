"""Assemble versioned desktop downloads and verify them without publishing.

Run with Python 3.12 from the project checkout. Desktop artifacts stay outside
Git. Only the relative download paths, sizes and checksum files are tracked.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "windows"
PACK = WINDOWS / "src-tauri" / "pack"
DIRECTORY = ROOT / "docs" / "releases"
PRODUCT = "Hypergravity"


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def app_version() -> str:
    text = (ROOT / "Version.xcconfig").read_text("utf-8")
    match = re.search(r"^MARKETING_VERSION = (\d+\.\d+\.\d+)$", text, re.MULTILINE)
    if not match:
        raise ValueError("Set the semantic version in Version.xcconfig")
    version = match[1]
    require(bool(re.search(r"^CURRENT_PROJECT_VERSION = \d+(?:\.\d+){0,2}$", text, re.MULTILINE)), "Check the internal build")
    for path in (WINDOWS / "src-tauri/tauri.conf.json", WINDOWS / "package.json", ROOT / "relay/package.json"):
        require(json.loads(path.read_bytes())["version"] == version, f"Check {path.name}")
    for folder in (WINDOWS, ROOT / "relay"):
        lock = json.loads((folder / "package-lock.json").read_bytes())
        require(lock["version"] == lock["packages"][""]["version"] == version, f"Check {folder.name} npm lock")
    cargo = WINDOWS / "src-tauri"
    manifest = tomllib.loads((cargo / "Cargo.toml").read_text("utf-8"))["package"]
    require(manifest["version"] == version, "Check the desktop Cargo manifest")
    for path, name in ((cargo / "Cargo.lock", manifest["name"]), (ROOT / "server/uv.lock", "hypergravity-server")):
        packages = tomllib.loads(path.read_text("utf-8"))["package"]
        require([p["version"] for p in packages if p["name"] == name] == [version], f"Check {path.name}")
    server = tomllib.loads((ROOT / "server/pyproject.toml").read_text("utf-8"))
    require(server["project"]["version"] == version, "Check server/pyproject.toml")
    for name, prefix in (("server/hypergravity_server/__init__.py", "__version__ = "), ("relay/src/index.ts", "version: ")):
        require(f'{prefix}"{version}"' in (ROOT / name).read_text("utf-8"), f"Check {name}")
    return version


def names(version: str) -> dict[str, dict[str, str]]:
    prefix = f"{PRODUCT}-{version}"
    return {
        "windows": {
            "setup": f"{prefix}-windows-x86_64-setup.exe",
            "msi": f"{prefix}-windows-x86_64.msi",
            "portable": f"{prefix}-windows-x86_64-portable.zip",
        },
        "linux": {
            "appimage": f"{prefix}-linux-x86_64.AppImage",
            "deb": f"{prefix}-linux-x86_64.deb",
            "rpm": f"{prefix}-linux-x86_64.rpm",
        },
    }


def copy_new(source: Path, dest: Path) -> None:
    require(source.is_file() and not source.is_symlink(), f"Missing regular file {source}")
    if not dest.exists():
        with source.open("rb") as inp, dest.open("xb") as out:
            shutil.copyfileobj(inp, out, 1024 * 1024)
    require(not dest.is_symlink() and digest(dest) == digest(source), f"Different file already present at {dest}")


def is_link(item: Path) -> bool:
    return item.is_symlink() or getattr(item, "is_junction", lambda: False)()


def files(folder: Path) -> dict[str, Path]:
    require(folder.is_dir() and not is_link(folder), f"Expected a regular directory {folder}")
    result = {}
    for item in sorted(folder.rglob("*")):
        require(not is_link(item), f"Unexpected link {item}")
        lower = item.name.lower()
        require(lower not in {".git", ".ssh", ".env", ".netrc", ".npmrc", "id_rsa", "id_ed25519"}
                and not lower.startswith(".env."), f"Review {item}")
        if item.is_file():
            name = item.relative_to(folder).as_posix()
            if name == "server/Lib/site-packages/certifi/cacert.pem":
                # Public TLS roots supplied by the pinned certifi wheel.
                markers = {line for line in item.read_bytes().splitlines() if line.startswith(b"-----")}
                require(markers == {b"-----BEGIN CERTIFICATE-----", b"-----END CERTIFICATE-----"}, "Review CA bundle")
            else:
                require(item.suffix.lower() not in {".gguf", ".pdb", ".pem", ".key", ".safetensors", ".pfx", ".p12",
                                                    ".db", ".sqlite", ".sqlite3"}, f"Review {item}")
            result[name] = item
    return result


def checksum_text(items: dict[str, Path]) -> str:
    return "".join(f"{digest(file)}  {name}\n" for name, file in sorted(items.items()))


def portable(release: Path, folder: Path) -> None:
    require(not folder.exists(), "Choose a new portable folder")
    expected = files(PACK)
    for name in ("server/hypergravity-helper.exe", "server/hypergravity-engine.exe", "server/hypergravity-hands.exe",
                 "server/engines/perigee.exe", "bin/hyg.cmd", "server/Hypergravity-LICENSE.txt", "server/Hypergravity-NOTICE.txt"):
        require(name in expected, f"Pack Windows with --perigee first. Missing {name}")
    expected.update({
        "Hypergravity.exe": release / "Hypergravity.exe",
        "LICENSE": ROOT / "LICENSE", "NOTICE": ROOT / "NOTICE",
        "START-HERE.md": WINDOWS / "pack/PORTABLE.md",
    })
    for name, src in expected.items():
        target = folder / name
        target.parent.mkdir(exist_ok=True, parents=True)
        copy_new(src, target)
    require(files(folder).keys() == expected.keys(), "Check the staged portable folder")
    (folder / "SHA256SUMS.txt").write_text(checksum_text(expected), encoding="utf-8", newline="\n")


def zip_portable(source: Path, output: Path, version: str) -> None:
    members = files(source)
    sums = members.pop("SHA256SUMS.txt")
    require(sums.read_text("utf-8") == checksum_text(members), "The portable folder changed")
    members[sums.name] = sums
    prefix = f"{PRODUCT}-{version}/"
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(prefix + name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, members[name].read_bytes(), compresslevel=7)
    with zipfile.ZipFile(output) as archive:
        require(archive.namelist() == [prefix + name for name in sorted(members)], "Unexpected ZIP entries")
        for name, file in members.items():
            require(hashlib.sha256(archive.read(prefix + name)).hexdigest() == digest(file), f"Bad ZIP member {name}")


def manifest(folder: Path, version: str, check: bool) -> None:
    entries = []
    metadata = DIRECTORY / version
    outputs = {}
    for platform, group in names(version).items():
        paths = {name: folder / name for name in group.values()}
        for kind, name in group.items():
            file = paths[name]
            require(file.is_file() and not file.is_symlink() and file.stat().st_size > 0, f"Missing {name}")
            entries.append({
                "platform": platform, "architecture": "x86_64", "format": kind,
                "name": name, "size_bytes": file.stat().st_size, "sha256": digest(file),
                "github_path": f"releases/download/{version}/{name}",
            })
        outputs[f"SHA256SUMS-{platform}.txt"] = checksum_text(paths)
    data = {"schema_version": 1, "product": PRODUCT, "version": version, "downloads": entries}
    outputs["downloads.json"] = json.dumps(data, indent=2) + "\n"
    # Detect stale sidecars before updating any tracked release files.
    for name, content in outputs.items():
        sidecar = folder / name
        require(not is_link(sidecar) and not is_link(metadata / name) and not is_link(metadata),
                f"Unexpected metadata link for {name}")
        if sidecar.exists():
            require(sidecar.is_file() and sidecar.read_bytes() == content.encode(), f"Stale release file {name}")
    for name, content in outputs.items():
        if check:
            require((metadata / name).read_bytes() == content.encode(), f"Checksum or manifest mismatch in {name}")
        else:
            metadata.mkdir(parents=True, exist_ok=True)
            (metadata / name).write_text(content, encoding="utf-8", newline="\n")
            copy_new(metadata / name, folder / name)
    print(f"Verified {len(entries)} desktop downloads for {version}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["version", "windows", "linux", "manifest", "check"])
    parser.add_argument("--out", type=Path, help="Directory for all six downloads, outside the checkout")
    parser.add_argument("--release", type=Path, help="Cargo release directory for this platform")
    parser.add_argument("--portable", type=Path, help="New Windows portable folder, outside the checkout")
    args = parser.parse_args()
    version = app_version()
    if args.action == "version":
        print(version)
        return
    if not args.out or args.out.resolve().is_relative_to(ROOT):
        parser.error("Set --out to a directory outside this checkout")
    if args.action in {"manifest", "check"}:
        manifest(args.out, version, args.action == "check")
        return
    if not args.release:
        parser.error("Supply --release")
    args.out.mkdir(parents=True, exist_ok=True)
    targets = names(version)[args.action]
    source = args.release / "bundle"
    if args.action == "windows":
        if not args.portable or args.portable.resolve().is_relative_to(ROOT):
            parser.error("Set --portable to a new directory outside this checkout")
        portable(args.release, args.portable)
        zip_portable(args.portable, args.out / targets["portable"], version)
        copy_new(source / f"nsis/Hypergravity_{version}_x64-setup.exe", args.out / targets["setup"])
        copy_new(source / f"msi/Hypergravity_{version}_x64_en-US.msi", args.out / targets["msi"])
    else:
        copy_new(source / f"deb/Hypergravity_{version}_amd64.deb", args.out / targets["deb"])
        copy_new(source / f"rpm/Hypergravity-{version}-1.x86_64.rpm", args.out / targets["rpm"])
        copy_new(source / f"appimage/Hypergravity_{version}_amd64.AppImage", args.out / targets["appimage"])
        (args.out / targets["appimage"]).chmod(0o755)


if __name__ == "__main__":
    main()
