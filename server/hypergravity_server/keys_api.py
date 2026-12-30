"""Keybinding defaults, validation, atomic storage, and HTTP routes."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from . import words
from .config import _write_private_file, get_config_path
from .rights import allow

Guard = Callable[..., Awaitable[None]]

SCHEMA_VERSION = 1
# Windows and Linux have their own defaults. There `command` stands for Ctrl and `option` for Alt.
IS_MAC = sys.platform == "darwin"
PACKAGED_KEYBINDINGS_PATH = Path(__file__).resolve().parent / "default-keybindings.json"
DEFAULT_KEYBINDINGS_PATH = (
    Path(__file__).resolve().parents[2]
    / "shared"
    / "Resources"
    / "default-keybindings.json"
)

CONTEXTS: tuple[str, ...] = ("everywhere", "composer", "changes", "files", "checks", "list")
CONTEXT_SET: frozenset[str] = frozenset(CONTEXTS)
CONTEXT_LABELS: dict[str, str] = {
    "everywhere": "Everywhere",  # words: draft
    "composer": "In the message box",  # words: draft
    "changes": "In Changes",  # words: draft
    "files": "In Files",  # words: draft
    "checks": "In Checks",  # words: draft
    "list": "In the session list",  # words: draft
}

JSON_MODIFIER_ORDER: tuple[str, ...] = ("command", "option", "control", "shift")
SYMBOL_MODIFIER_ORDER: tuple[str, ...] = ("control", "option", "shift", "command")
MODIFIER_SET: frozenset[str] = frozenset(JSON_MODIFIER_ORDER)
MODIFIER_SYMBOLS: dict[str, str] = {
    "control": "⌃",
    "option": "⌥",
    "shift": "⇧",
    "command": "⌘",
}
SHORTCUT_MODIFIERS: frozenset[str] = frozenset({"command", "option", "control"})

KEY_ALIASES: dict[str, str] = {
    " ": "space",
    "\r": "return",
    "\n": "return",
    "\t": "tab",
    "\x1b": "escape",
    "\x08": "delete",
    "\x7f": "delete",
    "\uf700": "up",
    "\uf701": "down",
    "\uf702": "left",
    "\uf703": "right",
    "return": "return",
    "enter": "return",
    "delete": "delete",
    "backspace": "delete",
    "tab": "tab",
    "space": "space",
    "escape": "escape",
    "esc": "escape",
    "up": "up",
    "uparrow": "up",
    "down": "down",
    "downarrow": "down",
    "left": "left",
    "leftarrow": "left",
    "right": "right",
    "rightarrow": "right",
}
KEY_DISPLAY: dict[str, str] = {
    "return": "Return",
    "delete": "Delete",
    "tab": "Tab",
    "space": "Space",
    "escape": "Esc",
    "up": "↑",
    "down": "↓",
    "left": "←",
    "right": "→",
}
PC_MODIFIERS: tuple[tuple[str, str], ...] = (("command", "Ctrl"), ("option", "Alt"), ("control", "Win"), ("shift", "Shift"))
PC_KEY_DISPLAY: dict[str, str] = {
    "return": "Enter",
    "delete": "Backspace",
    "tab": "Tab",
    "space": "Space",
    "escape": "Esc",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
}

ALWAYS_RESERVED: frozenset[tuple[str, frozenset[str]]] = frozenset({
    ("q", frozenset({"command"})),
    ("h", frozenset({"command"})),
    ("h", frozenset({"command", "option"})),
    ("w", frozenset({"command"})),
    ("m", frozenset({"command"})),
    (",", frozenset({"command"})),
    ("f", frozenset({"command", "control"})),
    ("tab", frozenset({"command"})),
    ("tab", frozenset({"command", "shift"})),
    ("space", frozenset({"command"})),
    ("space", frozenset({"control"})),
    ("space", frozenset({"command", "control"})),
})
# What the system, the settings, Slingshot, Quick Question and the emergency stop have on Windows and Linux.
PC_RESERVED: frozenset[tuple[str, frozenset[str]]] = frozenset({
    ("q", frozenset({"command"})),
    ("w", frozenset({"command"})),
    (",", frozenset({"command"})),
    ("tab", frozenset({"command"})),
    ("tab", frozenset({"command", "shift"})),
    ("tab", frozenset({"option"})),
    ("tab", frozenset({"option", "shift"})),
    ("space", frozenset({"option"})),
    ("space", frozenset({"option", "shift"})),
    ("space", frozenset({"command", "option"})),
    ("escape", frozenset({"option"})),
    ("escape", frozenset({"command"})),
    ("escape", frozenset({"command", "shift"})),
    ("escape", frozenset({"command", "option"})),
})
EDITING_KEYS: frozenset[tuple[str, frozenset[str]]] = frozenset({
    ("z", frozenset({"command"})),
    ("z", frozenset({"command", "shift"})),
    ("x", frozenset({"command"})),
    ("c", frozenset({"command"})),
    ("v", frozenset({"command"})),
    ("a", frozenset({"command"})),
})
EDITING_CONTEXTS: frozenset[str] = frozenset({"everywhere", "composer", "files"})
FIXED_MENU_KEYS: frozenset[tuple[str, frozenset[str]]] = frozenset({
    ("f", frozenset({"command"})),
    ("f", frozenset({"command", "option"})),
    ("g", frozenset({"command"})),
    ("g", frozenset({"command", "shift"})),
    ("e", frozenset({"command"})),
    ("0", frozenset({"command", "option"})),
    *((str(digit), frozenset({"command"})) for digit in range(1, 10)),
})
BARE_RETURN_CONTEXTS: frozenset[str] = frozenset({"composer", "list", "checks"})
BARE_DELETE_CONTEXTS: frozenset[str] = frozenset({"list"})
BARE_ARROW_CONTEXTS: frozenset[str] = frozenset({"list", "checks"})
ARROW_KEYS: frozenset[str] = frozenset({"up", "down", "left", "right"})


@dataclass(frozen=True)
class KeyBinding:
    command: str
    key: str | None
    modifiers: tuple[str, ...]
    when: str

    def __post_init__(self) -> None:
        if self.key is not None:
            normalized = normalize_key(self.key)
            if normalized is not None:
                object.__setattr__(self, "key", normalized)
        if all(isinstance(mod, str) and mod in MODIFIER_SET for mod in self.modifiers):
            present = set(self.modifiers)
            object.__setattr__(
                self,
                "modifiers",
                tuple(mod for mod in JSON_MODIFIER_ORDER if mod in present),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "key": self.key,
            "modifiers": list(self.modifiers),
            "when": self.when,
        }


def get_default_keybindings_path() -> Path:
    path = PACKAGED_KEYBINDINGS_PATH if PACKAGED_KEYBINDINGS_PATH.exists() else DEFAULT_KEYBINDINGS_PATH
    if IS_MAC:
        return path
    return path.with_name("default-keybindings-windows.json")


def get_keybindings_path() -> Path:
    return get_config_path().parent / "keybindings.json"


def normalize_key(raw: str) -> str | None:
    if raw in KEY_ALIASES:
        return KEY_ALIASES[raw]
    if not raw or raw != raw.strip():
        return None
    lower = raw.lower()
    if lower in KEY_ALIASES:
        return KEY_ALIASES[lower]
    if len(lower) == 1 and 0x21 <= ord(lower) <= 0x7E:
        return lower
    return None


def format_keys(key: str | None, modifiers: frozenset[str] | tuple[str, ...]) -> str | None:
    if key is None:
        return None
    mod_set = frozenset(modifiers)
    if not IS_MAC:
        named = [name for mod, name in PC_MODIFIERS if mod in mod_set]
        return "+".join([*named, PC_KEY_DISPLAY.get(key, key.upper())])
    prefix = "".join(MODIFIER_SYMBOLS[mod] for mod in SYMBOL_MODIFIER_ORDER if mod in mod_set)
    return prefix + KEY_DISPLAY.get(key, key.upper())


def contexts_overlap(first: str, second: str) -> bool:
    return first == "everywhere" or second == "everywhere" or first == second


def _issue(
    code: str,
    command: str,
    when: str,
    message: str,
    *,
    keys: str | None = None,
    conflicting_command: str | None = None,
    conflicting_context: str | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "command": command,
        "keys": keys,
        "when": when,
        "message": message,
        "conflicting_command": conflicting_command,
        "conflicting_context": conflicting_context,
    }


def _canonical_modifiers(raw_modifiers: Any, command: str, when: str) -> tuple[tuple[str, ...] | None, dict[str, Any] | None]:
    if raw_modifiers is None:
        return (), None
    if not isinstance(raw_modifiers, list):
        return None, _issue("invalid_key", command, when, words.KEYBINDINGS_BAD_SCHEMA)
    present: set[str] = set()
    for item in raw_modifiers:
        if not isinstance(item, str) or item not in MODIFIER_SET:
            return None, _issue(
                "invalid_key",
                command,
                when,
                words.key_invalid_modifier(str(item)),
            )
        present.add(item)
    return tuple(mod for mod in JSON_MODIFIER_ORDER if mod in present), None


def _parse_entry(raw: Any) -> tuple[KeyBinding | None, dict[str, Any] | None]:
    if not isinstance(raw, dict):
        return None, _issue("invalid_key", "", "everywhere", words.KEYBINDINGS_BAD_SCHEMA)
    raw_command = raw.get("command")
    if not isinstance(raw_command, str) or not raw_command.strip():
        return None, _issue("invalid_key", "", "everywhere", words.KEYBINDINGS_BAD_SCHEMA)
    command = raw_command.strip()

    raw_when = raw.get("when")
    if raw_when is None:
        raw_when = "everywhere"
    if not isinstance(raw_when, str) or raw_when not in CONTEXT_SET:
        return None, _issue(
            "invalid_key",
            command,
            "everywhere",
            words.key_invalid_context(str(raw_when)),
        )
    when = raw_when

    modifiers, mod_issue = _canonical_modifiers(raw.get("modifiers"), command, when)
    if mod_issue is not None or modifiers is None:
        return None, mod_issue

    raw_key = raw.get("key")
    if raw_key is None:
        return KeyBinding(command=command, key=None, modifiers=modifiers, when=when), None
    if not isinstance(raw_key, str):
        return None, _issue("invalid_key", command, when, words.key_invalid(str(raw_key)))
    key = normalize_key(raw_key)
    if key is None:
        return None, _issue("invalid_key", command, when, words.key_invalid(raw_key))
    return KeyBinding(command=command, key=key, modifiers=modifiers, when=when), None


def _check_single_rules(binding: KeyBinding) -> dict[str, Any] | None:
    if binding.when not in CONTEXT_SET:
        return _issue(
            "invalid_key",
            binding.command,
            binding.when,
            words.key_invalid_context(str(binding.when)),
        )
    for mod in binding.modifiers:
        if not isinstance(mod, str) or mod not in MODIFIER_SET:
            return _issue(
                "invalid_key",
                binding.command,
                binding.when,
                words.key_invalid_modifier(str(mod)),
            )
    if binding.key is None:
        return None
    normalized = normalize_key(binding.key)
    if normalized is None:
        return _issue("invalid_key", binding.command, binding.when, words.key_invalid(binding.key))
    mod_set = frozenset(binding.modifiers)
    combo = (normalized, mod_set)
    display = format_keys(normalized, mod_set) or normalized

    if normalized == "escape":
        return _issue("escape", binding.command, binding.when, words.key_escape(display), keys=display)
    if combo in (ALWAYS_RESERVED if IS_MAC else PC_RESERVED) or (not IS_MAC and "control" in combo[1]):
        return _issue("reserved", binding.command, binding.when, words.key_reserved(display), keys=display)
    if combo in FIXED_MENU_KEYS:
        return _issue("fixed_menu", binding.command, binding.when, words.key_fixed_menu(display), keys=display)
    if not mod_set:
        if normalized == "return":
            if binding.when not in BARE_RETURN_CONTEXTS:
                return _issue(
                    "context_restricted",
                    binding.command,
                    binding.when,
                    words.key_context_restricted(display, "in message box, session list, or Checks"),
                    keys=display,
                )
            return None
        if normalized == "delete":
            if binding.when not in BARE_DELETE_CONTEXTS:
                return _issue(
                    "context_restricted",
                    binding.command,
                    binding.when,
                    words.key_context_restricted(display, "in session list"),
                    keys=display,
                )
            return None
        if normalized in ARROW_KEYS:
            if binding.when not in BARE_ARROW_CONTEXTS:
                return _issue(
                    "context_restricted",
                    binding.command,
                    binding.when,
                    words.key_context_restricted(display, "in session list or Checks"),
                    keys=display,
                )
            return None
        return _issue("modifier_required", binding.command, binding.when, words.KEY_MODIFIER_REQUIRED, keys=display)
    if not (mod_set & SHORTCUT_MODIFIERS):
        return _issue("modifier_required", binding.command, binding.when, words.KEY_MODIFIER_REQUIRED, keys=display)
    types_letter = len(normalized) == 1 and normalized.isalpha() and mod_set - {"shift"} == {"option"}
    if (types_letter or combo in EDITING_KEYS) and binding.when in EDITING_CONTEXTS:
        return _issue("editing", binding.command, binding.when, words.key_editing(display), keys=display)
    return None


def validate_bindings(bindings: list[KeyBinding]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    seen_commands: set[str] = set()
    accepted: list[KeyBinding] = []
    for binding in bindings:
        display = format_keys(binding.key, binding.modifiers)
        if binding.command in seen_commands:
            issues.append(
                _issue(
                    "duplicate_command",
                    binding.command,
                    binding.when,
                    words.key_duplicate_command(binding.command),
                    keys=display,
                )
            )
            continue
        seen_commands.add(binding.command)
        single = _check_single_rules(binding)
        if single is not None:
            issues.append(single)
        elif binding.key is not None:
            combo = (binding.key, frozenset(binding.modifiers))
            for other in accepted:
                if other.key is None or other.command == binding.command:
                    continue
                other_combo = (other.key, frozenset(other.modifiers))
                if other_combo == combo and contexts_overlap(binding.when, other.when):
                    other_label = CONTEXT_LABELS.get(other.when, other.when)
                    issues.append(
                        _issue(
                            "clash",
                            binding.command,
                            binding.when,
                            words.key_clash(other.command, other_label),
                            keys=display,
                            conflicting_command=other.command,
                            conflicting_context=other.when,
                        )
                    )
            accepted.append(binding)
    return issues


def load_default_keybindings() -> list[KeyBinding]:
    raw = json.loads(get_default_keybindings_path().read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != SCHEMA_VERSION:
        raise ValueError(words.KEYBINDINGS_BAD_SCHEMA)
    raw_bindings = raw.get("bindings")
    if not isinstance(raw_bindings, list):
        raise ValueError(words.KEYBINDINGS_BAD_SCHEMA)
    bindings: list[KeyBinding] = []
    for item in raw_bindings:
        parsed, problem = _parse_entry(item)
        if problem is not None or parsed is None:
            raise ValueError(problem["message"] if problem else words.KEYBINDINGS_BAD_SCHEMA)
        bindings.append(parsed)
    return bindings


def _resolve(
    defaults: list[KeyBinding],
    overrides: list[KeyBinding],
    *,
    strict_commands: bool,
) -> tuple[list[KeyBinding], list[dict[str, Any]]]:
    known = {binding.command for binding in defaults}
    issues: list[dict[str, Any]] = []
    override_map: dict[str, KeyBinding] = {}
    for override in overrides:
        if override.command in override_map:
            issues.append(
                _issue(
                    "duplicate_command",
                    override.command,
                    override.when,
                    words.key_duplicate_command(override.command),
                    keys=format_keys(override.key, override.modifiers),
                )
            )
            continue
        if override.command not in known:
            if strict_commands:
                issues.append(
                    _issue(
                        "unknown_command",
                        override.command,
                        override.when,
                        words.key_unknown_command(override.command),
                        keys=format_keys(override.key, override.modifiers),
                    )
                )
            continue
        override_map[override.command] = override
    effective = [override_map.get(binding.command, binding) for binding in defaults]
    issues.extend(validate_bindings(effective))
    return effective, issues


def _parse_overrides_payload(
    raw_version: Any,
    raw_bindings: Any,
) -> tuple[list[KeyBinding], list[dict[str, Any]]]:
    if type(raw_version) is not int or raw_version != SCHEMA_VERSION or not isinstance(raw_bindings, list):
        return [], [_issue("invalid_key", "", "everywhere", words.KEYBINDINGS_BAD_SCHEMA)]
    overrides: list[KeyBinding] = []
    issues: list[dict[str, Any]] = []
    for item in raw_bindings:
        parsed, problem = _parse_entry(item)
        if problem is not None:
            issues.append(problem)
        elif parsed is not None:
            overrides.append(parsed)
    return overrides, issues


def _build_response(
    *,
    path: Path,
    defaults: list[KeyBinding],
    overrides: list[KeyBinding],
    effective: list[KeyBinding],
    issues: list[dict[str, Any]],
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "version": SCHEMA_VERSION,
        "path": str(path),
        "defaults": [binding.to_dict() for binding in defaults],
        "overrides": [binding.to_dict() for binding in overrides],
        "bindings": [binding.to_dict() for binding in effective],
        "issues": issues,
        "clashes": [issue for issue in issues if issue["code"] == "clash"],
        "error": error,
    }


def _read_overrides_from_disk(
    path: Path,
) -> tuple[list[KeyBinding], list[dict[str, Any]], str | None]:
    if not path.exists():
        return [], [], None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return [], [], words.KEYBINDINGS_LOAD_FAILED
    if (
        not isinstance(raw, dict)
        or type(raw.get("version")) is not int
        or raw["version"] != SCHEMA_VERSION
        or not isinstance(raw.get("bindings"), list)
    ):
        return [], [], words.KEYBINDINGS_LOAD_FAILED
    overrides, parse_issues = _parse_overrides_payload(raw["version"], raw["bindings"])
    error = words.KEYBINDINGS_LOAD_FAILED if parse_issues else None
    return overrides, parse_issues, error


def register_keys_routes(
    app: FastAPI, require_auth: Guard, require_this_mac: Guard
) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    @app.get("/api/keys", dependencies=look_guards)
    async def get_keys() -> dict[str, Any]:
        defaults = load_default_keybindings()
        path = get_keybindings_path()
        overrides, parse_issues, error = await asyncio.to_thread(_read_overrides_from_disk, path)
        effective, issues = _resolve(defaults, overrides, strict_commands=False)
        return _build_response(
            path=path,
            defaults=defaults,
            overrides=overrides,
            effective=effective,
            issues=[*parse_issues, *issues],
            error=error,
        )

    @app.put("/api/keys", dependencies=mac_guards)
    async def put_keys(request: Request) -> Any:
        defaults = load_default_keybindings()
        path = get_keybindings_path()
        try:
            raw = await request.json()
        except (ValueError, UnicodeDecodeError):
            raw = None
        if not isinstance(raw, dict):
            issue = _issue("invalid_key", "", "everywhere", words.KEYBINDINGS_BAD_SCHEMA)
            return JSONResponse(
                status_code=422,
                content={"detail": issue["message"], "issues": [issue], "clashes": []},
            )
        overrides, parse_issues = _parse_overrides_payload(raw.get("version"), raw.get("bindings"))
        if parse_issues:
            return JSONResponse(
                status_code=422,
                content={
                    "detail": parse_issues[0]["message"],
                    "issues": parse_issues,
                    "clashes": [],
                },
            )
        effective, issues = _resolve(defaults, overrides, strict_commands=True)
        if issues:
            return JSONResponse(
                status_code=422,
                content={
                    "detail": issues[0]["message"],
                    "issues": issues,
                    "clashes": [issue for issue in issues if issue["code"] == "clash"],
                },
            )
        payload = json.dumps(
            {
                "version": SCHEMA_VERSION,
                "bindings": [binding.to_dict() for binding in overrides],
            },
            indent=2,
        ) + "\n"
        try:
            await asyncio.to_thread(_write_private_file, path, payload)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return _build_response(
            path=path,
            defaults=defaults,
            overrides=overrides,
            effective=effective,
            issues=[],
        )
