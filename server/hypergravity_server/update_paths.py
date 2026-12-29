"""The installed app, its exchange slots and private update files."""

from __future__ import annotations

import os
import re
import shlex
import sys
from functools import cache
from pathlib import Path
from unicodedata import normalize

try:
    import pwd
except ImportError:  # pragma: no cover - Windows
    pwd = None  # type: ignore[assignment]

from .config import get_config_path, get_db_path


def bundle() -> Path | None:
    path = Path(sys.executable).resolve()
    if path.parts[-5:] == ("Contents", "Resources", "helper", "bin", "hypergravity-helper"):
        return path.parents[4]
    return None


@cache
def roots() -> frozenset[Path]:
    app = bundle()
    homes = {Path.home()}
    if app and pwd is not None and hasattr(os, "getuid"):
        homes.add(Path(pwd.getpwuid(os.getuid()).pw_dir))
    places = {Path("/Applications/Hypergravity.app")}
    if app:
        places.add(app)
    for home in homes:
        places.add(home / ".hypergravity/updates")
        places.add(home / "Applications/Hypergravity.app")
    return frozenset(places | {path.resolve() for path in places})


def shelves() -> set[str]:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return {str(p.parent / f".hypergravity-update-{uid}-") for p in roots() if p.name != "updates"}


def _name(path: Path | str) -> str:
    return normalize("NFD", str(path).replace("\\", "/")).casefold()


@cache
def _prefixes() -> tuple[str, ...]:
    return (*(_name(p) + "/" for p in roots()), *map(_name, shelves()))


def private(path: Path) -> bool:
    return (_name(os.path.normpath(path)) + "/").startswith(_prefixes())


def contains(folder: Path) -> bool:
    parent = _name(folder).rstrip("/") + "/"
    return any(prefix.startswith(parent) for prefix in _prefixes())


@cache
def _settings(config: Path, database: Path) -> tuple[str, ...]:
    paths = (config, config.with_name("mcp-token"), config.with_name("mcp.json"), database.parent / "computer")
    return tuple({_name(p).rstrip("/") + "/" for path in paths for p in (path, path.resolve())})


def protected(name: str, folder: str, *, parents: bool = False) -> bool:
    if not name:
        return False
    try:
        path = Path(folder) / os.path.expanduser(name)
        settings = _settings(get_config_path(), get_db_path())
        for p in (path, path.resolve()):
            key = _name(os.path.normpath(p)).rstrip("/") + "/"
            if private(p) or key.startswith(settings):
                return True
            if parents and (contains(p) or any(place.startswith(key) for place in settings)):
                return True
        return False
    except (OSError, ValueError, RuntimeError):
        return True


@cache
def _embedded(settings: tuple[str, ...]) -> re.Pattern[str]:
    """A literal in a script or in a provider's list of requested permissions."""
    names = [_name(path) for path in roots()] + [name.rstrip("/") for name in settings]
    paths = "|".join(map(re.escape, names))
    slots = "|".join(re.escape(_name(path)) for path in shelves())
    return re.compile(rf"""(?:^|[\s"'(=<>;:|])(?:(?:{paths})(?=$|[/\s"');|])|{slots})""")


def mentions(command: str, folder: str) -> bool:
    """Check a bridge request, including paths relative to its working directory."""
    home = str(Path.home())
    text = command.replace("${HOME}", home).replace("$HOME", home).replace("~/", home + "/")
    if os.name == "nt":
        text = text.replace("~\\", home + "\\")
    pattern = _embedded(_settings(get_config_path(), get_db_path()))
    # Check both slash-normalized text (catches Windows backslash paths) and backslash-stripped text
    # (catches POSIX shell backslash-escaped paths like /Appli\cations/Hypergravity.app).
    if pattern.search(_name(text)) or pattern.search(_name(text.replace("\\", ""))):
        return True
    shell = shlex.shlex(text, posix=(os.name != "nt"), punctuation_chars=True)
    shell.whitespace_split = True
    shell.commenters = ""
    try:
        tokens = list(shell)
    except ValueError:
        tokens = text.split()
    for index, token in enumerate(tokens):
        if os.name == "nt":
            token = token.strip('"\'')
        name = token.partition("=")[-1] if "=" in token else token
        if not name or name[0] in "-;&|<>()" or "\n" in name:
            continue
        if protected(name, folder):
            return True
        if index and tokens[index - 1] in ("cd", "pushd"):
            folder = str(Path(folder) / name)
    return False


def required() -> bool:
    return sys.platform == "darwin" and (bundle() is not None or (Path.home() / ".hypergravity/updates").exists())


def rules() -> str:
    def quoted(path: Path) -> str:
        return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = sorted(f"    (subpath {quoted(path)})" for path in roots())
    for shelf in sorted(shelves()):
        pattern = re.escape(shelf).replace(r"\ ", " ").replace(r"\-", "-").replace('"', r'\"')
        lines.append(f'    (regex #"^{pattern}[^/]+(/|$)")')
    parents = sorted(f"    (literal {quoted(p.parent)})" for p in roots() if p.name == "updates")
    return ("(deny file-read* file-write*\n" + "\n".join(lines) + ")\n"
            "(deny file-write-unlink\n" + "\n".join(parents) + ")\n")
