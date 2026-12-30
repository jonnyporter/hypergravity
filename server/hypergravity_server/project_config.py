"""Reads and updates `t3.json`, parses `.worktreeinclude`, and suggests actions from project files."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import stat
import tempfile
import tomllib
import unicodedata
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from . import git_run, project_text, words
from .config import is_config_file
from .files import disk, text as texts
from .files.hiding import looks_like_env, looks_secret
from .files.spots import Refused, Spot, find, parts_of, true_folder
from .platform import at

T3_CONFIG_NAME = "t3.json"
WORKTREE_INCLUDE_NAME = ".worktreeinclude"
MAX_ACTIONS = 50
_MAX_CONFIG_BYTES = 1024 * 1024
_MAX_MANIFEST_BYTES = 512 * 1024
_MAX_INCLUDE_FILES = 2_000
_CHECK_IGNORE_CHUNK = 1_000
_MAX_NAME_LEN = 80
_MAX_COMMAND_LEN = 2000

SubmoduleMode = Literal["recursive", "top-level", "none"]
EnvMode = Literal["copy", "folder"]
ActionSource = Literal["t3.json", "package.json", "Makefile", "pyproject.toml", "Package.swift"]

_ENV_MODES: dict[str, EnvMode] = {"worktree": "copy", "local": "folder"}
_SUBMODULE_MODES: frozenset[str] = frozenset({"recursive", "top-level", "none"})
_TOP_KEYS: frozenset[str] = frozenset(
    {
        "$schema",
        "defaultThreadEnvMode",
        "worktreeSubmodules",
        "worktreeSparsePatternsPath",
        "worktreeLayout",
        "ignoreRepositories",
        "scripts",
    }
)
_SCRIPT_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "command",
        "icon",
        "runOnWorktreeCreate",
        "async",
        "stopOnSettle",
        "runOnSettle",
        "previewUrl",
        "autoOpenPreview",
    }
)
_LAYOUT_KEYS: frozenset[str] = frozenset({"create", "remove"})
_BOOL_MAP: tuple[tuple[str, str], ...] = (
    ("runOnWorktreeCreate", "run_on_create"),
    ("async", "is_async"),
    ("stopOnSettle", "stop_on_settle"),
    ("runOnSettle", "run_on_settle"),
    ("autoOpenPreview", "auto_open_preview"),
)
_MAKE_TARGET = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)[ \t]*:(?!:=|::=|=|//)")
_MAKE_DEFINE = re.compile(r"^[ ]*(?:(?:override|export|private)[ \t]+)*define[ \t]+[^ \t]")
_MAKE_ENDEF = re.compile(r"^[ ]*endef(?:[ \t#]|$)")
_PYTEST_DEP = re.compile(r"^\s*pytest(?![A-Za-z0-9_-])", re.IGNORECASE)
_LOCKFILES: tuple[tuple[str, str], ...] = (
    ("pnpm-lock.yaml", "pnpm"),
    ("bun.lock", "bun"),
    ("bun.lockb", "bun"),
    ("yarn.lock", "yarn"),
)


class ConfigConflict(RuntimeError):
    """A project config file could not be safely read or written."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class WorktreeLayout(BaseModel):
    create: str | None = None
    remove: str | None = None


class ProjectAction(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    command: str
    source: ActionSource
    icon: str | None = None
    run_on_create: bool = False
    is_async: bool = Field(default=False, alias="async")
    stop_on_settle: bool = False
    run_on_settle: bool = False
    preview_url: str | None = None
    auto_open_preview: bool = False
    trust_hash: str


class ProjectConfig(BaseModel):
    schema_url: str | None = None
    default_env_mode: EnvMode | None = None
    worktree_submodules: SubmoduleMode = "recursive"
    worktree_sparse_patterns_path: str | None = None
    worktree_layout: WorktreeLayout | None = None
    ignore_repositories: list[str] = Field(default_factory=list)
    scripts: list[ProjectAction] = Field(default_factory=list)
    exists: bool = False
    malformed: bool = False
    warnings: list[str] = Field(default_factory=list)


class LoadedActions(BaseModel):
    source: Literal["t3.json", "suggested"]
    actions: list[ProjectAction]
    config: ProjectConfig
    warnings: list[str] = Field(default_factory=list)


def validate_preview_url(raw: str | None) -> str | None:
    """Returns stripped URL only when it is a valid http:// or https:// address without credentials."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if (
        not cleaned
        or _has_surrogate(cleaned)
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned)
    ):
        return None
    try:
        parsed = urlparse(cleaned)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or "\\" in parsed.netloc:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    return cleaned


def action_trust_hash(
    command: str,
    folder: str,
    *,
    layout: WorktreeLayout | dict[str, str | None] | None = None,
    preview_url: str | None = None,
) -> str:
    """SHA-256 trust hash covering command, folder, layout, and preview URL."""
    layout_data: dict[str, str | None] = {"create": None, "remove": None}
    if isinstance(layout, WorktreeLayout):
        layout_data = {"create": layout.create, "remove": layout.remove}
    elif isinstance(layout, dict):
        create, remove = layout.get("create"), layout.get("remove")
        layout_data = {
            "create": create if isinstance(create, str) else None,
            "remove": remove if isinstance(remove, str) else None,
        }
    payload = {
        "v": 1,
        "command": command,
        "folder": os.path.realpath(folder) if folder else "",
        "layout": layout_data,
        "preview_url": preview_url or None,
    }
    _reject_surrogates(payload)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def layout_trust_hash(kind: Literal["create", "remove"], command: str, folder: str = "") -> str:
    """SHA-256 trust hash for a `worktreeLayout.create` or `worktreeLayout.remove` command."""
    payload = {
        "v": 1,
        "kind": kind,
        "command": command,
        "folder": os.path.realpath(folder) if folder else "",
    }
    _reject_surrogates(payload)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def read_t3_config(root: str) -> ProjectConfig:
    """Reads `<root>/t3.json` without failing on missing files or unknown future keys."""
    try:
        real_root = true_folder(root)
        spot = find(real_root, T3_CONFIG_NAME, follows=False)
        found = disk.read(spot, _MAX_CONFIG_BYTES)
    except Refused as exc:
        if exc.status == 404 and not _lexists(root, T3_CONFIG_NAME):
            return ProjectConfig()
        return ProjectConfig(exists=True, malformed=True, warnings=[exc.detail])
    if found.data is None:
        return ProjectConfig(exists=True, malformed=True, warnings=[words.BAD_T3_JSON])
    try:
        data = _decode_json_object(found.data)
    except ValueError:
        return ProjectConfig(exists=True, malformed=True, warnings=[words.BAD_T3_JSON])
    return _parse_config_object(data, real_root, exists=True)


def write_t3_script(
    root: str,
    *,
    name: str,
    command: str,
    preview_url: str | None = None,
    run_on_create: bool = False,
    is_async: bool = False,
    stop_on_settle: bool = False,
    run_on_settle: bool = False,
    auto_open_preview: bool = False,
) -> ProjectAction:
    """Creates `<root>/t3.json` or appends a script entry, returning 409 on malformed JSON."""
    clean_name = name.strip()
    clean_command = command.strip()
    if (
        not clean_name
        or not clean_command
        or len(clean_name) > _MAX_NAME_LEN
        or len(clean_command) > _MAX_COMMAND_LEN
        or "\0" in clean_name
        or "\0" in clean_command
        or _has_surrogate(clean_name)
        or _has_surrogate(clean_command)
    ):
        raise ConfigConflict(400, words.BAD_ACTION_FIELDS)
    clean_preview: str | None = None
    if preview_url is not None and preview_url.strip():
        clean_preview = validate_preview_url(preview_url)
        if clean_preview is None:
            raise ConfigConflict(400, words.BAD_PREVIEW_URL)

    try:
        real_root = true_folder(root)
        spot = find(real_root, T3_CONFIG_NAME, follows=False)
    except Refused as exc:
        raise ConfigConflict(exc.status, exc.detail) from exc

    found: disk.Found | None = None
    data: dict[str, Any] = {}
    bom = b""
    line_end = "\n"
    try:
        found = disk.read(spot, _MAX_CONFIG_BYTES)
    except Refused as exc:
        if exc.status != 404 or os.path.lexists(spot.full):
            raise ConfigConflict(exc.status, exc.detail) from exc
    if found is not None:
        if found.data is None:
            raise ConfigConflict(409, words.BAD_T3_JSON)
        try:
            _, shape = texts.read(found.data)
            if shape.encoding != "utf-8":
                raise ValueError("unsupported encoding")
            bom = shape.bom
            if isinstance(shape.ends, str):
                line_end = shape.ends
            data = _decode_json_object(found.data)
        except (texts.NotText, ValueError) as exc:
            raise ConfigConflict(409, words.BAD_T3_JSON) from exc

    scripts = data.get("scripts")
    if scripts is None and "scripts" not in data:
        scripts = []
        data["scripts"] = scripts
    elif not isinstance(scripts, list):
        raise ConfigConflict(409, words.BAD_T3_JSON)
    if len(scripts) >= MAX_ACTIONS:
        raise ConfigConflict(409, words.TOO_MANY_ACTIONS)

    entry: dict[str, Any] = {"name": clean_name, "command": clean_command}
    if clean_preview is not None:
        entry["previewUrl"] = clean_preview
    for py_value, t3_key in (
        (run_on_create, "runOnWorktreeCreate"),
        (is_async, "async"),
        (stop_on_settle, "stopOnSettle"),
        (run_on_settle, "runOnSettle"),
        (auto_open_preview, "autoOpenPreview"),
    ):
        if py_value:
            entry[t3_key] = True
    scripts.append(entry)

    body = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if line_end != "\n":
        body = body.replace("\n", line_end)
    encoded = bom + body.encode("utf-8")
    try:
        if found is not None:
            disk.replace(spot, encoded, found)
        else:
            disk.make(spot, encoded)
    except disk.Changed as exc:
        raise ConfigConflict(409, words.SOMEBODY_ELSE_WRITES) from exc
    except Refused as exc:
        if found is None and exc.status == 400:
            raise ConfigConflict(409, words.SOMEBODY_ELSE_WRITES) from exc
        raise ConfigConflict(exc.status, exc.detail) from exc

    parsed = _parse_config_object(data, real_root, exists=True)
    return parsed.scripts[-1]


def suggest_actions(root: str) -> list[ProjectAction]:
    """Suggests read-only actions from package.json, Makefile, pyproject.toml, and Package.swift."""
    try:
        real_root = true_folder(root)
    except Refused:
        return []
    raw_items: list[tuple[str, str, ActionSource]] = []
    raw_items.extend(_from_package_json(real_root))
    raw_items.extend(_from_makefile(real_root))
    raw_items.extend(_from_pyproject(real_root))
    raw_items.extend(_from_package_swift(real_root))

    used: set[str] = set()
    actions: list[ProjectAction] = []
    for name, command, source in raw_items[:MAX_ACTIONS]:
        actions.append(
            ProjectAction(
                id=_unique_id(name, used),
                name=name,
                command=command,
                source=source,
                trust_hash=action_trust_hash(command, real_root),
            )
        )
    return actions


def load_actions(root: str) -> LoadedActions:
    """Loads actions from `t3.json` when present, otherwise returns read-only project suggestions."""
    cfg = read_t3_config(root)
    if cfg.exists:
        return LoadedActions(source="t3.json", actions=cfg.scripts, config=cfg, warnings=list(cfg.warnings))
    return LoadedActions(source="suggested", actions=suggest_actions(root), config=cfg, warnings=[])


async def parse_worktreeinclude(root: str) -> list[str]:
    """Returns Git-ignored relative paths matching `.worktreeinclude`, excluding escapes and non-env secrets."""
    try:
        real_root = await asyncio.to_thread(true_folder, root)
    except Refused:
        return []
    pattern_bytes = await asyncio.to_thread(_read_include_bytes, real_root)
    if pattern_bytes is None:
        return []

    tmp_fd, tmp_path = tempfile.mkstemp(prefix=".hyg-wti-", suffix=".txt")
    try:
        with os.fdopen(tmp_fd, "wb") as handle:
            handle.write(pattern_bytes)
        code, out, _ = await git_run.run(
            ["git", "ls-files", "-z", "--others", "--ignored", f"--exclude-from={tmp_path}"],
            real_root,
            limit=30,
        )
    except (git_run.GitProblem, OSError):
        return []
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    if code != 0 or not out:
        return []

    candidates = list(dict.fromkeys(p for p in out.split("\0") if p))
    if not candidates:
        return []
    ignored: set[str] = set()
    for start in range(0, len(candidates), _CHECK_IGNORE_CHUNK):
        chunk = candidates[start : start + _CHECK_IGNORE_CHUNK]
        try:
            ig_code, ig_out, _ = await git_run.run(
                ["git", "check-ignore", "-z", "--stdin"],
                real_root,
                given="".join(f"{p}\0" for p in chunk),
                limit=30,
            )
        except (git_run.GitProblem, OSError):
            return []
        if ig_code not in (0, 1):
            return []
        if ig_out:
            ignored.update(p for p in ig_out.split("\0") if p)
    if not ignored:
        return []

    ignored_sorted = sorted((p for p in candidates if p in ignored), key=lambda p: (p.count("/"), p))
    return await asyncio.to_thread(_filter_include_paths, real_root, ignored_sorted, limit=_MAX_INCLUDE_FILES)


def _lexists(root: str, name: str) -> bool:
    try:
        return os.path.lexists(os.path.join(true_folder(root), name))
    except Refused:
        return False


def _reject_constant(token: str) -> Any:
    raise ValueError(f"invalid JSON constant: {token}")


def _has_surrogate(value: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)


def _reject_surrogates(root: Any) -> None:
    stack: list[Any] = [root]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _has_surrogate(item):
                raise ValueError("surrogate code point")
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())


def _decode_json_object(raw: bytes) -> dict[str, Any]:
    if b"\0" in raw:
        raise ValueError("binary content")
    parsed = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
    if not isinstance(parsed, dict):
        raise ValueError("expected JSON object")
    _reject_surrogates(parsed)
    return parsed


def _parse_config_object(data: dict[str, Any], real_root: str, *, exists: bool) -> ProjectConfig:
    warnings: list[str] = []
    for key in data:
        if key not in _TOP_KEYS:
            warnings.append(f"Ignored unknown t3.json field: {key}.")  # words: draft

    schema_url: str | None = None
    raw_schema = data.get("$schema")
    if raw_schema is not None:
        if isinstance(raw_schema, str):
            schema_url = raw_schema
        else:
            warnings.append("Ignored invalid $schema in t3.json.")  # words: draft

    default_env_mode: EnvMode | None = None
    raw_env_mode = data.get("defaultThreadEnvMode")
    if raw_env_mode is not None:
        if isinstance(raw_env_mode, str) and raw_env_mode in _ENV_MODES:
            default_env_mode = _ENV_MODES[raw_env_mode]
        else:
            warnings.append("Ignored unrecognized defaultThreadEnvMode in t3.json.")  # words: draft

    submodules: SubmoduleMode = "recursive"
    raw_sub = data.get("worktreeSubmodules")
    if raw_sub is not None:
        if isinstance(raw_sub, str) and raw_sub in _SUBMODULE_MODES:
            submodules = raw_sub  # type: ignore[assignment]
        else:
            warnings.append("Ignored unrecognized worktreeSubmodules in t3.json, using recursive.")  # words: draft

    sparse_path: str | None = None
    raw_sparse = data.get("worktreeSparsePatternsPath")
    if raw_sparse is not None:
        sparse_path = _clean_rel_path(real_root, raw_sparse)
        if sparse_path is None:
            warnings.append("Ignored invalid worktreeSparsePatternsPath in t3.json.")  # words: draft

    layout = _parse_layout(data.get("worktreeLayout"), warnings)
    ignore_repos = _parse_ignore_repos(data.get("ignoreRepositories"), warnings)
    scripts = _parse_scripts(data.get("scripts"), real_root, layout, warnings)
    return ProjectConfig(
        schema_url=schema_url,
        default_env_mode=default_env_mode,
        worktree_submodules=submodules,
        worktree_sparse_patterns_path=sparse_path,
        worktree_layout=layout,
        ignore_repositories=ignore_repos,
        scripts=scripts,
        exists=exists,
        warnings=warnings,
    )


def _clean_rel_path(real_root: str, raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped or stripped.startswith("/") or "\0" in stripped:
        return None
    try:
        parts = parts_of(real_root, stripped)
    except Refused:
        return None
    return "/".join(parts) if parts else None


def _parse_layout(raw: object, warnings: list[str]) -> WorktreeLayout | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        warnings.append("Ignored invalid worktreeLayout in t3.json.")  # words: draft
        return None
    for key in raw:
        if key not in _LAYOUT_KEYS:
            warnings.append(f"Ignored unknown worktreeLayout field: {key}.")  # words: draft
    values: dict[str, str | None] = {}
    for side in ("create", "remove"):
        item = raw.get(side)
        if item is None:
            values[side] = None
        elif isinstance(item, str) and item.strip() and "\0" not in item:
            values[side] = item.strip()
        else:
            values[side] = None
            warnings.append(f"Ignored invalid worktreeLayout.{side} in t3.json.")  # words: draft
    return WorktreeLayout(**values) if any(values.values()) else None


def _parse_ignore_repos(raw: object, warnings: list[str]) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        warnings.append("Ignored invalid ignoreRepositories in t3.json.")  # words: draft
        return []
    kept: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip() and "\0" not in item:
            cleaned = item.strip()
            if cleaned not in kept:
                kept.append(cleaned)
        else:
            warnings.append("Ignored invalid entry in ignoreRepositories.")  # words: draft
    return kept


def _parse_scripts(
    raw: object,
    real_root: str,
    layout: WorktreeLayout | None,
    warnings: list[str],
) -> list[ProjectAction]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        warnings.append("Ignored invalid scripts field in t3.json.")  # words: draft
        return []
    if len(raw) > MAX_ACTIONS:
        warnings.append("t3.json has more than 50 scripts. Only the first 50 are shown.")  # words: draft
    used: set[str] = set()
    actions: list[ProjectAction] = []
    for index, entry in enumerate(raw):
        if len(actions) >= MAX_ACTIONS:
            break
        if not isinstance(entry, dict):
            warnings.append(f"Skipped invalid script entry {index + 1} in t3.json.")  # words: draft
            continue
        name = entry.get("name")
        command = entry.get("command")
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(command, str)
            or not command.strip()
            or "\0" in name
            or "\0" in command
        ):
            warnings.append(f"Skipped invalid script entry {index + 1} in t3.json.")  # words: draft
            continue
        clean_name, clean_command = name.strip(), command.strip()
        for key in entry:
            if key not in _SCRIPT_KEYS:
                warnings.append(f"Ignored unknown script field in “{clean_name}”: {key}.")  # words: draft
        icon: str | None = None
        raw_icon = entry.get("icon")
        if raw_icon is not None:
            if isinstance(raw_icon, str):
                icon = raw_icon
            else:
                warnings.append(f"Ignored invalid icon for “{clean_name}” in t3.json.")  # words: draft
        preview_url: str | None = None
        raw_preview = entry.get("previewUrl")
        if raw_preview is not None:
            preview_url = validate_preview_url(raw_preview)
            if preview_url is None:
                warnings.append(f"Ignored invalid previewUrl for “{clean_name}” in t3.json.")  # words: draft
        flags: dict[str, bool] = {}
        for t3_key, py_key in _BOOL_MAP:
            val = entry.get(t3_key)
            if val is None:
                flags[py_key] = False
            elif isinstance(val, bool):
                flags[py_key] = val
            else:
                flags[py_key] = False
                warnings.append(f"Ignored non-boolean {t3_key} for “{clean_name}” in t3.json.")  # words: draft
        actions.append(
            ProjectAction(
                id=_unique_id(clean_name, used),
                name=clean_name,
                command=clean_command,
                source="t3.json",
                icon=icon,
                preview_url=preview_url,
                trust_hash=action_trust_hash(clean_command, real_root, layout=layout, preview_url=preview_url),
                **flags,
            )
        )
    return actions


def _unique_id(name: str, used: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "action"
    candidate, number = base, 2
    while candidate in used:
        candidate = f"{base}-{number}"
        number += 1
    used.add(candidate)
    return candidate


def _read_include_bytes(real_root: str) -> bytes | None:
    raw = _read_manifest(real_root, WORKTREE_INCLUDE_NAME, _MAX_CONFIG_BYTES)
    if raw is None or b"\0" in raw:
        return None
    try:
        content = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        return None
    active = [line for line in content.split("\n") if line.strip() and not line.startswith("#")]
    if not active or all(line.startswith("!") for line in active):
        return None
    return (content.rstrip("\n") + "\n").encode("utf-8")


def _in_secret_folder(path: str) -> bool:
    parts = path.split("/")
    return any(part.lower() in project_text._SECRET_FOLDERS or looks_secret(part) for part in parts[:-1])


def _filter_include_paths(real_root: str, paths: list[str], *, limit: int = _MAX_INCLUDE_FILES) -> list[str]:
    prefix = real_root.rstrip(os.sep) + os.sep
    kept: list[str] = []
    for rel in paths:
        if len(kept) >= limit:
            break
        if not rel or rel.startswith("/"):
            continue
        try:
            parts = parts_of(real_root, rel)
        except Refused:
            continue
        if not parts:
            continue
        nfc_rel = unicodedata.normalize("NFC", rel)
        if _in_secret_folder(nfc_rel) or (project_text._is_secret(nfc_rel) and not looks_like_env(nfc_rel)):
            continue
        joined = os.path.join(real_root, rel)
        try:
            link_stat = os.lstat(joined)
        except OSError:
            continue
        if not (stat.S_ISREG(link_stat.st_mode) or stat.S_ISLNK(link_stat.st_mode)):
            continue
        real_target = os.path.realpath(joined)
        if not real_target.startswith(prefix):
            continue
        target_rel = os.path.relpath(real_target, real_root).replace(os.sep, "/")
        try:
            target_parts = parts_of(real_root, target_rel)
        except Refused:
            continue
        if not target_parts:
            continue
        try:
            fd = at.open(real_target, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW)
        except OSError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode) or is_config_file(fd):
                continue
        finally:
            os.close(fd)
        if real_target != os.path.normpath(joined):
            target_nfc = unicodedata.normalize("NFC", target_rel)
            if _in_secret_folder(target_nfc) or (
                project_text._is_secret(target_nfc) and not (looks_like_env(nfc_rel) and looks_like_env(target_nfc))
            ):
                continue
        kept.append(rel)
    return kept


def _read_manifest(real_root: str, name: str, limit: int = _MAX_MANIFEST_BYTES) -> bytes | None:
    try:
        spot: Spot = find(real_root, name, follows=False)
        if spot.path.lower() != name.lower():
            return None
        found = disk.read(spot, limit)
    except Refused:
        return None
    return found.data


def _from_package_json(real_root: str) -> list[tuple[str, str, ActionSource]]:
    raw = _read_manifest(real_root, "package.json")
    if raw is None:
        return []
    try:
        data = _decode_json_object(raw)
    except ValueError:
        return []
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        return []
    pm = next((mgr for lock, mgr in _LOCKFILES if os.path.lexists(os.path.join(real_root, lock))), "npm")
    items: list[tuple[str, str, ActionSource]] = []
    for key, val in scripts.items():
        if not isinstance(key, str) or not isinstance(val, str):
            continue
        name = key.strip()
        if not name or not val.strip() or name.startswith("//"):
            continue
        if pm == "npm" and name in ("test", "start"):
            cmd = f"npm {name}"
        else:
            cmd = f"{pm} run {shlex.quote(name)}"
        items.append((name, cmd, "package.json"))
    return items


def _from_makefile(real_root: str) -> list[tuple[str, str, ActionSource]]:
    raw = _read_manifest(real_root, "Makefile")
    if raw is None or b"\0" in raw:
        return []
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return []
    seen: set[str] = set()
    items: list[tuple[str, str, ActionSource]] = []
    define_depth = 0
    for line in content.splitlines():
        if _MAKE_DEFINE.match(line):
            define_depth += 1
            continue
        if _MAKE_ENDEF.match(line):
            define_depth = max(0, define_depth - 1)
            continue
        if define_depth:
            continue
        match = _MAKE_TARGET.match(line)
        if match is None:
            continue
        target = match[1]
        if target in seen:
            continue
        seen.add(target)
        items.append((target, f"make {shlex.quote(target)}", "Makefile"))
    return items


def _from_pyproject(real_root: str) -> list[tuple[str, str, ActionSource]]:
    raw = _read_manifest(real_root, "pyproject.toml")
    if raw is None:
        return []
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return []
    items: list[tuple[str, str, ActionSource]] = []
    seen: set[str] = set()
    project = data.get("project")
    scripts = project.get("scripts") if isinstance(project, dict) else None
    if isinstance(scripts, dict):
        for key, val in scripts.items():
            if isinstance(key, str) and key.strip() and isinstance(val, str) and val.strip():
                name = key.strip()
                seen.add(name.lower())
                items.append((name, shlex.quote(name), "pyproject.toml"))
    if _has_pytest(data) and "pytest" not in seen:
        items.append(("Test", "pytest", "pyproject.toml"))
    return items


def _has_pytest(data: dict[str, Any]) -> bool:
    tool = data.get("tool")
    if isinstance(tool, dict) and isinstance(tool.get("pytest"), dict):
        return True
    dep_lists: list[Any] = []
    project = data.get("project")
    if isinstance(project, dict):
        dep_lists.append(project.get("dependencies"))
        opt = project.get("optional-dependencies")
        if isinstance(opt, dict):
            dep_lists.extend(opt.values())
    groups = data.get("dependency-groups")
    if isinstance(groups, dict):
        dep_lists.extend(groups.values())
    return any(
        isinstance(entry, str) and _PYTEST_DEP.match(entry) is not None
        for deps in dep_lists
        if isinstance(deps, list)
        for entry in deps
    )


def _from_package_swift(real_root: str) -> list[tuple[str, str, ActionSource]]:
    if _read_manifest(real_root, "Package.swift") is None:
        return []
    return [
        ("Build", "swift build", "Package.swift"),
        ("Test", "swift test", "Package.swift"),
        ("Run", "swift run", "Package.swift"),
    ]
