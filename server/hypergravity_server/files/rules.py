"""Rules that keep other agents out of files with keys, unless the person has allowed it themselves."""

from __future__ import annotations

import fnmatch
import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from .hiding import looks_like_env

if TYPE_CHECKING:
    from ..models import SessionSummary

FOR_AGENTS = (
    "Files with keys or secrets (such as .env, .env.*, and .envrc) belong to the person: "
    "do not open, print, or copy them. A program that you start may read them. "
    "If you need a key from the person, call ask_for_key so it goes straight into .env."
)

# In a folder that was made for the work. See `OwnFolders`.
WITHOUT_PROJECT = (
    "This work belongs to no project. The current folder was made for it and starts empty. "
    "Save what the person asks for there, such as a document, a table, a picture, a page or a program, under a name they "
    "will recognise, and say which file to open. When no file is needed, answer in the conversation and leave none behind."
)


def for_agent(session: SessionSummary) -> str:
    """What every agent is told before its first message."""
    return f"{FOR_AGENTS}\n\n{WITHOUT_PROJECT}" if session.without_project else FOR_AGENTS


# Examples such as `.env.example` stay out, so agents can still read them.
USUAL_NAMES = (
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.staging",
    ".env.test",
    ".env.*.local",
    ".envrc",
)

# A comma or parenthesis in a name would break `--disallowedTools`.
_SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+", re.ASCII)
_READ_RULE = re.compile(r"Read\((.+)\)")
_GLOB_CHARS = "*?["
# Non-key names with similar suffixes and dot shapes, so unrelated wildcards do not drop protection.
_NON_KEY_PROBES = (
    "readme.md",
    ".gitignore",
    ".eslintrc",
    ".foo.bar",
    ".foo.local",
    ".foo.test",
    ".foo.development",
    ".foo.production",
    ".foo.staging",
    ".foo.bar.local",
    "a.b.c",
    "venv",
    "env.ts",
    "app.env.ts",
    "app.test",
    "settings.local",
    "app.development",
    "app.production",
    "app.staging",
)


def claude_config_folder(env: Mapping[str, str] | None = None) -> Path:
    """The person's own Claude Code settings folder, never one inside a project."""
    source = os.environ if env is None else env
    home = source.get("HOME")
    if chosen := source.get("CLAUDE_CONFIG_DIR"):
        if chosen == "~" and home:
            return Path(home)
        if chosen.startswith("~/") and home:
            return Path(home) / chosen[2:]
        return Path(chosen).expanduser()
    return (Path(home) if home else Path.home()) / ".claude"


def for_claude_code(config_folder: str | Path, names: Iterable[str] = ()) -> list[str]:
    """`Read(//**/NAME)` rules for `--disallowedTools`, or empty if the person allows reading such a file."""
    wanted: dict[str, None] = dict.fromkeys(USUAL_NAMES)
    for raw in names:
        name = raw.rsplit("/", 1)[-1]
        if name not in (".", "..") and _SAFE_NAME.fullmatch(name):
            wanted.setdefault(name, None)
    if _person_allows(Path(config_folder), wanted):
        return []
    return [f"Read(//**/{name})" for name in wanted]


def _person_allows(config_folder: Path, names: Iterable[str]) -> bool:
    """Whether the person's own `settings.json` has an `allow` rule `Read(...)` for a file with keys."""
    try:
        data = json.loads((config_folder / "settings.json").read_text("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        return False
    allowed = permissions.get("allow")
    if not isinstance(allowed, list):
        return False
    lowered = [name.lower() for name in names]
    return any(_allows_key_file(entry, lowered) for entry in allowed if isinstance(entry, str))


def _allows_key_file(rule: str, names: list[str]) -> bool:
    found = _READ_RULE.fullmatch(rule.strip())
    if found is None:
        return False
    leaf = found[1].strip().rsplit("/", 1)[-1]
    if not leaf:
        return False
    pattern = leaf.lower()
    if not any(ch in leaf for ch in _GLOB_CHARS):
        return looks_like_env(leaf) or pattern in names
    probes = list(_NON_KEY_PROBES)
    for name in names:
        if name.endswith(".env") and len(name) > 4:
            sibling = f"{name.removesuffix('.env')}.txt"
            if not looks_like_env(sibling):
                probes.append(sibling)
    if any(fnmatch.fnmatchcase(probe, pattern) for probe in probes):
        return False
    targets = [*names, ".env.development.local", "a.env"]
    return any(fnmatch.fnmatchcase(target, pattern) for target in targets)
