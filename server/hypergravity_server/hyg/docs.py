"""`hyg doc`: document metadata and bounded page, slide, or table-row reads."""

from __future__ import annotations

from .. import i18n

import argparse
import asyncio
import contextlib
import itertools
import json
import os
import re
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .. import platform
from .. import words as texts
from ..docs import archives, extract, tables
from ..files.hiding import looks_secret
from ..files.spots import Refused, find
from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, Desk, in_own_copy
from .mac import HygProblem, Mac
from .words import count, gigabytes, plain, span

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_DEFAULT_ROWS = 50
_MAX_INDEX_DIGITS = 12
_DIGITS_RE = re.compile(r"^[0-9]+$", re.ASCII)
_ROWS_RE = re.compile(r"^([0-9]+):([0-9]+)$", re.ASCII)
_SLIDE_FORMATS = frozenset({"pptx", "odp"})
_PDF_REQUEST_IDS = itertools.count(1)
_CopyRoot = tuple[str, Path, str]
_ProjectRoot = tuple[str, Path]
# Extensions handled as non-text previews by `files/pages.py` beyond `extract` and `archives`.
_OTHER_PREVIEW_EXTS = frozenset({
    ".doc", ".xls", ".ppt", ".rtf", ".pages", ".key", ".numbers",
    ".7z", ".rar",
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".aiff", ".aif", ".caf",
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".ogv",
})  # fmt: skip


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    parser = add("doc", doc)
    parser.add_argument("what", nargs="*")
    parser.add_argument("--page")
    parser.add_argument("--rows")
    parser.add_argument("--json", action="store_true")


def _parse_page(raw: str) -> int:
    if not _DIGITS_RE.fullmatch(raw) or len(raw) > _MAX_INDEX_DIGITS:
        raise HygProblem(hyg_words.DOC_PAGE_INVALID)
    value = int(raw)
    if value < 1:
        raise HygProblem(hyg_words.DOC_PAGE_INVALID)
    return value


def _parse_rows(raw: str) -> tuple[int, int]:
    match = _ROWS_RE.fullmatch(raw)
    if match is None:
        raise HygProblem(hyg_words.DOC_ROWS_INVALID)
    start_s, end_s = match.groups()
    if len(start_s) > _MAX_INDEX_DIGITS or len(end_s) > _MAX_INDEX_DIGITS:
        raise HygProblem(hyg_words.DOC_ROWS_INVALID)
    start, end = int(start_s), int(end_s)
    if start < 1 or end < start:
        raise HygProblem(hyg_words.DOC_ROWS_INVALID)
    return start, end


def _parse_args(args: argparse.Namespace) -> tuple[str, str, int | None, tuple[int, int] | None]:
    what = list(getattr(args, "what", None) or ())
    if not what or what[0] not in ("info", "read") or len(what) > 2:
        raise HygProblem(hyg_words.DOC_USAGE)
    action = what[0]
    if len(what) < 2 or not what[1]:
        raise HygProblem(hyg_words.DOC_EMPTY_PATH)
    raw_file = what[1]
    if "\x00" in raw_file:
        raise HygProblem(texts.NO_SUCH_FILE)
    expanded = Path(raw_file).expanduser()
    if raw_file.endswith(("/", os.sep)) or expanded.name in ("", ".", ".."):
        raise HygProblem(texts.NOT_A_FILE)
    raw_page = getattr(args, "page", None)
    raw_rows = getattr(args, "rows", None)
    if action == "info":
        if raw_page is not None or raw_rows is not None:
            raise HygProblem(hyg_words.DOC_PAGE_ON_INFO)
        return action, raw_file, None, None
    if raw_page is not None and raw_rows is not None:
        raise HygProblem(hyg_words.DOC_PAGE_AND_ROWS)
    page = _parse_page(raw_page) if raw_page is not None else None
    rows = _parse_rows(raw_rows) if raw_rows is not None else None
    return action, raw_file, page, rows


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_DOCS) from exc
        raise


def _is_preview_doc(path: str) -> bool:
    if extract.document_format(path) is not None or archives.archive_format(path) is not None:
        return True
    return os.path.splitext(path)[1].lower() in _OTHER_PREVIEW_EXTS


def _resolved(path: str) -> Path | None:
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):
        return None


def _cell_text(value: Any) -> str:
    return plain(str(value), strict=True).replace("\n", "\\n").replace("\t", "\\t")


async def _known_roots(mac: Mac) -> tuple[list[_CopyRoot], list[_ProjectRoot]]:
    """Returns known session copies and projects, skipping malformed entries."""
    sessions_data = await _request(mac.get("/api/sessions"))
    sessions = sessions_data.get("sessions") if isinstance(sessions_data, dict) else []
    copies: list[_CopyRoot] = []
    for session in sessions if isinstance(sessions, list) else []:
        if not isinstance(session, dict):
            continue
        session_id = session.get("id")
        raw_path = session.get("workspace_path")
        if not (isinstance(session_id, str) and session_id and isinstance(raw_path, str) and raw_path):
            continue
        if in_own_copy(session) and (resolved := _resolved(raw_path)) is not None:
            copies.append((raw_path, resolved, session_id))
    projects_data = await _request(mac.get("/api/projects"))
    projects = projects_data.get("projects") if isinstance(projects_data, dict) else []
    matched_projects: list[_ProjectRoot] = []
    for row in projects if isinstance(projects, list) else []:
        if not isinstance(row, dict):
            continue
        raw_path = row.get("path")
        if isinstance(raw_path, str) and raw_path and (resolved := _resolved(raw_path)) is not None:
            matched_projects.append((raw_path, resolved))
    return copies, matched_projects


def _prefix_match_root(target_parent: Path, raw_root: str, resolved_root: Path) -> Path | None:
    """Matches `target_parent` against a root without resolving symlinks inside the root or `..`."""
    raw_root_path = Path(raw_root)
    if target_parent.is_relative_to(raw_root_path):
        return raw_root_path
    if target_parent.is_relative_to(resolved_root):
        return resolved_root
    parts = target_parent.parts
    if not parts:
        return None
    prefix = Path(parts[0])
    for idx in range(1, len(parts) + 1):
        if idx > 1:
            if parts[idx - 1] == "..":
                break
            prefix = prefix / parts[idx - 1]
        if _resolved(str(prefix)) == resolved_root:
            return prefix
    return None


def _place_for_folder(
    folder: Path, copies: list[_CopyRoot], projects: list[_ProjectRoot]
) -> tuple[dict[str, str], Path, Path]:
    matching_copies = [(raw, resolved, sid) for raw, resolved, sid in copies if folder.is_relative_to(resolved)]
    if matching_copies:
        _, closest_root, session_id = max(matching_copies, key=lambda item: len(item[1].parts))
        return {"session": session_id}, folder.relative_to(closest_root), closest_root
    matching_projects = [(raw, resolved) for raw, resolved in projects if folder.is_relative_to(resolved)]
    if matching_projects:
        closest_path, closest_root = max(matching_projects, key=lambda item: len(item[1].parts))
        return {"project": closest_path}, folder.relative_to(closest_root), closest_root
    return {"project": str(folder)}, Path("."), folder


def _match_unresolved_root(
    candidate: Path, copies: list[_CopyRoot], projects: list[_ProjectRoot]
) -> tuple[dict[str, str], str, Path] | None:
    parent = candidate.parent
    copy_hits: list[tuple[int, dict[str, str], str, Path]] = []
    for raw, resolved, session_id in copies:
        if (prefix := _prefix_match_root(parent, raw, resolved)) is not None:
            copy_hits.append((len(resolved.parts), {"session": session_id}, candidate.relative_to(prefix).as_posix(), resolved))
    if copy_hits:
        _, place, rel_path, root = max(copy_hits, key=lambda item: item[0])
        return place, rel_path, root
    project_hits: list[tuple[int, dict[str, str], str, Path]] = []
    for raw, resolved in projects:
        if (prefix := _prefix_match_root(parent, raw, resolved)) is not None:
            project_hits.append((len(resolved.parts), {"project": raw}, candidate.relative_to(prefix).as_posix(), resolved))
    if project_hits:
        _, place, rel_path, root = max(project_hits, key=lambda item: item[0])
        return place, rel_path, root
    return None


async def _resolve_target(desk: Desk, raw_file: str) -> tuple[dict[str, str], str, Path]:
    has_folder_flag = getattr(desk.args, "folder", None) is not None
    folder = desk.folder
    candidate = Path(raw_file).expanduser()
    copies, projects = await _known_roots(desk.mac)
    if candidate.is_absolute():
        if has_folder_flag:
            place, rel, root = _place_for_folder(folder, copies, projects)
            if (prefix := _prefix_match_root(candidate.parent, str(folder), folder)) is not None:
                return place, (rel / candidate.relative_to(prefix)).as_posix(), root
            return place, str(candidate), root
        # Match before resolving so directory symlinks and `..` inside a known root stay rejected by the helper.
        if (matched := _match_unresolved_root(candidate, copies, projects)) is not None:
            return matched
        # Resolve only the parent so a leaf symlink is still checked by the helper.
        parent = _resolved(str(candidate.parent)) or Path(os.path.normpath(str(candidate.parent)))
        place, rel, root = _place_for_folder(parent, copies, projects)
        return place, (rel / candidate.name).as_posix(), root
    place, rel, root = _place_for_folder(folder, copies, projects)
    if not has_folder_flag and ".." in candidate.parts:
        resolved_parent = _resolved(str((folder / candidate).parent))
        if resolved_parent is not None and resolved_parent.is_relative_to(root):
            return place, (resolved_parent.relative_to(root) / candidate.name).as_posix(), root
    return place, (rel / candidate).as_posix(), root


async def _open_doc(desk: Desk, raw_file: str) -> tuple[dict[str, str], Path, dict[str, Any]]:
    place, rel_path, local_root = await _resolve_target(desk, raw_file)
    opened = await _request(desk.mac.get("/api/files/open", params={**place, "path": rel_path}))
    if not isinstance(opened, dict):
        raise HygProblem(texts.DOC_UNREADABLE)
    opened_path = str(opened.get("path") or rel_path)
    kind = str(opened.get("kind") or "")
    if kind in ("env", "secret") or looks_secret(raw_file) or looks_secret(opened_path):
        raise HygProblem(hyg_words.DOC_SECRET_REFUSED)
    doc_meta = opened.get("doc_meta")
    if not isinstance(doc_meta, dict) and kind in ("binary", "text", "large") and _is_preview_doc(opened_path):
        raise HygProblem(hyg_words.UPDATE_FOR_DOCS)
    return place, local_root, opened


def _size_text(size: int) -> str:
    if size < 1024:
        return count(size, "byte")
    if size < 1024 * 1024:
        return f"{size / 1024:.1f}".removesuffix(".0") + " KB"
    if size < 1024**3:
        return f"{size / 1024**2:.1f}".removesuffix(".0") + " MB"
    return gigabytes(size / 1024**3)


def _info_details(kind: str, size: Any, doc_meta: dict[str, Any]) -> list[str]:
    fmt = doc_meta.get("format") if isinstance(doc_meta.get("format"), str) else None
    details: list[str] = [plain(fmt, strict=True).upper() if fmt else plain(kind, strict=True)]
    pages = doc_meta.get("pages")
    if isinstance(pages, int) and not isinstance(pages, bool):
        unit = "slide" if kind == "document" and (fmt or "").lower() in _SLIDE_FORMATS else "page"
        details.append(count(pages, unit))
    if kind == "table":
        sheets = doc_meta.get("sheets")
        if isinstance(sheets, list) and len(sheets) > 1:
            details.append(count(len(sheets), "sheet"))
        rows = doc_meta.get("rows")
        if isinstance(rows, int) and not isinstance(rows, bool):
            details.append(count(rows, "row"))
        cols = doc_meta.get("cols")
        if isinstance(cols, int) and not isinstance(cols, bool):
            details.append(count(cols, "column"))
    elif kind == "archive":
        entry_count = doc_meta.get("entry_count")
        if isinstance(entry_count, int) and not isinstance(entry_count, bool):
            details.append(count(entry_count, "item"))
    elif kind in ("audio", "video"):
        duration = doc_meta.get("duration_seconds")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            details.append(span(duration))
    if isinstance(size, int) and not isinstance(size, bool):
        details.append(_size_text(size))
    return [part for part in details if part]


async def _info(desk: Desk, raw_file: str) -> int:
    _, _, opened = await _open_doc(desk, raw_file)
    opened_path = str(opened.get("path") or raw_file)
    kind = str(opened.get("kind") or "")
    size = opened.get("size")
    doc_meta = opened.get("doc_meta") if isinstance(opened.get("doc_meta"), dict) else None
    payload: dict[str, Any] = {"path": opened_path, "kind": kind, "size": size}
    if doc_meta is not None:
        payload["doc_meta"] = doc_meta
    if desk.args.json:
        desk.screen.tell(json.dumps(payload, ensure_ascii=False))
        return DONE
    screen = desk.screen
    details = _info_details(kind, size, doc_meta or {})
    screen.tell(f"{screen.bold(plain(opened_path, strict=True))}  {screen.dim(', '.join(details))}")
    sheets = (doc_meta or {}).get("sheets")
    if kind == "table" and isinstance(sheets, list) and len(sheets) > 1:
        names = ", ".join(plain(str(name), strict=True) for name in sheets)
        screen.tell(screen.dim(i18n.t("hyg.docs._info", "Sheets: {names}", names=names)))
    return DONE


async def _read_table(
    desk: Desk,
    place: dict[str, str],
    opened_path: str,
    page: int | None,
    rows_range: tuple[int, int] | None,
) -> int:
    if page is not None:
        raise HygProblem(hyg_words.DOC_PAGE_ONLY_DOCUMENT)
    row_start, row_end = rows_range if rows_range is not None else (1, _DEFAULT_ROWS)
    offset = row_start - 1
    requested = row_end - row_start + 1
    limit = min(requested, tables.MAX_PAGE_LIMIT)
    data = await _request(
        desk.mac.get(
            "/api/files/table",
            params={**place, "path": opened_path, "offset": offset, "limit": limit},
        )
    )
    if not isinstance(data, dict):
        raise HygProblem(texts.DOC_UNREADABLE)
    if desk.args.json:
        if requested > tables.MAX_PAGE_LIMIT:
            desk.screen.say(desk.screen.dim(hyg_words.doc_rows_capped(tables.MAX_PAGE_LIMIT)))
        desk.screen.tell(json.dumps(data, ensure_ascii=False))
        return DONE
    screen = desk.screen
    sheet = str(data.get("sheet") or "")
    sheets = data.get("sheets") if isinstance(data.get("sheets"), list) else []
    headers = data.get("headers") if isinstance(data.get("headers"), list) else []
    rows = data.get("rows") if isinstance(data.get("rows"), list) else []
    raw_total = data.get("total_rows")
    total_rows = raw_total if isinstance(raw_total, int) and not isinstance(raw_total, bool) else len(rows)
    is_complete = bool(data.get("is_complete", True))
    total_label = i18n.number(total_rows) if is_complete else f"{total_rows:,}+"
    meta: list[str] = []
    if sheet and (len(sheets) > 1 or sheet != Path(opened_path).name):
        meta.append(plain(sheet, strict=True))
    if rows:
        shown_end = row_start + len(rows) - 1
        meta.append(i18n.t("hyg.docs._read_table.2", "rows {row_start} to {shown_end} of {total_label}", row_start=i18n.number(row_start), shown_end=i18n.number(shown_end), total_label=total_label))
    elif total_rows == 0:
        meta.append(i18n.t("hyg.docs._read_table.4", "0 data rows") if headers else i18n.t("hyg.docs._read_table.5", "0 rows"))
    else:
        meta.append(i18n.t("hyg.docs._read_table.3", "row {row_start} of {total_label}", row_start=i18n.number(row_start), total_label=total_label))
    screen.tell(f"{screen.bold(plain(opened_path, strict=True))}  {screen.dim(', '.join(meta))}")
    if len(sheets) > 1:
        names = ", ".join(plain(str(name), strict=True) for name in sheets)
        screen.tell(screen.dim(i18n.t("hyg.docs._read_table", "Sheets: {names}", names=names)))
    if headers:
        screen.tell("row\t" + "\t".join(_cell_text(cell) for cell in headers))
    if rows:
        for index, row in enumerate(rows, start=row_start):
            cells = row if isinstance(row, list) else []
            screen.tell(f"{index}\t" + "\t".join(_cell_text(cell) for cell in cells))
        shown_end = row_start + len(rows) - 1
        if not is_complete or shown_end < total_rows:
            next_start = shown_end + 1
            next_end = next_start + limit - 1
            if is_complete:
                next_end = min(next_end, total_rows)
            screen.tell(screen.dim(i18n.t("hyg.docs._read_table.1", "Next: --rows {next_start}:{next_end}", next_start=next_start, next_end=next_end)))
    elif total_rows == 0 and not headers:
        screen.tell(hyg_words.DOC_SHEET_EMPTY)
    elif total_rows > 0:
        screen.tell(hyg_words.doc_no_rows_from(row_start))
    return DONE


async def _stop_proc_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    if platform.IS_WINDOWS:
        platform.kill_process_tree(proc.pid)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        return
    for sig, wait in ((signal.SIGTERM, extract._HELPER_EXIT_GRACE), (platform.SIGKILL, 1.0)):
        if proc.returncode is not None:
            return
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, sig)
        try:
            await asyncio.wait_for(proc.wait(), timeout=wait)
            return
        except TimeoutError:
            continue
        except asyncio.CancelledError:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, platform.SIGKILL)
            raise


async def _drain_stderr(stream: asyncio.StreamReader | None) -> None:
    if stream is None:
        return
    while await stream.read(65_536):
        pass


async def _call_pdf_helper_async(payload: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    """Calls `hypergravity-docs` asynchronously so Ctrl-C stops its process group promptly."""
    program = extract.find_docs_helper()
    if program is None:
        raise Refused(503, texts.NO_DOCS_HELPER)
    request_id = next(_PDF_REQUEST_IDS)
    raw_request = (json.dumps({"id": request_id, **payload}, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        proc = await asyncio.create_subprocess_exec(
            *extract.helper_command(program),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=extract._helper_env(),
            **platform.new_session_kwargs(),
        )
    except OSError as exc:
        raise Refused(503, texts.NO_DOCS_HELPER) from exc

    stderr_task: asyncio.Task[None] | None = None
    reply: dict[str, Any] | None = None
    try:
        stderr_task = asyncio.create_task(_drain_stderr(proc.stderr))
        try:
            cold = payload.get("progress") is True
            async with asyncio.timeout(timeout) as timer:
                if proc.stdin is not None:
                    try:
                        proc.stdin.write(raw_request)
                        await proc.stdin.drain()
                    except OSError:
                        pass
                    finally:
                        with contextlib.suppress(OSError):
                            proc.stdin.close()
                stdout_buf = bytearray()
                stdout_total = 0
                assert proc.stdout is not None
                while True:
                    chunk = await proc.stdout.read(65_536)
                    if not chunk:
                        break
                    stdout_total += len(chunk)
                    if stdout_total > extract._MAX_HELPER_STDOUT_BYTES:
                        raise Refused(500, texts.DOC_HELPER_FAILED)
                    stdout_buf.extend(chunk)
                    while (nl := stdout_buf.find(b"\n")) >= 0:
                        line = bytes(stdout_buf[:nl])
                        del stdout_buf[: nl + 1]
                        if (found := extract._parse_reply_line(line, request_id)) is not None:
                            if type(page := found.get("ocr_page")) is int and page > 0:
                                if cold and (deadline := timer.when()) is not None:
                                    timer.reschedule(deadline + extract._FIRST_OCR_TIMEOUT)
                                    cold = False
                                continue
                            reply = found
                            break
                    if reply is not None:
                        break
                if reply is None and stdout_buf:
                    reply = extract._parse_reply_line(bytes(stdout_buf), request_id)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(proc.wait(), timeout=extract._HELPER_EXIT_GRACE)
        except TimeoutError as exc:
            raise Refused(504, texts.DOC_HELPER_TIMEOUT) from exc
    finally:
        if stderr_task is not None:
            stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await stderr_task
        if proc.stdin is not None:
            with contextlib.suppress(OSError):
                proc.stdin.close()
        if proc.returncode is None:
            await _stop_proc_group(proc)

    if reply is None:
        raise Refused(500, texts.DOC_HELPER_FAILED)
    if "ok" in reply and isinstance(reply["ok"], dict):
        return reply["ok"]
    why = str(reply.get("why") or "").lower()
    err = str(reply.get("error") or "").lower()
    if why == "timeout":
        raise Refused(504, texts.DOC_HELPER_TIMEOUT)
    if why == "limit":
        raise Refused(413, texts.DOC_UNREADABLE)
    if why == "encrypted" or "password" in err or "encrypted" in err:
        raise Refused(400, texts.DOC_ENCRYPTED)
    raise Refused(400, texts.DOC_HELPER_FAILED)


async def _read_pdf_async(path: str, page_num: int, known_pages: Any) -> extract.DocumentSlice:
    abs_path = await asyncio.to_thread(extract._verify_regular_file, path)
    name = os.path.basename(abs_path)
    if isinstance(known_pages, int) and not isinstance(known_pages, bool) and known_pages > 0:
        total = known_pages
    else:
        info = await _call_pdf_helper_async(
            {"do": "pdf_info", "path": abs_path}, timeout=extract._PDF_INFO_TIMEOUT
        )
        raw_pages = info.get("pages", 0)
        if isinstance(raw_pages, bool) or not isinstance(raw_pages, int) or raw_pages < 0:
            raise Refused(500, texts.DOC_HELPER_FAILED)
        if info.get("encrypted"):
            raise Refused(400, texts.DOC_ENCRYPTED)
        total = raw_pages
    if total == 0:
        body = f"Document: {name} (PDF, 0 pages)\n\n{texts.DOC_NO_TEXT}"
        text, truncated = extract._truncate_text(body, extract.MAX_OUTPUT_CHARS)
        return extract.DocumentSlice("pdf", "page", 0, 0, 0, text, truncated=truncated)
    if page_num > total:
        unit = "page" if total == 1 else "pages"
        header = f"Document: {name} (PDF, {total:,} {unit}; requested page {page_num:,} is past the end)"
        text, truncated = extract._truncate_text(header, extract.MAX_OUTPUT_CHARS)
        return extract.DocumentSlice("pdf", "page", page_num, total, total, text, truncated=truncated)

    fetched = await _call_pdf_helper_async(
        {"do": "pdf_pages", "path": abs_path, "start": page_num, "end": page_num, "ocr": False, "progress": True},
        timeout=extract._PDF_PAGE_TIMEOUT + extract._PDF_TIMEOUT_SLACK,
    )
    raw_list = fetched.get("pages")
    if not isinstance(raw_list, list):
        raise Refused(500, texts.DOC_HELPER_FAILED)
    pages: list[dict[str, Any]] = []
    for offset, entry in enumerate(raw_list):
        if not isinstance(entry, dict):
            continue
        raw_num = entry.get("page", page_num + offset)
        num = raw_num if isinstance(raw_num, int) and not isinstance(raw_num, bool) else page_num + offset
        raw_text = entry.get("text")
        pages.append({
            "page": num,
            "text": raw_text if isinstance(raw_text, str) else "",
            "used_ocr": bool(entry.get("used_ocr")),
        })
    raw_total = fetched.get("total", len(pages))
    if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0:
        total = max(total, raw_total)
    used_ocr = any(item["used_ocr"] for item in pages)
    next_hint = (
        f"page_start={page_num + 1}, page_end={min(total, page_num + extract.MAX_PDF_PAGES)}"
        if page_num < total
        else None
    )
    header = f"Document: {name} (PDF, page {page_num:,} of {total:,})"
    if next_hint:
        header = f"{header}\nNext slice: {next_hint}"
    sections = [
        f"--- Page {item['page']:,}{' (OCR)' if item['used_ocr'] else ''} ---\n{item['text'].strip() or texts.DOC_NO_TEXT}"
        for item in pages
    ]
    raw_text = f"{header}\n\n" + "\n\n".join(sections) if sections else header
    text, truncated = extract._truncate_text(raw_text, extract.MAX_OUTPUT_CHARS)
    return extract.DocumentSlice(
        format="pdf",
        unit_kind="page",
        start=page_num,
        end=page_num,
        total=total,
        text=text,
        next_hint=next_hint,
        used_ocr=used_ocr,
        truncated=truncated,
    )


async def _read_extracted(
    desk: Desk,
    local_root: Path,
    opened_path: str,
    page: int | None,
    rows_range: tuple[int, int] | None,
    known_pages: Any = None,
) -> int:
    if rows_range is not None:
        raise HygProblem(hyg_words.DOC_ROWS_ONLY_TABLE)
    page_num = page if page is not None else 1
    try:
        spot = await asyncio.to_thread(find, str(local_root), opened_path)
        if not spot.path:
            raise HygProblem(texts.NOT_A_FILE)
        if looks_secret(spot.path):
            raise HygProblem(hyg_words.DOC_SECRET_REFUSED)
        if extract.document_format(spot.full) == "pdf":
            sliced = await _read_pdf_async(spot.full, page_num, known_pages)
        else:
            sliced = await asyncio.to_thread(
                extract.extract_document, spot.full, page_start=page_num, page_end=page_num
            )
    except Refused as exc:
        raise HygProblem(exc.detail) from exc
    if desk.args.json:
        desk.screen.tell(json.dumps({"path": opened_path, **sliced.to_dict()}, ensure_ascii=False))
        return DONE
    desk.screen.tell(plain(sliced.text, strict=True))
    return DONE


async def _read(desk: Desk, raw_file: str, page: int | None, rows_range: tuple[int, int] | None) -> int:
    place, local_root, opened = await _open_doc(desk, raw_file)
    opened_path = str(opened.get("path") or raw_file)
    kind = str(opened.get("kind") or "")
    doc_meta = opened.get("doc_meta") if isinstance(opened.get("doc_meta"), dict) else {}
    if kind == "table":
        return await _read_table(desk, place, opened_path, page, rows_range)
    raw_extract = doc_meta.get("can_extract_text")
    can_extract = (extract.document_format(opened_path) is not None) if raw_extract is None else bool(raw_extract)
    if kind in ("pdf", "document") and can_extract:
        return await _read_extracted(desk, local_root, opened_path, page, rows_range, doc_meta.get("pages"))
    raise HygProblem(texts.DOC_UNSUPPORTED)


async def doc(desk: Desk) -> int:
    action, raw_file, page, rows_range = _parse_args(desk.args)
    if action == "info":
        return await _info(desk, raw_file)
    return await _read(desk, raw_file, page, rows_range)
