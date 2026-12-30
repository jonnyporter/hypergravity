"""`hyg setup`: show or retry copy setup for a session."""

from __future__ import annotations

import argparse
import json
import shlex
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from ..platform.names import here
from . import words as hyg_words
from .actions import _confirm_trust
from .commands import DONE, FAILED, Desk, place_of
from .mac import HygProblem
from .words import one_line, plain

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_RETRY_TIMEOUT_SECONDS = 360.0


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    parser = add("setup", setup, on_session=True)
    parser.add_argument("--retry", action="store_true")
    parser.add_argument("--json", action="store_true")


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL) from exc
        raise


def _status_line(state: str, step: str | None, line: str, missing: list[str]) -> str:
    if line:
        return line
    if state == "ready":
        return hyg_words.SETUP_READY
    if state == "running":
        return hyg_words.setup_running(step)
    if state == "failed":
        return hyg_words.setup_failed(missing[0] if missing else step)
    if state == "idle":
        return hyg_words.SETUP_IDLE
    return plain(state, strict=True)


def _terminal_hint(desk: Desk, session: dict[str, Any], terminal_id: str) -> str:
    parts = ["hyg", "terminal"]
    raw_named = " ".join(getattr(desk.args, "session", None) or []).strip()
    raw_folder = getattr(desk.args, "folder", None)
    if raw_named:
        parts.append(shlex.quote(plain(str(session["id"]), strict=True)))
    if raw_folder is not None:
        parts.extend(["-C", shlex.quote(plain(str(raw_folder), strict=True))])
    parts.extend(["--id", shlex.quote(plain(terminal_id, strict=True))])
    return " ".join(parts)


async def setup(desk: Desk) -> int:
    """Shows copy setup state for a session, or retries failed setup steps."""
    session = await desk.session()
    session_id = quote(str(session["id"]), safe="")
    route = f"/api/sessions/{session_id}/setup"
    found = await _request(desk.mac.get(route, limit=60))
    if not isinstance(found, dict):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
    pending = found.get("pending_commands") or []
    if desk.args.retry:
        hashes = []
        for item in pending:
            if not isinstance(item, dict) or not item.get("command") or not found.get("copy_path"):
                raise HygProblem(hyg_words.ACTIONS_CANNOT_TRUST)
            approved = await _confirm_trust(desk, item, found["copy_path"])
            if not approved:
                return FAILED
            hashes.append(approved)
        body = {"trust_hashes": hashes} if hashes else {}
        found = await _request(desk.mac.post(f"{route}/retry", body, limit=_RETRY_TIMEOUT_SECONDS))
    elif pending and not desk.args.json:
        desk.screen.say(hyg_words.SETUP_REVIEW)
    if not isinstance(found, dict):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)

    state = str(found.get("state") or "idle")
    exit_code = FAILED if state == "failed" else DONE
    if desk.args.json:
        desk.screen.tell(json.dumps(found, ensure_ascii=False))
        return exit_code

    screen = desk.screen
    screen.say(screen.dim(f"{one_line(str(session.get('title') or ''), 60)}, {place_of(session)}"))
    raw_step = found.get("step")
    step = plain(str(raw_step), strict=True) if isinstance(raw_step, str) and raw_step.strip() else None
    raw_line = found.get("line")
    line = plain(str(raw_line), strict=True) if isinstance(raw_line, str) and raw_line.strip() else ""
    raw_missing = found.get("missing")
    missing = [
        plain(item, strict=True)
        for item in (raw_missing if isinstance(raw_missing, list) else ())
        if isinstance(item, str) and item.strip()
    ]
    headline = _status_line(state, step, line, missing)
    marks = {
        "ready": screen.good("●"),
        "running": screen.accent("◐"),
        "failed": screen.bad("×"),
    }
    screen.tell(f"{marks.get(state, screen.dim('○'))} {headline}")
    if step and step not in headline:
        screen.tell(screen.dim(f"  {step}"))
    for item in missing:
        screen.tell(f"  {screen.bad(item)}")
    terminal_id = found.get("terminal_id")
    if isinstance(terminal_id, str) and terminal_id.strip():
        screen.tell(screen.dim(f"  {_terminal_hint(desk, session, terminal_id.strip())}"))
    raw_warnings = found.get("warnings")
    if isinstance(raw_warnings, list):
        for warning in raw_warnings:
            if isinstance(warning, str) and (text := plain(warning, strict=True).strip()):
                screen.say(screen.dim(text))
    return exit_code
