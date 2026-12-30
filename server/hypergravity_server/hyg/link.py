"""`hyg link`: print or open a `hypergravity://` link for a session, message, or file line."""

from __future__ import annotations

import argparse
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import quote

from .. import platform
from . import words as hyg_words
from .commands import DONE, Desk, _resolve_session
from .mac import HygProblem, open_app

_BAD_ENCODED_RE = re.compile(r"%(?:25|2e|2f|5c|00)", re.IGNORECASE)


def add_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("session", nargs="*")
    parser.add_argument("--message")
    parser.add_argument("--file")
    parser.add_argument("--line")
    parser.add_argument("--open", action="store_true")


def _has_bad_chars(text: str) -> bool:
    return any(
        ch == "\0" or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp")
        for ch in text
    )


def _validate_session_id(raw: object) -> str:
    if (
        not isinstance(raw, str)
        or not raw
        or raw in (".", "..")
        or _has_bad_chars(raw)
        or any(ch.isspace() or ch in "/\\?#&" for ch in raw)
    ):
        raise HygProblem(hyg_words.LINK_BAD_SESSION_ID)
    return raw


def _validate_message_id(raw: str) -> str:
    if not raw or _has_bad_chars(raw) or any(ch.isspace() for ch in raw):
        raise HygProblem(hyg_words.LINK_BAD_MESSAGE)
    return raw


def _validate_line(raw: str) -> int:
    if not (raw.isascii() and raw.isdecimal()):
        raise HygProblem(hyg_words.LINK_BAD_LINE)
    stripped = raw.lstrip("0")
    if not stripped or len(stripped) > 20:
        raise HygProblem(hyg_words.LINK_BAD_LINE)
    return int(stripped)


def _validate_file_path(raw: str, workspace: str | None) -> str:
    if platform.IS_WINDOWS:
        raw = raw.replace("\\", "/")
        if ":" in raw:
            raise HygProblem(hyg_words.LINK_BAD_FILE_PATH)
    if not raw or _has_bad_chars(raw) or "\\" in raw or raw.startswith("/"):
        raise HygProblem(hyg_words.LINK_BAD_FILE_PATH)
    if _BAD_ENCODED_RE.search(raw):
        raise HygProblem(hyg_words.LINK_BAD_FILE_PATH)
    parts = raw.split("/")
    if any(not part or part in (".", "..") or part.casefold() == ".git" for part in parts):
        raise HygProblem(hyg_words.LINK_BAD_FILE_PATH)
    if workspace and os.path.isdir(workspace):
        ws_real = Path(os.path.realpath(workspace))
        target_real = Path(os.path.realpath(ws_real.joinpath(*parts)))
        if (
            target_real == ws_real
            or not target_real.is_relative_to(ws_real)
            or any(part.casefold() == ".git" for part in target_real.relative_to(ws_real).parts)
        ):
            raise HygProblem(hyg_words.LINK_BAD_FILE_PATH)
    return raw


def build_session_url(
    session_id: str,
    *,
    message: str | None = None,
    file_path: str | None = None,
    line: int | None = None,
) -> str:
    base = f"hypergravity://session/{quote(session_id, safe='')}"
    if message is not None:
        return f"{base}?message={quote(message, safe='')}"
    if file_path is not None:
        query = f"file={quote(file_path, safe='/')}"
        if line is not None:
            query += f"&line={line}"
        return f"{base}?{query}"
    return base


def check_args(args: argparse.Namespace) -> tuple[str | None, int | None]:
    """Rejects invalid `hyg link` flags and syntax before reaching or starting the helper."""
    if args.message is not None and args.file is not None:
        raise HygProblem(hyg_words.LINK_FLAG_CONFLICT)
    if args.line is not None and args.file is None:
        raise HygProblem(hyg_words.LINK_LINE_NEEDS_FILE)
    message = _validate_message_id(args.message) if args.message is not None else None
    line = _validate_line(args.line) if args.line is not None else None
    if args.file is not None:
        _validate_file_path(args.file, None)
    return message, line


async def link(desk: Desk) -> int:
    # Run check_args here too for direct callers; _start() runs it before Mac.reach().
    message, line = check_args(desk.args)
    session = await _resolve_session(desk)
    session_id = _validate_session_id(session.get("id"))
    file_path = (
        _validate_file_path(desk.args.file, session.get("workspace_path"))
        if desk.args.file is not None
        else None
    )
    url = build_session_url(session_id, message=message, file_path=file_path, line=line)
    if desk.args.open:
        open_app(url)
    desk.screen.tell(url)
    return DONE
