"""Fake LM Studio HTTP server for local and automated testing."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_CONTEXT_LENGTH = 32768

_EDIT_RE = re.compile(r"\[edit\s+([^\]]+)\]")
_WRITE_RE = re.compile(r"\[write\s+([^\]]+)\]")
_RUN_RE = re.compile(r"\[run\s+([^\]]+)\]")
_LINE_NUM_RE = re.compile(r"^\d+: (.*)$")
_EXIT_CODE_RE = re.compile(r"exit_code\s*[:=]\s*(-?\d+)")

_EDIT_OLD_TOKEN = 'day = row["date"]'
_EDIT_NEW_TOKEN = 'day = row.get("date")'


def default_state() -> dict[str, Any]:
    """Return the initial fake LM Studio model catalog and loaded state."""
    return {
        "models": [
            {
                "id": "muse-glimmer-1.5-30b-mlx",
                "display_name": "Muse Glimmer 1.5 30B",
                "architecture": "muse_glimmer",
                "params": "30B",
                "format": "mlx",
                "quantization": "4bit",
                "vision": True,
                "tool_use": True,
                "size_bytes": 18_200_000_000,
                "max_context_length": 131072,
                "path": "fake/muse-glimmer-1.5-30b-mlx",
            },
            {
                "id": "coder-small-8b",
                "display_name": "Coder Small 8B",
                "architecture": "coder",
                "params": "8B",
                "format": "gguf",
                "quantization": "Q4_K_M",
                "vision": False,
                "tool_use": True,
                "size_bytes": 5_100_000_000,
                "max_context_length": 65536,
                "path": "fake/coder-small-8b.gguf",
            },
            {
                "id": "writer-14b",
                "display_name": "Writer 14B",
                "architecture": "writer",
                "params": "14B",
                "format": "mlx",
                "quantization": "4bit",
                "vision": False,
                "tool_use": False,
                "size_bytes": 8_400_000_000,
                "max_context_length": 65536,
                "path": "fake/writer-14b",
            },
        ],
        "loaded": [
            {
                "id": "muse-glimmer-1.5-30b-mlx",
                "context_length": DEFAULT_CONTEXT_LENGTH,
            }
        ],
    }


def save_state(state_path: str | Path, state: dict[str, Any]) -> None:
    """Write state atomically via a temp file in the same directory."""
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
            f.write("\n")
            f.flush()
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_state(state_path: str | Path) -> dict[str, Any]:
    """Read state from disk, creating the default state file when missing."""
    path = Path(state_path)
    if not path.exists():
        state = default_state()
        save_state(path, state)
        return state
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"State file must contain a JSON object: {path}")
    raw.setdefault("models", [])
    raw.setdefault("loaded", [])
    return raw


@dataclass
class _ToolCallSpec:
    name: str
    arguments: dict[str, Any]


@dataclass
class _TurnPlan:
    status_code: int = 200
    error_message: str | None = None
    wait: float = 0.0
    reasoning_pieces: list[str] = field(default_factory=list)
    content_pieces: list[str] = field(default_factory=list)
    tool_calls: list[_ToolCallSpec] = field(default_factory=list)


def _extract_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return ""


def _last_user_and_tool_results(messages: Any) -> tuple[str, list[str]]:
    if not isinstance(messages, list):
        return "", []
    last_user_idx = -1
    for idx, msg in enumerate(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            last_user_idx = idx
    if last_user_idx == -1:
        return "", []
    user_text = _extract_message_text(messages[last_user_idx].get("content"))
    tool_results: list[str] = []
    for msg in messages[last_user_idx + 1 :]:
        if isinstance(msg, dict) and msg.get("role") == "tool":
            tool_results.append(_extract_message_text(msg.get("content")))
    return user_text, tool_results


def _is_tool_rejected(output: str) -> bool:
    stripped = output.strip()
    if not stripped:
        return False
    first_line = stripped.splitlines()[0].lower()
    return (
        first_line.startswith("rejected")
        or first_line.startswith("blocked:")
        or first_line.startswith("cancelled")
        or "rejected by user" in first_line
    )


def _is_tool_error(output: str) -> bool:
    stripped = output.strip()
    if not stripped:
        return False
    return stripped.splitlines()[0].lower().startswith("error:")


def _find_edit_line(read_output: str) -> tuple[str, str]:
    for raw_line in read_output.splitlines():
        match = _LINE_NUM_RE.match(raw_line)
        line = match.group(1) if match else raw_line
        if _EDIT_OLD_TOKEN in line:
            return line, line.replace(_EDIT_OLD_TOKEN, _EDIT_NEW_TOKEN, 1)
    return _EDIT_OLD_TOKEN, _EDIT_NEW_TOKEN


def _split_pieces(text: str, max_piece: int = 24) -> list[str]:
    if len(text) <= 1:
        return [text]
    if len(text) <= max_piece:
        mid = max(1, len(text) // 2)
        return [text[:mid], text[mid:]]
    return [text[i : i + max_piece] for i in range(0, len(text), max_piece)]


def _scripted(scripts: Any, user_text: str, step: int) -> _TurnPlan | None:
    """Answers written down in the state file: {"scripts": {"part of the message": [step, ...]}}.

    A step has "reasoning", "content" and "tools", all optional, and "wait": the seconds it
    reads before the first word.
    """
    if not isinstance(scripts, dict):
        return None
    for part, steps in scripts.items():
        if part not in user_text:
            continue
        if step >= len(steps):
            return _TurnPlan(content_pieces=["That is all."])
        turn = steps[step]
        return _TurnPlan(
            wait=float(turn.get("wait", 0)),
            reasoning_pieces=re.findall(r"\S+\s*", turn.get("reasoning", "")),
            content_pieces=re.findall(r"\S+\s*", turn.get("content", "")),
            tool_calls=[
                _ToolCallSpec(name=tool["name"], arguments=tool["arguments"])
                for tool in turn.get("tools", [])
            ],
        )
    return None


def _plan_response(messages: Any, scripts: Any = None) -> _TurnPlan:
    user_text, tool_results = _last_user_and_tool_results(messages)

    scripted = _scripted(scripts, user_text, len(tool_results))
    if scripted is not None:
        return scripted

    if "[fail]" in user_text:
        return _TurnPlan(status_code=500, error_message="Simulated server error.")

    if "[say]" in user_text:
        return _TurnPlan(
            reasoning_pieces=[
                "Planning a short structured reply. ",
                "Include two paragraphs, a list, and a Python snippet.",
            ],
            content_pieces=[
                "This reply comes from the fake model server. ",
                "It streams text in small pieces so the client can render live updates.\n\n",
                "- First item: streaming reasoning and text.\n",
                "- Second item: a short bulleted list.\n",
                "- Third item: one Python code block.\n\n",
                "Here is a small helper function that adds numbers together.\n\n",
                "```python\n",
                "def total(values: list[int]) -> int:\n",
                "    return sum(values)\n",
                "```\n",
            ],
        )

    if "[long]" in user_text:
        return _TurnPlan(
            content_pieces=[
                f"{idx}. Line {idx} of the long reply.\n"
                for idx in range(1, 401)
            ]
        )

    edit_match = _EDIT_RE.search(user_text)
    if edit_match:
        path = edit_match.group(1).strip()
        step_count = len(tool_results)
        if step_count == 0:
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(
                        name="update_plan",
                        arguments={
                            "steps": [
                                {"title": "Read target file", "status": "in_progress"},
                                {"title": "Update date lookup", "status": "pending"},
                                {"title": "Confirm change", "status": "pending"},
                            ]
                        },
                    )
                ]
            )
        if step_count == 1:
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(name="read_file", arguments={"path": path})
                ]
            )
        if step_count == 2:
            old_text, new_text = _find_edit_line(tool_results[1])
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(
                        name="edit_file",
                        arguments={
                            "path": path,
                            "old_text": old_text,
                            "new_text": new_text,
                        },
                    )
                ]
            )
        if step_count == 3:
            edit_result = tool_results[2]
            if _is_tool_rejected(edit_result):
                return _TurnPlan(
                    content_pieces=[
                        f"The edit to {path} was rejected, so the file was left as it was."
                    ]
                )
            if _is_tool_error(edit_result):
                return _TurnPlan(
                    content_pieces=[
                        f"The edit to {path} failed, so the file was left as it was."
                    ]
                )
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(
                        name="update_plan",
                        arguments={
                            "steps": [
                                {"title": "Read target file", "status": "done"},
                                {"title": "Update date lookup", "status": "done"},
                                {"title": "Confirm change", "status": "done"},
                            ]
                        },
                    )
                ]
            )
        return _TurnPlan(
            content_pieces=[
                f'Updated {path} to use row.get("date").'
            ]
        )

    write_match = _WRITE_RE.search(user_text)
    if write_match:
        path = write_match.group(1).strip()
        if not tool_results:
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(
                        name="write_file",
                        arguments={
                            "path": path,
                            "content": (
                                "First line written by the fake model.\n"
                                "Second line for testing.\n"
                                "Third line at the end of the file.\n"
                            ),
                        },
                    )
                ]
            )
        write_result = tool_results[-1]
        if _is_tool_rejected(write_result) or _is_tool_error(write_result):
            return _TurnPlan(
                content_pieces=[f"{path} was not written."]
            )
        return _TurnPlan(content_pieces=[f"Wrote {path}."])

    run_match = _RUN_RE.search(user_text)
    if run_match:
        command = run_match.group(1).strip()
        if not tool_results:
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(
                        name="run_command",
                        arguments={"command": command},
                    )
                ]
            )
        run_result = tool_results[-1]
        if _is_tool_rejected(run_result):
            return _TurnPlan(
                content_pieces=["The command was rejected and did not run."]
            )
        code_match = _EXIT_CODE_RE.search(run_result)
        if code_match:
            return _TurnPlan(
                content_pieces=[
                    f"The command finished with exit code {code_match.group(1)}."
                ]
            )
        return _TurnPlan(
            content_pieces=["The command finished without reporting an exit code."]
        )

    if "[ask]" in user_text:
        if not tool_results:
            return _TurnPlan(
                tool_calls=[
                    _ToolCallSpec(
                        name="ask_user",
                        arguments={
                            "question": "Which output format do you prefer?",
                            "options": ["JSON", "CSV", "Plain text"],
                        },
                    )
                ]
            )
        answer_raw = tool_results[-1].strip()
        if _is_tool_rejected(answer_raw):
            return _TurnPlan(content_pieces=["No answer was provided."])
        if answer_raw.lower().startswith("user answered:"):
            answer = answer_raw[len("user answered:") :].strip()
        else:
            answer = answer_raw
        suffix = "" if answer.endswith(".") else "."
        return _TurnPlan(content_pieces=[f"You answered: {answer}{suffix}"])

    return _TurnPlan(content_pieces=[f"You wrote: {user_text[:80]}"])


def _format_v1_models(state: dict[str, Any]) -> dict[str, Any]:
    loaded_map = {
        str(item["id"]): int(item.get("context_length") or DEFAULT_CONTEXT_LENGTH)
        for item in state.get("loaded", [])
        if isinstance(item, dict) and item.get("id")
    }
    data = []
    for model in state.get("models", []):
        if not isinstance(model, dict) or not model.get("id"):
            continue
        mid = str(model["id"])
        data.append(
            {
                "id": mid,
                "object": "model",
                "owned_by": "lmstudio",
                "state": "loaded" if mid in loaded_map else "not-loaded",
                "size_bytes": int(model.get("size_bytes") or 0),
                "architecture": str(model.get("architecture") or "unknown"),
                "vision": bool(model.get("vision", False)),
            }
        )
    return {"object": "list", "data": data}


def _format_v0_models(state: dict[str, Any]) -> dict[str, Any]:
    loaded_map = {
        str(item["id"]): int(item.get("context_length") or DEFAULT_CONTEXT_LENGTH)
        for item in state.get("loaded", [])
        if isinstance(item, dict) and item.get("id")
    }
    data = []
    for model in state.get("models", []):
        if not isinstance(model, dict) or not model.get("id"):
            continue
        mid = str(model["id"])
        entry: dict[str, Any] = {
            "id": mid,
            "object": "model",
            "type": "vlm" if model.get("vision") else "llm",
            "architecture": str(model.get("architecture") or "unknown"),
            "quantization": str(model.get("quantization") or ""),
            "format": str(model.get("format") or "mlx"),
            "params_string": str(model.get("params") or ""),
            "state": "loaded" if mid in loaded_map else "not-loaded",
            "max_context_length": int(model.get("max_context_length") or 131072),
            "size_bytes": int(model.get("size_bytes") or 0),
            "vision": bool(model.get("vision", False)),
            "tool_use": bool(model.get("tool_use", False)),
        }
        if mid in loaded_map:
            entry["loaded_context_length"] = loaded_map[mid]
        data.append(entry)
    return {"object": "list", "data": data}


class _FakeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    fake: FakeLMStudio

    def handle_error(self, request: Any, client_address: Any) -> None:
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        if isinstance(exc, OSError) and self.fake.is_stopping():
            return
        super().handle_error(request, client_address)


class _FakeRequestHandler(BaseHTTPRequestHandler):
    server: _FakeHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _write_sse(self, data: str) -> bool:
        try:
            self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def _pause(self) -> bool:
        """Pause between pieces; returns False if the server is shutting down."""
        delay = self.server.fake.delay
        if delay <= 0:
            return not self.server.fake.is_stopping()
        return not self.server.fake.wait_stop(delay)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        state = load_state(self.server.fake.state_path)
        if path == "/v1/models":
            self._send_json(200, _format_v1_models(state))
            return
        if path == "/api/v0/models":
            self._send_json(200, _format_v0_models(state))
            return
        self._send_json(404, {"error": {"message": f"Not found: {path}"}})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path != "/v1/chat/completions":
            self._send_json(404, {"error": {"message": f"Not found: {path}"}})
            return

        content_length = int(self.headers.get("Content-Length") or "0")
        try:
            raw_body = self.rfile.read(content_length) if content_length > 0 else b""
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": {"message": "Invalid JSON body."}})
            return
        if not isinstance(body, dict):
            self._send_json(400, {"error": {"message": "Request body must be a JSON object."}})
            return

        self.server.fake.record_request(body)

        state = load_state(self.server.fake.state_path)
        loaded = [
            item for item in state.get("loaded", []) if isinstance(item, dict) and item.get("id")
        ]
        if not loaded:
            self._send_json(400, {"error": {"message": "No models loaded"}})
            return

        plan = _plan_response(body.get("messages"), state.get("scripts"))
        if plan.status_code != 200:
            self._send_json(
                plan.status_code,
                {"error": {"message": plan.error_message or "Request failed."}},
            )
            return

        model_id = str(body.get("model") or loaded[0]["id"])
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        self._send_streaming(completion_id, created, model_id, plan)

    def _send_streaming(
        self,
        completion_id: str,
        created: int,
        model_id: str,
        plan: _TurnPlan,
    ) -> None:
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

        def emit_chunk(delta: dict[str, Any], finish_reason: str | None = None) -> bool:
            payload = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_id,
                "choices": [
                    {
                        "index": 0,
                        "delta": delta,
                        "finish_reason": finish_reason,
                    }
                ],
            }
            return self._write_sse(json.dumps(payload))

        if plan.wait and self.server.fake.wait_stop(plan.wait):
            return
        for piece in plan.reasoning_pieces:
            if not emit_chunk({"reasoning_content": piece}):
                return
            if not self._pause():
                return

        for piece in plan.content_pieces:
            if not emit_chunk({"content": piece}):
                return
            if not self._pause():
                return

        for index, tc in enumerate(plan.tool_calls):
            call_id = f"call_{uuid.uuid4().hex[:12]}"
            args_pieces = _split_pieces(json.dumps(tc.arguments))
            for piece_idx, arg_piece in enumerate(args_pieces):
                if piece_idx == 0:
                    tc_delta: dict[str, Any] = {
                        "index": index,
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": arg_piece,
                        },
                    }
                else:
                    tc_delta = {
                        "index": index,
                        "function": {
                            "arguments": arg_piece,
                        },
                    }
                if not emit_chunk({"tool_calls": [tc_delta]}):
                    return
                if not self._pause():
                    return

        finish_reason = "tool_calls" if plan.tool_calls else "stop"
        if not emit_chunk({}, finish_reason=finish_reason):
            return
        self._write_sse("[DONE]")


class FakeLMStudio:
    """Threaded fake LM Studio server bound to 127.0.0.1."""

    def __init__(
        self,
        state_path: str | Path,
        port: int = 0,
        delay: float = 0.0,
    ) -> None:
        self.state_path = Path(state_path)
        self._requested_port = int(port)
        self.port = int(port)
        self.delay = float(delay)
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._server: _FakeHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        if self._server is None and self.port == 0:
            raise RuntimeError("FakeLMStudio has not been started yet.")
        return f"http://127.0.0.1:{self.port}"

    def record_request(self, body: dict[str, Any]) -> None:
        with self._lock:
            self.requests.append(body)

    def is_stopping(self) -> bool:
        return self._stop_event.is_set()

    def wait_stop(self, seconds: float) -> bool:
        return self._stop_event.wait(seconds)

    def start(self) -> None:
        if self._server is not None:
            return
        load_state(self.state_path)
        self._stop_event.clear()
        server = _FakeHTTPServer(("127.0.0.1", self._requested_port), _FakeRequestHandler)
        server.fake = self
        self._server = server
        self.port = int(server.server_address[1])
        self._thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name=f"fake-lmstudio-{self.port}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5.0)

    def __enter__(self) -> FakeLMStudio:
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a fake LM Studio HTTP server.")
    parser.add_argument("--port", type=int, default=1234, help="Port on 127.0.0.1.")
    parser.add_argument("--state", required=True, help="Path to shared state JSON file.")
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Pause in seconds between streamed pieces.",
    )
    args = parser.parse_args(argv)

    fake = FakeLMStudio(state_path=args.state, port=args.port, delay=args.delay)
    fake.start()

    stop_now = threading.Event()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        stop_now.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        while not stop_now.is_set():
            stop_now.wait(0.5)
    finally:
        fake.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
