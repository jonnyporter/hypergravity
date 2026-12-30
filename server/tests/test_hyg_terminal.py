"""Tests for `Mac.terminal`, `hyg terminal`, `hyg actions`, `hyg setup`, and `hyg space`."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import shlex
import signal
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.frames import Close
from websockets.http11 import Response as WsResponse

from hypergravity_server.hyg import __main__ as hyg_main
from hypergravity_server.hyg import actions, mac as mac_mod, setup, space, terminal
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen

if sys.platform != "win32":
    import pty
    import termios

MAIN_PATH = Path(__file__).resolve().parents[1] / "hypergravity_server" / "hyg" / "__main__.py"


class _FakeKeyboard:
    def __init__(self, keys: list[str] | None = None) -> None:
        self._keys = list(keys or ())
        self.prompts: list[str] = []

    async def key(self, allowed: str) -> str:
        self.prompts.append(allowed)
        if not self._keys:
            raise EOFError
        pressed = self._keys.pop(0)
        assert pressed in allowed, f"{pressed!r} not in {allowed!r}"
        return pressed


class _FakeWS:
    def __init__(
        self,
        incoming: list[dict[str, Any] | Exception],
        *,
        on_send: Any = None,
    ) -> None:
        self._queue: asyncio.Queue[dict[str, Any] | Exception] = asyncio.Queue()
        for item in incoming:
            self._queue.put_nowait(item)
        self.sent: list[dict[str, Any]] = []
        self._on_send = on_send

    async def __aenter__(self) -> _FakeWS:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def recv(self) -> str:
        item = await self._queue.get()
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)

    async def send(self, raw: str) -> None:
        payload = json.loads(raw)
        self.sent.append(payload)
        if self._on_send is not None:
            reply = self._on_send(payload)
            if reply is not None:
                self._queue.put_nowait(reply)

    def __aiter__(self) -> _FakeWS:
        return self

    async def __anext__(self) -> str:
        if self._queue.empty():
            raise StopAsyncIteration
        item = await self._queue.get()
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)


class _AsyncFakeWS(_FakeWS):
    """Streaming fake WebSocket that waits until frames arrive or close is signaled."""

    async def __anext__(self) -> str:
        item = await self._queue.get()
        if isinstance(item, Exception):
            raise item
        if item.get("_eof"):
            raise StopAsyncIteration
        return json.dumps(item)

    def push(self, item: dict[str, Any] | Exception) -> None:
        self._queue.put_nowait(item)


class _FakeConnectError:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def __aenter__(self) -> Any:
        raise self._exc

    async def __aexit__(self, *_: object) -> None:
        return None


class _FakeMac:
    def __init__(
        self,
        handler: Any,
        *,
        sockets: dict[str, Any] | None = None,
    ) -> None:
        self._handler = handler
        self._sockets = sockets or {}
        self.calls: list[tuple[str, str, Any]] = []
        self.ws_calls: list[str] = []

    async def get(self, path: str, **more: Any) -> Any:
        return self._call("GET", path, more.get("params"))

    async def post(self, path: str, body: dict[str, Any] | None = None, **more: Any) -> Any:
        return self._call("POST", path, body)

    async def delete(self, path: str) -> Any:
        return self._call("DELETE", path, None)

    def _call(self, method: str, path: str, payload: Any) -> Any:
        self.calls.append((method, path, payload))
        result = self._handler(method, path, payload)
        if isinstance(result, Exception):
            raise result
        return result

    def terminal(self, terminal_id: str) -> Any:
        self.ws_calls.append(terminal_id)
        return self._sockets[terminal_id]


def _desk(
    mac: Any,
    argv: list[str],
    *,
    keyboard: _FakeKeyboard | None = None,
) -> tuple[Desk, io.StringIO, io.StringIO, Any]:
    _, args, action = read(argv)
    out, err = io.StringIO(), io.StringIO()
    return Desk(mac, Screen(out=out, err=err), keyboard, args), out, err, action  # type: ignore[arg-type]


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _session(sid: str = "s1", folder: str = "/work/harbor-api", copy_of: str | None = None) -> dict[str, Any]:
    return {
        "id": sid,
        "title": "Rate limits",
        "workspace_path": folder,
        "copy_of": copy_of,
        "updated_at": "2026-12-26T12:00:00Z",
    }


def _old_helper() -> HygProblem:
    return HygProblem("Update Hypergravity on your Mac to use this command.")


def _tty_stdin(fd: int) -> Any:
    return SimpleNamespace(
        closed=False,
        isatty=lambda: True,
        fileno=lambda: fd,
    )


class _TtyStringIO(io.StringIO):
    def isatty(self) -> bool:
        return True


class _BrokenPipeStringIO(io.StringIO):
    def write(self, s: str) -> int:
        raise BrokenPipeError("broken pipe")


# --- wiring, help, and Mac.terminal ---


def test_help_and_main_wiring() -> None:
    source = MAIN_PATH.read_text(encoding="utf-8")
    for line in (
        "    terminal.add_parser(add)",
        "    actions.add_parser(add)",
        "    setup.add_parser(add)",
        "    space.add_parser(add)",
    ):
        assert source.count(line) == 1, line

    for cmd in ("hyg terminal", "hyg actions", "hyg setup", "hyg space"):
        assert cmd in HELP
    for line in HELP.splitlines():
        assert len(line) <= 80, line

    assert read(["terminal", "--list"])[2] is terminal.terminal
    assert read(["actions", "run", "Dev"])[2] is actions.actions
    assert read(["setup", "--retry"])[2] is setup.setup
    assert read(["space", "--clear"])[2] is space.space


def test_mac_terminal_builds_websocket_url_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    def fake_connect(url: str, **kwargs: Any) -> str:
        captured.append((url, kwargs))
        return "conn"

    monkeypatch.setattr(mac_mod, "connect", fake_connect)
    client = httpx.AsyncClient(base_url="http://127.0.0.1:8765")
    mac = Mac("http://127.0.0.1:8765", "tok-123", client=client)

    assert mac.terminal("term-1") == "conn"
    assert mac.terminal("a/b c") == "conn"
    assert captured[0][0] == "ws://127.0.0.1:8765/ws/terminal/term-1"
    assert captured[0][1] == {
        "additional_headers": {"Authorization": "Bearer tok-123", "Accept-Language": "en", "X-Hypergravity-Sure": "1"},
        "proxy": None,
        "max_size": None,
        "open_timeout": 10,
    }
    assert captured[1][0] == "ws://127.0.0.1:8765/ws/terminal/a%2Fb%20c"
    asyncio.run(mac._http.aclose())


# --- hyg terminal ---


async def test_terminal_list_new_close_and_validation(tmp_path: Path) -> None:
    sess = _session(folder=str(tmp_path))
    live_item = {
        "id": "term_aaa111",
        "session_id": "s1",
        "cwd": str(tmp_path),
        "title": "dev\x1b[31m\u202e",
        "status": "running",
        "exit_code": None,
        "port": 5173,
        "is_history": False,
        "created_at": "2026-12-26T10:00:00Z",
        "updated_at": "2026-12-26T10:01:00Z",
    }
    hist_item = {
        "id": "term_bbb222",
        "session_id": "s1",
        "cwd": str(tmp_path),
        "title": "tests",
        "status": "exited",
        "exit_code": 7,
        "port": None,
        "is_history": True,
        "created_at": "2026-12-26T09:00:00Z",
        "updated_at": "2026-12-26T09:05:00Z",
    }

    def handler(method: str, path: str, payload: Any) -> Any:
        if method == "GET" and path == "/api/sessions":
            return {"sessions": [sess]}
        if method == "GET" and path == "/api/terminals":
            return {"terminals": [live_item, hist_item]}
        if method == "POST" and path == "/api/terminals":
            return {**live_item, "id": "term_new333", "title": payload.get("title") or "shell"}
        if method == "DELETE" and path.startswith("/api/terminals/"):
            return {"deleted": True, "id": path.split("/")[-1].split("?")[0], "keep_log": "keep_log=true" in path}
        raise AssertionError(f"unexpected {method} {path}")

    # Empty list text and JSON.
    empty_mac = _FakeMac(lambda m, p, _d: {"sessions": [sess]} if p == "/api/sessions" else {"terminals": []})
    desk, out, _, action = _desk(empty_mac, ["terminal", "--list", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert out.getvalue().strip() == hyg_words.TERMINAL_EMPTY

    desk, out, _, action = _desk(empty_mac, ["terminal", "--json", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert json.loads(out.getvalue()) == {"terminals": []}

    # List escapes terminal/bidi characters and displays port + exit code.
    mac = _FakeMac(handler)
    desk, out, _, action = _desk(mac, ["terminal", "--list", "-C", str(tmp_path)])
    assert await action(desk) == 0
    listed = out.getvalue()
    assert "\x1b" not in listed and "\u202e" not in listed and "\\u202e" in listed
    assert "port 5173" in listed and "exited (7)" in listed

    # --new --title in non-TTY creates tab without opening WS.
    desk, out, _, action = _desk(mac, ["terminal", "--new", "--title", "Build", "--json", "-C", str(tmp_path)])
    assert await action(desk) == 0
    created = json.loads(out.getvalue())
    assert created["id"] == "term_new333" and created["title"] == "Build"
    assert mac.ws_calls == []

    # 409 cap error surfaces cleanly.
    cap_msg = "At most 12 terminals can run in one session. Close one first."
    cap_mac = _FakeMac(lambda m, p, _d: {"sessions": [sess]} if p == "/api/sessions" else HygProblem(cap_msg))
    desk, _, _, action = _desk(cap_mac, ["terminal", "--new", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=cap_msg):
        await action(desk)

    # --close on running tab requires TTY confirmation.
    no_tty_mac = _FakeMac(handler)
    desk, _, _, action = _desk(no_tty_mac, ["terminal", "--close", "term_aaa", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.NEEDS_CONFIRMATION):
        await action(desk)
    assert all(m != "DELETE" for m, _, _ in no_tty_mac.calls)

    # Declined confirmation keeps the shell running.
    decline_mac = _FakeMac(handler)
    desk, _, err, action = _desk(
        decline_mac,
        ["terminal", "--close", "term_aaa", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["n"]),
    )
    assert await action(desk) == 1
    assert hyg_words.TERMINAL_END_ASK in err.getvalue()
    assert all(m != "DELETE" for m, _, _ in decline_mac.calls)

    # Confirmed close passes keep_log=true when requested.
    confirm_mac = _FakeMac(handler)
    desk, out, _, action = _desk(
        confirm_mac,
        ["terminal", "--close", "term_aaa", "--keep-log", "--json", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert await action(desk) == 0
    assert json.loads(out.getvalue()) == {"deleted": True, "id": "term_aaa111", "keep_log": True}
    assert ("DELETE", "/api/terminals/term_aaa111?keep_log=true", None) in confirm_mac.calls

    # Closing an exited history tab needs no TTY prompt.
    hist_close_mac = _FakeMac(handler)
    desk, out, _, action = _desk(hist_close_mac, ["terminal", "--close", "term_bbb", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert ("DELETE", "/api/terminals/term_bbb222?keep_log=false", None) in hist_close_mac.calls
    assert hyg_words.terminal_closed("term_bbb222") in out.getvalue()

    # Ambiguous prefix, missing ID, conflicting flags, and older helper 404.
    dup_mac = _FakeMac(
        lambda m, p, _d: {"sessions": [sess]}
        if p == "/api/sessions"
        else {"terminals": [live_item, {**hist_item, "id": "term_aab999"}]}
    )
    desk, _, _, action = _desk(dup_mac, ["terminal", "--id", "term_aa", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match="term_aaa111"):
        await action(desk)

    for bad_argv in (
        ["terminal", "--list", "--new"],
        ["terminal", "--keep-log"],
        ["terminal", "--title", "hi"],
        ["terminal", "--new", "--title", "   "],
        ["terminal", "--id", ""],
    ):
        desk, _, _, action = _desk(mac, [*bad_argv, "-C", str(tmp_path)])
        with pytest.raises(HygProblem):
            await action(desk)

    old_mac = _FakeMac(lambda m, p, _d: {"sessions": [sess]} if p == "/api/sessions" else _old_helper())
    desk, _, _, action = _desk(old_mac, ["terminal", "--list", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.UPDATE_FOR_TERMINAL):
        await action(desk)


async def test_terminal_history_snapshot_and_ws_errors(tmp_path: Path) -> None:
    sess = _session(folder=str(tmp_path))
    hist_item = {"id": "term_hist", "session_id": "s1", "cwd": str(tmp_path), "title": "old", "status": "exited", "is_history": True}
    live_item = {"id": "term_live", "session_id": "s1", "cwd": str(tmp_path), "title": "sh", "status": "running", "is_history": False}

    def handler(_m: str, path: str, _d: Any) -> Any:
        if path == "/api/sessions":
            return {"sessions": [sess]}
        return {"terminals": [hist_item, live_item]}

    hist_ws = _FakeWS([
        {"type": "ready", "is_history": True},
        {"type": "output", "data": _b64("hello ")},
        {"type": "output", "data": _b64("history\n")},
        {"type": "exit", "code": 7},
    ])
    live_ws = _FakeWS([
        {"type": "ready", "is_history": False},
        {"type": "output", "data": _b64("snap\n")},
        {"type": "exit", "code": 3},
    ])
    mac = _FakeMac(handler, sockets={"term_hist": hist_ws, "term_live": live_ws})

    desk, out, err, action = _desk(mac, ["terminal", "--id", "term_hist", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert out.getvalue() == "hello history\n"
    assert hyg_words.TERMINAL_PREVIOUS in err.getvalue()

    # Live non-TTY snapshot drains output and honors exit frame code.
    desk, out, _, action = _desk(mac, ["terminal", "--id", "term_live", "-C", str(tmp_path)])
    assert await action(desk) == 3
    assert out.getvalue() == "snap\n"

    # A busy shell never gives the pipe an idle interval.
    chunk = {"type": "output", "data": _b64("x" * 65536)}
    stream = _FakeWS([{"type": "ready", "is_history": False}, *([chunk] * 40)])
    busy = _FakeMac(handler, sockets={"term_live": stream})
    desk, out, _, action = _desk(busy, ["terminal", "--id", "term_live", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert len(out.getvalue()) == 2 * 1024 * 1024

    # WebSocket refusal codes and pre-accept HTTP 403/401/404 map to plain errors.
    for fake_conn, expected in (
        (_FakeConnectError(InvalidStatus(WsResponse(401, "Unauthorized", Headers()))), mac_mod.KEY_CHANGED),
        (_FakeConnectError(InvalidStatus(WsResponse(403, "Forbidden", Headers()))), hyg_words.TERMINAL_NOT_ALLOWED),
        (_FakeConnectError(InvalidStatus(WsResponse(404, "Not Found", Headers()))), hyg_words.UPDATE_FOR_TERMINAL),
        (_FakeWS([ConnectionClosedError(Close(4403, "off"), None)]), "off"),
        (_FakeWS([ConnectionClosedError(Close(4404, ""), None)]), hyg_words.TERMINAL_NOT_FOUND),
        (_FakeWS([ConnectionClosedError(Close(4400, ""), None)]), hyg_words.TERMINAL_BAD_ID),
    ):
        err_mac = _FakeMac(handler, sockets={"term_hist": fake_conn})
        desk, _, _, action = _desk(err_mac, ["terminal", "--id", "term_hist", "-C", str(tmp_path)])
        with pytest.raises(HygProblem, match=re.escape(expected)):
            await action(desk)

    # Pre-accept HTTP 403 distinguishes deleted tabs and invalid IDs from denied terminal access.
    list_calls = 0

    def deleted_after_list(_m: str, path: str, _d: Any) -> Any:
        nonlocal list_calls
        if path == "/api/sessions":
            return {"sessions": [sess]}
        list_calls += 1
        return {"terminals": [hist_item]} if list_calls == 1 else {"terminals": []}

    deleted_mac = _FakeMac(
        deleted_after_list,
        sockets={"term_hist": _FakeConnectError(InvalidStatus(WsResponse(403, "Forbidden", Headers())))},
    )
    desk, _, _, action = _desk(deleted_mac, ["terminal", "--id", "term_hist", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=re.escape(hyg_words.TERMINAL_NOT_FOUND)):
        await action(desk)

    list_calls = 0

    def denied_on_recheck(_m: str, path: str, _d: Any) -> Any:
        nonlocal list_calls
        if path == "/api/sessions":
            return {"sessions": [sess]}
        list_calls += 1
        return {"terminals": [hist_item]} if list_calls == 1 else HygProblem(hyg_words.TERMINAL_NOT_ALLOWED)

    denied_mac = _FakeMac(
        denied_on_recheck,
        sockets={"term_hist": _FakeConnectError(InvalidStatus(WsResponse(403, "Forbidden", Headers())))},
    )
    desk, _, _, action = _desk(denied_mac, ["terminal", "--id", "term_hist", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=re.escape(hyg_words.TERMINAL_NOT_ALLOWED)):
        await action(desk)

    bad_id_mac = _FakeMac(
        handler,
        sockets={"bad/id": _FakeConnectError(InvalidStatus(WsResponse(403, "Forbidden", Headers())))},
    )
    desk, _, _, action = _desk(bad_id_mac, ["terminal", "--list", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=re.escape(hyg_words.TERMINAL_BAD_ID)):
        await terminal._attach(desk, "s1", "bad/id")

    # BrokenPipeError from stdout propagates so __main__ exits 141 instead of reporting a disconnect.
    for target_id, frames in (
        ("term_hist", [{"type": "ready", "is_history": True}, {"type": "output", "data": _b64("data\n")}]),
        ("term_live", [{"type": "ready", "is_history": False}, {"type": "output", "data": _b64("data\n")}]),
    ):
        pipe_mac = _FakeMac(handler, sockets={target_id: _FakeWS(frames)})
        _, args, action = read(["terminal", "--id", target_id, "-C", str(tmp_path)])
        pipe_desk = Desk(pipe_mac, Screen(out=_BrokenPipeStringIO(), err=io.StringIO()), None, args)  # type: ignore[arg-type]
        with pytest.raises(BrokenPipeError):
            await action(pipe_desk)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no terminal files: test_hyg_console.py has its console")
async def test_terminal_attach_live_raw_pty_and_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    master_fd, slave_fd = pty.openpty()
    try:
        before = termios.tcgetattr(slave_fd)
        monkeypatch.setattr(terminal.sys, "stdin", _tty_stdin(slave_fd))

        resized = asyncio.Event()

        def on_send(payload: dict[str, Any]) -> dict[str, Any] | None:
            if payload["type"] == "resize":
                resized.set()
            elif payload["type"] == "input":
                data = base64.b64decode(payload["data"])
                ws.push({"type": "output", "data": _b64(f"echo:{data.decode()}")})
                ws.push({"type": "exit", "code": 5})
            return None

        ws = _AsyncFakeWS([], on_send=on_send)
        sess = _session(folder=str(tmp_path))
        live_item = {"id": "term_pty", "session_id": "s1", "cwd": str(tmp_path), "title": "sh", "status": "running", "is_history": False}
        ws.push({"type": "ready", "is_history": False})

        def handler(_m: str, path: str, _d: Any) -> Any:
            return {"sessions": [sess]} if path == "/api/sessions" else {"terminals": [live_item]}

        mac = _FakeMac(handler, sockets={"term_pty": ws})
        _, args, action = read(["terminal", "-C", str(tmp_path)])
        out = _TtyStringIO()
        desk = Desk(mac, Screen(out=out, err=io.StringIO()), _FakeKeyboard(), args)  # type: ignore[arg-type]

        async def _feed_stdin() -> None:
            await resized.wait()
            os.write(master_fd, b"hi")

        feeder = asyncio.create_task(_feed_stdin())
        exit_code = await asyncio.wait_for(action(desk), timeout=5.0)
        await feeder

        assert exit_code == 5
        assert out.getvalue() == "echo:hi"
        assert ws.sent[0]["type"] == "resize"
        assert ws.sent[1] == {"type": "input", "data": _b64("hi")}
        assert termios.tcgetattr(slave_fd) == before
    finally:
        os.close(master_fd)
        os.close(slave_fd)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no terminal files: test_hyg_console.py has its console")
async def test_terminal_piped_stdout_avoids_raw_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    master_fd, slave_fd = pty.openpty()
    try:
        before = termios.tcgetattr(slave_fd)
        monkeypatch.setattr(terminal.sys, "stdin", _tty_stdin(slave_fd))
        sess = _session(folder=str(tmp_path))
        live_item = {"id": "term_live", "session_id": "s1", "cwd": str(tmp_path), "title": "sh", "status": "running", "is_history": False}

        def handler(method: str, path: str, _d: Any) -> Any:
            if path == "/api/sessions":
                return {"sessions": [sess]}
            if method == "POST" and path == "/api/terminals":
                return {**live_item, "id": "term_created", "title": "shell"}
            return {"terminals": [live_item]}

        snap_ws = _FakeWS([
            {"type": "ready", "is_history": False},
            {"type": "output", "data": _b64("snap\n")},
        ])
        mac = _FakeMac(handler, sockets={"term_live": snap_ws})

        # Default command lists instead of opening raw mode when stdout is piped.
        desk, out, _, action = _desk(mac, ["terminal", "-C", str(tmp_path)], keyboard=_FakeKeyboard())
        assert await action(desk) == 0
        assert "term_live" in out.getvalue()
        assert mac.ws_calls == []
        assert termios.tcgetattr(slave_fd) == before

        # --new prints the created row without opening a WebSocket when stdout is piped.
        desk, out, _, action = _desk(mac, ["terminal", "--new", "-C", str(tmp_path)], keyboard=_FakeKeyboard())
        assert await action(desk) == 0
        assert "term_created" in out.getvalue()
        assert mac.ws_calls == []
        assert termios.tcgetattr(slave_fd) == before

        # --id <live> drains a snapshot without sending resize or altering termios.
        desk, out, _, action = _desk(mac, ["terminal", "--id", "term_live", "-C", str(tmp_path)], keyboard=_FakeKeyboard())
        assert await action(desk) == 0
        assert out.getvalue() == "snap\n"
        assert snap_ws.sent == []
        assert termios.tcgetattr(slave_fd) == before
    finally:
        os.close(master_fd)
        os.close(slave_fd)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no terminal files: test_hyg_console.py has its console")
async def test_terminal_attach_cancel_during_finally_restores_termios(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    master_fd, slave_fd = pty.openpty()
    hold_cleanup = asyncio.Event()
    try:
        before = termios.tcgetattr(slave_fd)
        monkeypatch.setattr(terminal.sys, "stdin", _tty_stdin(slave_fd))
        first_resize = asyncio.Event()
        second_resize_started = asyncio.Event()
        resize_cancelling = asyncio.Event()
        send_count = 0

        class _SlowResizeWS(_AsyncFakeWS):
            async def send(self, raw: str) -> None:
                nonlocal send_count
                payload = json.loads(raw)
                self.sent.append(payload)
                if payload["type"] == "resize":
                    send_count += 1
                    if send_count == 1:
                        first_resize.set()
                        return
                    second_resize_started.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        resize_cancelling.set()
                        await hold_cleanup.wait()
                        raise

        ws = _SlowResizeWS([])
        _, args, _ = read(["terminal", "-C", str(tmp_path)])
        desk = Desk(_FakeMac(lambda *_: {}), Screen(out=_TtyStringIO(), err=io.StringIO()), _FakeKeyboard(), args)  # type: ignore[arg-type]

        attach_task = asyncio.create_task(terminal._attach_live(desk, ws, cols=80, rows=24))
        await asyncio.wait_for(first_resize.wait(), timeout=5.0)
        assert termios.tcgetattr(slave_fd) != before

        os.kill(os.getpid(), signal.SIGWINCH)
        await asyncio.wait_for(second_resize_started.wait(), timeout=5.0)

        # First cancel enters finally and waits on resize_tasks; termios must already be restored.
        attach_task.cancel()
        await asyncio.wait_for(resize_cancelling.wait(), timeout=5.0)
        assert termios.tcgetattr(slave_fd) == before

        # Second cancel interrupts finally while awaiting resize_tasks; termios stays restored.
        attach_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(attach_task, timeout=5.0)
        assert termios.tcgetattr(slave_fd) == before
    finally:
        hold_cleanup.set()
        await asyncio.sleep(0)
        os.close(master_fd)
        os.close(slave_fd)


# --- hyg actions ---


async def test_actions_list_trust_confirmation_and_exit_codes(tmp_path: Path) -> None:
    trusted = {
        "id": "dev",
        "name": "Dev",
        "command": "pnpm dev",
        "source": "t3.json",
        "trusted": True,
        "trust_hash": "hash-dev",
        "preview_url": "http://localhost:5173",
        "running": {"pid": 48210, "started_at": "2026-12-26T01:40:12Z", "ports": [5173], "seconds": 120},
    }
    untrusted = {
        "id": "test",
        "name": "Test\u202e",
        "command": "pytest\x1b[31m -q",
        "source": "t3.json",
        "trusted": False,
        "trust_hash": "hash-test",
        "run_on_create": True,
        "preview_url": None,
        "running": None,
    }
    no_hash = {
        "id": "broken",
        "name": "Broken",
        "command": "echo hi",
        "source": "t3.json",
        "trusted": False,
        "running": None,
    }
    sess = _session(sid="sess-42", folder=str(tmp_path / "copy-1"), copy_of=str(tmp_path))
    (tmp_path / "copy-1").mkdir()

    def base_handler(method: str, path: str, payload: Any) -> Any:
        if method == "GET" and path == "/api/sessions":
            return {"sessions": [sess]}
        if method == "GET" and path == "/api/project/actions":
            return {"source": "t3.json", "actions": [trusted, untrusted, no_hash], "warnings": ["bad\u200b line"]}
        if method == "POST" and path == "/api/project/actions/test/run":
            return {"id": "test", "status": "failed", "exit_code": 3, "output": "2 failed\n", "running": None}
        if method == "POST" and path == "/api/project/actions/dev/run":
            return {
                "id": "dev",
                "status": "running",
                "exit_code": None,
                "running": {"pid": 999, "started_at": "2026-12-26T02:00:00Z", "ports": [5173], "seconds": 1},
            }
        raise AssertionError(f"unexpected {method} {path}")

    # Empty list.
    empty_mac = _FakeMac(lambda m, p, _d: {"source": "suggested", "actions": [], "warnings": []})
    desk, out, _, action = _desk(empty_mac, ["actions", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert hyg_words.ACTIONS_SUGGESTED in out.getvalue()
    assert hyg_words.ACTIONS_EMPTY in out.getvalue()

    # Populated list escapes control/bidi chars and prints warnings to stderr.
    mac = _FakeMac(base_handler)
    desk, out, err, action = _desk(mac, ["actions", "-C", str(tmp_path)])
    assert await action(desk) == 0
    text = out.getvalue()
    assert hyg_words.ACTIONS_FROM_T3 in text
    assert "http://localhost:5173" in text and "running 2 min" in text
    assert hyg_words.ACTIONS_RUNS_ON_CREATE in text and hyg_words.ACTIONS_NOT_TRUSTED in text
    assert "\x1b" not in text and "\u202e" not in text and "\\u202e" in text
    assert "\u200b" not in err.getvalue() and "\\u200b" in err.getvalue()

    # Untrusted action without TTY refuses without calling run.
    no_tty_mac = _FakeMac(base_handler)
    desk, _, _, action = _desk(no_tty_mac, ["actions", "run", "test", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.ACTIONS_TRUST_NEEDS_TERMINAL):
        await action(desk)
    assert all(m != "POST" for m, _, _ in no_tty_mac.calls)

    # Untrusted action without trust_hash fails closed.
    desk, _, _, action = _desk(
        _FakeMac(base_handler),
        ["actions", "run", "broken", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    with pytest.raises(HygProblem, match=hyg_words.ACTIONS_CANNOT_TRUST):
        await action(desk)

    # Declined trust confirmation sends no POST.
    decline_mac = _FakeMac(base_handler)
    desk, _, err, action = _desk(
        decline_mac,
        ["actions", "run", "test", "--session", "sess-42", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["n"]),
    )
    assert await action(desk) == 1
    assert "pytest\\u001b[31m -q" in err.getvalue()
    assert str(tmp_path / "copy-1") in err.getvalue()
    assert hyg_words.ACTIONS_TRUST_NOTE in err.getvalue()
    assert all(m != "POST" for m, _, _ in decline_mac.calls)

    # Confirmed untrusted action sends trust_hash + session_id and propagates exit_code=3.
    confirm_mac = _FakeMac(base_handler)
    desk, out, err, action = _desk(
        confirm_mac,
        ["actions", "run", "test", "--session", "sess-42", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert await action(desk) == 3
    assert out.getvalue() == "2 failed\n"
    assert "exited with code 3." in err.getvalue()
    assert (
        "POST",
        "/api/project/actions/test/run",
        {"path": str(tmp_path.resolve()), "session_id": "sess-42", "trust_hash": "hash-test"},
    ) in confirm_mac.calls

    # Already-trusted action runs without TTY and omits trust_hash.
    trusted_mac = _FakeMac(base_handler)
    desk, out, _, action = _desk(trusted_mac, ["actions", "run", "Dev", "--json", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert json.loads(out.getvalue())["status"] == "running"
    assert (
        "POST",
        "/api/project/actions/dev/run",
        {"path": str(tmp_path.resolve())},
    ) in trusted_mac.calls

    # Missing action, bad flags, and older helper 404.
    desk, _, _, action = _desk(_FakeMac(base_handler), ["actions", "run", "missing", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match="No action matches"):
        await action(desk)
    for bad_argv in (
        ["actions", "run"],
        ["actions", "bogus"],
        ["actions", "--session", "s1"],
        ["actions", "run", "Dev", "--session", ""],
        ["actions", "run", "Dev", "--session", "   "],
    ):
        bad_mac = _FakeMac(base_handler)
        desk, _, _, action = _desk(bad_mac, [*bad_argv, "-C", str(tmp_path)])
        with pytest.raises(HygProblem):
            await action(desk)
        assert bad_mac.calls == [], bad_argv

    old_mac = _FakeMac(lambda m, p, _d: _old_helper())
    desk, _, _, action = _desk(old_mac, ["actions", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.UPDATE_FOR_TERMINAL):
        await action(desk)


def test_talk_session_injection_for_actions_and_on_session(monkeypatch: pytest.MonkeyPatch) -> None:
    inputs = iter([
        "hi",
        "/actions",
        "/actions run Dev",
        "/actions run Dev --session s2",
        '/actions run Dev --session ""',
        "/pin",
        "/quit",
    ])
    recorded: list[tuple[Any, Any]] = []

    async def fake_begin(_desk: Desk) -> dict[str, Any]:
        return {"id": "s1"}

    async def fake_follow(
        _desk: Desk, _session: dict[str, Any], _text: str | None, *,
        worker: dict[str, str] | None = None,
    ) -> int:
        assert worker is None
        return 0

    def fake_start(args: Any, command: Any, screen: Screen) -> int:
        if command.__name__ == "turn":
            return asyncio.run(command(Desk(None, screen, None, args)))  # type: ignore[arg-type]
        recorded.append((command, args))
        return 0

    monkeypatch.setattr(hyg_main, "_one_message", lambda: next(inputs))
    monkeypatch.setattr(hyg_main, "_start", fake_start)
    monkeypatch.setattr(hyg_main.c, "begin", fake_begin)
    monkeypatch.setattr(hyg_main.c, "follow", fake_follow)

    _, args, _ = read(["run"])
    assert hyg_main.talk(args, Screen(out=io.StringIO(), err=io.StringIO())) == 0
    assert [(cmd, getattr(a, "session", None)) for cmd, a in recorded] == [
        (actions.actions, None),
        (actions.actions, "s1"),
        (actions.actions, "s2"),
        (actions.actions, ""),
        (hyg_main.c.pin, ["s1"]),
    ]


# --- hyg setup ---


async def test_setup_states_retry_json_and_errors(tmp_path: Path) -> None:
    sess = _session(folder=str(tmp_path / "copy"), copy_of=str(tmp_path))

    def make_mac(setup_reply: Any, retry_reply: Any = None) -> _FakeMac:
        def handler(method: str, path: str, _d: Any) -> Any:
            if method == "GET" and path == "/api/sessions":
                return {"sessions": [sess]}
            if method == "GET" and path == "/api/sessions/s1/setup":
                return setup_reply
            if method == "POST" and path == "/api/sessions/s1/setup/retry":
                return retry_reply if retry_reply is not None else setup_reply
            raise AssertionError(f"unexpected {method} {path}")

        return _FakeMac(handler)

    # Idle, running, ready exit 0.
    for state, expected in (
        ({"state": "idle", "line": "", "missing": []}, hyg_words.SETUP_IDLE),
        ({"state": "running", "step": "pnpm install", "line": "", "missing": []}, "Setting up copy, running pnpm install"),
        ({"state": "ready", "line": "", "missing": []}, hyg_words.SETUP_READY),
    ):
        desk, out, _, action = _desk(make_mac(state), ["setup", "-C", str(tmp_path)])
        assert await action(desk) == 0
        assert expected in out.getvalue()

    # Failed exits 1 (text and --json) and escapes control/bidi chars.
    failed_payload = {
        "state": "failed",
        "step": "install",
        "line": "",
        "missing": ["missing pnpm\u202e"],
        "terminal_id": "term_setup_1",
        "warnings": ["Skipped untrusted\x1b[31m script."],
    }
    desk, out, _, action = _desk(make_mac(failed_payload), ["setup", "-C", str(tmp_path)])
    assert await action(desk) == 1
    assert "Setup failed: missing pnpm\\u202e. Copy is ready." in out.getvalue()
    assert "\u202e" not in out.getvalue()
    assert f"hyg terminal -C {shlex.quote(str(tmp_path))} --id term_setup_1" in out.getvalue()

    desk, out, _, action = _desk(make_mac(failed_payload), ["setup", "--json", "-C", str(tmp_path)])
    assert await action(desk) == 1
    assert json.loads(out.getvalue())["state"] == "failed"

    # --retry posts {} and prints warnings to stderr.
    retry_mac = make_mac(failed_payload, retry_reply={"state": "ready", "line": "", "missing": [], "warnings": ["note\u200b"]})
    desk, out, err, action = _desk(retry_mac, ["setup", "--retry", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert hyg_words.SETUP_READY in out.getvalue()
    assert "\\u200b" in err.getvalue()
    assert ("POST", "/api/sessions/s1/setup/retry", {}) in retry_mac.calls

    pending = {"copy_path": str(tmp_path), "pending_commands": [{"command": "make deps", "trust_hash": "h1"}]}
    for keys, expected_code in ((None, 1), (["n"], 1), (["y"], 0)):
        helper = make_mac(pending, {"state": "ready"})
        desk, _, err, action = _desk(helper, ["setup", "--retry", "-C", str(tmp_path)],
                                     keyboard=_FakeKeyboard(keys) if keys else None)
        if keys:
            assert await action(desk) == expected_code
            assert "make deps" in err.getvalue() and str(tmp_path) in err.getvalue()
        else:
            with pytest.raises(HygProblem, match=hyg_words.ACTIONS_TRUST_NEEDS_TERMINAL):
                await action(desk)
        posts = [data for method, _, data in helper.calls if method == "POST"]
        assert posts == ([{"trust_hashes": ["h1"]}] if expected_code == 0 else [])

    # Unknown state is escaped, non-string missing/warnings items are skipped, and hints carry session/-C.
    other_sess = _session(sid="sess-other", folder=str(tmp_path / "other"), copy_of=str(tmp_path))

    def multi_handler(method: str, path: str, _d: Any) -> Any:
        if method == "GET" and path == "/api/sessions":
            return {"sessions": [sess, other_sess]}
        return {
            "state": "\x1b[31mweird\u202e",
            "line": "",
            "missing": [None, "", "   ", 123, "missing pnpm"],
            "terminal_id": "term_setup_1",
            "warnings": [None, "warn"],
        }

    desk, out, err, action = _desk(_FakeMac(multi_handler), ["setup", "sess-other"])
    assert await action(desk) == 0
    text = out.getvalue()
    assert "\\u001b[31mweird\\u202e" in text
    assert "\x1b" not in text and "\u202e" not in text
    assert "None" not in text and "123" not in text
    assert "missing pnpm" in text
    assert "hyg terminal sess-other --id term_setup_1" in text
    assert err.getvalue().splitlines()[-1] == "warn"
    assert "None" not in err.getvalue()

    spaced_dir = tmp_path / "my repo"
    spaced_dir.mkdir()
    desk, out, _, action = _desk(_FakeMac(multi_handler), ["setup", "-C", str(spaced_dir)])
    assert await action(desk) == 0
    assert f"hyg terminal -C '{spaced_dir}' --id term_setup_1" in out.getvalue()

    desk, out, _, action = _desk(_FakeMac(multi_handler), ["setup", "sess-other", "-C", str(spaced_dir)])
    assert await action(desk) == 0
    assert f"hyg terminal sess-other -C '{spaced_dir}' --id term_setup_1" in out.getvalue()

    orig_cwd = Path.cwd()
    try:
        os.chdir(tmp_path)
        desk, out, _, action = _desk(_FakeMac(multi_handler), ["setup"])
        assert await action(desk) == 0
        assert "hyg terminal --id term_setup_1" in out.getvalue()
    finally:
        os.chdir(orig_cwd)

    # Older helper 404 maps to UPDATE_FOR_TERMINAL, specific 404 stays intact.
    desk, _, _, action = _desk(make_mac(_old_helper()), ["setup", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.UPDATE_FOR_TERMINAL):
        await action(desk)

    desk, _, _, action = _desk(make_mac(HygProblem("Session not found")), ["setup", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match="Session not found"):
        await action(desk)


# --- hyg space ---


def test_decimal_size_uses_finder_units() -> None:
    assert space.decimal_size(0) == "0 bytes"
    assert space.decimal_size(1) == "1 byte"
    assert space.decimal_size(500) == "500 bytes"
    assert space.decimal_size(1_500) == "1.5 KB"
    assert space.decimal_size(999_999) == "1 MB"
    assert space.decimal_size(1_500_000) == "1.5 MB"
    assert space.decimal_size(999_999_999) == "1 GB"
    assert space.decimal_size(2_800_000_000) == "2.8 GB"
    assert space.decimal_size(11_200_000_000) == "11.2 GB"
    assert space.decimal_size(100_000_000_000) == "100 GB"


async def test_space_summary_cap_clear_confirm_and_refusals(tmp_path: Path) -> None:
    empty_report = {"copy_count": 0, "total_bytes": 0, "clearable_bytes": 0, "folders": []}
    desk, out, _, action = _desk(_FakeMac(lambda m, p, _d: empty_report), ["space", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert out.getvalue().strip() == hyg_words.SPACE_EMPTY

    one_report = {
        "copy_count": 1,
        "total_bytes": 2_800_000_000,
        "clearable_bytes": 1_200_000_000,
        "folders": [{"copy": "c1", "path": "node_modules", "bytes": 1_200_000_000, "safe": True}],
    }
    desk, out, _, action = _desk(_FakeMac(lambda m, p, _d: one_report), ["space", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert "1 copy uses 2.8 GB" in out.getvalue()
    assert "1.2 GB in package and build folders, work stays safe" in out.getvalue()

    many_folders = [
        {"copy": f"c{i}", "path": "node_modules", "bytes": 100_000_000, "safe": True}
        for i in range(12)
    ]
    many_report = {
        "copy_count": 4,
        "total_bytes": 11_200_000_000,
        "clearable_bytes": 1_200_000_000,
        "folders": many_folders,
    }
    desk, out, _, action = _desk(_FakeMac(lambda m, p, _d: many_report), ["space", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert "4 copies use 11.2 GB" in out.getvalue()
    assert "and 2 more" in out.getvalue()
    assert "c11/node_modules" not in out.getvalue()

    desk, out, _, action = _desk(_FakeMac(lambda m, p, _d: many_report), ["space", "--all", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert "c11/node_modules" in out.getvalue() and "and 2 more" not in out.getvalue()

    desk, out, _, action = _desk(_FakeMac(lambda m, p, _d: many_report), ["space", "--json", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert json.loads(out.getvalue()) == many_report

    # Unsafe or missing-safe folders are never sent to clear.
    unsafe_report = {
        "copy_count": 1,
        "total_bytes": 1000,
        "clearable_bytes": 0,
        "folders": [
            {"copy": "c1", "path": "node_modules", "bytes": 500, "safe": False},
            {"copy": "c1", "path": "dist", "bytes": 500},
        ],
    }
    unsafe_mac = _FakeMac(lambda m, p, _d: unsafe_report)
    desk, out, _, action = _desk(unsafe_mac, ["space", "--clear", "-C", str(tmp_path)])
    assert await action(desk) == 0
    assert out.getvalue().strip() == hyg_words.SPACE_NOTHING_TO_CLEAR
    assert all(m != "POST" for m, _, _ in unsafe_mac.calls)

    # Duplicate safe folders are deduplicated before sizing prompt and clearing.
    dup_report = {
        "copy_count": 1,
        "total_bytes": 2_000_000_000,
        "clearable_bytes": 1_000_000_000,
        "folders": [
            {"copy": "c1", "path": "node_modules", "bytes": 1_000_000_000, "safe": True},
            {"copy": "c1", "path": "node_modules", "bytes": 1_000_000_000, "safe": True},
        ],
    }

    def clear_handler(method: str, path: str, payload: Any) -> Any:
        if method == "GET":
            return dup_report
        return {"freed_bytes": 1_000_000_000, "cleared": ["c1/node_modules"], "refused": []}

    # Non-TTY refuses without calling clear.
    no_tty_mac = _FakeMac(clear_handler)
    desk, _, _, action = _desk(no_tty_mac, ["space", "--clear", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.NEEDS_CONFIRMATION):
        await action(desk)
    assert all(m != "POST" for m, _, _ in no_tty_mac.calls)

    # Declined confirmation sends no POST.
    decline_mac = _FakeMac(clear_handler)
    desk, _, err, action = _desk(
        decline_mac,
        ["space", "--clear", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["n"]),
    )
    assert await action(desk) == 1
    assert "Clear 1 GB from 1 copy?" in err.getvalue()
    assert hyg_words.SPACE_CLEAR_NOTE in err.getvalue()
    assert all(m != "POST" for m, _, _ in decline_mac.calls)

    # Confirmed clear deduplicates target and returns 0.
    confirm_mac = _FakeMac(clear_handler)
    desk, out, _, action = _desk(
        confirm_mac,
        ["space", "--clear", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert await action(desk) == 0
    assert "Cleared 1 GB from 1 folder." in out.getvalue()
    assert (
        "POST",
        "/api/project/space/clear",
        {"path": str(tmp_path.resolve()), "folders": ["c1/node_modules"], "confirm": True},
    ) in confirm_mac.calls

    # Refused entries print escaped reasons on stderr and exit 1.
    def partial_handler(method: str, path: str, payload: Any) -> Any:
        if method == "GET":
            return one_report
        return {
            "freed_bytes": 0,
            "cleared": [],
            "refused": [{"folder": "c1/node_modules", "reason": "Contains\u202e symlink."}],
        }

    desk, _, err, action = _desk(
        _FakeMac(partial_handler),
        ["space", "--clear", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert await action(desk) == 1
    assert "\u202e" not in err.getvalue() and "Contains\\u202e symlink." in err.getvalue()

    # --clear --all lists every folder in the confirmation prompt instead of capping at 10.
    all_clear_mac = _FakeMac(lambda m, p, d: many_report if m == "GET" else {"freed_bytes": 1_200_000_000, "cleared": d["folders"], "refused": []})
    desk, _, err, action = _desk(
        all_clear_mac,
        ["space", "--clear", "--all", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert await action(desk) == 0
    assert "c11/node_modules" in err.getvalue()
    assert "and 2 more" not in err.getvalue()

    # --clear batches requests at 1,000 folders and combines freed_bytes, cleared, and refused.
    huge_folders = [
        {"copy": f"c{i}", "path": "node_modules", "bytes": 1000, "safe": True}
        for i in range(1205)
    ]
    huge_report = {"copy_count": 1205, "total_bytes": 1_205_000, "clearable_bytes": 1_205_000, "folders": huge_folders}
    batch_sizes: list[int] = []

    def batch_handler(method: str, path: str, payload: Any) -> Any:
        if method == "GET":
            return huge_report
        batch_sizes.append(len(payload["folders"]))
        if len(batch_sizes) == 1:
            return {"freed_bytes": 999_000, "cleared": payload["folders"][:-1], "refused": [{"folder": payload["folders"][-1], "reason": "busy"}]}
        return {"freed_bytes": 205_000, "cleared": payload["folders"], "refused": []}

    batch_mac = _FakeMac(batch_handler)
    desk, out, err, action = _desk(
        batch_mac,
        ["space", "--clear", "--json", "-C", str(tmp_path)],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert await action(desk) == 1
    assert batch_sizes == [1000, 205]
    assert "and 1,195 more" in err.getvalue()
    combined = json.loads(out.getvalue())
    assert combined["freed_bytes"] == 1_204_000
    assert len(combined["cleared"]) == 1204
    assert combined["refused"] == [{"folder": "c999/node_modules", "reason": "busy"}]

    # Older helper 404 maps to UPDATE_FOR_TERMINAL.
    desk, _, _, action = _desk(_FakeMac(lambda m, p, _d: _old_helper()), ["space", "-C", str(tmp_path)])
    with pytest.raises(HygProblem, match=hyg_words.UPDATE_FOR_TERMINAL):
        await action(desk)
