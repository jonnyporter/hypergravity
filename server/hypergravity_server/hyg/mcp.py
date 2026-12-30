"""`hyg mcp`: bridges stdio MCP clients to Hypergravity's loopback external MCP listener.

Reads `mcp.json` and `mcp-token` from the config folder on each request so key rotation and
listener restarts take effect without reconnecting the client. Never reads `config.json`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import queue as std_queue
import re
import signal
import sys
import threading
from typing import Any, BinaryIO

import httpx

from .. import platform
from ..config import get_config_path
from ..platform.names import here
from .commands import DONE, FAILED
from .mac import HygProblem
from .screen import Screen, on_interrupt

MCP_JSON_NAME = "mcp.json"
MCP_TOKEN_NAME = "mcp-token"
_MAX_LINE_BYTES = 16 * 1024 * 1024
_MAX_ERROR_BYTES = 64 * 1024
_EOF_GRACE_SECONDS = 5.0
_TOO_LARGE = object()
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")

# words: draft
_NOT_ENABLED = "External agents are turned off. Turn on External agents in Hypergravity Settings, Agents."
# words: draft
_MISSING_KEY = "External agents access key is missing. Turn External agents off and on again in Settings, Agents."
# words: draft
_BAD_DISCOVERY = "External agents connection file is damaged. Turn External agents off and on again in Settings, Agents."
# words: draft
_BAD_KEY = "External agents access key file is damaged. Reset the access key in Settings, Agents."
# words: draft
_REJECTED_KEY = "External agents access key was rejected. Try again, or reset it in Settings, Agents."
# words: draft
_ACCESS_DENIED = "Hypergravity refused this connection."
# words: draft
_UNREACHABLE = "Couldn’t reach Hypergravity. Make sure Hypergravity is running."
# words: draft
_CONNECTION_FAILED = "Connection to Hypergravity failed."
# words: draft
_STREAM_CLOSED = "Connection closed before a response arrived."
# words: draft
_UNEXPECTED_REPLY = "Hypergravity returned an unexpected response."

# words: draft
SKILL_TEXT = here("""\
# Hypergravity over MCP

Connect an external coding agent to Hypergravity on this Mac.

## Setup

1. Open Hypergravity on your Mac.
2. Go to Settings, Agents, and turn on External agents.
3. Add this entry to your agent’s MCP configuration:

```json
{
  "mcpServers": {
    "hypergravity": {
      "command": "hyg",
      "args": ["mcp"]
    }
  }
}
```

`hyg mcp` reads its connection details from Hypergravity automatically.
Never put access keys in your setup file or prompts.

## Available tools

- `check_clash(path, other=None)`: Check whether a project folder clashes with
  a branch or another project folder.
- `run_checks(path, check=None)`: Run the checks chosen for a project. Refuses
  if no checks have been chosen yet.
- `make_checkpoint(path, label)`: Save a checkpoint of a project without
  including secrets from `.env`.
- `ask_person(path, question, options=[])`: Ask the person a question in
  Hypergravity and wait for the answer.
- `bring_in(path, message=None)`: Ask the person to approve merging an existing
  session copy into its target branch.
- `wait_events(since, timeout, project, kind)` waits at most 60 seconds.
  Omit since to start now. Pass back cursor even after an empty reply. If
  missed is true, some history is missing. Use an absolute project root.
  Each event gives its number, kind, session_id, title and state. A title
  that could expose private words is empty.
  Kinds are needs_you, finished, check_failed, ready and in_main.
  Subscribe to `hypergravity://sessions/events` for updates.
  Only a person can answer questions or approve steps.
- `update_widget(slot, form, title, ...)`: Show a metric, progress, list or
  status in one of six widgets. Leave secrets out of all fields.

## Boundaries

- Pass an absolute `path` inside a known Hypergravity project. Other folders
  are refused.
- Only checks chosen by the person can run.
- Merges never start without approval from the person on Mac or iPhone.
- Hypergravity’s own child agents can’t use this connection.
""")


def _is_valid_token(token: str) -> bool:
    return (
        len(token) >= 16
        and token.isascii()
        and not any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in token)
    )


def load_connection() -> tuple[int, str]:
    """Reads `mcp.json` and `mcp-token` from the Hypergravity config folder."""
    config_dir = get_config_path().parent
    discovery_path = config_dir / MCP_JSON_NAME
    token_path = config_dir / MCP_TOKEN_NAME

    try:
        raw_discovery = discovery_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HygProblem(_NOT_ENABLED) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise HygProblem(_BAD_DISCOVERY) from exc
    try:
        discovery = json.loads(raw_discovery)
    except ValueError as exc:
        raise HygProblem(_BAD_DISCOVERY) from exc
    port = discovery.get("port") if isinstance(discovery, dict) else None
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise HygProblem(_BAD_DISCOVERY)

    try:
        token = token_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise HygProblem(_MISSING_KEY) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise HygProblem(_BAD_KEY) from exc
    if not _is_valid_token(token):
        raise HygProblem(_BAD_KEY)

    return port, token


def _scrub(text: str, token: str) -> str:
    return text.replace(token, "[hidden]") if token and token in text else text


def _rpc_error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _id_key(req_id: str | int) -> tuple[str, str | int]:
    return (type(req_id).__name__, req_id)


def _has_lone_surrogate(value: Any) -> bool:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _SURROGATE_RE.search(item):
                return True
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def _safe_reply_id(message: dict[str, Any]) -> Any:
    if "id" not in message:
        return None
    msg_id = message["id"]
    if isinstance(msg_id, str) and not _SURROGATE_RE.search(msg_id):
        return msg_id
    if isinstance(msg_id, int) and not isinstance(msg_id, bool):
        return msg_id
    return None


def _set_future_done(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


def _set_future_error(future: asyncio.Future[None], exc: OSError) -> None:
    if not future.done():
        future.set_exception(exc)


def _stdout_writer(
    sink: BinaryIO,
    out_queue: std_queue.SimpleQueue[tuple[bytes, asyncio.Future[None]] | None],
    loop: asyncio.AbstractEventLoop,
) -> None:
    broken = False
    while True:
        item = out_queue.get()
        if item is None:
            break
        data, done = item
        if broken:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(_set_future_error, done, BrokenPipeError())
            continue
        try:
            sink.write(data)
            sink.flush()
        except OSError as exc:
            broken = True
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(_set_future_error, done, exc)
        else:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(_set_future_done, done)


async def _read_limited(response: httpx.Response, limit: int) -> bytes:
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        remaining = limit - len(buf)
        if len(chunk) >= remaining:
            buf.extend(chunk[:remaining])
            break
        buf.extend(chunk)
    return bytes(buf)


def _error_detail(raw: bytes, token: str) -> str | None:
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    if not isinstance(detail, str):
        return None
    cleaned = _scrub(detail.strip(), token)
    return cleaned or None


async def _read_sse_json(response: httpx.Response) -> dict[str, Any] | None:
    data_lines: list[str] = []
    event_name = ""

    def parse_event() -> dict[str, Any] | None:
        nonlocal data_lines, event_name
        if not data_lines:
            event_name = ""
            return None
        raw = "\n".join(data_lines)
        kind = event_name or "message"
        data_lines = []
        event_name = ""
        if kind != "message":
            return None
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Expected JSON object")
        return parsed

    async for line in response.aiter_lines():
        if not line:
            if (found := parse_event()) is not None:
                return found
            continue
        if line.startswith(":"):
            continue
        field, sep, value = line.partition(":")
        if not sep:
            continue
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event_name = value
        elif field == "data":
            data_lines.append(value)

    return parse_event()


async def _forward(client: httpx.AsyncClient, message: dict[str, Any]) -> dict[str, Any] | None:
    expects_reply = "id" in message
    msg_id = message.get("id")
    try:
        port, token = load_connection()
    except HygProblem as exc:
        return _rpc_error(msg_id, -32000, str(exc)) if expects_reply else None

    url = f"http://127.0.0.1:{port}/mcp"
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    try:
        async with client.stream(
            "POST",
            url,
            headers=headers,
            content=json.dumps(message, ensure_ascii=True).encode("utf-8"),
        ) as response:
            status = response.status_code
            if status == 202:
                return _rpc_error(msg_id, -32603, _UNEXPECTED_REPLY) if expects_reply else None
            if status == 401:
                return _rpc_error(msg_id, -32001, _REJECTED_KEY) if expects_reply else None
            if status == 403:
                if not expects_reply:
                    return None
                raw = await _read_limited(response, _MAX_ERROR_BYTES)
                detail = _error_detail(raw, token) or _ACCESS_DENIED
                return _rpc_error(msg_id, -32003, detail)
            if status >= 400:
                if not expects_reply:
                    return None
                return _rpc_error(msg_id, -32000, f"Hypergravity returned HTTP {status}.")
            if not expects_reply:
                return None
            content_type = response.headers.get("content-type", "").lower()
            if "text/event-stream" in content_type:
                reply = await _read_sse_json(response)
                if reply is None:
                    return _rpc_error(msg_id, -32001, _STREAM_CLOSED)
                return reply
            return _rpc_error(msg_id, -32603, _UNEXPECTED_REPLY)
    except (ValueError, UnicodeDecodeError):
        return _rpc_error(msg_id, -32603, _UNEXPECTED_REPLY) if expects_reply else None
    except httpx.ConnectError:
        return _rpc_error(msg_id, -32000, _UNREACHABLE) if expects_reply else None
    except httpx.HTTPError:
        return _rpc_error(msg_id, -32000, _CONNECTION_FAILED) if expects_reply else None


def _stdin_reader(
    stream: BinaryIO,
    loop: asyncio.AbstractEventLoop,
    queue: asyncio.Queue[bytes | object | None],
    stop: threading.Event,
) -> None:
    def put(item: bytes | object | None) -> None:
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(queue.put_nowait, item)

    try:
        while not stop.is_set():
            line = stream.readline(_MAX_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > _MAX_LINE_BYTES:
                if not line.endswith(b"\n"):
                    while True:
                        more = stream.readline(65536)
                        if not more or more.endswith(b"\n"):
                            break
                put(_TOO_LARGE)
                continue
            put(line)
    except (OSError, ValueError):
        pass
    finally:
        put(None)


async def serve_stdio(
    in_stream: BinaryIO | None = None,
    out_stream: BinaryIO | None = None,
) -> int:
    """Bridges newline-delimited JSON-RPC over stdio until EOF or signal."""
    source = sys.stdin.buffer if in_stream is None else in_stream
    sink = sys.stdout.buffer if out_stream is None else out_stream
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes | object | None] = asyncio.Queue()
    out_queue: std_queue.SimpleQueue[tuple[bytes, asyncio.Future[None]] | None] = std_queue.SimpleQueue()
    stop = threading.Event()
    stop_future: asyncio.Future[None] = loop.create_future()
    tasks: set[asyncio.Task[None]] = set()
    in_flight: dict[tuple[str, str | int], set[asyncio.Task[None]]] = {}
    broken_pipe = False
    exit_code = DONE
    installed: list[signal.Signals] = []

    def wake_stop() -> None:
        stop.set()
        if not stop_future.done():
            stop_future.set_result(None)
        with contextlib.suppress(RuntimeError):
            queue.put_nowait(None)
        for pending in list(tasks):
            pending.cancel()

    def on_signal(code: int) -> None:
        nonlocal exit_code
        exit_code = code
        wake_stop()

    for sig, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143)):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, on_signal, code)
            installed.append(sig)
    stop_waiting = None
    if platform.IS_WINDOWS:
        with contextlib.suppress(RuntimeError, ValueError):
            stop_waiting = on_interrupt(loop, lambda: on_signal(130))

    async def write_message(payload: dict[str, Any]) -> None:
        nonlocal broken_pipe, exit_code
        if broken_pipe or stop.is_set():
            return
        data = (json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
        done: asyncio.Future[None] = loop.create_future()
        out_queue.put((data, done))
        try:
            finished, _ = await asyncio.wait({done, stop_future}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            done.cancel()
            raise
        if done not in finished:
            done.cancel()
            return
        if (exc := done.exception()) is not None:
            broken_pipe = True
            if not stop.is_set():
                exit_code = 141 if isinstance(exc, BrokenPipeError) else FAILED
            wake_stop()

    # Only stdio has a persistent peer. Use the same authenticated wait as tools/call.
    subscribed: asyncio.Task[None] | None = None
    resources = False
    changes = asyncio.Lock()

    async def event_page(since: int | None) -> int | None:
        result = await _forward(client, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "wait_events", "arguments": {"since": since, "timeout": 60 if since is not None else 0}},
        })
        try:
            page = json.loads((result or {})["result"]["content"][0]["text"])
            cursor = page["cursor"]
            return cursor if type(cursor) is int else None
        except (ValueError, KeyError, TypeError, IndexError):
            return None

    async def notify(uri: str, cursor: int) -> None:
        while not stop.is_set():
            updated = await event_page(cursor)
            if updated is None:
                return
            if updated != cursor:
                cursor = updated
                await write_message({"jsonrpc": "2.0", "method": "notifications/resources/updated", "params": {"uri": uri}})

    async def subscription(message: dict[str, Any]) -> dict[str, Any]:
        nonlocal subscribed
        from ..work_events import RESOURCE

        params = message.get("params")
        if not isinstance(params, dict) or params.get("uri") != RESOURCE or params.keys() - {"uri", "_meta"}:
            return _rpc_error(message["id"], -32002, "Resource not found")
        async with changes:
            if message["method"] == "resources/subscribe":
                if subscribed is None or subscribed.done():
                    cursor = await event_page(None)
                    if cursor is None:
                        return _rpc_error(message["id"], -32000, _CONNECTION_FAILED)
                    subscribed = asyncio.create_task(notify(RESOURCE, cursor))
            elif subscribed:
                subscribed.cancel()
                await asyncio.gather(subscribed, return_exceptions=True)
                subscribed = None
        return {"jsonrpc": "2.0", "id": message["id"], "result": {}}

    async def run_one(message: dict[str, Any], key: tuple[str, str | int] | None) -> None:
        nonlocal resources
        task = asyncio.current_task()
        try:
            if resources and message.get("method") in ("resources/subscribe", "resources/unsubscribe") and key:
                reply = await subscription(message)
            else:
                reply = await _forward(client, message)
            if reply is not None:
                if message.get("method") == "initialize":
                    caps = (reply.get("result") or {}).get("capabilities", {})
                    resources = isinstance(caps.get("resources"), dict)
                    if resources:
                        caps["resources"]["subscribe"] = True
                await write_message(reply)
        finally:
            if task is not None:
                tasks.discard(task)
                if key is not None and (bucket := in_flight.get(key)) is not None:
                    bucket.discard(task)
                    if not bucket:
                        in_flight.pop(key, None)

    # Daemon threads avoid blocking exit on a stalled stdin read or a full stdout pipe.
    reader = threading.Thread(target=_stdin_reader, args=(source, loop, queue, stop), daemon=True)
    writer = threading.Thread(target=_stdout_writer, args=(sink, out_queue, loop), daemon=True)
    reader.start()
    writer.start()
    timeout = httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0)
    try:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=timeout) as client:
            while not stop.is_set():
                item = await queue.get()
                if item is None:
                    break
                if item is _TOO_LARGE:
                    await write_message(_rpc_error(None, -32600, "Invalid Request"))
                    continue
                assert isinstance(item, bytes)
                if not item.strip():
                    continue
                try:
                    message = json.loads(item.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    await write_message(_rpc_error(None, -32700, "Parse error"))
                    continue
                if not isinstance(message, dict):
                    await write_message(_rpc_error(None, -32600, "Invalid Request"))
                    continue
                if _has_lone_surrogate(message):
                    await write_message(_rpc_error(_safe_reply_id(message), -32600, "Invalid Request"))
                    continue
                if "id" not in message and message.get("method") == "notifications/cancelled":
                    params = message.get("params")
                    req_id = params.get("requestId") if isinstance(params, dict) else None
                    if isinstance(req_id, (str, int)) and not isinstance(req_id, bool):
                        if (bucket := in_flight.pop(_id_key(req_id), None)) is not None:
                            for existing in list(bucket):
                                existing.cancel()
                    continue
                req_id = message.get("id")
                key = (
                    _id_key(req_id)
                    if "id" in message and isinstance(req_id, (str, int)) and not isinstance(req_id, bool)
                    else None
                )
                task = asyncio.create_task(run_one(message, key))
                tasks.add(task)
                if key is not None:
                    in_flight.setdefault(key, set()).add(task)

            if tasks:
                if stop.is_set():
                    for pending in list(tasks):
                        pending.cancel()
                    await asyncio.gather(*list(tasks), return_exceptions=True)
                else:
                    _, still_open = await asyncio.wait(list(tasks), timeout=_EOF_GRACE_SECONDS)
                    if still_open:
                        for pending in still_open:
                            pending.cancel()
                        await asyncio.gather(*list(still_open), return_exceptions=True)
    finally:
        stop.set()
        if subscribed:
            subscribed.cancel()
            await asyncio.gather(subscribed, return_exceptions=True)
        if not stop_future.done():
            stop_future.set_result(None)
        out_queue.put(None)
        if stop_waiting:
            stop_waiting()
        for sig in installed:
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.remove_signal_handler(sig)
    return exit_code


def run(args: argparse.Namespace, screen: Screen) -> int:
    if args.skill:
        screen.tell(SKILL_TEXT.rstrip("\n"))
        return DONE
    load_connection()
    return asyncio.run(serve_stdio())
