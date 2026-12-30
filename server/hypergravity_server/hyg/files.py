"""`hyg env` and `hyg edit`: names and hidden values in `.env`, and opening files in the app."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import select
import stat
import sys
import threading
import time

from pathlib import Path
from typing import Any

from .. import platform, words as texts

if not platform.IS_WINDOWS:
    import termios
else:
    termios = None  # type: ignore[assignment]
from ..files.env import may_be_new
from . import words
from .commands import DONE, Desk, in_own_copy
from .mac import HygProblem, open_app
from .screen import Screen
from .words import one_line, plain

# Matches the helper's limit on a single `.env` value.
_MAX_VALUE = 64 * 1024
_SEARCH_LIMIT = 15.0
_MAX_VALUE_COLUMN = 24
_PASTE_WAIT = 0.05
_MAX_DRAIN = 1024 * 1024


def _env_tokens(rest: list[str]) -> tuple[list[str], bool]:
    """Positional and unknown tokens for `hyg env`, leaving out `-C` / `--folder`."""
    tokens: list[str] = []
    missing_folder = False
    index = 0
    while index < len(rest):
        arg = rest[index]
        if arg == "--":
            tokens.extend(rest[index + 1 :])
            break
        if arg in ("-C", "--folder"):
            if index + 1 >= len(rest):
                missing_folder = True
                break
            index += 2
            continue
        if arg.startswith(("-C", "--folder=")):
            index += 1
            continue
        tokens.append(arg)
        index += 1
    return tokens, missing_folder


def check_env_argv(rest: list[str], *, parsed: bool = False) -> None:
    """Refuses command-line values and bad subcommands before anything is sent to the helper."""
    tokens, missing_folder = (list(rest), False) if parsed else _env_tokens(rest)
    if any("=" in token for token in tokens):
        raise HygProblem(words.ENV_VALUE_ON_COMMAND_LINE)
    if tokens:
        if tokens[0] == "rm":
            if len(tokens) != 2 or not tokens[1].strip() or tokens[1].startswith("-"):
                raise HygProblem(words.ENV_RM_USAGE)
        elif "set" in tokens:
            at = tokens.index("set")
            if len(tokens) - at > 2:
                raise HygProblem(words.ENV_VALUE_ON_COMMAND_LINE)
            if at > 0:
                raise HygProblem(words.ENV_USAGE)
            if len(tokens) < 2 or not tokens[1].strip() or tokens[1].startswith("-"):
                raise HygProblem(words.ENV_SET_USAGE)
        else:
            raise HygProblem(words.ENV_USAGE)
    if missing_folder:
        raise HygProblem(words.ENV_FOLDER_USAGE)


def _resolved(path: str) -> Path | None:
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):
        return None


async def _place(desk: Desk) -> tuple[dict[str, str], Path]:
    """The copy or known project that holds the current folder, and the subfolder inside it."""
    folder = desk.folder
    copies = [
        (resolved, session)
        for session in await desk.sessions()
        if in_own_copy(session)
        and (resolved := _resolved(session["workspace_path"])) is not None
        and folder.is_relative_to(resolved)
    ]
    if copies:
        closest_root, closest = max(copies, key=lambda item: len(item[0].parts))
        return {"session": closest["id"]}, folder.relative_to(closest_root)
    projects = (await desk.mac.get("/api/projects"))["projects"]
    matching = [
        (resolved, row["path"])
        for row in projects
        if (resolved := _resolved(row["path"])) is not None and folder.is_relative_to(resolved)
    ]
    if matching:
        closest_root, closest_path = max(matching, key=lambda item: len(item[0].parts))
        return {"project": closest_path}, folder.relative_to(closest_root)
    return {"project": str(folder)}, Path(".")


async def _fetch_env(desk: Desk, place: dict[str, str], *, wait_for_search: bool = False) -> dict[str, Any]:
    page: dict[str, Any] = await desk.mac.get("/api/env", params=place, limit=60)
    if not wait_for_search or not page.get("is_searching"):
        return page
    desk.screen.status(words.ENV_LOOKING)
    try:
        deadline = time.monotonic() + _SEARCH_LIMIT
        while page.get("is_searching") and time.monotonic() < deadline:
            await asyncio.sleep(0.15)
            page = await desk.mac.get("/api/env", params=place, limit=60)
    finally:
        desk.screen.status(None)
    return page


def _path_rank(path: str, rel: Path) -> tuple[int, int, int, str]:
    """Prefers files in `rel`, then inside `rel`, then nearest ancestors of `rel`, then siblings."""
    folder = Path(path).parent
    not_dot_env = 0 if Path(path).name == ".env" else 1
    if folder == rel:
        return (0, 0, not_dot_env, path)
    if folder.is_relative_to(rel):
        return (1, len(folder.parts) - len(rel.parts), not_dot_env, path)
    if rel.is_relative_to(folder):
        return (2, len(rel.parts) - len(folder.parts), not_dot_env, path)
    return (3, len(folder.parts), not_dot_env, path)


def _target_file(page: dict[str, Any], name: str, rel: Path) -> str:
    """Which `.env` file a name belongs in: where it is set, where it is missing, or in `rel`."""
    files = page["files"]
    has_name = [file["path"] for file in files if any(entry["name"] == name for entry in file["names"])]
    if has_name:
        return min(has_name, key=lambda path: _path_rank(path, rel))
    missing_into = [str(item["into"]) for item in page["missing"] if item["name"] == name]
    if missing_into:
        return min(missing_into, key=lambda path: _path_rank(path, rel))
    in_rel = [file for file in files if Path(file["path"]).parent == rel]
    default_path = (rel / ".env").as_posix()
    if any(file["path"] == default_path for file in in_rel):
        return default_path
    writable = [file["path"] for file in in_rel if file.get("can_write")]
    if writable:
        return min(writable, key=lambda path: _path_rank(path, rel))
    return default_path


def _is_piped() -> bool:
    """True when standard input comes from a pipe or a file rather than a terminal or /dev/null."""
    if sys.stdin is None or sys.stdin.closed or sys.stdin.isatty():
        return False
    try:
        mode = os.fstat(sys.stdin.fileno()).st_mode
    except OSError:
        return False
    return stat.S_ISFIFO(mode) or stat.S_ISREG(mode) or stat.S_ISSOCK(mode)


def _decode_secret(raw: bytes) -> str:
    if len(raw) > _MAX_VALUE + 2:
        raise HygProblem(words.ENV_VALUE_TOO_LARGE)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HygProblem(words.ENV_VALUE_NOT_TEXT) from exc
    if text.endswith("\r\n"):
        bare = text[:-2]
    elif text.endswith(("\n", "\r")):
        bare = text[:-1]
    else:
        bare = text
    # Keep the trailing newline on multi-line values such as private keys.
    value = text if "\n" in bare else bare
    if len(value) > _MAX_VALUE:
        raise HygProblem(words.ENV_VALUE_TOO_LARGE)
    if not value.strip():
        raise HygProblem(words.ENV_NOTHING_ENTERED)
    return value


def _resolve(
    loop: asyncio.AbstractEventLoop,
    future: asyncio.Future[bytes],
    value: bytes | None,
    exc: BaseException | None,
) -> None:
    def finish() -> None:
        if future.done():
            return
        if exc is not None:
            future.set_exception(exc)
        else:
            future.set_result(value if value is not None else b"")

    with contextlib.suppress(RuntimeError):
        loop.call_soon_threadsafe(finish)


def _cc_byte(cc: list[Any], index: int, fallback: int) -> int:
    raw = cc[index]
    value = raw[0] if isinstance(raw, (bytes, bytearray)) and raw else int(raw)
    return fallback if value in (0, 0xFF) else value


def _drain_tty(fd: int, awake: int) -> None:
    """Consumes remaining queued bytes of an oversized paste while echo is still off."""
    drained = 0
    while drained < _MAX_DRAIN:
        ready, _, _ = select.select([fd, awake], [], [], _PASTE_WAIT)
        if awake in ready or not ready:
            return
        chunk = os.read(fd, 4096)
        if not chunk:
            return
        drained += len(chunk)


async def _read_piped() -> str:
    """Reads piped input without blocking Ctrl-C on the event loop."""
    if platform.IS_WINDOWS:
        from . import console

        try:
            return _decode_secret(await console.piped(_MAX_VALUE + 3))
        except OSError as exc:
            raise HygProblem(words.ENV_NOTHING_ENTERED) from exc
    fd = sys.stdin.fileno()
    awake, wake = os.pipe()
    loop = asyncio.get_running_loop()
    done: asyncio.Future[bytes] = loop.create_future()

    def read_all() -> None:
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                ready, _, _ = select.select([fd, awake], [], [])
                if awake in ready:
                    return
                data = os.read(fd, min(4096, _MAX_VALUE + 3 - total))
                if not data:
                    _resolve(loop, done, b"".join(chunks), None)
                    return
                chunks.append(data)
                total += len(data)
                if total > _MAX_VALUE + 2:
                    _resolve(loop, done, b"".join(chunks), None)
                    return
        except BaseException as exc:
            _resolve(loop, done, None, exc)
        finally:
            with contextlib.suppress(OSError):
                os.close(awake)

    thread = threading.Thread(target=read_all, daemon=True)
    try:
        thread.start()
        try:
            raw = await done
        except OSError as exc:
            raise HygProblem(words.ENV_NOTHING_ENTERED) from exc
    finally:
        with contextlib.suppress(OSError):
            os.close(wake)
        if thread.is_alive():
            thread.join(timeout=0.5)
        elif thread.ident is None:
            with contextlib.suppress(OSError):
                os.close(awake)
    return _decode_secret(raw)


async def _read_secret_from_console(screen: Screen, prompt: str) -> str:
    from . import console

    def show(text: str) -> None:
        screen.err.write(text)
        screen.err.flush()

    try:
        raw = await console.secret(lambda: show(prompt), _MAX_VALUE + 2)
    except (EOFError, OSError) as exc:
        show("\n")
        raise HygProblem(words.ENV_NOTHING_ENTERED) from exc
    except asyncio.CancelledError:
        show("\n")
        raise
    if raw is None:
        raise HygProblem(words.ENV_NEEDS_TERMINAL)
    show("\n")
    return _decode_secret(raw)


async def _read_secret(screen: Screen, prompt: str) -> str:
    """Reads a secret from the terminal without echoing it, restoring the terminal in every case."""
    if platform.IS_WINDOWS:
        return await _read_secret_from_console(screen, prompt)
    fd = sys.stdin.fileno()
    try:
        if os.tcgetpgrp(fd) != os.getpgrp():
            raise HygProblem(words.ENV_NEEDS_TERMINAL)
        before = termios.tcgetattr(fd)
    except (OSError, termios.error) as exc:
        raise HygProblem(words.ENV_NEEDS_TERMINAL) from exc
    hidden = list(before)
    # Use non-canonical VMIN=0/VTIME=0 input so os.read never blocks and multi-line pastes arrive whole.
    hidden[3] = hidden[3] & ~(termios.ECHO | getattr(termios, "ECHONL", 0) | termios.ICANON)
    cc = list(before[6])
    cc[termios.VMIN] = 0
    cc[termios.VTIME] = 0
    hidden[6] = cc
    eof_byte = _cc_byte(before[6], termios.VEOF, 0x04)
    erase_byte = _cc_byte(before[6], termios.VERASE, 0x7F)
    kill_byte = _cc_byte(before[6], termios.VKILL, 0x15)
    awake, wake = os.pipe()
    loop = asyncio.get_running_loop()
    done: asyncio.Future[bytes] = loop.create_future()
    prompted = False

    def read_tty() -> None:
        buf = bytearray()
        saw_newline = False
        prev_cr = False
        try:
            while True:
                timeout = _PASTE_WAIT if saw_newline else None
                ready, _, _ = select.select([fd, awake], [], [], timeout)
                if awake in ready:
                    return
                if not ready:
                    _resolve(loop, done, bytes(buf), None)
                    return
                data = os.read(fd, 4096)
                if not data:
                    # Distinguish a closed PTY from a queue flushed by Ctrl-C.
                    again, _, _ = select.select([fd, awake], [], [], 0.02)
                    if awake in again:
                        return
                    if fd not in again:
                        continue
                    data = os.read(fd, 4096)
                    if not data:
                        if buf:
                            _resolve(loop, done, bytes(buf), None)
                        else:
                            _resolve(loop, done, None, EOFError())
                        return
                for byte in data:
                    if byte == eof_byte:
                        if buf:
                            _resolve(loop, done, bytes(buf), None)
                        else:
                            _resolve(loop, done, None, EOFError())
                        return
                    if byte == erase_byte or byte == 0x08:
                        prev_cr = False
                        if buf and buf[-1] != 0x0A:
                            while buf and (buf[-1] & 0xC0) == 0x80:
                                buf.pop()
                            if buf:
                                buf.pop()
                        continue
                    if byte == kill_byte:
                        prev_cr = False
                        while buf and buf[-1] != 0x0A:
                            buf.pop()
                        continue
                    if byte == 0x0D:
                        buf.append(0x0A)
                        saw_newline = True
                        prev_cr = True
                    elif byte == 0x0A:
                        if prev_cr:
                            prev_cr = False
                        else:
                            buf.append(0x0A)
                            saw_newline = True
                    else:
                        prev_cr = False
                        buf.append(byte)
                    if len(buf) > _MAX_VALUE + 2:
                        _drain_tty(fd, awake)
                        _resolve(loop, done, bytes(buf), None)
                        return
        except BaseException as exc:
            _resolve(loop, done, None, exc)
        finally:
            with contextlib.suppress(OSError):
                os.close(awake)

    thread = threading.Thread(target=read_tty, daemon=True)
    try:
        try:
            # Disable echo before showing the prompt so fast typing never appears on screen.
            termios.tcsetattr(fd, termios.TCSANOW, hidden)
            screen.err.write(prompt)
            screen.err.flush()
            prompted = True
            thread.start()
            try:
                raw = await done
            except (EOFError, OSError) as exc:
                raise HygProblem(words.ENV_NOTHING_ENTERED) from exc
        finally:
            with contextlib.suppress(OSError):
                os.close(wake)
            if thread.is_alive():
                thread.join(timeout=0.5)
            elif thread.ident is None:
                with contextlib.suppress(OSError):
                    os.close(awake)
    finally:
        # Flush unread bytes while echo is still off so nothing leaks to the shell.
        with contextlib.suppress(termios.error, OSError):
            termios.tcflush(fd, termios.TCIFLUSH)
        with contextlib.suppress(termios.error, OSError):
            termios.tcsetattr(fd, termios.TCSANOW, before)
        # Clear PENDIN that macOS sets on lflag when switching back to canonical mode.
        if before[3] & termios.ICANON and not (before[3] & getattr(termios, "PENDIN", 0)):
            with contextlib.suppress(termios.error, OSError):
                termios.tcflush(fd, termios.TCIFLUSH)
        if prompted:
            with contextlib.suppress(OSError):
                screen.err.write("\n")
                screen.err.flush()
    return _decode_secret(raw)


def _entry_notes(screen: Screen, entry: dict[str, Any]) -> str:
    parts: list[str] = []
    if entry.get("is_risky"):
        parts.append(screen.bad(words.ENV_RISKY))
    if entry.get("is_public"):
        parts.append(screen.bad(words.ENV_PUBLIC))
    dim_parts: list[str] = []
    if entry.get("is_twice"):
        dim_parts.append(words.ENV_TWICE)
    if entry.get("has_unseen"):
        dim_parts.append(words.ENV_UNSEEN)
    if differs := entry.get("differs_in"):
        dim_parts.append(words.env_differs(differs))
    if note := entry.get("note"):
        dim_parts.append(one_line(note, 60))
    if dim_parts:
        parts.append(screen.dim(", ".join(dim_parts)))
    return ", ".join(parts)


def _show_file(screen: Screen, file: dict[str, Any]) -> None:
    header = screen.bold(plain(file["path"], strict=True))
    flags: list[str] = []
    if file.get("is_in_git"):
        flags.append(screen.bad(words.ENV_IN_GIT))
    if not file.get("can_write") and not file.get("problem"):
        flags.append(screen.dim(words.ENV_READ_ONLY))
    if flags:
        header += f"  {', '.join(flags)}"
    screen.tell(header)
    if problem := file.get("problem"):
        screen.tell(f"  {screen.bad(plain(problem))}")
        return
    names = file.get("names") or []
    if not names:
        screen.tell(f"  {screen.dim(words.ENV_FILE_EMPTY)}")
    else:
        rows: list[tuple[str, str, str, str]] = []
        for entry in names:
            name = plain(entry["name"], strict=True)
            if entry.get("is_empty"):
                raw_shown, shown = words.ENV_EMPTY, screen.dim(words.ENV_EMPTY)
            elif entry.get("value") is not None:
                raw_shown = one_line(plain(entry["value"], strict=True), 60)
                shown = raw_shown
            else:
                raw_shown, shown = words.ENV_HIDDEN, screen.dim(words.ENV_HIDDEN)
            rows.append((name, raw_shown, shown, _entry_notes(screen, entry)))
        room = max(len(row[0]) for row in rows)
        wide = min(_MAX_VALUE_COLUMN, max(len(row[1]) for row in rows))
        for name, raw_shown, shown, notes in rows:
            if notes:
                pad = " " * max(2, wide - len(raw_shown) + 2)
                screen.tell(f"  {name:<{room}}  {shown}{pad}{notes}")
            else:
                screen.tell(f"  {name:<{room}}  {shown}")
    if odd := file.get("odd_lines"):
        screen.tell(f"  {screen.dim(words.env_odd_lines(odd))}")


def _show_missing(screen: Screen, missing: list[dict[str, Any]]) -> None:
    screen.tell(screen.bold(words.ENV_MISSING))
    room = max(len(plain(item["name"], strict=True)) for item in missing)
    for item in missing:
        name = plain(item["name"], strict=True)
        why = item["why"]
        parts: list[str] = []
        if why == "code":
            parts.append(words.env_missing_in_code(plain(item["path"], strict=True), int(item.get("line") or 0)))
        elif why == "example":
            parts.append(words.env_missing_in_example(plain(item["path"], strict=True)))
        elif item.get("from") == "project":
            parts.append(words.ENV_MISSING_IN_PROJECT)
        else:
            parts.append(words.ENV_MISSING_IN_COPY)
        if item.get("into") and item["into"] != ".env":
            parts.append(words.env_for_file(plain(item["into"], strict=True)))
        if note := item.get("note"):
            parts.append(one_line(note, 60))
        detail = screen.dim(", ".join(parts))
        if item.get("is_risky"):
            detail = f"{detail}, {screen.bad(words.ENV_RISKY)}" if detail else screen.bad(words.ENV_RISKY)
        screen.tell(f"  {screen.accent('○')} {name:<{room}}  {detail}")


def _warn_saved(screen: Screen, env_page: dict[str, Any] | None, path: str, name: str) -> None:
    if not isinstance(env_page, dict):
        return
    file = next((one for one in env_page.get("files") or [] if one["path"] == path), None)
    if file is None:
        return
    entry = next((one for one in file.get("names") or [] if one["name"] == name), None)
    if entry is None:
        return
    warnings = [
        text
        for flag, text in (("is_risky", words.ENV_RISKY), ("is_public", words.ENV_PUBLIC))
        if entry.get(flag)
    ]
    if warnings:
        screen.say(screen.bad(", ".join(warnings)))


async def _list_env(desk: Desk, place: dict[str, str]) -> int:
    page = await _fetch_env(desk, place, wait_for_search=True)
    files, missing = page.get("files") or [], page.get("missing") or []
    if not files and not missing:
        desk.screen.tell(words.ENV_NONE)
        return DONE
    for index, file in enumerate(files):
        if index:
            desk.screen.tell("")
        _show_file(desk.screen, file)
    if missing:
        if files:
            desk.screen.tell("")
        _show_missing(desk.screen, missing)
    return DONE


async def _set_env(desk: Desk, place: dict[str, str], rel: Path, name: str) -> int:
    page = await _fetch_env(desk, place)
    in_files = any(entry["name"] == name for one in page["files"] for entry in one["names"])
    in_missing = any(item["name"] == name for item in page["missing"])
    if not in_files and not in_missing and page.get("is_searching"):
        # Wait for the code scan so a missing name goes into the right subfolder's file.
        page = await _fetch_env(desk, place, wait_for_search=True)
    path = _target_file(page, name, rel)
    file = next((one for one in page["files"] if one["path"] == path), None)
    exists = file is not None and any(entry["name"] == name for entry in file["names"])
    if not exists and not may_be_new(name):
        raise HygProblem(texts.NOT_A_NAME_FOR_KEYS)
    if _is_piped():
        value = await _read_piped()
    elif sys.stdin is not None and not sys.stdin.closed and sys.stdin.isatty():
        desk.screen.status(None)
        value = await _read_secret(desk.screen, words.env_prompt(plain(name, strict=True)))
    else:
        raise HygProblem(words.ENV_NEEDS_TERMINAL)
    body = {"path": path, "set": {name: value}, "only_new": not exists}
    saved = await desk.mac.post("/api/env/save", body, params=place, limit=60)
    if name in (saved.get("would_change") or []):
        raise HygProblem(texts.SURE_CHANGED)
    also = len(saved.get("also_in") or [])
    desk.screen.tell(words.env_saved(plain(name, strict=True), plain(path, strict=True), also))
    _warn_saved(desk.screen, saved.get("env"), path, name)
    return DONE


async def _rm_env(desk: Desk, place: dict[str, str], rel: Path, name: str) -> int:
    page = await _fetch_env(desk, place)
    matches = [
        file["path"]
        for file in page.get("files") or []
        if any(entry["name"] == name for entry in file.get("names") or [])
    ]
    if not matches:
        raise HygProblem(words.env_not_found(plain(name, strict=True)))
    path = min(matches, key=lambda item: _path_rank(item, rel))
    saved = await desk.mac.post("/api/env/save", {"path": path, "remove": [name]}, params=place, limit=60)
    also = len(saved.get("also_in") or [])
    desk.screen.tell(words.env_removed(plain(name, strict=True), plain(path, strict=True), also))
    return DONE


async def env(desk: Desk) -> int:
    what: list[str] = list(desk.args.what)
    check_env_argv(what, parsed=True)
    place, rel = await _place(desk)
    if not what:
        return await _list_env(desk, place)
    if what[0] == "set":
        return await _set_env(desk, place, rel, what[1])
    if what[0] == "rm":
        return await _rm_env(desk, place, rel, what[1])
    raise HygProblem(words.ENV_USAGE)


def _open_files(folder: Path, names: list[str]) -> int:
    paths: list[str] = []
    for given in names:
        if not given:
            raise HygProblem(words.EDIT_EMPTY_PATH)
        shown = plain(given, strict=True)
        try:
            target = (folder / Path(given).expanduser()).resolve()
        except (OSError, RuntimeError) as exc:
            raise HygProblem(words.edit_not_file(shown)) from exc
        if not target.exists():
            raise HygProblem(words.edit_not_found(shown))
        if target.is_dir():
            raise HygProblem(words.edit_is_folder(shown))
        if not target.is_file():
            raise HygProblem(words.edit_not_file(shown))
        paths.append(str(target))
    open_app(*paths)
    return DONE


def edit(args: argparse.Namespace) -> int:
    """Opens files directly in Hypergravity without waiting for the helper."""
    raw_folder = getattr(args, "folder", None)
    if raw_folder is not None and not str(raw_folder):
        raise HygProblem(words.edit_folder_not_found('""'))
    shown = plain(str(raw_folder), strict=True) if raw_folder is not None else "."
    try:
        folder = Path(raw_folder or Path.cwd()).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise HygProblem(words.edit_folder_not_found(shown)) from exc
    if not folder.is_dir():
        raise HygProblem(words.edit_folder_not_found(plain(str(folder), strict=True)))
    return _open_files(folder, list(args.files))
