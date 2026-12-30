"""Catch an incomplete Swift package even on hosts without Xcode."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def missing_targets(package):
    manifest = (package / "Package.swift").read_text()
    targets = re.findall(r'\.(target|testTarget|executableTarget)\(\s*name:\s*"([^"]+)"([^)]*)', manifest)
    assert targets, package
    for kind, name, options in targets:
        path = re.search(r'\bpath:\s*"([^"]+)"', options)
        base = "Tests" if kind == "testTarget" else "Sources"
        folder = package / path[1] if path else package / base / name
        if folder.is_file():  # Git writes a link as a file with the way in it, where links need special rights.
            folder = folder.parent / folder.read_text().strip()
        if not any(src.is_file() for src in folder.rglob("*.swift")):
            yield name


def test_every_swift_target_has_sources():
    missing = []
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
        if "Package.swift" in files:
            missing.extend(f"{Path(root).relative_to(ROOT)}/{name}" for name in missing_targets(Path(root)))
    assert not missing, missing


def test_manifest_alone_cannot_pass(tmp_path):
    (tmp_path / "Package.swift").write_bytes((ROOT / "docs-helper/Package.swift").read_bytes())
    assert set(missing_targets(tmp_path)) == {"DocsKit", "hypergravity-docs", "DocsKitTests"}
