"""`hyg keys`: inspect and check shortcuts, with local keybindings.json fallback."""

from __future__ import annotations

import argparse
import json
from typing import Any

from .. import words as texts
from . import words as hyg_words
from .commands import DONE, FAILED, Desk
from .mac import HygProblem, Mac
from .screen import Screen
from .words import plain

_NOT_RUNNING = "Hypergravity isn’t running. Open the app or run hyg open."
_OLD_HELPER = "Update Hypergravity on your Mac to use this command."
_UNREACHABLE = frozenset({"Hypergravity timed out.", "Hypergravity stopped responding."})


def add_parser(
    made: dict[str, tuple[argparse.ArgumentParser, Any]],
    parser_cls: type[argparse.ArgumentParser],
) -> None:
    parser = parser_cls(prog="hyg keys", add_help=False, allow_abbrev=False)
    parser.add_argument("-C", "--folder")
    parser.add_argument("--custom", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    made["keys"] = (parser, keys)


def _dict_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _load_local_payload() -> dict[str, Any]:
    from .. import keys_api

    try:
        defaults = keys_api.load_default_keybindings()
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise HygProblem(str(exc) or texts.KEYBINDINGS_LOAD_FAILED) from exc
    path = keys_api.get_keybindings_path()
    overrides, parse_issues, error = keys_api._read_overrides_from_disk(path)
    effective, issues = keys_api._resolve(defaults, overrides, strict_commands=False)
    return keys_api._build_response(
        path=path,
        defaults=defaults,
        overrides=overrides,
        effective=effective,
        issues=[*parse_issues, *issues],
        error=error,
    )


def _all_issues(payload: dict[str, Any]) -> list[dict[str, Any]]:
    issues = _dict_list(payload.get("issues"))
    seen = {
        (
            item.get("code"),
            item.get("command"),
            item.get("when"),
            item.get("message"),
            item.get("conflicting_command"),
            item.get("conflicting_context"),
        )
        for item in issues
    }
    for clash in _dict_list(payload.get("clashes")):
        key = (
            clash.get("code"),
            clash.get("command"),
            clash.get("when"),
            clash.get("message"),
            clash.get("conflicting_command"),
            clash.get("conflicting_context"),
        )
        if key not in seen:
            issues.append(clash)
            seen.add(key)
    return issues


def _shortcut_label(row: dict[str, Any]) -> str:
    from .. import keys_api

    raw_key = row.get("key")
    if raw_key is None:
        return hyg_words.KEYS_UNBOUND
    if not isinstance(raw_key, str):
        return plain(str(raw_key), strict=True)
    raw_mods = row.get("modifiers")
    if isinstance(raw_mods, (list, tuple)):
        known = tuple(mod for mod in raw_mods if isinstance(mod, str) and mod in keys_api.MODIFIER_SET)
        unknown = list(
            dict.fromkeys(
                plain(mod, strict=True)
                for mod in raw_mods
                if isinstance(mod, str) and mod not in keys_api.MODIFIER_SET
            )
        )
    else:
        known = ()
        unknown = []
    if not unknown:
        shown = keys_api.format_keys(raw_key, known) or raw_key
        return plain(shown, strict=True)
    key_part = plain(keys_api.format_keys(raw_key, ()) or raw_key, strict=True)
    known_set = set(known)
    known_part = "".join(
        keys_api.MODIFIER_SYMBOLS[mod] for mod in keys_api.SYMBOL_MODIFIER_ORDER if mod in known_set
    )
    parts = [part for part in (known_part, *unknown, key_part) if part]
    return "+".join(parts)


def _context_label(row: dict[str, Any]) -> str:
    from .. import keys_api

    raw_when = str(row.get("when") or "everywhere")
    return keys_api.CONTEXT_LABELS.get(raw_when, plain(raw_when, strict=True))


def _issue_text(issue: dict[str, Any]) -> str:
    parts: list[str] = []
    if command := issue.get("command"):
        parts.append(plain(str(command), strict=True))
    if keys_text := issue.get("keys"):
        parts.append(plain(str(keys_text), strict=True))
    message = plain(str(issue.get("message") or issue.get("code") or ""), strict=True)
    if parts and message:
        return f"{'  '.join(parts)}  {message}"
    return message or "  ".join(parts)


def _render_check(screen: Screen, payload: dict[str, Any], *, as_json: bool) -> int:
    error = payload.get("error")
    issues = _all_issues(payload)
    raw_bindings = payload.get("bindings")
    missing_bindings = not isinstance(raw_bindings, list)
    empty_bindings = not missing_bindings and len(raw_bindings) == 0 and not error and not issues
    has_problems = bool(error or issues or missing_bindings or empty_bindings)
    if as_json:
        screen.tell(json.dumps(payload, ensure_ascii=False))
        return FAILED if has_problems else DONE
    if not has_problems:
        screen.tell(hyg_words.KEYS_CHECK_OK)
        return DONE
    if error:
        screen.tell(screen.bad(plain(str(error), strict=True)))
    for issue in issues:
        screen.tell(f"{screen.bad('×')} {_issue_text(issue)}")
    if missing_bindings:
        screen.tell(f"{screen.bad('×')} {hyg_words.KEYS_BAD_RESPONSE}")
    elif empty_bindings:
        screen.tell(f"{screen.bad('×')} {hyg_words.KEYS_NONE}")
    return FAILED


def _render_list(screen: Screen, payload: dict[str, Any], *, custom: bool, as_json: bool) -> int:
    overrides = _dict_list(payload.get("overrides"))
    raw_bindings = payload.get("bindings")
    bindings = _dict_list(raw_bindings)
    error = payload.get("error")
    issues = _all_issues(payload)
    if as_json:
        output = {**payload, "bindings": overrides} if custom else payload
        screen.tell(json.dumps(output, ensure_ascii=False))
        return DONE

    rows = overrides if custom else bindings
    override_cmds = {str(item.get("command") or "") for item in overrides}
    if not rows:
        if custom:
            screen.tell(hyg_words.KEYS_NO_CUSTOM)
        elif not isinstance(raw_bindings, list):
            screen.tell(hyg_words.KEYS_BAD_RESPONSE)
        else:
            screen.tell(hyg_words.KEYS_NONE)
    else:
        commands = [plain(str(row.get("command") or ""), strict=True) for row in rows]
        shortcuts = [_shortcut_label(row) for row in rows]
        contexts = [_context_label(row) for row in rows]
        cmd_room = max(len(text) for text in commands)
        key_room = max(len(text) for text in shortcuts)
        ctx_room = max(len(text) for text in contexts)
        for row, cmd, shortcut, context in zip(rows, commands, shortcuts, contexts, strict=True):
            is_custom = not custom and str(row.get("command") or "") in override_cmds
            tag = f"  {screen.accent(hyg_words.KEYS_CUSTOM_TAG)}" if is_custom else ""
            shown_key = screen.dim(shortcut) if row.get("key") is None else shortcut
            key_pad = " " * (key_room - len(shortcut))
            ctx_text = f"{context:<{ctx_room}}" if tag else context
            screen.tell(f"{cmd:<{cmd_room}}  {shown_key}{key_pad}  {screen.dim(ctx_text)}{tag}")

    if error:
        screen.say(screen.bad(plain(str(error), strict=True)))
    for issue in issues:
        screen.say(screen.bad(_issue_text(issue)))
    return DONE


def _render(screen: Screen, payload: dict[str, Any], args: argparse.Namespace) -> int:
    if args.check:
        return _render_check(screen, payload, as_json=bool(args.json))
    return _render_list(screen, payload, custom=bool(args.custom), as_json=bool(args.json))


def _local(args: argparse.Namespace, screen: Screen, note: str) -> int:
    screen.say(screen.dim(note))
    return _render(screen, _load_local_payload(), args)


async def keys(desk: Desk) -> int:
    try:
        found = await desk.mac.get("/api/keys")
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            return _local(desk.args, desk.screen, hyg_words.KEYS_LOCAL_OLD)
        if exc.code == "offline" or exc.matches("timeout", *_UNREACHABLE):
            return _local(desk.args, desk.screen, hyg_words.KEYS_LOCAL_UNREACHABLE)
        raise
    payload = found if isinstance(found, dict) else {}
    return _render(desk.screen, payload, desk.args)


async def start(args: argparse.Namespace, screen: Screen) -> int:
    """Uses the running helper when available, otherwise reads keybindings.json directly."""
    try:
        mac = await Mac.reach(start=False)
    except HygProblem as exc:
        if exc.matches("not_running", _NOT_RUNNING):
            return _local(args, screen, hyg_words.KEYS_LOCAL_OFFLINE)
        raise
    async with mac:
        return await keys(Desk(mac, screen, None, args))
