"""`hyg week`: show the weekly summary and drill into contributing sessions."""

from __future__ import annotations

import argparse
import json
from collections.abc import Awaitable, Sequence
from pathlib import Path
from typing import Any

from .. import words as texts
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, Desk
from .mac import HygProblem
from .screen import Screen
from .words import one_line, plain, when

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_DEFAULT_DAYS = 7
_MIN_DAYS = 1
_MAX_DAYS = 365
_DEFAULT_LIMIT = 200
_MAX_LIMIT = 200


def add_parser(
    made: dict[str, tuple[argparse.ArgumentParser, Any]],
    parser_cls: type[argparse.ArgumentParser],
) -> None:
    class _WeekParser(parser_cls):  # type: ignore[valid-type, misc]
        def parse_intermixed_args(
            self,
            args: Sequence[str] | None = None,
            namespace: argparse.Namespace | None = None,
        ) -> argparse.Namespace:
            parsed = super().parse_intermixed_args(args, namespace)
            check_args(parsed)
            return parsed

    parser = _WeekParser(prog="hyg week", add_help=False, allow_abbrev=False)
    parser.add_argument("extra", nargs="*")
    parser.add_argument("-C", "--folder")
    parser.add_argument("--days", type=int, default=_DEFAULT_DAYS)
    parser.add_argument("--items")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--offset", type=int)
    parser.add_argument("--json", action="store_true")
    made["week"] = (parser, week)


def check_args(args: argparse.Namespace) -> None:
    """Reject extra arguments and invalid `--days`, `--items`, `--limit`, or `--offset` values."""
    if getattr(args, "extra", None):
        raise HygProblem(hyg_words.WEEK_USAGE)
    days = getattr(args, "days", _DEFAULT_DAYS)
    if isinstance(days, bool) or not (_MIN_DAYS <= days <= _MAX_DAYS):
        raise HygProblem(hyg_words.WEEK_DAYS_RANGE)
    items = getattr(args, "items", None)
    limit = getattr(args, "limit", None)
    offset = getattr(args, "offset", None)
    if items is None:
        if limit is not None or offset is not None:
            raise HygProblem(hyg_words.WEEK_ITEMS_ONLY_FLAGS)
        return
    if not str(items).strip():
        raise HygProblem(hyg_words.WEEK_METRIC_EMPTY)
    if limit is not None and (isinstance(limit, bool) or not (1 <= limit <= _MAX_LIMIT)):
        raise HygProblem(hyg_words.WEEK_LIMIT_RANGE)
    if offset is not None and (isinstance(offset, bool) or offset < 0):
        raise HygProblem(hyg_words.WEEK_OFFSET_RANGE)


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.NIGHT_UPDATE_MAC) from exc
        raise


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _single_line(value: Any) -> str:
    text = value if isinstance(value, str) else str(value or "")
    return plain(text, strict=True).replace("\n", "\\u000a").replace("\t", "\\u0009").strip(" ")


def _dict_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _int_or_zero(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _project_name(raw_path: Any) -> str | None:
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    return _single_line(Path(raw_path).name or raw_path)


def _render_section(screen: Screen, heading: str, lines: list[str]) -> None:
    screen.tell(f"\n{screen.bold(heading)}")
    if not lines:
        screen.tell(f"  {screen.dim(hyg_words.WEEK_NONE)}")
        return
    for line in lines:
        screen.tell(f"  {line}")


def _render_week(screen: Screen, payload: dict[str, Any]) -> None:
    days = _int_or_zero(payload.get("days")) or _DEFAULT_DAYS
    project_name = _project_name(payload.get("project"))
    screen.tell(screen.bold(hyg_words.week_title(days, project_name)))

    if payload.get("is_empty"):
        empty = _single_line(payload.get("empty_line") or texts.week_empty(days))
        screen.tell(screen.dim(empty))
        return

    raw_headings = payload.get("headings")
    headings = raw_headings if isinstance(raw_headings, dict) else {}

    in_main = payload.get("in_main") if isinstance(payload.get("in_main"), dict) else {}
    in_main_lines = [_single_line(in_main["line"])] if in_main.get("line") else []
    _render_section(
        screen,
        _single_line(headings.get("in_main") or texts.WEEK_IN_MAIN),
        in_main_lines,
    )

    waiting = payload.get("waiting") if isinstance(payload.get("waiting"), dict) else {}
    waiting_lines: list[str] = []
    if waiting.get("for_you_line"):
        waiting_lines.append(_single_line(waiting["for_you_line"]))
    if waiting.get("for_agents_line"):
        waiting_lines.append(_single_line(waiting["for_agents_line"]))
    _render_section(
        screen,
        _single_line(headings.get("waiting") or texts.WEEK_WAITING),
        waiting_lines,
    )

    caught = payload.get("caught") if isinstance(payload.get("caught"), dict) else {}
    caught_lines: list[str] = []
    for item in _dict_list(caught.get("checks")):
        if item.get("line"):
            caught_lines.append(_single_line(item["line"]))
    for item in _dict_list(caught.get("guards")):
        if item.get("line"):
            caught_lines.append(_single_line(item["line"]))
    if not caught_lines and caught.get("line"):
        caught_lines.append(_single_line(caught["line"]))
    _render_section(
        screen,
        _single_line(headings.get("caught") or texts.WEEK_CAUGHT),
        caught_lines,
    )

    rework = payload.get("rework") if isinstance(payload.get("rework"), dict) else {}
    rework_lines = [
        _single_line(item["line"]) for item in _dict_list(rework.get("agents")) if item.get("line")
    ]
    _render_section(
        screen,
        _single_line(headings.get("rework") or texts.WEEK_REWORK),
        rework_lines,
    )

    spend = payload.get("spend") if isinstance(payload.get("spend"), dict) else {}
    spend_lines = [
        _single_line(item["line"]) for item in _dict_list(spend.get("agents")) if item.get("line")
    ]
    _render_section(
        screen,
        _single_line(headings.get("spend") or texts.WEEK_SPENT),
        spend_lines,
    )


def _render_items(screen: Screen, payload: dict[str, Any]) -> None:
    metric = _single_line(payload.get("metric") or "")
    items = _dict_list(payload.get("items"))
    total = _int_or_zero(payload.get("total"))
    offset = _int_or_zero(payload.get("offset"))
    if metric:
        screen.tell(screen.bold(metric))
    if not items:
        screen.tell(screen.dim(hyg_words.WEEK_ITEMS_EMPTY))
        return
    for item in items:
        raw_sid = _single_line(item.get("session_id") or "")
        short_sid = raw_sid[:4] if len(raw_sid) > 4 else raw_sid
        title = one_line(_single_line(item.get("title") or raw_sid), 60)
        parts: list[str] = []
        if item.get("deleted"):
            parts.append(hyg_words.WEEK_DELETED)
        if proj := _project_name(item.get("project")):
            parts.append(proj)
        if item.get("agent_name"):
            parts.append(_single_line(item["agent_name"]))
        if item.get("detail"):
            parts.append(_single_line(item["detail"]))
        if stamp := when(item.get("last_at") if isinstance(item.get("last_at"), str) else None):
            parts.append(stamp)
        meta = f"  {screen.dim(', '.join(parts))}" if parts else ""
        screen.tell(f"  {short_sid}  {title}{meta}")
    if total > offset + len(items):
        screen.tell(screen.dim(hyg_words.week_items_more(len(items), total, offset + len(items))))


async def week(desk: Desk) -> int:
    check_args(desk.args)
    params: dict[str, Any] = {"days": desk.args.days}
    if desk.args.folder is not None:
        params["path"] = str(desk.folder)

    if desk.args.items is not None:
        params["metric"] = str(desk.args.items).strip()
        params["limit"] = _DEFAULT_LIMIT if desk.args.limit is None else desk.args.limit
        params["offset"] = 0 if desk.args.offset is None else desk.args.offset
        raw = await _request(desk.mac.get("/api/week/items", params=params))
        payload = raw if isinstance(raw, dict) else {}
        if desk.args.json:
            _json(desk, payload)
            return DONE
        _render_items(desk.screen, payload)
        return DONE

    raw = await _request(desk.mac.get("/api/week", params=params))
    payload = raw if isinstance(raw, dict) else {}
    if desk.args.json:
        _json(desk, payload)
        return DONE
    _render_week(desk.screen, payload)
    return DONE
