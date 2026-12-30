"""Puts together what the app brings along, in src-tauri/pack, and the text with the licenses of all of it.

    server/  Python, the helper and its packages, the engine and the hands
    bin/     hyg

It downloads nothing. What `mac/make-app.sh` leaves out of the Mac app is left out here too.
"""

from __future__ import annotations

import compileall
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

WINDOWS = Path(__file__).resolve().parents[1]
ROOT = WINDOWS.parent
OUT = WINDOWS / "src-tauri" / "pack"
LICENSES = WINDOWS / "src" / "generated" / "licenses.txt"
IS_WINDOWS = sys.platform == "win32"
END = ".exe" if IS_WINDOWS else ""
HELPER = f"hypergravity-helper{END}"
PROGRAMS = {"hypergravity-engine": ROOT / "engine" / "rust", "hypergravity-hands": ROOT / "hands" / "rust"}

sys.path.insert(0, str(ROOT / "mac" / "tools"))
import licenses

# Tests, the developer's tools, Tk, and everything that installs packages.
_NOT_OF_PYTHON = {
    "__pycache__", "site-packages", "test", "idlelib", "tkinter", "turtledemo", "turtle.py", "ensurepip", "venv", "pydoc_data",
    "_pyrepl", "lib2to3", "EXTERNALLY-MANAGED",
}  # fmt: skip
_NOT_OF_LIBRARIES = re.compile(r"_tkinter.*|_dbm.*|_test.*|_ctypes_test.*|_msi.*|(tcl|tk)\d+t?\.dll|config-.*")
# Only used while developing the helper.
_NOT_NEEDED = {"watchfiles", "python-dotenv", "pyyaml"}
_NOT_OF_PACKAGES = re.compile(r"__pycache__|tests?|.*\.(pyi|c|pyx|pxd)")


def say(words: str) -> None:
    print(f"==> {words}", flush=True)


def stop(words: str) -> None:
    raise SystemExit(words)


def python(server: Path) -> Path:
    """Copies the Python of the environment without what the helper never uses. Gives the folder of its packages."""
    base = Path(sys.base_prefix)
    say(f"Python {sys.version.split()[0]} from {base.name}")
    if IS_WINDOWS:
        library = server / "Lib"
        shutil.copy2(base / "python.exe", server / HELPER)
        for file in (*base.glob("python3*.dll"), *base.glob("vcruntime*.dll"), base / "LICENSE.txt"):
            shutil.copy2(file, server / file.name)
        _copy(base / "DLLs", server / "DLLs", lambda name: name == "__pycache__" or _NOT_OF_LIBRARIES.fullmatch(name) is not None)
        found = base / "Lib"
    else:
        if "/uv/python/" not in f"{base}/":
            stop(f"This is not a Python that uv installed, and only that one runs from another folder: {base}")
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        library = server / "lib" / version
        (server / "bin").mkdir(parents=True)
        library.parent.mkdir(parents=True)
        shutil.copy2(base / "bin" / version, server / "bin" / HELPER)
        for file in (base / "lib").glob("libpython3*.so*"):
            shutil.copy2(file, server / "lib" / file.name, follow_symlinks=False)
        found = base / "lib" / version
    _copy(found, library, lambda name: name in _NOT_OF_PYTHON or _NOT_OF_LIBRARIES.fullmatch(name) is not None)
    for file in library.glob("_sysconfigdata_*.py"):
        # It notes where it was installed, which names the home folder of whoever builds this.
        file.write_text(file.read_text("utf-8").replace(str(base), "/python"), "utf-8", newline="\n")
    (packages := library / "site-packages").mkdir()
    return packages


def _copy(source: Path, target: Path, leaves_out: Callable[[str], bool]) -> None:
    shutil.copytree(source, target, ignore=lambda _, names: [name for name in names if leaves_out(name)], symlinks=True)


def needed(requirements: list[str]) -> list[metadata.Distribution]:
    """The packages that the helper needs here, with what those need."""
    found: dict[str, metadata.Distribution] = {}
    asked: set[tuple[str, frozenset[str]]] = set()
    left = [(Requirement(text), frozenset({""})) for text in requirements]
    while left:
        requirement, extras = left.pop()
        if requirement.marker and not any(requirement.marker.evaluate({"extra": extra}) for extra in extras):
            continue
        name = canonicalize_name(requirement.name)
        wanted = frozenset({"", *requirement.extras})
        if name in _NOT_NEEDED or (name, wanted) in asked:
            continue
        asked.add((name, wanted))
        try:
            package = metadata.distribution(requirement.name)
        except metadata.PackageNotFoundError:
            stop(f"A package is missing: {requirement.name}. Get it once with: cd server && uv sync")
        if not requirement.specifier.contains(package.version, prereleases=True):
            stop(f"{name} {package.version} is not what the helper asks for: {requirement.specifier}")
        found[name] = package
        left += [(Requirement(text), wanted) for text in package.requires or ()]
    return [found[name] for name in sorted(found)]


def packages(target: Path) -> None:
    project = tomllib.loads((ROOT / "server" / "pyproject.toml").read_text("utf-8"))["project"]
    chosen = needed(project["dependencies"])
    say(f"{len(chosen)} packages: {', '.join(package.metadata['Name'] for package in chosen)}")
    for package in chosen:
        for file in package.files or ():
            parts = Path(str(file)).parts
            # Starters in Scripts lie outside, and nobody calls them here.
            if ".." in parts or file.is_absolute() or any(_NOT_OF_PACKAGES.fullmatch(part) for part in parts):
                continue
            if (source := Path(str(file.locate()))).is_file():
                (place := target / file).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, place)
    helper = target / "hypergravity_server"
    _copy(ROOT / "server" / "hypergravity_server", helper, lambda name: name == "__pycache__")
    for file in (ROOT / "shared" / "Resources").glob("default-keybindings*.json"):
        shutil.copy2(file, helper / file.name)


def programs(server: Path) -> None:
    for name, folder in PROGRAMS.items():
        say(f"Building {name}")
        subprocess.run(["cargo", "build", "--release", "--locked", "--bin", name], cwd=folder, check=True)
        target = Path(os.environ.get("CARGO_TARGET_DIR", folder / "target"))
        # Beside the program that runs the helper, where the helper looks for them.
        shutil.copy2(target / "release" / f"{name}{END}", (server if IS_WINDOWS else server / "bin") / f"{name}{END}")


def perigee(server: Path) -> None:
    """Optionally include only the native Windows engine, never weights or an SDK."""
    if not IS_WINDOWS:
        stop("The Perigee build needs Windows.")
    source = ROOT / "engines" / "perigee-hip" / "bin" / "perigee.exe"
    if not source.is_file() or source.is_symlink():
        stop(f"Build the Perigee engine first. Expected {source}")
    with source.open("rb") as stream:
        if stream.read(2) != b"MZ":
            stop(f"Expected a Windows executable at {source}")
    target = server / "engines"
    target.mkdir(exist_ok=True)
    shutil.copy2(source, target / "perigee.exe")
    say("Included Perigee for Windows. Models and ROCm stay on this PC.")


def _license_of(folder: Path) -> str:
    files = sorted(file for file in folder.iterdir() if licenses.LICENSE_FILE.match(file.name) and file.is_file())
    return "\n\n".join(licenses.paragraphs(file.read_text("utf-8", errors="replace")) for file in files)


def _crates() -> Iterator[tuple[str, str, str]]:
    host = next(
        line.split()[1] for line in subprocess.check_output(["rustc", "-vV"], text=True).splitlines() if line.startswith("host:")
    )
    for folder in (WINDOWS / "src-tauri", *PROGRAMS.values()):
        told = subprocess.check_output(
            ["cargo", "metadata", "--format-version", "1", "--offline", "--filter-platform", host], cwd=folder, encoding="utf-8"
        )
        for crate in json.loads(told)["packages"]:
            if crate["source"]:  # Ours have none.
                yield f"{crate['name']} {crate['version']}", crate["license"] or "", _license_of(Path(crate["manifest_path"]).parent)


def _of_the_page() -> Iterator[tuple[str, str, str]]:
    locked = json.loads((WINDOWS / "package-lock.json").read_text("utf-8"))["packages"]
    for place, about in locked.items():
        folder = WINDOWS / place
        if place and not about.get("dev") and folder.is_dir():
            kind = about.get("license") or json.loads((folder / "package.json").read_text("utf-8")).get("license") or ""
            yield f"{place.rpartition('node_modules/')[2]} {about['version']}", str(kind), _license_of(folder)


def texts(site_packages: Path, server: Path) -> str:
    """Whoever has the same license text as another stands above the same one."""
    notes = ROOT / "mac" / "licenses"
    python_text = (server if IS_WINDOWS else site_packages.parent) / "LICENSE.txt"
    missing: list[str] = []
    found = [
        licenses.section("Hypergravity", (ROOT / "NOTICE").read_text("utf-8").strip()),
        (ROOT / "LICENSE").read_text("utf-8").strip(),
        licenses.section("Fonts", licenses.paragraphs((ROOT / "shared" / "Fonts" / "LICENSES.txt").read_text("utf-8"))),
        licenses.section(f"Python {sys.version.split()[0]}", licenses.paragraphs(python_text.read_text("utf-8"))),
        (notes / "python-parts.txt").read_text("utf-8").strip(),
        licenses.noted(notes / "voices.txt"),
        *licenses.of_packages(site_packages, missing),
    ]
    if missing:
        stop(f"No license text inside: {', '.join(missing)}")
    names: dict[str, set[str]] = {}
    for name, kind, text in (*_crates(), *_of_the_page()):
        names.setdefault(text or f"License: {kind or 'not stated'}", set()).add(name)
        if not text and not kind:
            stop(f"No license stated: {name}")
    found += [licenses.section(", ".join(sorted(those)), text) for text, those in sorted(names.items(), key=lambda one: min(one[1]))]
    return "\n\n".join(found) + "\n"


def main() -> None:
    if sys.version_info[:2] != (3, 12):
        stop(f"The helper is packed with Python 3.12, and this is {sys.version.split()[0]}.")
    # Everything here is ours and made new each time, so nothing old can end up in the app.
    shutil.rmtree(OUT, ignore_errors=True)
    server = OUT / "server"
    server.mkdir(parents=True)
    site_packages = python(server)
    packages(site_packages)
    programs(server)
    include_perigee = "--perigee" in sys.argv[1:]
    if include_perigee:
        perigee(server)
    say("Licenses")
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, server / f"Hypergravity-{name}.txt")
    LICENSES.parent.mkdir(exist_ok=True)
    LICENSES.write_text(texts(site_packages, server), "utf-8", newline="\n")
    say("Compiling")
    # The compiled files neither depend on dates, which an installer changes, nor name the folder of this build.
    if not compileall.compile_dir(
        server, quiet=1, workers=0, stripdir=str(server), prependdir="server", maxlevels=50,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    ):  # fmt: skip
        stop("A part of the helper does not compile.")
    (OUT / "bin").mkdir()
    name = "hyg.cmd" if IS_WINDOWS else "hyg"
    text = (WINDOWS / "pack" / name).read_text("utf-8")
    (OUT / "bin" / name).write_text(text, "utf-8", newline="\r\n" if IS_WINDOWS else "\n")
    if not IS_WINDOWS:
        (OUT / "bin" / name).chmod(0o755)
    say("Trying it")
    helper = server / HELPER if IS_WINDOWS else server / "bin" / HELPER
    look = (
        "import sys, hypergravity_server.main, hypergravity_server.cli, hypergravity_server.hyg.__main__;"
        "from hypergravity_server.engine import find_engine; from hypergravity_server.computer.hands import find_hands;"
        "assert all(str(p).startswith(sys.prefix) for p in (find_engine(), find_hands())), (sys.prefix, find_engine(), find_hands())"
    )
    if include_perigee:
        look += (
            "; from hypergravity_server.localmodels.perigee_hip import discover_perigee_exe;"
            " from pathlib import Path;"
            " assert discover_perigee_exe() == Path(sys.executable).parent / 'engines' / 'perigee.exe'"
        )
    # Nothing of this environment may be needed.
    clean = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "VIRTUAL_ENV", "HYPERGRAVITY"))}
    subprocess.run([helper, "-I", "-B", "-X", "utf8", "-c", look], cwd=OUT, env=clean, check=True)
    size = sum(file.stat().st_size for file in OUT.rglob("*") if file.is_file())
    say(f"{size // 1_000_000} MB in {OUT}")


if __name__ == "__main__":
    main()
