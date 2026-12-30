"""`hyg space`: show disk space used by session copies, and clear safe caches."""

from __future__ import annotations

from .. import i18n

import argparse
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, reviews
from .mac import HygProblem
from .screen import Screen
from .words import count, gigabytes, plain

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_TOP_FOLDERS = 10
_CLEAR_BATCH_SIZE = 1000
_SPACE_TIMEOUT_SECONDS = 120.0


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    parser = add("space", space)
    parser.add_argument("--clear", action="store_true")
    parser.add_argument("--all", action="store_true")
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
        raise HygProblem(i18n.t("hyg.space._folder", "Folder not found: \"\"."))
    return desk.folder


def _nonneg_int(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def decimal_size(num_bytes: int) -> str:
    """Formats bytes using decimal 1,000/1e9 units to match Finder and the space API."""
    size = max(0, int(num_bytes))
    if size < 1_000:
        return count(size, "byte")
    if size < 999_950:
        return f"{size / 1_000:.1f}".removesuffix(".0") + " KB"
    if size < 999_950_000:
        return f"{size / 1_000_000:.1f}".removesuffix(".0") + " MB"
    return gigabytes(size / 1_000_000_000)


def _target_of(item: dict[str, Any]) -> str | None:
    copy_name = item.get("copy")
    rel_path = item.get("path")
    if not (isinstance(copy_name, str) and copy_name and isinstance(rel_path, str) and rel_path):
        return None
    return f"{copy_name}/{rel_path}"


def _print_folders(screen: Screen, folders: list[dict[str, Any]], *, show_all: bool) -> None:
    if not folders:
        return
    shown = folders if show_all else folders[:_TOP_FOLDERS]
    labels = [plain(_target_of(item) or "", strict=True) for item in shown]
    room = max((len(label) for label in labels), default=0)
    for item, label in zip(shown, labels, strict=True):
        if not label:
            continue
        size = decimal_size(_nonneg_int(item.get("bytes")))
        screen.tell(f"  {label:<{room}}  {screen.dim(size)}")
    if hidden := len(folders) - len(shown):
        screen.tell(f"  {screen.dim(hyg_words.space_and_more(hidden))}")


async def _clear(desk: Desk, folder: Path, folders: list[dict[str, Any]]) -> int:
    by_target: dict[str, dict[str, Any]] = {}
    for item in folders:
        if item.get("safe") is True and (target := _target_of(item)) is not None:
            by_target.setdefault(target, item)
    targets = list(by_target)
    if not targets:
        if desk.args.json:
            desk.screen.tell(json.dumps({"freed_bytes": 0, "cleared": [], "refused": []}, ensure_ascii=False))
        else:
            desk.screen.tell(hyg_words.SPACE_NOTHING_TO_CLEAR)
        return DONE

    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(hyg_words.NEEDS_CONFIRMATION)

    safe_bytes = sum(_nonneg_int(item.get("bytes")) for item in by_target.values())
    safe_copies = len({str(item["copy"]) for item in by_target.values()})
    shown = targets if desk.args.all else targets[:_TOP_FOLDERS]
    lines = [f"  {plain(target, strict=True)}" for target in shown]
    if hidden := len(targets) - len(shown):
        lines.append(f"  {desk.screen.dim(hyg_words.space_and_more(hidden))}")
    lines.append(desk.screen.dim(hyg_words.SPACE_CLEAR_NOTE))
    desk.screen.say("\n".join(lines), "asked")
    if not await desk.review(hyg_words.space_clear_ask(decimal_size(safe_bytes), safe_copies)):
        desk.screen.say(desk.screen.dim(hyg_words.NOTHING_CHANGED))
        return FAILED

    freed = 0
    cleared: list[str] = []
    refused: list[dict[str, Any]] = []
    for start in range(0, len(targets), _CLEAR_BATCH_SIZE):
        batch = targets[start : start + _CLEAR_BATCH_SIZE]
        result = await _request(
            desk.mac.post(
                "/api/project/space/clear",
                {"path": str(folder), "folders": batch, "confirm": True},
                limit=_SPACE_TIMEOUT_SECONDS,
            )
        )
        if not isinstance(result, dict):
            raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
        freed += _nonneg_int(result.get("freed_bytes"))
        if isinstance(result.get("cleared"), list):
            cleared.extend(str(item) for item in result["cleared"])
        raw_refused = result.get("refused")
        if isinstance(raw_refused, list):
            refused.extend(entry for entry in raw_refused if isinstance(entry, dict))

    combined = {"freed_bytes": freed, "cleared": cleared, "refused": refused}
    if desk.args.json:
        desk.screen.tell(json.dumps(combined, ensure_ascii=False))
    else:
        if cleared:
            desk.screen.tell(hyg_words.space_cleared(decimal_size(freed), len(cleared)))
        elif not refused:
            desk.screen.tell(hyg_words.SPACE_NOTHING_TO_CLEAR)
        for entry in refused:
            where = plain(str(entry.get("folder") or ""), strict=True)
            reason = plain(str(entry.get("reason") or ""), strict=True)
            desk.screen.say(desk.screen.bad(f"{where}: {reason}" if where else reason))
    return FAILED if refused else DONE


async def space(desk: Desk) -> int:
    """Shows disk space used by project copies, or clears safe package and build caches."""
    folder = _folder(desk)
    report = await _request(desk.mac.get("/api/project/space", params={"path": str(folder)}, limit=_SPACE_TIMEOUT_SECONDS))
    if not isinstance(report, dict):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
    raw_folders = report.get("folders")
    folders = [item for item in raw_folders if isinstance(item, dict)] if isinstance(raw_folders, list) else []
    if desk.args.clear:
        return await _clear(desk, folder, folders)
    if desk.args.json:
        desk.screen.tell(json.dumps(report, ensure_ascii=False))
        return DONE
    copy_count = _nonneg_int(report.get("copy_count"))
    if copy_count == 0:
        desk.screen.tell(hyg_words.SPACE_EMPTY)
        return DONE
    total_bytes = _nonneg_int(report.get("total_bytes"))
    clearable_bytes = _nonneg_int(report.get("clearable_bytes"))
    desk.screen.tell(desk.screen.bold(hyg_words.space_summary(copy_count, decimal_size(total_bytes))))
    if clearable_bytes > 0:
        desk.screen.tell(desk.screen.dim(hyg_words.space_clearable(decimal_size(clearable_bytes))))
    _print_folders(desk.screen, folders, show_all=bool(desk.args.all))
    return DONE
