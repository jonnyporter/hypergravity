"""`hyg terminal`: list, open, attach to, or close shell tabs for a session."""

from __future__ import annotations

from .. import i18n

import argparse
import asyncio
import base64
import binascii
import contextlib
import json
import os
import re
import select
import shutil
import signal
import sys
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from .. import platform

if not platform.IS_WINDOWS:
    import termios
    import tty
else:
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

from ..platform.names import here
from . import words as hyg_words
from .commands import DONE, FAILED, Desk, reviews
from .mac import KEY_CHANGED, HygProblem
from .screen import Screen
from .words import count, plain, short_path

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_DEFAULT_COLS = 80
_DEFAULT_ROWS = 24
_MIN_COLS = 1
_MAX_COLS = 500
_MIN_ROWS = 1
_MAX_ROWS = 200
_MAX_TITLE = 200
_READ_BYTES = 4096
_SNAPSHOT_IDLE_SECONDS = 0.25
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    parser = add("terminal", terminal, on_session=True)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--new", action="store_true")
    parser.add_argument("--title")
    parser.add_argument("--id", dest="terminal_id")
    parser.add_argument("--close", dest="close_id")
    parser.add_argument("--keep-log", action="store_true")
    parser.add_argument("--json", action="store_true")


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL) from exc
        raise


def _check_args(args: argparse.Namespace) -> None:
    modes = sum(bool(flag) for flag in (args.list, args.new, args.terminal_id is not None, args.close_id is not None))
    if modes > 1:
        raise HygProblem(hyg_words.TERMINAL_USAGE)
    if args.keep_log and args.close_id is None:
        raise HygProblem(hyg_words.TERMINAL_USAGE)
    if args.title is not None:
        if not args.new:
            raise HygProblem(hyg_words.TERMINAL_USAGE)
        cleaned = args.title.strip()
        if not cleaned or len(cleaned) > _MAX_TITLE:
            raise HygProblem(hyg_words.TERMINAL_BAD_TITLE)
    if args.terminal_id is not None and not args.terminal_id.strip():
        raise HygProblem(hyg_words.TERMINAL_BAD_FLAG_ID)
    if args.close_id is not None and not args.close_id.strip():
        raise HygProblem(hyg_words.TERMINAL_BAD_FLAG_ID)


def _interactive_tty(desk: Desk) -> bool:
    if desk.keyboard is None:
        return False
    if sys.stdin is None or sys.stdin.closed or not sys.stdin.isatty():
        return False
    out = desk.screen.out
    return out is not None and not getattr(out, "closed", False) and out.isatty()


def _valid_terminal_id(terminal_id: str) -> bool:
    return bool(terminal_id) and terminal_id not in (".", "..") and _SAFE_ID.fullmatch(terminal_id) is not None


def _terminal_size() -> tuple[int, int]:
    size = shutil.get_terminal_size((_DEFAULT_COLS, _DEFAULT_ROWS))
    cols = max(_MIN_COLS, min(_MAX_COLS, size.columns))
    rows = max(_MIN_ROWS, min(_MAX_ROWS, size.lines))
    return cols, rows


def _is_running(item: dict[str, Any]) -> bool:
    return item.get("status") == "running" and not bool(item.get("is_history"))


def _exit_code_of(raw: Any) -> int:
    if raw is None:
        return DONE
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw if 0 <= raw <= 255 else FAILED
    return FAILED


def _find_terminal(items: list[dict[str, Any]], named: str) -> dict[str, Any]:
    wanted = named.strip()
    lower = wanted.lower()
    with_id = [item for item in items if isinstance(item.get("id"), str) and item["id"]]
    found = [item for item in with_id if item["id"] == wanted]
    if not found and len(lower) >= 3:
        found = [item for item in with_id if item["id"].lower().startswith(lower)]
    if not found:
        raise HygProblem(hyg_words.terminal_not_found(plain(wanted, strict=True)))
    if len(found) > 1:
        lines = "\n".join(
            f"  {plain(str(item['id']), strict=True)}  {plain(str(item.get('title') or ''), strict=True)}"
            for item in found[:8]
        )
        # words: draft
        raise HygProblem(i18n.t("hyg.terminal._find_terminal", "{value1} match. Specify one by its ID:\n{lines}", value1=count(len(found), 'terminal'), lines=lines))
    return found[0]


def _print_list(screen: Screen, items: list[dict[str, Any]]) -> None:
    if not items:
        screen.tell(hyg_words.TERMINAL_EMPTY)
        return
    titles = [plain(str(item.get("title") or item.get("id") or "shell"), strict=True) for item in items]
    room = max(len(title) for title in titles)
    for item, title in zip(items, titles, strict=True):
        running = _is_running(item)
        mark = screen.good("●") if running else screen.dim("○")
        parts: list[str] = [plain(str(item.get("id") or ""), strict=True)]
        if running:
            parts.append("running")
        else:
            raw_exit = item.get("exit_code")
            if isinstance(raw_exit, int) and not isinstance(raw_exit, bool):
                parts.append(i18n.t("hyg.terminal._print_list.1", "exited ({raw_exit})", raw_exit=raw_exit))
            else:
                parts.append("exited")
        port = item.get("port")
        if isinstance(port, int) and not isinstance(port, bool):
            parts.append(i18n.t("hyg.terminal._print_list", "port {port}", port=port))
        cwd = item.get("cwd")
        if isinstance(cwd, str) and cwd:
            parts.append(short_path(cwd))
        screen.tell(f"{mark} {title:<{room}}  {screen.dim(', '.join(p for p in parts if p))}")


def _decode_output(frame: dict[str, Any]) -> bytes | None:
    raw = frame.get("data")
    if not isinstance(raw, str):
        return None
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        return None


def _write_out(screen: Screen, data: bytes) -> None:
    if not data:
        return
    buf = getattr(screen.out, "buffer", None)
    if buf is not None:
        buf.write(data)
        buf.flush()
    else:
        screen.out.write(data.decode("utf-8", errors="replace"))
        screen.out.flush()


def _ws_status_code(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return code if isinstance(code, int) and not isinstance(code, bool) else None


def _ws_closed_problem(exc: ConnectionClosed) -> HygProblem:
    rcvd = getattr(exc, "rcvd", None)
    code = getattr(rcvd, "code", None)
    reason = plain(str(getattr(rcvd, "reason", "") or ""), strict=True)
    if code == 4403:
        return HygProblem(reason or hyg_words.TERMINAL_NOT_ALLOWED)
    if code == 4404:
        return HygProblem(hyg_words.TERMINAL_NOT_FOUND)
    if code == 4400:
        return HygProblem(hyg_words.TERMINAL_BAD_ID)
    return HygProblem(hyg_words.TERMINAL_DISCONNECTED)


async def _recv_json(ws: Any, *, timeout: float | None = None) -> dict[str, Any] | None:
    raw = await ws.recv() if timeout is None else await asyncio.wait_for(ws.recv(), timeout=timeout)
    if not isinstance(raw, str):
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


async def _drain_history(desk: Desk, ws: Any) -> int:
    while True:
        try:
            frame = await _recv_json(ws)
        except ConnectionClosed as exc:
            rcvd = getattr(exc, "rcvd", None)
            if getattr(rcvd, "code", None) == 1000:
                return DONE
            raise _ws_closed_problem(exc) from exc
        if frame is None:
            continue
        kind = frame.get("type")
        if kind == "output":
            if (chunk := _decode_output(frame)) is not None:
                _write_out(desk.screen, chunk)
        elif kind == "exit":
            return DONE
        elif kind == "error":
            message = plain(str(frame.get("message") or ""), strict=True)
            if message:
                raise HygProblem(message)


async def _drain_snapshot(desk: Desk, ws: Any) -> int:
    # A busy shell may never reach the idle timeout.
    remaining = 2 * 1024 * 1024
    deadline = asyncio.get_running_loop().time() + 3
    while remaining > 0 and asyncio.get_running_loop().time() < deadline:
        try:
            frame = await _recv_json(ws, timeout=_SNAPSHOT_IDLE_SECONDS)
        except TimeoutError:
            return DONE
        except ConnectionClosed as exc:
            rcvd = getattr(exc, "rcvd", None)
            if getattr(rcvd, "code", None) == 1000:
                return DONE
            raise _ws_closed_problem(exc) from exc
        if frame is None:
            continue
        kind = frame.get("type")
        if kind == "output":
            if (chunk := _decode_output(frame)) is not None:
                _write_out(desk.screen, chunk[:remaining])
                remaining -= len(chunk)
        elif kind == "exit":
            return _exit_code_of(frame.get("code"))
        elif kind == "error":
            message = plain(str(frame.get("message") or ""), strict=True)
            if message:
                raise HygProblem(message)
    return DONE


async def _safe_send(send_frame: Callable[[dict[str, Any]], Awaitable[None]], frame: dict[str, Any]) -> None:
    with contextlib.suppress(ConnectionClosed, WebSocketException, OSError):
        await send_frame(frame)


async def _show_output(desk: Desk, ws: Any) -> tuple[bool, int | None]:
    """Until the shell ends or the connection does. Gives which of them it was, and with what the shell ended."""
    async for raw in ws:
        if not isinstance(raw, str):
            continue
        try:
            frame = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(frame, dict):
            continue
        kind = frame.get("type")
        if kind == "output":
            if (chunk := _decode_output(frame)) is not None:
                _write_out(desk.screen, chunk)
        elif kind == "exit":
            raw_code = frame.get("code")
            return True, raw_code if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
        elif kind == "error":
            message = plain(str(frame.get("message") or ""), strict=True)
            if message:
                desk.screen.err.write(f"\r\n{message}\r\n")
                desk.screen.err.flush()
    return False, None


async def _attach_console(desk: Desk, ws: Any, *, cols: int, rows: int) -> int:
    """The same in the console of Windows."""
    from .console import Keys

    keys = Keys.open()
    if keys is None:
        return await _drain_snapshot(desk, ws)
    loop = asyncio.get_running_loop()
    # Everything goes one after the other, in the order in which it was typed.
    waiting: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def send(frame: dict[str, Any]) -> None:
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(waiting.put_nowait, frame)

    def on_resize() -> None:
        now_cols, now_rows = _terminal_size()
        send({"type": "resize", "cols": now_cols, "rows": now_rows})

    def read() -> None:
        with contextlib.suppress(EOFError, OSError):
            while typed := keys.read():
                send({"type": "input", "data": base64.b64encode(typed.encode("utf-8", "replace")).decode("ascii")})

    async def pump() -> None:
        while True:
            await ws.send(json.dumps(await waiting.get()))

    keys.on_resize = on_resize
    try:
        with keys.one_by_one(everything=True):
            send({"type": "resize", "cols": cols, "rows": rows})
            reading = loop.run_in_executor(None, read)
            showing, sending = asyncio.create_task(_show_output(desk, ws)), asyncio.create_task(pump())
            try:
                await asyncio.wait({showing, sending, reading}, return_when=asyncio.FIRST_COMPLETED)
                if sending.done() and (problem := sending.exception()):
                    raise problem
                saw_exit, code = showing.result() if showing.done() else (False, None)
                return _exit_code_of(code) if saw_exit else DONE
            finally:
                keys.stop()
                showing.cancel()
                sending.cancel()
                await asyncio.gather(showing, sending, reading, return_exceptions=True)
    finally:
        keys.close()


async def _attach_live(desk: Desk, ws: Any, *, cols: int, rows: int) -> int:
    if platform.IS_WINDOWS:
        return await _attach_console(desk, ws, cols=cols, rows=rows)
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    awake, wake = os.pipe()
    os.set_blocking(awake, False)
    os.set_blocking(wake, False)
    loop = asyncio.get_running_loop()
    send_lock = asyncio.Lock()
    active_reads: list[asyncio.Future[bytes]] = []
    resize_tasks: set[asyncio.Task[None]] = set()
    exit_code: int | None = None
    saw_exit = False

    async def send_frame(frame: dict[str, Any]) -> None:
        async with send_lock:
            await ws.send(json.dumps(frame))

    def on_resize() -> None:
        cur_cols, cur_rows = _terminal_size()
        task = loop.create_task(_safe_send(send_frame, {"type": "resize", "cols": cur_cols, "rows": cur_rows}))
        resize_tasks.add(task)
        task.add_done_callback(resize_tasks.discard)

    def read_stdin() -> bytes:
        while True:
            ready, _, _ = select.select([fd, awake], [], [])
            if awake in ready:
                return b""
            try:
                return os.read(fd, _READ_BYTES)
            except InterruptedError:
                continue
            except OSError:
                return b""

    async def pump_stdin() -> None:
        while True:
            fut = loop.run_in_executor(None, read_stdin)
            active_reads.append(fut)
            try:
                data = await asyncio.shield(fut)
            finally:
                if fut.done() and fut in active_reads:
                    active_reads.remove(fut)
            if not data:
                return
            await send_frame({"type": "input", "data": base64.b64encode(data).decode("ascii")})

    async def pump_ws() -> None:
        nonlocal exit_code, saw_exit
        saw_exit, exit_code = await _show_output(desk, ws)

    tty.setraw(fd, termios.TCSANOW)
    with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
        loop.add_signal_handler(signal.SIGWINCH, on_resize)
    try:
        await send_frame({"type": "resize", "cols": cols, "rows": rows})
        ws_task = asyncio.create_task(pump_ws())
        in_task = asyncio.create_task(pump_stdin())
        try:
            done, pending = await asyncio.wait({ws_task, in_task}, return_when=asyncio.FIRST_COMPLETED)
            with contextlib.suppress(OSError):
                os.write(wake, b"\x01")
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                exc = task.exception()
                if exc is not None:
                    raise exc
        except BaseException:
            with contextlib.suppress(OSError):
                os.write(wake, b"\x01")
            ws_task.cancel()
            in_task.cancel()
            await asyncio.gather(ws_task, in_task, return_exceptions=True)
            raise
    finally:
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.remove_signal_handler(signal.SIGWINCH)
        with contextlib.suppress(OSError):
            os.write(wake, b"\x01")
        with contextlib.suppress(OSError, termios.error):
            termios.tcsetattr(fd, termios.TCSANOW, before)
        # Clear PENDIN that macOS sets on lflag when switching back to canonical mode.
        if before[3] & termios.ICANON and not (before[3] & getattr(termios, "PENDIN", 0)):
            with contextlib.suppress(termios.error, OSError):
                termios.tcflush(fd, termios.TCIFLUSH)
        for task in list(resize_tasks):
            task.cancel()
        try:
            if resize_tasks:
                await asyncio.gather(*resize_tasks, return_exceptions=True)
            if active_reads:
                await asyncio.gather(*active_reads, return_exceptions=True)
        finally:
            # Only close pipe fds after every executor read has exited.
            if all(fut.done() for fut in active_reads):
                with contextlib.suppress(OSError):
                    os.close(awake)
                with contextlib.suppress(OSError):
                    os.close(wake)

    return _exit_code_of(exit_code) if saw_exit else DONE


async def _ws_403_problem(desk: Desk, session_id: str, terminal_id: str) -> HygProblem:
    """Distinguishes pre-accept 4400/4404 WS closes (reported as HTTP 403 by ASGI) from access denial."""
    if not _valid_terminal_id(terminal_id):
        return HygProblem(hyg_words.TERMINAL_BAD_ID)
    items = await _list_terminals(desk, session_id)
    if all(item.get("id") != terminal_id for item in items):
        return HygProblem(hyg_words.TERMINAL_NOT_FOUND)
    return HygProblem(hyg_words.TERMINAL_NOT_ALLOWED)


async def _attach(desk: Desk, session_id: str, terminal_id: str) -> int:
    cols, rows = _terminal_size()
    is_tty = _interactive_tty(desk)
    try:
        async with desk.mac.terminal(terminal_id) as ws:
            first = await _recv_json(ws)
            if first is None:
                raise HygProblem(hyg_words.TERMINAL_DISCONNECTED)
            if first.get("type") == "error":
                message = plain(str(first.get("message") or ""), strict=True)
                raise HygProblem(message or hyg_words.TERMINAL_DISCONNECTED)
            if first.get("type") != "ready":
                raise HygProblem(hyg_words.TERMINAL_DISCONNECTED)
            if bool(first.get("is_history")):
                desk.screen.say(desk.screen.dim(hyg_words.TERMINAL_PREVIOUS))
                return await _drain_history(desk, ws)
            if not is_tty:
                return await _drain_snapshot(desk, ws)
            return await _attach_live(desk, ws, cols=cols, rows=rows)
    except InvalidStatus as exc:
        status = _ws_status_code(exc)
        if status == 401:
            raise HygProblem(KEY_CHANGED) from exc
        if status == 403:
            raise await _ws_403_problem(desk, session_id, terminal_id) from exc
        if status == 404:
            raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL) from exc
        raise HygProblem(hyg_words.TERMINAL_DISCONNECTED) from exc
    except ConnectionClosed as exc:
        raise _ws_closed_problem(exc) from exc
    except BrokenPipeError:
        raise
    except (WebSocketException, OSError) as exc:
        raise HygProblem(hyg_words.TERMINAL_DISCONNECTED) from exc


async def _create_terminal(desk: Desk, session_id: str) -> dict[str, Any]:
    cols, rows = _terminal_size()
    body: dict[str, Any] = {"session_id": session_id, "cols": cols, "rows": rows}
    if desk.args.title is not None:
        body["title"] = desk.args.title.strip()
    created = await _request(desk.mac.post("/api/terminals", body, limit=60))
    if not isinstance(created, dict) or not isinstance(created.get("id"), str):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
    return created


async def _list_terminals(desk: Desk, session_id: str) -> list[dict[str, Any]]:
    found = await _request(desk.mac.get("/api/terminals", params={"session": session_id}, limit=60))
    if not isinstance(found, dict) or not isinstance(found.get("terminals"), list):
        raise HygProblem(hyg_words.UPDATE_FOR_TERMINAL)
    return [item for item in found["terminals"] if isinstance(item, dict)]


async def terminal(desk: Desk) -> int:
    """Lists, creates, attaches to, or closes terminals for a session."""
    args = desk.args
    _check_args(args)
    session = await desk.session()
    session_id = str(session["id"])

    if args.close_id is not None:
        items = await _list_terminals(desk, session_id)
        target = _find_terminal(items, args.close_id)
        target_id = str(target["id"])
        if _is_running(target):
            if desk.keyboard is None and not reviews(desk):
                raise HygProblem(hyg_words.NEEDS_CONFIRMATION)
            title = plain(str(target.get("title") or target_id), strict=True)
            desk.screen.say(desk.screen.dim(f"{title} ({plain(target_id, strict=True)})"), "asked")
            if not await desk.review(hyg_words.TERMINAL_END_ASK):
                desk.screen.say(desk.screen.dim(hyg_words.NOTHING_CHANGED))
                return FAILED
        keep = "true" if args.keep_log else "false"
        result = await _request(desk.mac.delete(f"/api/terminals/{quote(target_id, safe='')}?keep_log={keep}"))
        if args.json:
            desk.screen.tell(json.dumps(result if isinstance(result, dict) else {"deleted": True, "id": target_id}, ensure_ascii=False))
        else:
            desk.screen.tell(hyg_words.terminal_closed(plain(target_id, strict=True)))
        return DONE

    if args.new:
        created = await _create_terminal(desk, session_id)
        if args.json:
            desk.screen.tell(json.dumps(created, ensure_ascii=False))
            return DONE
        if not _interactive_tty(desk):
            _print_list(desk.screen, [created])
            return DONE
        return await _attach(desk, session_id, str(created["id"]))

    items = await _list_terminals(desk, session_id)
    if args.terminal_id is not None:
        target = _find_terminal(items, args.terminal_id)
        if args.json:
            desk.screen.tell(json.dumps(target, ensure_ascii=False))
            return DONE
        return await _attach(desk, session_id, str(target["id"]))

    if args.list or args.json or not _interactive_tty(desk):
        if args.json:
            desk.screen.tell(json.dumps({"terminals": items}, ensure_ascii=False))
        else:
            _print_list(desk.screen, items)
        return DONE

    running = [item for item in items if _is_running(item) and isinstance(item.get("id"), str)]
    if running:
        chosen = max(running, key=lambda item: (str(item.get("updated_at") or ""), str(item.get("created_at") or "")))
        return await _attach(desk, session_id, str(chosen["id"]))
    created = await _create_terminal(desk, session_id)
    return await _attach(desk, session_id, str(created["id"]))
