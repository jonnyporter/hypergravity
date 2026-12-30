"""`hyg widget`: list, update, and remove saved agent glance widgets."""

from __future__ import annotations

import argparse
import json
import math
import time
import unicodedata
from collections.abc import Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .. import words as texts
from ..glance import (
    MAX_LIST_ITEMS,
    MAX_WIDGET_EXPIRES_SECONDS,
    RESERVED_BY_NAMES,
    SLOT_ID_RE,
    WIDGET_FORMS,
    WIDGET_STATUSES,
)
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, Desk
from .mac import HygProblem
from .screen import Screen
from .words import plain, when

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_SET_ATTRS = (
    "form",
    "title",
    "value",
    "progress",
    "note",
    "status",
    "items",
    "by",
    "project",
    "session_id",
    "expires_in_seconds",
)
_VALUE_FLAGS = frozenset({
    "--form",
    "--title",
    "--value",
    "--progress",
    "--note",
    "--status",
    "--item",
    "--by",
    "--project",
    "--session",
    "--expires",
})


def join_arg_values(args: list[str]) -> list[str]:
    """Keeps values starting with `-` attached to widget flags so argparse does not treat them as options."""
    joined: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            joined.extend(args[i:])
            break
        if arg in ("-C", "--folder") and i + 1 < len(args):
            joined.extend(args[i : i + 2])
            i += 2
            continue
        if arg in _VALUE_FLAGS and i + 1 < len(args):
            joined.append(f"{arg}={args[i + 1]}")
            i += 2
            continue
        joined.append(arg)
        i += 1
    return joined


def add_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("what", nargs="*")
    parser.add_argument("--form")
    parser.add_argument("--title")
    parser.add_argument("--value")
    parser.add_argument("--progress")
    parser.add_argument("--note")
    parser.add_argument("--status")
    parser.add_argument("--item", action="append", dest="items")
    parser.add_argument("--by")
    parser.add_argument("--project")
    parser.add_argument("--session", dest="session_id")
    parser.add_argument("--expires", dest="expires_in_seconds")
    parser.add_argument("--json", action="store_true")


def _has_set_flags(args: argparse.Namespace) -> bool:
    return any(getattr(args, attr, None) is not None for attr in _SET_ATTRS)


def _check_slot(slot: str) -> str:
    if not SLOT_ID_RE.fullmatch(slot):
        raise HygProblem(texts.WIDGET_BAD_FORM)
    return slot


def _clean_text(text: str) -> str:
    visible = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Co", "Cn"))
    return texts.strip_escapes(visible)


def _is_reserved_by(text: str) -> bool:
    return unicodedata.normalize("NFKC", text).casefold() in RESERVED_BY_NAMES


def _project_for_scrub(args: argparse.Namespace, desk: Desk | None) -> str | None:
    if args.project is not None:
        cleaned = args.project.strip()
        if not cleaned or "\0" in cleaned:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        try:
            # Resolve relative to the caller's cwd, never the helper process's cwd.
            return str(Path(cleaned).expanduser().resolve())
        except (OSError, RuntimeError) as exc:
            raise HygProblem(texts.WIDGET_BAD_FORM) from exc
    if desk is not None and getattr(args, "folder", None) is not None:
        return str(desk.folder)
    return None


def _parse_expires(raw: str) -> int:
    if not (raw.isascii() and raw.isdecimal()):
        raise HygProblem(texts.WIDGET_BAD_FORM)
    stripped = raw.lstrip("0")
    if not stripped or len(stripped) > 20:
        raise HygProblem(texts.WIDGET_BAD_FORM)
    seconds = int(stripped)
    if not (1 <= seconds <= MAX_WIDGET_EXPIRES_SECONDS):
        raise HygProblem(texts.WIDGET_BAD_FORM)
    return seconds


def _parse_progress(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise HygProblem(texts.WIDGET_BAD_FORM) from exc
    if not math.isfinite(value) or not (0.0 <= value <= 1.0):
        raise HygProblem(texts.WIDGET_BAD_FORM)
    return value


def _parse_items(raw_items: list[str] | None) -> list[dict[str, str]]:
    if not raw_items:
        return []
    if len(raw_items) > MAX_LIST_ITEMS:
        raise HygProblem(texts.WIDGET_BAD_FORM)
    parsed: list[dict[str, str]] = []
    for raw in raw_items:
        if "=" not in raw:
            raise HygProblem(hyg_words.WIDGET_ITEM_USAGE)
        label, value = raw.split("=", 1)
        if not _clean_text(label):
            raise HygProblem(texts.WIDGET_BAD_FORM)
        parsed.append({"label": label, "value": value})
    return parsed


def _build_payload(args: argparse.Namespace, desk: Desk | None = None) -> dict[str, Any]:
    form = args.form
    if not isinstance(form, str) or form not in WIDGET_FORMS:
        raise HygProblem(texts.WIDGET_BAD_FORM)
    if not isinstance(args.title, str) or not _clean_text(args.title):
        raise HygProblem(texts.WIDGET_BAD_FORM)

    payload: dict[str, Any] = {"form": form, "title": args.title}
    if args.by is not None:
        cleaned_by = _clean_text(args.by)
        if not cleaned_by or _is_reserved_by(cleaned_by):
            raise HygProblem(texts.WIDGET_BAD_BY)
        payload["by"] = args.by
    if args.expires_in_seconds is not None:
        payload["expires_in_seconds"] = _parse_expires(args.expires_in_seconds)
    if (project := _project_for_scrub(args, desk)) is not None:
        payload["project"] = project
    if args.session_id is not None:
        sid = args.session_id.strip()
        if not sid or "\0" in sid:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        payload["session_id"] = sid

    if form == "metric":
        if args.progress is not None or args.status is not None or args.items is not None:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        if not isinstance(args.value, str) or not _clean_text(args.value):
            raise HygProblem(texts.WIDGET_BAD_FORM)
        payload["value"] = args.value
        if args.note is not None:
            payload["note"] = args.note
    elif form == "progress":
        if args.status is not None or args.items is not None:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        if not isinstance(args.value, str) or not _clean_text(args.value):
            raise HygProblem(texts.WIDGET_BAD_FORM)
        if args.progress is None:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        payload["value"] = args.value
        payload["progress"] = _parse_progress(args.progress)
        if args.note is not None:
            payload["note"] = args.note
    elif form == "list":
        if (
            args.value is not None
            or args.progress is not None
            or args.status is not None
            or args.note is not None
        ):
            raise HygProblem(texts.WIDGET_BAD_FORM)
        payload["items"] = _parse_items(args.items)
    elif form == "status":
        if args.value is not None or args.progress is not None or args.items is not None:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        if not isinstance(args.status, str) or args.status not in WIDGET_STATUSES:
            raise HygProblem(texts.WIDGET_BAD_FORM)
        payload["status"] = args.status
        if args.note is not None:
            payload["note"] = args.note
    return payload


def check_args(args: argparse.Namespace) -> None:
    """Rejects bad `hyg widget` syntax and values before reaching or starting the helper."""
    what = list(args.what or ())
    if not what or what == ["ls"]:
        if _has_set_flags(args):
            raise HygProblem(hyg_words.WIDGET_USAGE)
        return
    if what[0] == "set":
        if len(what) != 2:
            raise HygProblem(hyg_words.WIDGET_SET_USAGE)
        _check_slot(what[1])
        _build_payload(args)
        return
    if what[0] == "rm":
        if len(what) != 2:
            raise HygProblem(hyg_words.WIDGET_RM_USAGE)
        if _has_set_flags(args):
            raise HygProblem(hyg_words.WIDGET_USAGE)
        _check_slot(what[1])
        return
    raise HygProblem(hyg_words.WIDGET_USAGE)


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_WIDGETS) from exc
        raise


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _is_expired(row: dict[str, Any], now: float) -> bool:
    expires_at = row.get("expires_at")
    return (
        isinstance(expires_at, (int, float))
        and not isinstance(expires_at, bool)
        and math.isfinite(float(expires_at))
        and float(expires_at) <= now
    )


def _widget_mark(screen: Screen, row: dict[str, Any], *, expired: bool) -> str:
    if row.get("form") == "status":
        status = row.get("status")
        if status in ("ready", "done"):
            return screen.good("●")
        if status == "working":
            return screen.accent("◐")
        if status == "failed":
            return screen.bad("×")
        return screen.dim("○")
    return screen.dim("○") if expired else screen.good("●")


def _widget_summary(row: dict[str, Any]) -> str:
    form = str(row.get("form") or "")
    title = plain(str(row.get("title") or ""), strict=True)
    note = plain(str(row.get("note") or ""), strict=True)
    if form == "metric":
        value = plain(str(row.get("value") or ""), strict=True)
        head = f"{title}: {value}" if title and value else (title or value)
        return f"{head}, {note}" if head and note else (head or note)
    if form == "progress":
        value = plain(str(row.get("value") or ""), strict=True)
        progress = row.get("progress")
        pct = ""
        if isinstance(progress, (int, float)) and not isinstance(progress, bool):
            num = float(progress)
            scaled = num * 100
            if math.isfinite(scaled) and 0.0 <= num <= 1.0:
                pct = f"({round(scaled)}%)"
        metric = " ".join(part for part in (value, pct) if part)
        head = f"{title}: {metric}" if title and metric else (title or metric)
        return f"{head}, {note}" if head and note else (head or note)
    if form == "list":
        raw_items = row.get("items")
        items = raw_items if isinstance(raw_items, list) else []
        parts: list[str] = []
        for entry in items[:MAX_LIST_ITEMS]:
            if not isinstance(entry, dict):
                continue
            label = plain(str(entry.get("label") or ""), strict=True)
            val = plain(str(entry.get("value") or ""), strict=True)
            if label and val:
                parts.append(f"{label} {val}")
            elif label or val:
                parts.append(label or val)
        joined = ", ".join(parts)
        return f"{title}: {joined}" if title and joined else (title or joined)
    if form == "status":
        status = plain(str(row.get("status") or ""), strict=True)
        head = f"{title}: {status}" if title and status else (title or status)
        return f"{head}, {note}" if head and note else (head or note)
    return title or note


def _widget_meta(row: dict[str, Any], *, now: float, expired: bool) -> str:
    meta: list[str] = []
    by = row.get("by")
    if isinstance(by, str) and by:
        meta.append(f"by {plain(by, strict=True)}")
    updated_at = row.get("updated_at")
    if (
        isinstance(updated_at, (int, float))
        and not isinstance(updated_at, bool)
        and math.isfinite(float(updated_at))
    ):
        try:
            stamp = datetime.fromtimestamp(float(updated_at), UTC).isoformat()
        except (OSError, OverflowError, ValueError):
            stamp = ""
        if stamp and (formatted := when(stamp)):
            meta.append(formatted)
    if expired:
        meta.append(hyg_words.WIDGET_OUT_OF_DATE)
    return ", ".join(meta)


def _print_widgets(screen: Screen, widgets: list[dict[str, Any]]) -> None:
    if not widgets:
        screen.tell(screen.dim(hyg_words.WIDGET_NONE))
        return
    now = time.time()
    slots = [plain(str(row.get("slot") or ""), strict=True) for row in widgets]
    forms = [plain(str(row.get("form") or ""), strict=True) for row in widgets]
    slot_room = max(len(slot) for slot in slots)
    form_room = max(len(form) for form in forms)
    for row, slot, form in zip(widgets, slots, forms, strict=True):
        expired = _is_expired(row, now)
        mark = _widget_mark(screen, row, expired=expired)
        summary = _widget_summary(row)
        meta = _widget_meta(row, now=now, expired=expired)
        line = f"{mark} {slot:<{slot_room}}  {screen.dim(f'{form:<{form_room}}')}"
        if summary:
            line += f"  {summary}"
        if meta:
            line += f"  {screen.dim(meta)}"
        screen.tell(line)


async def _list_widgets(desk: Desk) -> int:
    if _has_set_flags(desk.args):
        raise HygProblem(hyg_words.WIDGET_USAGE)
    found = await _request(desk.mac.get("/api/widgets"))
    raw = found.get("widgets") if isinstance(found, dict) else None
    widgets = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    if desk.args.json:
        _json(desk, widgets)
        return DONE
    _print_widgets(desk.screen, widgets)
    return DONE


async def _set_widget(desk: Desk, slot: str) -> int:
    slot_id = _check_slot(slot)
    payload = _build_payload(desk.args, desk)
    saved = await _request(
        desk.mac.call("PUT", f"/api/widgets/{quote(slot_id, safe='')}", json=payload)
    )
    if desk.args.json:
        _json(desk, saved if isinstance(saved, dict) else {})
        return DONE
    row = saved if isinstance(saved, dict) else {"slot": slot_id, **payload}
    _print_widgets(desk.screen, [row])
    return DONE


async def _rm_widget(desk: Desk, slot: str) -> int:
    if _has_set_flags(desk.args):
        raise HygProblem(hyg_words.WIDGET_USAGE)
    slot_id = _check_slot(slot)
    deleted = await _request(desk.mac.delete(f"/api/widgets/{quote(slot_id, safe='')}"))
    if desk.args.json:
        _json(desk, deleted if isinstance(deleted, dict) else {"deleted": True, "slot": slot_id})
        return DONE
    desk.screen.tell(hyg_words.widget_removed(slot_id))
    return DONE


async def widget(desk: Desk) -> int:
    check_args(desk.args)
    what = list(desk.args.what or ())
    if not what or what == ["ls"]:
        return await _list_widgets(desk)
    if what[0] == "set":
        if len(what) != 2:
            raise HygProblem(hyg_words.WIDGET_SET_USAGE)
        return await _set_widget(desk, what[1])
    if what[0] == "rm":
        if len(what) != 2:
            raise HygProblem(hyg_words.WIDGET_RM_USAGE)
        return await _rm_widget(desk, what[1])
    raise HygProblem(hyg_words.WIDGET_USAGE)
