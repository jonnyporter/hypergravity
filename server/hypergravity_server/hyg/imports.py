"""`hyg import`: list, scan, search, and continue past conversations from other tools."""

from __future__ import annotations

import argparse
import json
import unicodedata
from collections.abc import Awaitable, Sequence
from typing import Any
from urllib.parse import quote

from .. import words as texts
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, folder_of, short_id
from .mac import HygProblem
from .screen import Screen
from .words import count, one_line, plain, when

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_LIST_LIMIT = 50
_SOURCE_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "pi": "Pi",
    "t3code": "T3 Code",
}


def _valid_import_id(raw: str) -> bool:
    return (
        bool(raw.strip())
        and raw == raw.strip()
        and raw not in (".", "..")
        and not any(ch in raw for ch in ("/", "\\", "\0"))
        and not any(unicodedata.category(ch) == "Cc" for ch in raw)
    )


def check_import_args(args: argparse.Namespace) -> None:
    """Rejects conflicting or invalid `hyg import` options before calling Hypergravity."""
    raw_folder = getattr(args, "folder", None)
    if raw_folder is not None and not str(raw_folder).strip():
        raise HygProblem(hyg_words.edit_folder_not_found('""'))
    continue_id = getattr(args, "continue_id", None)
    if continue_id is not None:
        if not _valid_import_id(continue_id.strip()):
            raise HygProblem(hyg_words.IMPORT_CONTINUE_USAGE)
        if args.scan or args.search is not None:
            raise HygProblem(hyg_words.IMPORT_FLAG_CONFLICT)
    if args.search is not None and not " ".join(args.search).strip():
        raise HygProblem(hyg_words.IMPORT_SEARCH_USAGE)


def add_parser(
    made: dict[str, tuple[argparse.ArgumentParser, Any]],
    parser_cls: type[argparse.ArgumentParser],
) -> None:
    class _ImportParser(parser_cls):  # type: ignore[valid-type, misc]
        def parse_intermixed_args(
            self,
            args: Sequence[str] | None = None,
            namespace: argparse.Namespace | None = None,
        ) -> argparse.Namespace:
            parsed = super().parse_intermixed_args(args, namespace)
            check_import_args(parsed)
            return parsed

    parser = _ImportParser(prog="hyg import", add_help=False, allow_abbrev=False)
    parser.add_argument("-C", "--folder")
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--search", nargs="+", metavar="WORDS")
    parser.add_argument("--continue", dest="continue_id", metavar="ID")
    parser.add_argument("--json", action="store_true")
    made["import"] = (parser, imports)


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_IMPORTS) from exc
        raise


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _source_label(source_id: str) -> str:
    return _SOURCE_LABELS.get(source_id, plain(source_id, strict=True))


def _int_or_zero(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _sources_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _all_sources_failed(payload: dict[str, Any]) -> bool:
    sources = _sources_list(payload.get("sources"))
    return bool(sources) and all(bool(item.get("error")) for item in sources)


def _print_source_errors(screen: Screen, raw_sources: Any) -> None:
    for item in _sources_list(raw_sources):
        error = item.get("error")
        if error:
            label = _source_label(str(item.get("id") or ""))
            screen.say(screen.bad(f"{label}: {plain(str(error), strict=True)}"))


def _print_scan(screen: Screen, payload: dict[str, Any]) -> None:
    total = _int_or_zero(payload.get("total"))
    updated = _int_or_zero(payload.get("indexed"))
    skipped = _int_or_zero(payload.get("skipped"))
    screen.tell(hyg_words.import_scan_summary(total, updated, skipped))
    sources = _sources_list(payload.get("sources"))
    if not sources:
        return
    labels = [_source_label(str(item.get("id") or "")) for item in sources]
    room = max(len(label) for label in labels)
    counts = [f"{_int_or_zero(item.get('count')):,}" for item in sources]
    count_room = max(len(text) for text in counts)
    for item, label, shown_count in zip(sources, labels, counts, strict=True):
        error = item.get("error")
        suffix = f"  {screen.bad(plain(str(error), strict=True))}" if error else ""
        screen.tell(f"  {label:<{room}}  {shown_count:>{count_room}}{suffix}")


def _resume_label(item: dict[str, Any]) -> str:
    if item.get("existing_session_id"):
        return hyg_words.IMPORT_ALREADY_IN
    if item.get("resume_kind") == "native":
        return hyg_words.IMPORT_NATIVE_RESUME
    return hyg_words.IMPORT_SUMMARY_RESUME


def _print_list(screen: Screen, payload: dict[str, Any], *, query: str) -> None:
    if payload.get("is_scanning"):
        screen.say(screen.dim(hyg_words.IMPORT_SCANNING))
    _print_source_errors(screen, payload.get("sources"))

    raw_groups = payload.get("groups")
    groups = [group for group in raw_groups if isinstance(group, dict)] if isinstance(raw_groups, list) else []
    shown = 0
    for group in groups:
        raw_items = group.get("items")
        items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
        if not items:
            continue
        if shown:
            screen.tell("")
        heading = str(group.get("name") or group.get("project") or hyg_words.IMPORT_OTHER_PROJECT)
        screen.tell(f"{screen.bold(plain(heading, strict=True))}  {screen.dim(str(len(items)))}")
        room = max(20, screen.width - 30)
        for item in items:
            imp_id = plain(str(item.get("id") or ""), strict=True)
            title = one_line(str(item.get("title") or imp_id), room, strict=True)
            updated = when(item.get("updated_at") if isinstance(item.get("updated_at"), str) else None)
            mark = screen.dim("●") if item.get("existing_session_id") else screen.accent("○")
            tail = f"  {screen.dim(updated)}" if updated else ""
            screen.tell(f"{mark} {screen.dim(imp_id)}  {title}{tail}")
            source = _source_label(str(item.get("source") or ""))
            messages = count(_int_or_zero(item.get("message_count")), "message")
            detail = ", ".join(part for part in (source, messages, _resume_label(item)) if part)
            screen.tell(f"    {screen.dim(detail)}")
            shown += 1

    if shown == 0:
        if query:
            screen.tell(hyg_words.IMPORT_NO_MATCH)
        elif not payload.get("scanned_at"):
            screen.tell(hyg_words.IMPORT_NOTHING_SCANNED)
            screen.tell(screen.dim(hyg_words.IMPORT_SCAN_HINT))
        else:
            screen.tell(hyg_words.IMPORT_NONE_FOUND)
        return

    total = _int_or_zero(payload.get("total"))
    if total > shown:
        screen.tell(screen.dim(hyg_words.import_more(total - shown)))


async def _scan(desk: Desk) -> dict[str, Any]:
    desk.screen.status(hyg_words.IMPORT_SCANNING)
    try:
        found = await _request(desk.mac.post("/api/imports/scan", limit=120))
    finally:
        desk.screen.status(None)
    return found if isinstance(found, dict) else {}


async def _list(desk: Desk, query: str) -> int:
    params: dict[str, Any] = {"limit": _LIST_LIMIT}
    if query:
        params["q"] = query
    found = await _request(desk.mac.get("/api/imports", params=params))
    payload = found if isinstance(found, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    _print_list(desk.screen, payload, query=query)
    return DONE


async def _continue(desk: Desk, import_id: str) -> int:
    body: dict[str, Any] = {}
    if getattr(desk.args, "folder", None) is not None:
        body["workspace_path"] = str(desk.folder)
    encoded = quote(import_id, safe="")
    try:
        found = await _request(desk.mac.post(f"/api/imports/{encoded}/continue", body, limit=60))
    except HygProblem as exc:
        if exc.code == "source_file_missing" or (exc.code is None and str(exc) == texts.IMPORT_FILE_MISSING.source):
            raise HygProblem(hyg_words.IMPORT_FILE_MISSING_CLI) from exc
        raise
    payload = found if isinstance(found, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    session = payload.get("session") if isinstance(payload.get("session"), dict) else {}
    sid = short_id(session) if session.get("id") else ""
    title = one_line(str(session.get("title") or import_id), 70, strict=True)
    header = f"{desk.screen.dim(sid)}  {desk.screen.bold(title)}" if sid else desk.screen.bold(title)
    desk.screen.tell(header)
    folder = folder_of(session) if (session.get("copy_of") or session.get("workspace_path")) else ""
    note = hyg_words.import_continued_note(
        str(payload.get("resume_kind") or "summary"),
        folder,
        sid,
        already=bool(payload.get("already_existed")),
    )
    desk.screen.tell(desk.screen.dim(note))
    return DONE


async def imports(desk: Desk) -> int:
    check_import_args(desk.args)
    if desk.args.continue_id is not None:
        return await _continue(desk, desk.args.continue_id.strip())
    scan_failed = False
    if desk.args.scan:
        scan_result = await _scan(desk)
        scan_failed = _all_sources_failed(scan_result)
        if desk.args.search is None:
            if desk.args.json:
                _json(desk, scan_result)
            else:
                _print_scan(desk.screen, scan_result)
            return FAILED if scan_failed else DONE
    query = " ".join(desk.args.search).strip() if desk.args.search is not None else ""
    code = await _list(desk, query)
    return FAILED if scan_failed else code
