"""`hyg actions`: list project actions from `t3.json` or suggestions, and run one."""

from __future__ import annotations

from .. import i18n

import argparse
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, reviews, find_session
from .mac import HygProblem
from .screen import Screen
from .words import count, plain, span

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_RUN_TIMEOUT_SECONDS = 360.0


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    parser = add("actions", actions)
    parser.add_argument("what", nargs="*")
    parser.add_argument("--session")
    parser.add_argument("--json", action="store_true")


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL) from exc
        raise


def _folder(desk: Desk) -> Path:
    if getattr(desk.args, "folder", None) == "":
        raise HygProblem(i18n.t("hyg.actions._folder", "Folder not found: \"\"."))
    return desk.folder


def _check_args(args: argparse.Namespace) -> tuple[str, str]:
    what = list(getattr(args, "what", None) or ())
    raw_session = getattr(args, "session", None)
    if not what:
        if raw_session is not None:
            raise HygProblem(hyg_words.ACTIONS_USAGE)
        return "list", ""
    if what[0] != "run":
        raise HygProblem(hyg_words.ACTIONS_USAGE)
    if raw_session is not None and not str(raw_session).strip():
        raise HygProblem(hyg_words.ACTIONS_USAGE)
    name = " ".join(what[1:]).strip()
    if not name:
        raise HygProblem(hyg_words.ACTIONS_RUN_USAGE)
    return "run", name


def _source_label(source: Any) -> str:
    if source == "t3.json":
        return hyg_words.ACTIONS_FROM_T3
    if source == "suggested":
        return hyg_words.ACTIONS_SUGGESTED
    return plain(str(source), strict=True) if source else ""


def _running_parts(action: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    preview_url = action.get("preview_url")
    if isinstance(preview_url, str) and preview_url:
        parts.append(plain(preview_url, strict=True))
    running = action.get("running")
    if isinstance(running, dict):
        ports = running.get("ports")
        if isinstance(ports, list) and ports and not preview_url:
            clean_ports = ", ".join(str(p) for p in ports if isinstance(p, int) and not isinstance(p, bool))
            if clean_ports:
                parts.append(i18n.t("hyg.actions._running_parts.1", "port {clean_ports}", clean_ports=clean_ports) if len(ports) == 1 else i18n.t("hyg.actions._running_parts.2", "ports {clean_ports}", clean_ports=clean_ports))
        seconds = running.get("seconds")
        if isinstance(seconds, int) and not isinstance(seconds, bool):
            parts.append(i18n.t("hyg.actions._running_parts", "running {value1}", value1=span(seconds)))
        else:
            parts.append("running")
    else:
        if action.get("run_on_create") is True:
            parts.append(hyg_words.ACTIONS_RUNS_ON_CREATE)
        if action.get("trusted") is not True:
            parts.append(hyg_words.ACTIONS_NOT_TRUSTED)
    return parts


def _print_actions(screen: Screen, source: Any, items: list[dict[str, Any]]) -> None:
    label = _source_label(source)
    heading = f"{screen.bold(hyg_words.ACTIONS_TITLE)}  {screen.dim(label)}" if label else screen.bold(hyg_words.ACTIONS_TITLE)
    screen.tell(heading)
    if not items:
        screen.tell(hyg_words.ACTIONS_EMPTY)
        return
    names = [plain(str(item.get("name") or item.get("id") or "action"), strict=True) for item in items]
    room = max(len(name) for name in names)
    for item, name in zip(items, names, strict=True):
        is_running = isinstance(item.get("running"), dict)
        mark = screen.good("●") if is_running else screen.dim("○")
        parts = _running_parts(item)
        suffix = f"  {screen.dim(', '.join(parts))}" if parts else ""
        screen.tell(f"{mark} {name:<{room}}{suffix}")
        command = item.get("command")
        if isinstance(command, str) and command:
            for line in plain(command, strict=True).splitlines():
                screen.tell(f"    {screen.dim(line)}")


def _print_warnings(screen: Screen, warnings: Any) -> None:
    if not isinstance(warnings, list):
        return
    for entry in warnings:
        text = plain(str(entry), strict=True).strip()
        if text:
            screen.say(screen.dim(text))


def _find_action(items: list[dict[str, Any]], named: str) -> dict[str, Any]:
    wanted = named.strip().lower()
    checks = (
        lambda item: str(item.get("id") or "").lower() == wanted,
        lambda item: str(item.get("name") or "").lower() == wanted,
        lambda item: wanted in str(item.get("name") or "").lower() or wanted in str(item.get("id") or "").lower(),
    )
    for matches in checks:
        found = [item for item in items if isinstance(item.get("id"), str) and item["id"] and matches(item)]
        if not found:
            continue
        if len(found) == 1:
            return found[0]
        lines = "\n".join(
            f"  {plain(str(item['id']), strict=True)}  {plain(str(item.get('name') or item['id']), strict=True)}"
            for item in found[:8]
        )
        # words: draft
        raise HygProblem(i18n.t("hyg.actions._find_action", "{value1} match. Specify one by its ID:\n{lines}", value1=count(len(found), 'action'), lines=lines))
    raise HygProblem(hyg_words.action_not_found(plain(named.strip(), strict=True)))


async def _confirm_trust(desk: Desk, action: dict[str, Any], target_folder: str) -> str:
    trust_hash = action.get("trust_hash")
    if not isinstance(trust_hash, str) or not trust_hash or not action.get("command"):
        raise HygProblem(hyg_words.ACTIONS_CANNOT_TRUST)
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(hyg_words.ACTIONS_TRUST_NEEDS_TERMINAL)
    screen = desk.screen
    name = plain(str(action.get("name") or action.get("id") or "action"), strict=True)
    command = plain(str(action.get("command") or ""), strict=True)
    lines = [f"  {line}" for line in command.splitlines()] or ["  "]
    lines.append(screen.dim(f"  {plain(target_folder, strict=True)}"))
    preview_url = action.get("preview_url")
    if isinstance(preview_url, str) and preview_url:
        lines.append(screen.dim(f"  {plain(preview_url, strict=True)}"))
    if action.get("run_on_create"):
        lines.append(screen.dim(hyg_words.ACTIONS_RUNS_ON_CREATE))
    if action.get("run_on_settle"):
        lines.append(screen.dim(hyg_words.ACTIONS_RUNS_ON_SETTLE))
    lines.append(screen.dim(hyg_words.ACTIONS_TRUST_NOTE))
    screen.say("\n".join(lines), "asked")
    if not await desk.review(hyg_words.action_trust_ask(name)):
        screen.say(screen.dim(hyg_words.NOTHING_CHANGED))
        return ""
    return trust_hash


async def _run_action(desk: Desk, folder: Path, wanted: str) -> int:
    session: dict[str, Any] | None = None
    raw_session = getattr(desk.args, "session", None)
    if raw_session is not None:
        wanted_session = str(raw_session).strip()
        if not wanted_session:
            raise HygProblem(hyg_words.ACTIONS_USAGE)
        session = find_session(await desk.sessions(), wanted_session)
    found = await _request(desk.mac.get("/api/project/actions", params={"path": str(folder)}, limit=60))
    if not isinstance(found, dict):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
    if not desk.args.json:
        _print_warnings(desk.screen, found.get("warnings"))
    raw_actions = found.get("actions")
    items = [entry for entry in raw_actions if isinstance(entry, dict)] if isinstance(raw_actions, list) else []
    action = _find_action(items, wanted)
    action_id = str(action["id"])
    target_folder = str(session["workspace_path"]) if session is not None else str(folder)

    body: dict[str, Any] = {"path": str(folder)}
    if session is not None:
        body["session_id"] = str(session["id"])
    if action.get("trusted") is not True:
        approved_hash = await _confirm_trust(desk, action, target_folder)
        if not approved_hash:
            return FAILED
        body["trust_hash"] = approved_hash

    route = f"/api/project/actions/{quote(action_id, safe='')}/run"
    result = await _request(desk.mac.post(route, body, limit=_RUN_TIMEOUT_SECONDS))
    if not isinstance(result, dict):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)

    status = str(result.get("status") or "")
    raw_exit = result.get("exit_code")
    exit_code = raw_exit if isinstance(raw_exit, int) and not isinstance(raw_exit, bool) else None
    if desk.args.json:
        desk.screen.tell(json.dumps(result, ensure_ascii=False))
    else:
        name = plain(str(action.get("name") or action_id), strict=True)
        if status == "running":
            running = result.get("running") if isinstance(result.get("running"), dict) else {}
            parts: list[str] = []
            preview_url = action.get("preview_url")
            if isinstance(preview_url, str) and preview_url:
                parts.append(plain(preview_url, strict=True))
            ports = running.get("ports")
            if isinstance(ports, list) and ports and not preview_url:
                clean_ports = ", ".join(str(p) for p in ports if isinstance(p, int) and not isinstance(p, bool))
                if clean_ports:
                    parts.append(i18n.t("hyg.actions._run_action.1", "port {clean_ports}", clean_ports=clean_ports) if len(ports) == 1 else i18n.t("hyg.actions._run_action.2", "ports {clean_ports}", clean_ports=clean_ports))
            pid = running.get("pid")
            if isinstance(pid, int) and not isinstance(pid, bool):
                parts.append(i18n.t("hyg.actions._run_action", "pid {pid}", pid=pid))
            suffix = f"  {desk.screen.dim(', '.join(parts))}" if parts else ""
            desk.screen.tell(f"{desk.screen.good('●')} {name}{suffix}")
        else:
            output = result.get("output")
            if isinstance(output, str) and (cleaned := plain(output, strict=True).rstrip("\n")):
                desk.screen.tell(cleaned)
            if status == "failed" or (exit_code is not None and exit_code != 0):
                desk.screen.say(desk.screen.bad(hyg_words.action_failed(name, exit_code)))

    if status == "running":
        return DONE
    if status == "completed" and (exit_code is None or exit_code == 0):
        return DONE
    if exit_code is not None and 1 <= exit_code <= 255:
        return exit_code
    return FAILED


async def actions(desk: Desk) -> int:
    """Lists project actions or runs one by name or ID."""
    mode, wanted = _check_args(desk.args)
    folder = _folder(desk)
    if mode == "run":
        return await _run_action(desk, folder, wanted)
    found = await _request(desk.mac.get("/api/project/actions", params={"path": str(folder)}, limit=60))
    if not isinstance(found, dict):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
    if desk.args.json:
        desk.screen.tell(json.dumps(found, ensure_ascii=False))
        return DONE
    _print_warnings(desk.screen, found.get("warnings"))
    raw_actions = found.get("actions")
    items = [entry for entry in raw_actions if isinstance(entry, dict)] if isinstance(raw_actions, list) else []
    _print_actions(desk.screen, found.get("source"), items)
    return DONE
