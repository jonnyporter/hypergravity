"""Comprehensive test suite for the Hypergravity Mac agent daemon."""

from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest
from fastapi.testclient import TestClient

from hypergravity_server.agent import (
    build_system_prompt,
    parse_atem_fallback_tool_calls,
)
from hypergravity_server.config import (
    ServerConfig,
    get_memory_telemetry,
    load_or_create_config,
    parse_swapusage,
    parse_vm_stat,
)
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import (
    AccumulatedToolCall,
    LMStudioClient,
    ProgressCallback,
    StreamEvent,
    parse_load_progress_line,
)
from hypergravity_server.main import create_app
from hypergravity_server.models import ChatMessage, ModelInfo, SessionSummary
from hypergravity_server.pairing import (
    build_pairing_uri,
    render_qr_png,
    render_terminal_qr,
)
from hypergravity_server.tools import (
    WorkspaceSecurityError,
    build_tool_preview,
    edit_file,
    find_files,
    get_workspace_git_changes,
    git_diff,
    git_status,
    list_dir,
    read_file,
    resolve_workspace_path,
    run_command,
    search_files,
    write_file,
)

TEST_TOKEN = "test-secret-token-0123456789abcdef"


class MockLMStudioClient(LMStudioClient):
    """Deterministic mock of LM Studio CLI & SSE streaming for tests."""

    def __init__(
        self,
        *,
        loaded_models: list[str] | None = None,
        scripted_turns: list[list[StreamEvent]] | None = None,
        stream_delay: float = 0.0,
        turn_gates: dict[int, asyncio.Event] | None = None,
    ) -> None:
        super().__init__(base_url="http://127.0.0.1:1234")
        self.loaded_models: list[str] = list(loaded_models or [])
        self.scripted_turns: list[list[StreamEvent]] = list(scripted_turns or [])
        self.stream_delay = stream_delay
        self.turn_gates = turn_gates or {}
        self.load_calls: list[tuple[str, int]] = []
        self.unload_calls: int = 0
        self.recorded_requests: list[dict[str, Any]] = []
        self._turn_index = 0

    async def is_online(self) -> bool:
        return True

    async def get_loaded_models(self) -> list[str]:
        return list(self.loaded_models)

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="muse-glimmer-1.5-30b-mlx",
                display_name="Muse Glimmer 1.5 30B",
                architecture="muse_glimmer",
                params_label="30B",
                quant_format="MLX",
                size_bytes=17404952403,
                loaded="muse-glimmer-1.5-30b-mlx" in self.loaded_models,
                is_abliterated=False,
                is_vision=True,
                fits_in_memory=True,
            ),
            ModelInfo(
                id="muse-glimmer-1.5-30b-abliterated-qad-mlx",
                display_name="Muse Glimmer 1.5 30B Abliterated QAD",
                architecture="muse_glimmer",
                params_label="30B",
                quant_format="MLX",
                size_bytes=17404984831,
                loaded="muse-glimmer-1.5-30b-abliterated-qad-mlx" in self.loaded_models,
                is_abliterated=True,
                is_vision=True,
                fits_in_memory=True,
            ),
        ]

    async def load_model_streaming(
        self,
        model_id: str,
        context_length: int = 32768,
        progress_cb: ProgressCallback | None = None,
    ) -> None:
        self.load_calls.append((model_id, context_length))
        if progress_cb is not None:
            for pct, detail in [
                (0.25, "Loading 25%..."),
                (0.65, "Loading 65%..."),
                (1.0, f"Loaded {model_id}"),
            ]:
                res = progress_cb(pct, detail)
                if asyncio.iscoroutine(res):
                    await res
        self.loaded_models = [model_id]

    async def load_model(self, model_id: str, context_length: int = 32768) -> None:
        await self.load_model_streaming(model_id, context_length=context_length)

    async def unload_all(self) -> None:
        self.unload_calls += 1
        self.loaded_models = []

    async def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
    ) -> AsyncIterator[StreamEvent]:
        idx = self._turn_index
        self._turn_index += 1
        self.recorded_requests.append(
            {"model_id": model_id, "messages": messages, "tools": tools}
        )
        events = (
            self.scripted_turns.pop(0)
            if self.scripted_turns
            else [
                StreamEvent(kind="content_delta", text="Done."),
                StreamEvent(kind="done", finish_reason="stop"),
            ]
        )
        for ev in events:
            if self.stream_delay > 0:
                await asyncio.sleep(self.stream_delay)
            yield ev
            gate = self.turn_gates.get(idx)
            if gate is not None and ev.kind == "content_delta":
                await gate.wait()


@pytest.fixture
def workspace() -> Any:
    # Create the workspace outside any git repo. pytest's tmp_path /
    # basetemp can fall back to the CWD when TMPDIR is unset, which
    # puts "non-git" workspaces inside the hypergravity repo itself
    # and git correctly reports them as inside a work tree.
    import shutil
    import tempfile

    base = Path(os.environ.get("TMPDIR") or "/tmp")
    tmp_dir = Path(tempfile.mkdtemp(prefix="hg-tests-", dir=str(base)))
    ws = tmp_dir / "workspace"
    ws.mkdir()
    (ws / "hello.txt").write_text("line one\nline two\nline three\n", encoding="utf-8")
    sub = ws / "src"
    sub.mkdir()
    (sub / "app.py").write_text(
        'def greet(name):\n    return f"Hello, {name}!"\n', encoding="utf-8"
    )
    yield ws
    shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture
def git_workspace(workspace: Path) -> Path:
    subprocess.run(["git", "init", "-b", "main"], cwd=workspace, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@hypergravity.dev"], cwd=workspace, check=True)
    subprocess.run(["git", "config", "user.name", "Hypergravity Test"], cwd=workspace, check=True)
    subprocess.run(["git", "add", "."], cwd=workspace, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=workspace, check=True, capture_output=True)
    return workspace


def _make_test_app(
    tmp_path: Path,
    workspace: Path,
    mock_lm: MockLMStudioClient | None = None,
):
    cfg = ServerConfig(
        token=TEST_TOKEN,
        port=8765,
        lm_studio_url="http://127.0.0.1:1234",
        default_model="muse-glimmer-1.5-30b-mlx",
        default_workspace=str(workspace),
    )
    db = Database(tmp_path / "test_hypergravity.db")
    lm = mock_lm or MockLMStudioClient(loaded_models=["muse-glimmer-1.5-30b-mlx"])
    app = create_app(
        config=cfg, db=db, lmstudio=lm, enable_mdns=False, enable_wormhole=False
    )
    return app, lm, db


def _auth_headers(token: str = TEST_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_who_takes_over_gets_a_model_of_its_own(tmp_path: Path, workspace: Path) -> None:
    app, _, _ = _make_test_app(tmp_path, workspace)
    with TestClient(app) as client:
        model_of = app.state.steps._default_model_of
        assert client.portal is not None
        assert client.portal.call(model_of, "local") == "muse-glimmer-1.5-30b-mlx"
        assert client.portal.call(model_of, "codex") == "default"


def _receive_until(ws, predicate, max_events: int = 80) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for _ in range(max_events):
        ev = ws.receive_json()
        collected.append(ev)
        if predicate(ev):
            return collected
    raise AssertionError(f"Did not receive expected event. Saw: {collected}")


# ---------------------------------------------------------------------------
# 1. Config, Pairing, Auth, and Memory Telemetry Tests
# ---------------------------------------------------------------------------


def test_config_creation_permissions_and_pairing(tmp_path: Path) -> None:
    cfg_path = tmp_path / "conf" / "config.json"
    cfg = load_or_create_config(cfg_path)
    assert cfg_path.exists()
    mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
    assert mode == 0o600
    assert len(cfg.token) >= 32
    assert cfg.port == 8765

    cfg2 = load_or_create_config(cfg_path)
    assert cfg2.token == cfg.token

    uri = build_pairing_uri(
        "http://192.168.1.8:8765", "http://100.64.0.5:8765", cfg.token, "MacBook-Pro"
    )
    assert uri.startswith("hypergravity://pair?")
    assert "token=" in uri
    assert "MacBook-Pro" in uri

    terminal_qr = render_terminal_qr(uri)
    assert len(terminal_qr.strip()) > 20

    png = render_qr_png(uri)
    assert png.startswith(b"\x89PNG")


def test_memory_telemetry_parsers_and_status(tmp_path: Path, workspace: Path) -> None:
    sample_vm_stat = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free: 10000.\n"
        "Pages active: 800000.\n"
        "Pages wired down: 500000.\n"
        "Pages purgeable: 20000.\n"
        "Anonymous pages: 1000000.\n"
        "Pages occupied by compressor: 100000.\n"
    )
    page_size, counts = parse_vm_stat(sample_vm_stat)
    assert page_size == 16384
    assert counts["pages wired down"] == 500000
    assert counts["anonymous pages"] == 1000000

    assert round(parse_swapusage("total = 8192.00M  used = 4096.00M  free = 4096.00M"), 2) == 4.0
    assert round(parse_swapusage("total = 8.00G  used = 2.50G  free = 5.50G"), 2) == 2.5

    mem = get_memory_telemetry()
    assert mem["memory_total_gb"] > 0
    assert 0.0 <= mem["memory_used_gb"] <= mem["memory_total_gb"]
    assert 0.0 <= mem["memory_available_gb"] <= mem["memory_total_gb"]
    assert mem["swap_used_gb"] >= 0.0

    app, _, _ = _make_test_app(tmp_path, workspace)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["app"] == "Hypergravity"
        assert health.json()["version"] == "2.0.0"

        # Unauthorized rejected
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/sessions").status_code == 401
        assert client.get("/api/models", headers=_auth_headers("wrong")).status_code == 401

        status_resp = client.get("/api/status", headers=_auth_headers())
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["lm_studio_online"] is True
        assert body["loaded_models"] == ["muse-glimmer-1.5-30b-mlx"]
        assert body["memory_total_gb"] > 0
        assert "memory_used_gb" in body
        assert "memory_available_gb" in body
        assert "swap_used_gb" in body

        pairing_resp = client.get("/api/pairing", headers=_auth_headers())
        assert pairing_resp.status_code == 200
        assert pairing_resp.json()["pairing_uri"].startswith("hypergravity://pair?")

        qr_resp = client.get("/api/pairing/qr.png", headers=_auth_headers())
        assert qr_resp.status_code == 200
        assert qr_resp.headers["content-type"] == "image/png"
        assert qr_resp.content.startswith(b"\x89PNG")


# ---------------------------------------------------------------------------
# 2. Workspace Sandboxing, All Tools, Live Streaming Command, Git Endpoints
# ---------------------------------------------------------------------------


def test_workspace_path_traversal_blocked(tmp_path: Path, workspace: Path) -> None:
    with pytest.raises(WorkspaceSecurityError):
        resolve_workspace_path(workspace, "../../etc/passwd")

    with pytest.raises(WorkspaceSecurityError):
        resolve_workspace_path(workspace, "src/../../../etc/passwd")

    with pytest.raises(WorkspaceSecurityError):
        resolve_workspace_path(workspace, "/etc/passwd")

    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("top secret", encoding="utf-8")
    escape_link = workspace / "escape_link.txt"
    escape_link.symlink_to(outside_file)

    with pytest.raises(WorkspaceSecurityError):
        read_file(workspace, "escape_link.txt")

    with pytest.raises(WorkspaceSecurityError):
        write_file(workspace, "../outside_write.txt", "nope")


@pytest.mark.asyncio
async def test_workspace_tools_streaming_and_git(git_workspace: Path) -> None:
    # 1. list_dir
    listing = list_dir(git_workspace, ".")
    assert "src/" in listing
    assert "hello.txt" in listing

    # 2. find_files
    found_py = find_files(git_workspace, "*.py")
    assert "src/app.py" in found_py
    assert "hello.txt" not in found_py

    # 3. read_file
    content = read_file(git_workspace, "hello.txt", start_line=2, end_line=3)
    assert re.fullmatch(r"File: hello\.txt \(lines 2-3 of \d+\)\nline two\nline three", content)

    # 4. search_files
    found = await search_files(git_workspace, "Hello", glob="*.py")
    assert "app.py" in found

    # 5. edit_file preview + apply
    edit_preview = build_tool_preview(
        git_workspace,
        "edit_file",
        {
            "path": "src/app.py",
            "old_text": 'return f"Hello, {name}!"',
            "new_text": 'return f"Hi, {name}!"',
        },
    )
    assert edit_preview.diff_preview is not None
    assert "--- a/src/app.py" in edit_preview.diff_preview
    assert '-    return f"Hello, {name}!"' in edit_preview.diff_preview
    assert '+    return f"Hi, {name}!"' in edit_preview.diff_preview
    assert "Hello," in (git_workspace / "src/app.py").read_text(encoding="utf-8")

    edit_out = edit_file(
        git_workspace,
        "src/app.py",
        'return f"Hello, {name}!"',
        'return f"Hi, {name}!"',
    )
    assert "Successfully edited src/app.py" in edit_out

    # 6. write_file preview + apply
    write_preview = build_tool_preview(
        git_workspace,
        "write_file",
        {"path": "notes/todo.md", "content": "# Todo\n- Ship Hypergravity\n"},
    )
    assert write_preview.diff_preview is not None
    assert "--- /dev/null" in write_preview.diff_preview
    assert not (git_workspace / "notes/todo.md").exists()

    write_out = write_file(
        git_workspace, "notes/todo.md", "# Todo\n- Ship Hypergravity\n"
    )
    assert "Created notes/todo.md" in write_out

    # 7. git_status & git_diff
    st = await git_status(git_workspace)
    assert "src/app.py" in st
    assert "notes/todo.md" in st

    df = await git_diff(git_workspace, "src/app.py")
    assert '-    return f"Hello, {name}!"' in df
    assert '+    return f"Hi, {name}!"' in df

    # git_diff path traversal blocked
    with pytest.raises(WorkspaceSecurityError):
        await git_diff(git_workspace, "../../etc/passwd")

    # 8. get_workspace_git_changes
    changes = await get_workspace_git_changes(git_workspace)
    assert changes["is_git_repo"] is True
    assert changes["branch"] == "main"
    by_path = {f["path"]: f for f in changes["files"]}
    assert by_path["src/app.py"]["status"] == "M"
    assert '+    return f"Hi, {name}!"' in by_path["src/app.py"]["diff"]
    assert by_path["notes/todo.md"]["status"] == "?"
    assert "--- /dev/null" in by_path["notes/todo.md"]["diff"]

    # 9. run_command with streaming output deltas
    deltas: list[str] = []

    async def on_delta(chunk: str) -> None:
        deltas.append(chunk)

    cmd_out = await run_command(
        git_workspace,
        "echo chunk_one; sleep 0.05; echo chunk_two >&2",
        on_output_delta=on_delta,
    )
    assert "exit_code: 0" in cmd_out
    assert "chunk_one" in cmd_out
    assert "chunk_two" in cmd_out
    joined_deltas = "".join(deltas)
    assert "chunk_one" in joined_deltas
    assert "chunk_two" in joined_deltas


def test_session_changes_and_file_viewer_endpoints(
    tmp_path: Path, git_workspace: Path
) -> None:
    # Modify a tracked file and add an untracked file
    (git_workspace / "hello.txt").write_text("line one\nchanged\nline three\n", encoding="utf-8")
    (git_workspace / "new_file.txt").write_text("brand new\n", encoding="utf-8")

    app, _, _ = _make_test_app(tmp_path, git_workspace)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(git_workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        changes_resp = client.get(
            f"/api/sessions/{sid}/changes", headers=_auth_headers()
        )
        assert changes_resp.status_code == 200
        cdata = changes_resp.json()
        assert cdata["is_git_repo"] is True
        assert cdata["branch"] == "main"
        paths = {f["path"] for f in cdata["files"]}
        assert "hello.txt" in paths
        assert "new_file.txt" in paths

        file_resp = client.get(
            f"/api/sessions/{sid}/file",
            params={"path": "src/app.py"},
            headers=_auth_headers(),
        )
        assert file_resp.status_code == 200
        fdata = file_resp.json()
        assert fdata["path"] == "src/app.py"
        assert fdata["line_count"] == 2
        assert "def greet" in fdata["content"]

        # Traversal blocked with 403
        escape_resp = client.get(
            f"/api/sessions/{sid}/file",
            params={"path": "../../etc/passwd"},
            headers=_auth_headers(),
        )
        assert escape_resp.status_code == 403

        # Missing file returns 404
        missing_resp = client.get(
            f"/api/sessions/{sid}/file",
            params={"path": "does_not_exist.txt"},
            headers=_auth_headers(),
        )
        assert missing_resp.status_code == 404


# ---------------------------------------------------------------------------
# 3. LM Studio SSE, Model Metadata/Sorting, Streaming Load Progress, ATEM Fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lmstudio_sse_streaming_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    sse_payload = "\n".join(
        [
            'data: {"choices":[{"delta":{"reasoning_content":"Step 1. "}}]}',
            'data: {"choices":[{"delta":{"reasoning_content":"Step 2."}}]}',
            'data: {"choices":[{"delta":{"content":"Checking files."}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_42","type":"function","function":{"name":"read_file","arguments":"{\\"path\\":"}}]}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"hello.txt\\"}"}}]}}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}',
            "data: [DONE]",
            "",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse_payload.encode("utf-8"),
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    client = LMStudioClient("http://127.0.0.1:1234")
    events: list[StreamEvent] = []
    async for ev in client.stream_chat_completion(
        model_id="muse-glimmer-1.5-30b-mlx",
        messages=[{"role": "user", "content": "read hello.txt"}],
    ):
        events.append(ev)

    assert "".join(e.text for e in events if e.kind == "reasoning_delta") == "Step 1. Step 2."
    assert "".join(e.text for e in events if e.kind == "content_delta") == "Checking files."
    tool_events = [e for e in events if e.kind == "tool_calls"]
    assert len(tool_events) == 1
    assert tool_events[0].tool_calls[0].name == "read_file"


@pytest.mark.asyncio
async def test_lmstudio_model_sorting_metadata_and_fits_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_lms_ls = json.dumps(
        [
            {
                "type": "llm",
                "modelKey": "qwen4-35b-a3b-abliterated-ud",
                "format": "gguf",
                "path": "SC117/Qwen4-35B.gguf",
                "displayName": "Qwen4 35B A3B Abliterated UD",
                "paramsString": "35B-A3B",
                "architecture": "qwen4",
                "sizeBytes": 33_000_000_000,  # Exceeds ~28 GiB on 36 GiB Mac
                "vision": False,
            },
            {
                "type": "embedding",
                "modelKey": "nomic-embed",
                "displayName": "Nomic Embed",
                "sizeBytes": 100_000_000,
            },
            {
                "type": "llm",
                "modelKey": "gemma-4-31b-it",
                "format": "gguf",
                "path": "google/gemma-4-31b.gguf",
                "displayName": "Gemma 4 31B",
                "paramsString": "31B",
                "architecture": "gemma4",
                "sizeBytes": 19_000_000_000,
                "vision": True,
            },
            {
                "type": "llm",
                "modelKey": "muse-glimmer-1.5-30b-abliterated-qad-mlx",
                "format": "safetensors",
                "path": "lukejstern/Muse-Glimmer-1.5-30B-MLX-4bit",
                "displayName": "Muse Glimmer 1.5 30B Abliterated QAD",
                "paramsString": "30B",
                "architecture": "muse_glimmer",
                "sizeBytes": 17_404_984_831,
                "vision": True,
            },
            {
                "type": "llm",
                "modelKey": "muse-glimmer-1.5-30b-mlx",
                "format": "safetensors",
                "path": "lmstudio-community/Muse-Glimmer-1.5-30B-MLX-4bit",
                "displayName": "Muse Glimmer 1.5 30B",
                "paramsString": "30B",
                "architecture": "muse_glimmer",
                "sizeBytes": 17_404_952_403,
                "vision": True,
            },
        ]
    )

    # Simulate 36 GiB unified memory Mac.
    monkeypatch.setattr(
        "hypergravity_server.lmstudio.get_total_memory_bytes",
        lambda: 36 * (1024 ** 3),
    )

    client = LMStudioClient()

    async def fake_run_lms(args: list[str], timeout: float = 10.0):
        if args == ["ls", "--json"]:
            return (0, fake_lms_ls, "")
        if args == ["ps", "--json"]:
            # Mark gemma-4-31b-it as loaded to verify loaded-first sorting!
            return (0, json.dumps([{"modelKey": "gemma-4-31b-it"}]), "")
        return (0, "", "")

    monkeypatch.setattr(client, "_run_lms", fake_run_lms)
    models = await client.list_models()

    # Loaded first -> Muse Glimmer standard -> Muse Glimmer abliterated -> alphabetical others.
    assert [m.id for m in models] == [
        "gemma-4-31b-it",
        "muse-glimmer-1.5-30b-mlx",
        "muse-glimmer-1.5-30b-abliterated-qad-mlx",
        "qwen4-35b-a3b-abliterated-ud",
    ]
    by_id = {m.id: m for m in models}
    assert by_id["gemma-4-31b-it"].loaded is True
    assert by_id["gemma-4-31b-it"].quant_format == "GGUF"
    assert by_id["gemma-4-31b-it"].params_label == "31B"
    assert by_id["gemma-4-31b-it"].fits_in_memory is True

    assert by_id["muse-glimmer-1.5-30b-mlx"].quant_format == "MLX"
    assert by_id["muse-glimmer-1.5-30b-mlx"].params_label == "30B"
    assert by_id["muse-glimmer-1.5-30b-mlx"].is_vision is True
    assert by_id["muse-glimmer-1.5-30b-abliterated-qad-mlx"].is_abliterated is True

    assert by_id["qwen4-35b-a3b-abliterated-ud"].quant_format == "GGUF"
    assert by_id["qwen4-35b-a3b-abliterated-ud"].fits_in_memory is False


@pytest.mark.asyncio
async def test_lmstudio_load_model_streaming_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prog, clean = parse_load_progress_line("\x1b[32mLoading model... 65%\x1b[0m")
    assert prog == 0.65
    assert clean == "Loading model... 65%"

    # Create a tiny fake `lms` script that prints progress percentages with \r and \n.
    fake_lms = tmp_path / "fake_lms.py"
    fake_lms.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if sys.argv[1] == 'ps':\n"
        "    print('[]')\n"
        "elif sys.argv[1] == 'load':\n"
        "    sys.stdout.write('Loading tensors... 20%\\r')\n"
        "    sys.stdout.flush()\n"
        "    sys.stdout.write('Loading tensors... 75%\\n')\n"
        "    sys.stdout.flush()\n"
        "    sys.stderr.write('Finalizing 100%\\n')\n"
        "    sys.stderr.flush()\n",
        encoding="utf-8",
    )
    fake_lms.chmod(0o755)

    monkeypatch.setattr(
        "hypergravity_server.lmstudio.find_lms_binary", lambda: str(fake_lms)
    )

    client = LMStudioClient()
    updates: list[tuple[float, str]] = []

    async def cb(p: float, d: str) -> None:
        updates.append((p, d))

    await client.load_model_streaming("test-model", context_length=16384, progress_cb=cb)
    progresses = [p for p, _ in updates]
    assert any(abs(p - 0.20) < 0.01 for p in progresses)
    assert any(abs(p - 0.75) < 0.01 for p in progresses)
    assert progresses[-1] == 1.0


def test_atem_fallback_parser() -> None:
    # Dedicated ATEM block parses and generates a unique call ID.
    raw = (
        "<atem:function_calls>\n"
        '<atem:invoke name="read_file">\n'
        '<atem:parameter name="path">hello.txt</atem:parameter>\n'
        '<atem:parameter name="start_line">1</atem:parameter>\n'
        "</atem:invoke>\n"
        "</atem:function_calls>"
    )
    cleaned, calls = parse_atem_fallback_tool_calls(raw)
    assert cleaned == ""
    assert len(calls) == 1
    assert calls[0].name == "read_file"
    assert json.loads(calls[0].arguments_json) == {
        "path": "hello.txt",
        "start_line": 1,
        "end_line": 250,
    }

    # Fenced markdown documentation examples and mixed prose MUST remain inert (H14).
    fenced = (
        "Here is an example of ATEM syntax:\n"
        "```xml\n"
        "<atem:function_calls>\n"
        '<atem:invoke name="list_dir"><atem:parameter name="path">.</atem:parameter></atem:invoke>\n'
        "</atem:function_calls>\n"
        "```\n"
    )
    cleaned_fenced, calls_fenced = parse_atem_fallback_tool_calls(fenced)
    assert calls_fenced == []
    assert cleaned_fenced == fenced

    mixed_prose = (
        "Let me explain how tool calls work:\n"
        "<atem:function_calls>\n"
        '<atem:invoke name="list_dir"><atem:parameter name="path">.</atem:parameter></atem:invoke>\n'
        "</atem:function_calls>"
    )
    cleaned_prose, calls_prose = parse_atem_fallback_tool_calls(mixed_prose)
    assert calls_prose == []
    assert cleaned_prose == mixed_prose


# ---------------------------------------------------------------------------
# 4. Session CRUD, Schema Migration, Workspace Browser
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_db_legacy_schema_migration(tmp_path: Path, workspace: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Create an older v1 sessions table without agent_mode/context_length/plan_steps_json/current_focus
    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_path TEXT NOT NULL,
                model_id TEXT NOT NULL,
                reasoning_effort TEXT NOT NULL DEFAULT 'medium',
                auto_approve INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await conn.execute(
            """
            INSERT INTO sessions (id, title, workspace_path, model_id, reasoning_effort, auto_approve, created_at, updated_at)
            VALUES ('legacy-1', 'Old Chat', ?, 'muse-glimmer-1.5-30b-mlx', 'medium', 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (str(workspace),),
        )
        await conn.commit()

    db = Database(db_path)
    await db.init()
    sess = await db.get_session("legacy-1")
    assert sess is not None
    assert sess.agent_mode == "agent"
    assert sess.sandbox_policy == "workspace"
    assert sess.context_length == 32768
    assert sess.plan_steps == []
    assert sess.current_focus is None


def test_session_crud_and_workspace_browser(tmp_path: Path, workspace: Path) -> None:
    app, _, _ = _make_test_app(tmp_path, workspace)
    with TestClient(app) as client:
        ws_resp = client.get(
            "/api/workspaces",
            params={"path": str(workspace)},
            headers=_auth_headers(),
        )
        assert ws_resp.status_code == 200
        ws_data = ws_resp.json()
        assert ws_data["current_path"] == str(workspace.resolve())
        assert any(e["name"] == "src" and e["is_dir"] for e in ws_data["entries"])

        create_resp = client.post(
            "/api/sessions",
            json={
                "title": "Refactor App",
                "workspace_path": str(workspace),
                "model_id": "muse-glimmer-1.5-30b-mlx",
                "reasoning_effort": "high",
                "agent_mode": "plan",
                "context_length": 65536,
                "auto_approve": False,
            },
            headers=_auth_headers(),
        )
        assert create_resp.status_code == 200
        sess = create_resp.json()
        sid = sess["id"]
        assert sess["agent_mode"] == "plan"
        assert sess["context_length"] == 65536
        assert sess["plan_steps"] == []
        assert sess["current_focus"] is None
        assert sess["has_pending_question"] is False

        patch_resp = client.patch(
            f"/api/sessions/{sid}",
            json={
                "reasoning_effort": "xhigh",
                "agent_mode": "auto",
                "context_length": 131072,
                "auto_approve": True,
            },
            headers=_auth_headers(),
        )
        assert patch_resp.status_code == 200
        patched = patch_resp.json()
        assert patched["reasoning_effort"] == "xhigh"
        assert patched["agent_mode"] == "auto"
        assert patched["context_length"] == 131072
        assert patched["auto_approve"] is True

        detail_resp = client.get(f"/api/sessions/{sid}", headers=_auth_headers())
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["pending_approvals"] == []
        assert detail["pending_questions"] == []
        assert detail["queued_steers"] == []

        del_resp = client.delete(f"/api/sessions/{sid}", headers=_auth_headers())
        assert del_resp.status_code == 200
        assert del_resp.json() == {"deleted": True}


# ---------------------------------------------------------------------------
# 5. Agent Loop: Autoload + Progress, Plan/Focus, Ask User (WS + REST),
#    Agent Modes, Streaming Run Command, Approvals, Steering (Queue/Cancel/Interrupt)
# ---------------------------------------------------------------------------


def test_agent_loop_autoload_progress_plan_focus_and_ws_load_model(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=[],
        scripted_turns=[
            [
                StreamEvent(kind="reasoning_delta", text="Planning work."),
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_focus",
                            name="update_focus",
                            arguments_json=json.dumps({"focus": "Inspecting hello.txt"}),
                        ),
                        AccumulatedToolCall(
                            id="call_plan",
                            name="update_plan",
                            arguments_json=json.dumps(
                                {
                                    "steps": [
                                        {"title": "Read hello.txt", "status": "in_progress"},
                                        {"title": "Summarize findings", "status": "pending"},
                                    ]
                                }
                            ),
                        ),
                        AccumulatedToolCall(
                            id="call_read",
                            name="read_file",
                            arguments_json=json.dumps({"path": "hello.txt"}),
                        ),
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="The file says line one."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )

    app, lm, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={
                "workspace_path": str(workspace),
                "reasoning_effort": "high",
                "context_length": 65536,
            },
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

            ws.send_json(
                {
                    "type": "send_message",
                    "content": "Read hello.txt",
                    "images": ["data:image/png;base64,iVBORw0KGgo="],
                }
            )
            events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

            # Verify WS load_model streams model_load_progress events
            ws.send_json(
                {
                    "type": "load_model",
                    "model_id": "muse-glimmer-1.5-30b-abliterated-qad-mlx",
                    "context_length": 32768,
                }
            )
            load_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        assert lm.load_calls[0] == ("muse-glimmer-1.5-30b-mlx", 65536)
        assert any(e.get("type") == "model_load_progress" for e in events)
        assert any(
            e.get("type") == "focus_updated" and e.get("focus") == "Inspecting hello.txt"
            for e in events
        )
        assert any(
            e.get("type") == "plan_updated" and len(e.get("steps", [])) == 2
            for e in events
        )
        assert any(
            e.get("type") == "model_load_progress"
            and e.get("model_id") == "muse-glimmer-1.5-30b-abliterated-qad-mlx"
            and e.get("progress") == 0.65
            for e in load_events
        )

        # Verify plan_steps, current_focus, and switched model persisted in SQLite
        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["session"]["current_focus"] == "Inspecting hello.txt"
        assert len(detail["session"]["plan_steps"]) == 2
        assert detail["session"]["plan_steps"][0]["title"] == "Read hello.txt"
        assert detail["session"]["model_id"] == "muse-glimmer-1.5-30b-abliterated-qad-mlx"


def test_ask_user_tool_via_ws_and_rest(tmp_path: Path, workspace: Path) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_q1",
                            name="ask_user",
                            arguments_json=json.dumps(
                                {
                                    "question": "Which auth method?",
                                    "options": ["Bearer token", "mTLS"],
                                    "allow_custom": True,
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_q2",
                            name="ask_user",
                            arguments_json=json.dumps(
                                {
                                    "question": "Target port?",
                                    "options": ["8765", "9000"],
                                    "allow_custom": True,
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Configured Bearer on 8765."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )

    app, lm, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Configure auth"})

            ev1 = _receive_until(ws, lambda e: e.get("type") == "question_required")
            q1 = ev1[-1]["question"]
            assert q1["question"] == "Which auth method?"
            assert q1["options"] == ["Bearer token", "mTLS"]

            # Session reports has_pending_question=True
            detail_mid = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
            assert detail_mid["session"]["has_pending_question"] is True
            assert len(detail_mid["pending_questions"]) == 1

            # Answer first question via WebSocket
            ws.send_json(
                {
                    "type": "question_answer",
                    "question_id": q1["id"],
                    "answer": "Bearer token",
                }
            )

            ev2 = _receive_until(ws, lambda e: e.get("type") == "question_required")
            q2 = ev2[-1]["question"]
            assert q2["question"] == "Target port?"

            # Answer second question via REST fallback
            rest_resp = client.post(
                f"/api/questions/{q2['id']}",
                json={"answer": "8765"},
                headers=_auth_headers(),
            )
            assert rest_resp.status_code == 200
            assert rest_resp.json() == {"question_id": q2["id"], "answer": "8765"}

            _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        # Verify model received both user answers in tool results
        final_req_msgs = lm.recorded_requests[2]["messages"]
        tool_contents = [m["content"] for m in final_req_msgs if m["role"] == "tool"]
        assert any("Bearer token" in c for c in tool_contents)
        assert any("8765" in c for c in tool_contents)

        detail_after = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail_after["session"]["has_pending_question"] is False
        assert detail_after["pending_questions"] == []


def test_agent_modes_enforcement_ask_plan_and_auto(
    tmp_path: Path, workspace: Path
) -> None:
    # 1. Plan mode blocks write_file & run_command (read-only), allows update_plan
    mock_plan = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_blocked_write",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "blocked.txt", "content": "should not write"}
                            ),
                        ),
                        AccumulatedToolCall(
                            id="call_plan_ok",
                            name="update_plan",
                            arguments_json=json.dumps(
                                {"steps": [{"title": "Draft plan", "status": "done"}]}
                            ),
                        ),
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Ready for Agent mode."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, lm, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_plan)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "plan"},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Plan the refactor"})
            events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        assert not any(e.get("type") == "approval_required" for e in events)
        assert not (workspace / "blocked.txt").exists()
        # System prompt instructs plan mode behavior
        assert "update_plan" in lm.recorded_requests[0]["messages"][0]["content"]
        assert "PLAN" in lm.recorded_requests[0]["messages"][0]["content"]
        # Tool result tells model session is read-only
        turn2_tools = [
            m["content"]
            for m in lm.recorded_requests[1]["messages"]
            if m["role"] == "tool"
        ]
        assert any("read-only" in c for c in turn2_tools)

    # 2. Auto mode executes write_file & run_command automatically with live output deltas
    mock_auto = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_auto_write",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "auto_mode.txt", "content": "autonomous!\n"}
                            ),
                        ),
                        AccumulatedToolCall(
                            id="call_auto_cmd",
                            name="run_command",
                            arguments_json=json.dumps(
                                {"command": "echo live_stream_line"}
                            ),
                        ),
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="All done autonomously."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app2, _, _ = _make_test_app(tmp_path / "auto", workspace, mock_lm=mock_auto)
    with TestClient(app2) as client:
        sid = client.post(
            "/api/sessions",
            json={
                "workspace_path": str(workspace),
                "agent_mode": "auto",
                "auto_approve": False,
            },
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Create file and run echo"})
            events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        assert not any(e.get("type") == "approval_required" for e in events)
        assert (workspace / "auto_mode.txt").read_text(encoding="utf-8") == "autonomous!\n"
        deltas = [e for e in events if e.get("type") == "tool_output_delta"]
        assert any("live_stream_line" in d["delta"] for d in deltas)


def test_steering_idle_queue_and_cancel(tmp_path: Path, workspace: Path) -> None:
    # 1. Steer when idle behaves like send_message.
    mock_idle = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Handled idle steer."),
                StreamEvent(kind="done", finish_reason="stop"),
            ]
        ],
    )
    app_idle, _, _ = _make_test_app(tmp_path / "idle", workspace, mock_lm=mock_idle)
    with TestClient(app_idle) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "steer", "content": "Hello from steer", "mode": "queue"})
            events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert any(
                e.get("type") == "content_delta" and "Handled idle steer" in e["delta"]
                for e in events
            )

    # 2. Queue two steers while waiting for approval, cancel one, approve tool -> remaining steer applies cleanly!
    mock_queue = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_w1",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "step1.txt", "content": "step1\n"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Applied your queued steer!"),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app_q, lm_q, _ = _make_test_app(tmp_path / "queue", workspace, mock_lm=mock_queue)
    with TestClient(app_q) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "agent", "auto_approve": False},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Write step1.txt"})
            ev_app = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            approval_id = ev_app[-1]["approval"]["id"]

            # Queue two steers while paused on approval
            ws.send_json({"type": "steer", "content": "Keep this steer", "mode": "queue"})
            q1_ev = _receive_until(ws, lambda e: e.get("type") == "steer_queued")[-1]
            steer1_id = q1_ev["steer"]["id"]

            ws.send_json({"type": "steer", "content": "Cancel this steer", "mode": "queue"})
            q2_ev = _receive_until(ws, lambda e: e.get("type") == "steer_queued")[-1]
            steer2_id = q2_ev["steer"]["id"]

            # GET session detail exposes queued_steers
            detail_q = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
            assert len(detail_q["queued_steers"]) == 2

            # Cancel second steer
            ws.send_json({"type": "cancel_steer", "steer_id": steer2_id})
            cancel_ev = _receive_until(ws, lambda e: e.get("type") == "steer_cancelled")[-1]
            assert cancel_ev["steer_id"] == steer2_id

            # Now approve tool -> tool runs, then steer1 is applied before next LLM step
            ws.send_json(
                {
                    "type": "approval_decision",
                    "approval_id": approval_id,
                    "decision": "approve",
                }
            )
            rest_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        applied_events = [e for e in rest_events if e.get("type") == "steer_applied"]
        assert len(applied_events) == 1
        assert applied_events[0]["steer_id"] == steer1_id
        assert applied_events[0]["message"]["role"] == "steer"
        assert applied_events[0]["message"]["content"] == "Keep this steer"

        # Verify second LLM call received [User steering update]: Keep this steer
        turn2_msgs = lm_q.recorded_requests[1]["messages"]
        assert any(
            m["role"] == "user"
            and "[User steering update]: Keep this steer" in str(m["content"])
            for m in turn2_msgs
        )
        assert not any("Cancel this steer" in str(m["content"]) for m in turn2_msgs)


def test_steering_interrupt_cancels_current_stream_and_resumes(
    tmp_path: Path, workspace: Path
) -> None:
    gate = asyncio.Event()
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        turn_gates={0: gate},  # Turn 0 pauses after first content delta until cancelled
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Partial answer before interrupt..."),
                StreamEvent(kind="content_delta", text="NEVER REACHED"),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
            [
                StreamEvent(kind="content_delta", text="Pivoted immediately to new direction!"),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )

    app, lm, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Write a long essay"})

            # Wait until first partial content delta arrives (turn 0 is now blocked on gate)
            _receive_until(
                ws,
                lambda e: e.get("type") == "content_delta"
                and "Partial answer" in e.get("delta", ""),
            )

            # Send interrupt steer!
            ws.send_json(
                {
                    "type": "steer",
                    "content": "Actually just give me 3 bullets",
                    "mode": "interrupt",
                }
            )

            after_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        assert any(e.get("type") == "steer_queued" for e in after_events)
        assert any(e.get("type") == "steer_applied" for e in after_events)
        assert any(
            e.get("type") == "content_delta"
            and "Pivoted immediately" in e.get("delta", "")
            for e in after_events
        )
        assert not any("NEVER REACHED" in str(e) for e in after_events)

        # Verify partial assistant message was preserved and steer message persisted
        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        roles = [m["role"] for m in detail["messages"]]
        assert roles == ["user", "assistant", "steer", "assistant"]
        assert "Partial answer" in detail["messages"][1]["content"]
        assert detail["messages"][2]["content"] == "Actually just give me 3 bullets"
        assert "Pivoted immediately" in detail["messages"][3]["content"]

        # Verify second LLM request included the steering update
        turn2_msgs = lm.recorded_requests[1]["messages"]
        assert any(
            "[User steering update]: Actually just give me 3 bullets" in str(m["content"])
            for m in turn2_msgs
        )


def test_approval_gate_ws_approve_reject_and_rest_approve_session(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_edit",
                            name="edit_file",
                            arguments_json=json.dumps(
                                {
                                    "path": "hello.txt",
                                    "old_text": "line two",
                                    "new_text": "line TWO updated",
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_write_rej",
                            name="write_file",
                            arguments_json=json.dumps(
                                {
                                    "path": "should_not_exist.txt",
                                    "content": "rejected content",
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_cmd",
                            name="run_command",
                            arguments_json=json.dumps({"command": "echo approved_session"}),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_write_asked",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "asked.txt", "content": "asked again\n"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_write_auto",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "auto.txt", "content": "auto approved!\n"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="All done."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )

    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "agent", "auto_approve": False},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Do edits"})

            # 1. Approve edit_file via WS
            ev1 = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            a1 = ev1[-1]["approval"]
            assert a1["tool_name"] == "edit_file"
            assert "line TWO updated" not in (workspace / "hello.txt").read_text(encoding="utf-8")
            ws.send_json({"type": "approval_decision", "approval_id": a1["id"], "decision": "approve"})

            # 2. Reject write_file via WS
            ev2 = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            a2 = ev2[-1]["approval"]
            assert "line TWO updated" in (workspace / "hello.txt").read_text(encoding="utf-8")
            ws.send_json({"type": "approval_decision", "approval_id": a2["id"], "decision": "reject"})

            # 3. Approve session via REST for run_command
            ev3 = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            a3 = ev3[-1]["approval"]
            assert a3["command"] == "echo approved_session"
            rest_resp = client.post(
                f"/api/approvals/{a3['id']}",
                json={"decision": "approve_session"},
                headers=_auth_headers(),
            )
            assert rest_resp.status_code == 200

            # 4. Yes to a command says nothing about files. The next change is asked about.
            ev4 = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            a4 = ev4[-1]["approval"]
            assert a4["tool_name"] == "write_file"
            ws.send_json(
                {"type": "approval_decision", "approval_id": a4["id"], "decision": "approve_session"}
            )

            # 5. Subsequent write_file runs without approval_required
            remaining = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert not any(e.get("type") == "approval_required" for e in remaining)

        assert not (workspace / "should_not_exist.txt").exists()
        assert (workspace / "asked.txt").read_text(encoding="utf-8") == "asked again\n"
        assert (workspace / "auto.txt").read_text(encoding="utf-8") == "auto approved!\n"


def test_ask_mode_blocks_mutating_tools_and_interrupt_kills_running_command(
    tmp_path: Path, workspace: Path
) -> None:
    # 1. Ask mode blocks run_command and edit_file
    mock_ask = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_ask_cmd",
                            name="run_command",
                            arguments_json=json.dumps({"command": "touch should_not_run"}),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Understood, read-only ask mode."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app_ask, _, _ = _make_test_app(tmp_path / "ask", workspace, mock_lm=mock_ask)
    with TestClient(app_ask) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "ask"},
            headers=_auth_headers(),
        ).json()["id"]

        # Non-git workspace returns is_git_repo=False
        ch = client.get(f"/api/sessions/{sid}/changes", headers=_auth_headers()).json()
        assert ch == {"is_git_repo": False, "branch": None, "files": []}

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Run a shell command"})
            _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
        assert not (workspace / "should_not_run").exists()

    # 2. Interrupt steer kills an actively streaming long-running shell command and resumes cleanly
    mock_cmd = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_long_cmd",
                            name="run_command",
                            arguments_json=json.dumps(
                                {"command": "echo cmd_started; sleep 30; echo never_seen"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Stopped the long command as requested."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app_cmd, _, _ = _make_test_app(tmp_path / "cmd_int", workspace, mock_lm=mock_cmd)
    with TestClient(app_cmd) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "auto"},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Start long command"})
            _receive_until(
                ws,
                lambda e: e.get("type") == "tool_output_delta"
                and "cmd_started" in e.get("delta", ""),
            )
            ws.send_json(
                {
                    "type": "steer",
                    "content": "Cancel that command and summarize",
                    "mode": "interrupt",
                }
            )
            after = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert any(e.get("type") == "steer_applied" for e in after)
            assert any(
                e.get("type") == "content_delta"
                and "Stopped the long command" in e.get("delta", "")
                for e in after
            )


def test_stop_generation_cancels_waiting_approval_and_question(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_q_stop",
                            name="ask_user",
                            arguments_json=json.dumps(
                                {"question": "Proceed?", "options": ["Yes", "No"]}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ]
        ],
    )

    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(f"/ws/sessions/{sid}?token={TEST_TOKEN}") as ws:
            ws.send_json({"type": "send_message", "content": "Ask me"})
            _receive_until(ws, lambda e: e.get("type") == "question_required")

            ws.send_json({"type": "stop_generation"})
            events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert any(e.get("state") == "idle" for e in events)

        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["session"]["has_pending_question"] is False


def test_reasoning_strength_prompt_mapping(workspace: Path) -> None:
    expected = {"low": "8", "medium": "32", "high": "256", "xhigh": "512"}
    for effort, num in expected.items():
        s = SessionSummary(
            id="s1",
            title="Test",
            workspace_path=str(workspace),
            model_id="muse-glimmer-1.5-30b-mlx",
            reasoning_effort=effort,  # type: ignore[arg-type]
            agent_mode="agent",
            context_length=32768,
            auto_approve=False,
            created_at="2026-12-25T00:00:00Z",
            updated_at="2026-12-25T00:00:00Z",
        )
        prompt = build_system_prompt(s)
        assert f"Reasoning strength: {num}." in prompt
        assert "Hypergravity" in prompt


def test_models_endpoints_ws_bearer_header_and_db_env_override(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_db = tmp_path / "env_override.db"
    monkeypatch.setenv("HYPERGRAVITY_DB", str(env_db))
    cfg = ServerConfig(
        token=TEST_TOKEN,
        port=8765,
        lm_studio_url="http://127.0.0.1:1234",
        default_model="muse-glimmer-1.5-30b-mlx",
        default_workspace=str(workspace),
    )
    mock_lm = MockLMStudioClient(loaded_models=[])
    app = create_app(
        config=cfg, lmstudio=mock_lm, enable_mdns=False, enable_wormhole=False
    )

    with TestClient(app) as client:
        assert env_db.exists()

        models_resp = client.get("/api/models", headers=_auth_headers())
        assert models_resp.status_code == 200
        models = models_resp.json()["models"]
        assert models[0]["id"] == "muse-glimmer-1.5-30b-mlx"
        assert models[0]["params_label"] == "30B"
        assert models[0]["quant_format"] == "MLX"
        assert models[0]["fits_in_memory"] is True
        assert models[1]["is_abliterated"] is True

        load_resp = client.post(
            "/api/models/load",
            json={
                "model_id": "muse-glimmer-1.5-30b-abliterated-qad-mlx",
                "context_length": 32768,
            },
            headers=_auth_headers(),
        )
        assert load_resp.status_code == 200
        assert load_resp.json() == {
            "status": "loaded",
            "model_id": "muse-glimmer-1.5-30b-abliterated-qad-mlx",
            "context_length": 32768,
        }
        assert mock_lm.load_calls == [
            ("muse-glimmer-1.5-30b-abliterated-qad-mlx", 32768)
        ]

        unload_resp = client.post("/api/models/unload", headers=_auth_headers())
        assert unload_resp.status_code == 200
        assert unload_resp.json() == {"status": "unloaded"}
        assert mock_lm.unload_calls == 1

        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]
        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}


# ---------------------------------------------------------------------------
# 6. Hardening Regression Tests (C01-C02, H01-H18, M01-M16)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_h05_concurrent_sqlite_message_inserts_unique_monotonic_seq(
    tmp_path: Path, workspace: Path
) -> None:
    from hypergravity_server.db import utc_now
    from hypergravity_server.models import ChatMessage

    db = Database(tmp_path / "concurrent.db")
    await db.init()
    sess = await db.create_session(
        title="Concurrency",
        workspace_path=str(workspace),
        model_id="muse-glimmer-1.5-30b-mlx",
    )

    async def _insert(i: int) -> None:
        await db.add_message(
            ChatMessage(
                id=f"msg-{i}",
                session_id=sess.id,
                role="user",
                content=f"message {i}",
                created_at=utc_now(),
            )
        )

    await asyncio.gather(*[_insert(i) for i in range(12)])

    async with aiosqlite.connect(str(tmp_path / "concurrent.db")) as conn:
        async with conn.execute(
            "SELECT seq FROM messages WHERE session_id = ? ORDER BY seq ASC",
            (sess.id,),
        ) as cur:
            seqs = [int(r[0]) for r in await cur.fetchall()]

    assert seqs == list(range(1, 13))


def test_h02_stop_emits_cancellations_and_stale_approve_session_409_no_auto_approve(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_stale_w",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "stale.txt", "content": "nope"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ]
        ],
    )
    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={
                "workspace_path": str(workspace),
                "agent_mode": "agent",
                "auto_approve": False,
            },
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Write stale.txt"})
            app_ev = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            approval_id = app_ev[-1]["approval"]["id"]

            ws.send_json({"type": "steer", "content": "Queued steer", "mode": "queue"})
            steer_ev = _receive_until(ws, lambda e: e.get("type") == "steer_queued")
            steer_id = steer_ev[-1]["steer"]["id"]

            # Active detail reports is_active=True before Stop
            mid = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
            assert mid["is_active"] is True
            assert mid["active_state"] == "waiting_approval"

            ws.send_json({"type": "stop_generation"})
            stop_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        assert any(
            e.get("type") == "approval_cancelled" and e.get("approval_id") == approval_id
            for e in stop_events
        )
        assert any(
            e.get("type") == "steer_cancelled" and e.get("steer_id") == steer_id
            for e in stop_events
        )
        assert any(
            e.get("type") == "tool_call_updated"
            and e.get("tool_call", {}).get("status") == "rejected"
            for e in stop_events
        )

        # Stale approve_session MUST fail with 409 and MUST NOT flip auto_approve!
        stale_resp = client.post(
            f"/api/approvals/{approval_id}",
            json={"decision": "approve_session"},
            headers=_auth_headers(),
        )
        assert stale_resp.status_code == 409

        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["session"]["auto_approve"] is False
        assert detail["pending_approvals"] == []
        assert detail["queued_steers"] == []
        assert detail["is_active"] is False
        assert detail["active_state"] == "idle"
        assert not (workspace / "stale.txt").exists()


def test_h04_pending_write_invalidated_on_ask_mode_and_aborted_on_preimage_mismatch(
    tmp_path: Path, workspace: Path
) -> None:
    # 1. Switching to `ask` mode invalidates a pending write_file approval.
    mock_ask_switch = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_inv_write",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "must_not_create.txt", "content": "blocked"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Acknowledged mode switch."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app1, _, _ = _make_test_app(tmp_path / "m1", workspace, mock_lm=mock_ask_switch)
    with TestClient(app1) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "agent"},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Create file"})
            ev = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            aid = ev[-1]["approval"]["id"]

            patch = client.patch(
                f"/api/sessions/{sid}",
                json={"agent_mode": "ask"},
                headers=_auth_headers(),
            )
            assert patch.status_code == 200

            after = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert any(
                e.get("type") == "approval_cancelled" and e.get("approval_id") == aid
                for e in after
            )
            # Late approval returns 409
            assert (
                client.post(
                    f"/api/approvals/{aid}",
                    json={"decision": "approve"},
                    headers=_auth_headers(),
                ).status_code
                == 409
            )

        assert not (workspace / "must_not_create.txt").exists()

    # 2. External modification after preview causes preimage mismatch abort on approve.
    mock_preimage = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_edit_preimage",
                            name="edit_file",
                            arguments_json=json.dumps(
                                {
                                    "path": "hello.txt",
                                    "old_text": "line two",
                                    "new_text": "agent edit",
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Saw preimage mismatch."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app2, _, _ = _make_test_app(tmp_path / "m2", workspace, mock_lm=mock_preimage)
    with TestClient(app2) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "agent"},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Edit hello.txt"})
            ev = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            aid = ev[-1]["approval"]["id"]

            # Modify file externally while approval is pending!
            (workspace / "hello.txt").write_text(
                "line one\nline two\nEXTERNAL EDIT\n", encoding="utf-8"
            )

            resp = client.post(
                f"/api/approvals/{aid}",
                json={"decision": "approve"},
                headers=_auth_headers(),
            )
            assert resp.status_code == 200
            after = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )

        assert any(
            e.get("type") == "tool_call_updated"
            and e.get("tool_call", {}).get("status") == "error"
            and "changed on disk" in (e.get("tool_call", {}).get("output") or "")
            for e in after
        )
        # External edit must be preserved untouched!
        assert (workspace / "hello.txt").read_text(encoding="utf-8") == (
            "line one\nline two\nEXTERNAL EDIT\n"
        )


@pytest.mark.asyncio
async def test_h12_h11_lmstudio_context_length_reload_and_inference_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "lms_calls.log"
    state_file = tmp_path / "lms_ctx.txt"
    state_file.write_text("8192", encoding="utf-8")

    fake_lms = tmp_path / "fake_lms_ctx.py"
    fake_lms.write_text(
        f"#!{sys.executable}\n"
        "import json, sys, pathlib\n"
        f"log = pathlib.Path({str(log_file)!r})\n"
        f"state = pathlib.Path({str(state_file)!r})\n"
        "with log.open('a') as f:\n"
        "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "cmd = sys.argv[1]\n"
        "if cmd == 'ps':\n"
        "    ctx = int(state.read_text().strip())\n"
        "    if ctx == 0:\n"
        "        print('[]')\n"
        "    else:\n"
        "        print(json.dumps([{'modelKey': 'test-model', 'identifier': 'test-model', 'contextLength': ctx}]))\n"
        "elif cmd == 'unload':\n"
        "    state.write_text('0')\n"
        "elif cmd == 'load':\n"
        "    idx = sys.argv.index('--context-length')\n"
        "    state.write_text(sys.argv[idx + 1])\n"
        "    print('Loading 100%')\n",
        encoding="utf-8",
    )
    fake_lms.chmod(0o755)
    monkeypatch.setattr(
        "hypergravity_server.lmstudio.find_lms_binary", lambda: str(fake_lms)
    )

    client = LMStudioClient("http://127.0.0.1:1234")
    # 1. Requesting 65536 when 8192 is loaded MUST unload & reload at 65536!
    await client.load_model_streaming("test-model", context_length=65536)
    calls = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert ["unload", "--all"] in calls
    assert any(c[:2] == ["load", "test-model"] and "65536" in c for c in calls)

    # 2. Requesting 65536 again when already loaded at 65536 skips reload!
    prev_len = len(calls)
    await client.load_model_streaming("test-model", context_length=65536)
    calls2 = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert not any(c[0] == "load" for c in calls2[prev_len:])

    # 3. Inference lease prevents concurrent unload while active!
    unload_finished = asyncio.Event()
    async with client.inference_lease():
        unload_task = asyncio.create_task(client.unload_all())
        await asyncio.sleep(0.05)
        assert not unload_task.done()
    await unload_task
    unload_finished.set()
    assert unload_finished.is_set()


@pytest.mark.asyncio
async def test_h08_c01_run_command_kills_background_child_strips_env_and_caps_output(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.tools import is_shell_sandbox_enabled, run_command_detailed

    # 1. Background child MUST be killed on timeout even after shell leader exits (no late marker file!).
    marker = workspace / "late_marker.txt"
    res = await run_command_detailed(
        workspace,
        f"(sleep 1.4; touch {marker.name}) &",
        timeout_seconds=1,
    )
    assert res.timed_out is True
    assert res.is_error is True
    await asyncio.sleep(0.8)
    assert not marker.exists()

    # 2. Sensitive env vars are stripped from child environment.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("GH_TOKEN", "ghp-secret")
    monkeypatch.setenv("HYPERGRAVITY_SECRET_TEST", "hg-secret")
    env_res = await run_command_detailed(
        workspace,
        'echo "OPENAI=${OPENAI_API_KEY:-NONE} AWS=${AWS_SECRET_ACCESS_KEY:-NONE} GH=${GH_TOKEN:-NONE} HG=${HYPERGRAVITY_SECRET_TEST:-NONE}"',
    )
    assert env_res.exit_code == 0
    assert "OPENAI=NONE AWS=NONE GH=NONE HG=NONE" in env_res.output

    # 3. Verbose output is capped at 64 KB with explicit truncation marker.
    deltas: list[str] = []

    async def _on_delta(chunk: str) -> None:
        deltas.append(chunk)

    big_res = await run_command_detailed(
        workspace,
        f"{sys.executable} -c \"print('X' * 200000)\"",
        on_output_delta=_on_delta,
    )
    assert big_res.truncated is True
    joined_deltas = "".join(deltas)
    assert "output truncated at 64KB limit" in joined_deltas
    assert len(joined_deltas.encode("utf-8")) < 70 * 1024

    # 4. On macOS with sandbox-exec enabled, read_only policy blocks filesystem writes.
    if is_shell_sandbox_enabled("read_only"):
        outside = workspace.parent / "sandbox_escape.txt"
        sb_res = await run_command_detailed(
            workspace,
            f"echo escaped > '{outside}'",
            sandbox_policy="read_only",
        )
        assert sb_res.exit_code != 0
        assert not outside.exists()


def test_h18_unterminated_final_line_diff_and_crlf_preservation(
    workspace: Path,
) -> None:
    # 1. Unterminated final line produces separate -old and +new lines (never -old+new).
    f = workspace / "no_nl.txt"
    f.write_bytes(b"old")
    preview = build_tool_preview(
        workspace,
        "edit_file",
        {"path": "no_nl.txt", "old_text": "old", "new_text": "new"},
    )
    assert preview.diff_preview is not None
    assert "-old+new" not in preview.diff_preview
    diff_lines = preview.diff_preview.splitlines()
    assert "-old" in diff_lines
    assert "+new" in diff_lines
    assert "\\ No newline at end of file" in diff_lines

    # 2. CRLF line endings are preserved on disk after edit_file.
    crlf_file = workspace / "win.txt"
    crlf_file.write_bytes(b"first\r\nsecond\r\nthird\r\n")
    edit_file(workspace, "win.txt", "second", "SECOND")
    assert crlf_file.read_bytes() == b"first\r\nSECOND\r\nthird\r\n"


@pytest.mark.asyncio
async def test_h13_sse_multiline_data_error_envelope_and_premature_eof(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_async_client = httpx.AsyncClient

    def _install_mock(payload: bytes) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=payload,
            )

        transport = httpx.MockTransport(handler)

        def patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
            kwargs["transport"] = transport
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    client = LMStudioClient("http://127.0.0.1:1234")

    # 1. Valid RFC multiline `data:` record joined with `\n`.
    multiline_sse = (
        'data: {"choices":[\n'
        'data: {"delta":{"content":"hello multiline"},"finish_reason":"stop"}\n'
        "data: ]}\n"
        "\n"
        "data: [DONE]\n"
        "\n"
    ).encode("utf-8")
    _install_mock(multiline_sse)
    events = [
        ev
        async for ev in client.stream_chat_completion(
            model_id="m", messages=[{"role": "user", "content": "hi"}]
        )
    ]
    assert "".join(e.text for e in events if e.kind == "content_delta") == "hello multiline"

    # 2. Error envelope raises instead of yielding empty done.
    err_sse = b'data: {"error":{"message":"context length exceeded"}}\n\n'
    _install_mock(err_sse)
    with pytest.raises(RuntimeError, match="context length exceeded"):
        _ = [
            ev
            async for ev in client.stream_chat_completion(
                model_id="m", messages=[{"role": "user", "content": "hi"}]
            )
        ]

    # 3. Premature EOF after partial tool call fragment does NOT dispatch partial tool calls!
    truncated_tool_sse = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"write_file","arguments":"{\\"path\\":\\"a.txt\\""}}]}}]}\n\n'
    ).encode("utf-8")
    _install_mock(truncated_tool_sse)
    seen_tools: list[StreamEvent] = []
    with pytest.raises(RuntimeError):
        async for ev in client.stream_chat_completion(
            model_id="m", messages=[{"role": "user", "content": "hi"}]
        ):
            if ev.kind == "tool_calls":
                seen_tools.append(ev)
    assert seen_tools == []

    # 4. finish_reason="length" with buffered tool call refuses to dispatch!
    length_tool_sse = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"write_file","arguments":"{\\"path\\":\\"a.txt\\",\\"content\\":\\"x\\"}"}}]}}]}\n\n'
        'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")
    _install_mock(length_tool_sse)
    with pytest.raises(RuntimeError, match="Incomplete tool call stream"):
        _ = [
            ev
            async for ev in client.stream_chat_completion(
                model_id="m", messages=[{"role": "user", "content": "hi"}]
            )
        ]


def test_h14_missing_content_on_write_file_returns_validation_error_never_wipes_file(
    tmp_path: Path, workspace: Path
) -> None:
    target = workspace / "hello.txt"
    original = target.read_text(encoding="utf-8")

    # Direct preview validation rejects missing `content`
    with pytest.raises(ValueError, match="content"):
        build_tool_preview(workspace, "write_file", {"path": "hello.txt"})

    # Agent loop in auto mode rejects missing `content` and leaves file untouched!
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_bad_write",
                            name="write_file",
                            arguments_json=json.dumps({"path": "hello.txt"}),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Fixed arguments."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "auto"},
            headers=_auth_headers(),
        ).json()["id"]
        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Write file"})
            events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
    assert any(
        e.get("type") == "tool_call_updated"
        and e.get("tool_call", {}).get("status") == "error"
        and "content" in (e.get("tool_call", {}).get("output") or "")
        for e in events
    )
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_m12_ripgrep_literal_search_unmatched_bracket_and_leading_hyphen(
    workspace: Path,
) -> None:
    (workspace / "code.txt").write_text(
        "foo = after[0]\nflag = -foo-bar\n", encoding="utf-8"
    )
    res1 = await search_files(workspace, "after[")
    assert "code.txt" in res1
    assert "after[0]" in res1

    res2 = await search_files(workspace, "-foo-bar")
    assert "code.txt" in res2
    assert "-foo-bar" in res2


@pytest.mark.asyncio
async def test_h10_m11_nested_workspace_git_scoping_accented_names_and_bounded_reads(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    sub = repo / "sub"
    sub.mkdir(parents=True)
    (repo / "sibling.txt").write_text("sibling v1\n", encoding="utf-8")
    (sub / "inside.txt").write_text("inside v1\n", encoding="utf-8")
    (sub / "café.txt").write_text("coffee v1\n", encoding="utf-8")

    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@hypergravity.dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    # Modify sibling outside `sub/` and both files inside `sub/`
    (repo / "sibling.txt").write_text("sibling v2\n", encoding="utf-8")
    (sub / "inside.txt").write_text("inside v2\n", encoding="utf-8")
    (sub / "café.txt").write_text("coffee v2\n", encoding="utf-8")

    diff_out = await git_diff(sub)
    assert "sibling" not in diff_out
    assert "inside v2" in diff_out

    status_out = await git_status(sub)
    assert "sibling.txt" not in status_out
    assert "inside.txt" in status_out
    assert "café.txt" in status_out

    changes = await get_workspace_git_changes(sub)
    paths = [f["path"] for f in changes["files"]]
    assert "sibling.txt" not in paths
    assert "inside.txt" in paths
    assert "café.txt" in paths
    assert all(not p.startswith("sub/") for p in paths)
    by_path = {f["path"]: f for f in changes["files"]}
    assert "+inside v2" in by_path["inside.txt"]["diff"]
    assert "+coffee v2" in by_path["café.txt"]["diff"]

    # Bounded file reads (M11): >256KB file returns 413, binary file returns 415.
    (sub / "huge.txt").write_bytes(b"A" * (300 * 1024))
    (sub / "bin.dat").write_bytes(b"\x89PNG\x00\x01\x02")
    app, _, _ = _make_test_app(tmp_path / "app", sub)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(sub)},
            headers=_auth_headers(),
        ).json()["id"]
        assert (
            client.get(
                f"/api/sessions/{sid}/file",
                params={"path": "huge.txt"},
                headers=_auth_headers(),
            ).status_code
            == 413
        )
        assert (
            client.get(
                f"/api/sessions/{sid}/file",
                params={"path": "bin.dat"},
                headers=_auth_headers(),
            ).status_code
            == 415
        )


def test_m04_invalid_ws_load_model_and_failed_load_do_not_persist(
    tmp_path: Path, workspace: Path
) -> None:
    class FailingLoadLM(MockLMStudioClient):
        async def load_model_streaming(
            self,
            model_id: str,
            context_length: int = 32768,
            progress_cb: ProgressCallback | None = None,
        ) -> None:
            raise RuntimeError("Simulated LM Studio load failure")

    app, _, _ = _make_test_app(
        tmp_path, workspace, mock_lm=FailingLoadLM(loaded_models=["muse-glimmer-1.5-30b-mlx"])
    )
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={
                "workspace_path": str(workspace),
                "model_id": "muse-glimmer-1.5-30b-mlx",
                "context_length": 32768,
            },
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            # 1. Invalid negative context_length returns error without crashing socket
            ws.send_json(
                {
                    "type": "load_model",
                    "model_id": "other-model",
                    "context_length": -1,
                }
            )
            err_ev = ws.receive_json()
            assert err_ev["type"] == "error"
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

            # 2. Valid payload whose load fails does NOT overwrite SQLite model/context
            ws.send_json(
                {
                    "type": "load_model",
                    "model_id": "nonexistent-model",
                    "context_length": 65536,
                }
            )
            load_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert any(
                e.get("type") == "error" and "Simulated" in e.get("message", "")
                for e in load_events
            )

        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["session"]["model_id"] == "muse-glimmer-1.5-30b-mlx"
        assert detail["session"]["context_length"] == 32768


def test_m10_empty_fixed_choice_ask_user_returns_error_and_validates_fixed_answers(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_bad_q",
                            name="ask_user",
                            arguments_json=json.dumps(
                                {
                                    "question": "Pick one",
                                    "options": ["", "   "],
                                    "allow_custom": False,
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_fixed_q",
                            name="ask_user",
                            arguments_json=json.dumps(
                                {
                                    "question": "Choose A or B",
                                    "options": ["A", "B"],
                                    "allow_custom": False,
                                }
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Got option A."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Ask questions"})
            # First call fails immediately with validation error, second call emits question_required!
            evs = _receive_until(ws, lambda e: e.get("type") == "question_required")
            assert any(
                e.get("type") == "tool_call_updated"
                and e.get("tool_call", {}).get("id") == "call_bad_q"
                and e.get("tool_call", {}).get("status") == "error"
                for e in evs
            )
            qid = evs[-1]["question"]["id"]

            # Disallowed answer rejected with HTTP 400
            bad = client.post(
                f"/api/questions/{qid}",
                json={"answer": "C"},
                headers=_auth_headers(),
            )
            assert bad.status_code == 400

            # Allowed answer succeeds with HTTP 200
            ok = client.post(
                f"/api/questions/{qid}",
                json={"answer": "A"},
                headers=_auth_headers(),
            )
            assert ok.status_code == 200

            _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )


def test_c02_h01_m09_m14_identity_cors_pairing_encoding_and_config_safety(
    tmp_path: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from hypergravity_server.cli import redact_sensitive_query
    from hypergravity_server.config import ConfigError
    from hypergravity_server.pairing import print_pairing_banner

    # 1. Existing non-app parent dir permissions are NOT changed by load_or_create_config (M14).
    custom_dir = tmp_path / "shared_dir"
    custom_dir.mkdir(mode=0o755)
    os.chmod(custom_dir, 0o755)
    cfg_path = custom_dir / "config.json"
    cfg = load_or_create_config(cfg_path)
    assert stat.S_IMODE(os.stat(custom_dir).st_mode) == 0o755
    assert cfg.server_id

    # 2. Corrupt config raises ConfigError instead of silently overwriting token (M14).
    cfg_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_or_create_config(cfg_path)

    # 3. Pairing URI encodes spaces as %20 (never +) and includes server_id (C02, M09).
    uri = build_pairing_uri(
        "http://192.168.1.8:8765",
        None,
        cfg.token,
        "My Mac Studio",
        server_id=cfg.server_id,
    )
    assert "name=My%20Mac%20Studio" in uri
    assert "+" not in uri
    assert f"server_id={cfg.server_id}" in uri

    # 4. Banner suppresses raw token unless print_token=True, and redactor strips ?token= (H01).
    print_pairing_banner(cfg, print_token=False, show_qr=False)
    out = capsys.readouterr().out
    assert cfg.token not in out
    assert "hidden" in out

    assert (
        redact_sensitive_query("GET /ws/sessions/1?token=supersecret&foo=1")
        == "GET /ws/sessions/1?token=[REDACTED]&foo=1"
    )

    # 5. /health includes server_id and wildcard CORS is NOT enabled by default (C02).
    app, _, _ = _make_test_app(tmp_path / "app", workspace)
    with TestClient(app) as client:
        h = client.get("/health", headers={"Origin": "https://evil.example"})
        assert h.status_code == 200
        assert h.json()["server_id"]
        assert "access-control-allow-origin" not in h.headers


@pytest.mark.asyncio
async def test_h03_startup_reconciliation_and_m16_history_vision_trimming(
    tmp_path: Path, workspace: Path
) -> None:
    from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
    from hypergravity_server.db import utc_now
    from hypergravity_server.models import ApprovalRequest, ChatMessage, UserQuestion

    # 1. Startup reconciliation cancels stale pending approvals and questions (H03).
    db = Database(tmp_path / "reconcile.db")
    await db.init()
    sess = await db.create_session(
        title="Stale",
        workspace_path=str(workspace),
        model_id="text-only-model",
        context_length=1024,
    )
    await db.create_approval(
        ApprovalRequest(
            id="stale-a1",
            session_id=sess.id,
            tool_call_id="c1",
            tool_name="write_file",
            summary="Write",
            arguments_json="{}",
            created_at=utc_now(),
        )
    )
    await db.create_question(
        UserQuestion(
            id="stale-q1",
            session_id=sess.id,
            tool_call_id="c2",
            question="Ready?",
            options=["Yes"],
            allow_custom=False,
            created_at=utc_now(),
        )
    )

    runner = AgentRunner(
        db=db,
        lmstudio=MockLMStudioClient(),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    a_cnt, q_cnt = await runner.reconcile_startup()
    assert a_cnt == 1
    assert q_cnt == 1
    assert await db.list_pending_approvals(sess.id) == []
    assert await db.list_pending_questions(sess.id) == []

    # 2. History trimming drops oldest groups, skips empty placeholders, and strips images for non-vision models (M16).
    history = [
        ChatMessage(
            id="u1",
            session_id=sess.id,
            role="user",
            content="OLD " + ("x" * 2000),
            created_at=utc_now(),
        ),
        ChatMessage(
            id="a_empty",
            session_id=sess.id,
            role="assistant",
            content="",
            tool_calls=[],
            created_at=utc_now(),
        ),
        ChatMessage(
            id="u2",
            session_id=sess.id,
            role="user",
            content="LATEST QUESTION",
            image_data_urls=["data:image/png;base64,AAAA"],
            created_at=utc_now(),
        ),
    ]
    built = runner._build_openai_messages(sess, history, is_vision=False)
    assert built[0]["role"] == "system"
    # Old oversized message trimmed and empty assistant skipped; latest preserved without image_url
    assert not any("OLD " in str(m.get("content", "")) for m in built)
    assert built[-1]["role"] == "user"
    assert isinstance(built[-1]["content"], str)
    assert "LATEST QUESTION" in built[-1]["content"]
    assert "does not support vision" in built[-1]["content"]


def test_c01_agent_mode_auto_approve_still_requires_approval_for_run_command(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_shell_1",
                            name="run_command",
                            arguments_json=json.dumps({"command": "echo gated_shell"}),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Shell command ran after approval."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={
                "workspace_path": str(workspace),
                "agent_mode": "agent",
                "auto_approve": True,
            },
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Run echo"})
            ev = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            approval = ev[-1]["approval"]
            assert approval["tool_name"] == "run_command"
            assert approval["command"] == "echo gated_shell"
            assert isinstance(approval["sandboxed"], bool)

            ws.send_json(
                {
                    "type": "approval_decision",
                    "approval_id": approval["id"],
                    "decision": "approve",
                }
            )
            _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )


# ---------------------------------------------------------------------------
# Wormhole E2EE Crypto, Config, Pairing, and Host Bridge Tests
# ---------------------------------------------------------------------------


def test_wormhole_config_persistence_upgrade_and_env_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from urllib.parse import parse_qs, urlparse

    from hypergravity_server.config import DEFAULT_WORMHOLE_URL
    from hypergravity_server.pairing import pairing_info_from_config

    monkeypatch.delenv("HYPERGRAVITY_WORMHOLE_URL", raising=False)

    # 1. Fresh config auto-generates and persists all three wormhole fields cleanly.
    cfg_path = tmp_path / "fresh" / "config.json"
    cfg = load_or_create_config(cfg_path)
    assert cfg.wormhole_url == DEFAULT_WORMHOLE_URL
    assert len(cfg.wormhole_room_id) == 24
    assert len(cfg.wormhole_key_b64) == 43
    assert len(cfg.wormhole_host_secret) == 43
    assert "=" not in cfg.wormhole_key_b64
    assert "=" not in cfg.wormhole_host_secret
    assert cfg.wormhole_host_secret != cfg.wormhole_key_b64

    cfg_reloaded = load_or_create_config(cfg_path)
    assert cfg_reloaded.wormhole_url == cfg.wormhole_url
    assert cfg_reloaded.wormhole_room_id == cfg.wormhole_room_id
    assert cfg_reloaded.wormhole_key_b64 == cfg.wormhole_key_b64
    assert cfg_reloaded.wormhole_host_secret == cfg.wormhole_host_secret

    # 2. Legacy config without wormhole_* keys upgrades without rotating token/server_id.
    legacy_path = tmp_path / "legacy" / "config.json"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_text(
        json.dumps(
            {
                "token": "legacy-token-0123456789abcdef",
                "server_id": "legacy-server-id",
                "port": 8765,
                "host": "0.0.0.0",
                "lm_studio_url": "http://127.0.0.1:1234",
            }
        ),
        encoding="utf-8",
    )
    upgraded = load_or_create_config(legacy_path)
    assert upgraded.token == "legacy-token-0123456789abcdef"
    assert upgraded.server_id == "legacy-server-id"
    assert upgraded.wormhole_url == DEFAULT_WORMHOLE_URL
    assert len(upgraded.wormhole_room_id) == 24
    assert len(upgraded.wormhole_key_b64) == 43

    upgraded_again = load_or_create_config(legacy_path)
    assert upgraded_again.wormhole_room_id == upgraded.wormhole_room_id
    assert upgraded_again.wormhole_key_b64 == upgraded.wormhole_key_b64

    # 3. Pairing URI includes wormhole, room, and ekey when enabled.
    info = pairing_info_from_config(
        cfg,
        lan_url="http://192.168.1.9:8765",
        tailscale_url=None,
        use_precomputed_urls=True,
    )
    assert info["wormhole_url"] == DEFAULT_WORMHOLE_URL
    assert info["wormhole_room_id"] == cfg.wormhole_room_id
    assert info["pairing_uri"] is not None
    parsed = urlparse(info["pairing_uri"])
    qs = parse_qs(parsed.query)
    assert qs["wormhole"] == [DEFAULT_WORMHOLE_URL]
    assert qs["room"] == [cfg.wormhole_room_id]
    assert qs["ekey"] == [cfg.wormhole_key_b64]
    assert "+" not in info["pairing_uri"]

    # 4. HYPERGRAVITY_WORMHOLE_URL="" and "off" disable Wormhole without mutating disk config.
    for disable_val in ("", "off", "OFF"):
        monkeypatch.setenv("HYPERGRAVITY_WORMHOLE_URL", disable_val)
        disabled_cfg = load_or_create_config(cfg_path)
        assert disabled_cfg.wormhole_url is None
        disabled_info = pairing_info_from_config(
            disabled_cfg,
            lan_url="http://192.168.1.9:8765",
            tailscale_url=None,
            use_precomputed_urls=True,
        )
        assert disabled_info["wormhole_url"] is None
        assert disabled_info["wormhole_room_id"] is None
        assert "wormhole=" not in (disabled_info["pairing_uri"] or "")
        assert "ekey=" not in (disabled_info["pairing_uri"] or "")

    # Unsetting env restores persisted URL from disk.
    monkeypatch.delenv("HYPERGRAVITY_WORMHOLE_URL", raising=False)
    restored = load_or_create_config(cfg_path)
    assert restored.wormhole_url == DEFAULT_WORMHOLE_URL

def test_former_relay_address_moves_over_and_own_relay_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.config import DEFAULT_WORMHOLE_URL, FORMER_WORMHOLE_URLS

    monkeypatch.delenv("HYPERGRAVITY_WORMHOLE_URL", raising=False)
    path = tmp_path / "config.json"
    first = load_or_create_config(path)

    for former in FORMER_WORMHOLE_URLS:
        path.write_text(json.dumps({**json.loads(path.read_text()), "wormhole_url": former}))
        moved = load_or_create_config(path)
        assert moved.wormhole_url == DEFAULT_WORMHOLE_URL
        assert json.loads(path.read_text())["wormhole_url"] == DEFAULT_WORMHOLE_URL
        # Same room and keys, so phones that are already paired stay paired.
        assert moved.wormhole_room_id == first.wormhole_room_id
        assert moved.wormhole_key_b64 == first.wormhole_key_b64
        assert moved.wormhole_host_secret == first.wormhole_host_secret
        assert moved.token == first.token

    path.write_text(json.dumps({**json.loads(path.read_text()), "wormhole_url": "https://relay.example.org"}))
    assert load_or_create_config(path).wormhole_url == "https://relay.example.org"
    path.write_text(json.dumps({**json.loads(path.read_text()), "wormhole_url": None}))
    assert load_or_create_config(path).wormhole_url is None


def test_wormhole_crypto_hkdf_aead_direction_replay_and_tamper() -> None:
    from hypergravity_server.wormhole import (
        WormholeCipher,
        WormholeCryptoError,
        b64url_decode,
        b64url_encode,
        derive_wormhole_keys,
    )

    master_key = bytes(range(32))
    host_secret = bytes(range(32, 64))
    room_id = "AbCdEfGhIjKlMnOpQrStUvWx"
    host_keys = derive_wormhole_keys(master_key, room_id, host_secret=host_secret)
    client_keys = derive_wormhole_keys(master_key, room_id)

    assert len(host_keys.client_proof_b64) == 43
    assert len(host_keys.host_proof_b64) == 43
    assert "=" not in host_keys.client_proof_b64
    assert "=" not in host_keys.host_proof_b64
    assert host_keys.client_proof_b64 == client_keys.client_proof_b64
    assert host_keys.handshake_key == client_keys.handshake_key
    assert host_keys.host_proof_b64 != host_keys.client_proof_b64
    assert len(b64url_decode(host_keys.client_proof_b64)) == 32
    assert len(b64url_decode(host_keys.host_proof_b64)) == 32
    assert len(host_keys.handshake_key) == 32

    # Different room_id yields completely different derived keys.
    other_keys = derive_wormhole_keys(
        master_key, "ZyXwVuTsRqPoNmLkJiHgFeDc", host_secret=host_secret
    )
    assert other_keys.client_proof_b64 != host_keys.client_proof_b64
    assert other_keys.host_proof_b64 != host_keys.host_proof_b64
    assert other_keys.handshake_key != host_keys.handshake_key

    host_cipher = WormholeCipher(host_keys, room_id, role="host")
    client_cipher = WormholeCipher(client_keys, room_id, role="client")

    # Data frames MUST be rejected before v2 handshake completes.
    with pytest.raises(WormholeCryptoError, match="handshake"):
        client_cipher.encrypt_message({"kind": "http_req"}, peer_id="p1")
    with pytest.raises(WormholeCryptoError, match="handshake"):
        host_cipher.decrypt_message('{"v":2,"s":1,"n":"AAAAAAAAAAAAAAAA","c":"AAAAAAAAAAAAAAAAAAAAAA"}', peer_id="p1")

    # Complete v2 handshake for peer p1.
    hello_p1 = client_cipher.create_hello(peer_id="p1")
    welcome_p1 = host_cipher.process_hello(hello_p1, peer_id="p1")
    parsed_welcome = json.loads(welcome_p1)
    assert parsed_welcome["v"] == 2
    assert parsed_welcome["type"] == "wormhole_welcome"
    assert len(b64url_decode(parsed_welcome["cn"])) == 16
    assert len(b64url_decode(parsed_welcome["hn"])) == 16

    # Tampered welcome signature is rejected.
    bad_welcome = dict(parsed_welcome)
    bad_welcome["sig"] = b64url_encode(b"\x00" * 32)
    with pytest.raises(WormholeCryptoError, match="signature"):
        client_cipher.process_welcome(json.dumps(bad_welcome), peer_id="p1")

    # Legitimate welcome succeeds.
    client_cipher.process_welcome(welcome_p1, peer_id="p1")

    # Round-trip client -> host and host -> client.
    env_c2h_1 = client_cipher.encrypt_message({"kind": "http_req", "req_id": "r1"}, peer_id="p1")
    parsed_env = json.loads(env_c2h_1)
    assert parsed_env["v"] == 2
    assert parsed_env["s"] == 1
    assert len(b64url_decode(parsed_env["n"])) == 12
    assert host_cipher.decrypt_message(env_c2h_1, peer_id="p1") == {
        "kind": "http_req",
        "req_id": "r1",
    }

    env_h2c_1 = host_cipher.encrypt_message({"kind": "http_resp", "status": 200}, peer_id="p1")
    assert client_cipher.decrypt_message(env_h2c_1, peer_id="p1") == {
        "kind": "http_resp",
        "status": 200,
    }

    # Directional separation: host cannot decrypt its own m2i frame with i2m_key.
    env_h2c_2 = host_cipher.encrypt_message({"kind": "http_resp", "status": 201}, peer_id="p1")
    with pytest.raises(WormholeCryptoError):
        host_cipher.decrypt_message(env_h2c_2, peer_id="p1")

    # Client cannot decrypt its own i2m frame with m2i_key.
    env_c2h_2 = client_cipher.encrypt_message({"kind": "http_req", "req_id": "r2"}, peer_id="p1")
    with pytest.raises(WormholeCryptoError):
        client_cipher.decrypt_message(env_c2h_2, peer_id="p1")

    # Replay rejection on same peer (s <= last_recv_seq).
    with pytest.raises(WormholeCryptoError, match="Replay"):
        host_cipher.decrypt_message(env_c2h_1, peer_id="p1")

    # Cross-peer replay rejection (Opus #1, Astra #01): replaying p1's recorded frame under p2 fails!
    hello_p2 = client_cipher.create_hello(peer_id="p2")
    welcome_p2 = host_cipher.process_hello(hello_p2, peer_id="p2")
    client_cipher.process_welcome(welcome_p2, peer_id="p2")
    with pytest.raises(WormholeCryptoError, match="GCM"):
        host_cipher.decrypt_message(env_c2h_1, peer_id="p2")

    # Replaying p1's recorded frame after reset_peer + new handshake also fails!
    host_cipher.reset_peer("p1")
    with pytest.raises(WormholeCryptoError, match="handshake"):
        host_cipher.decrypt_message(env_c2h_1, peer_id="p1")

    # Restore p1 handshake for tamper/version checks.
    hello_p1_b = client_cipher.create_hello(peer_id="p1")
    welcome_p1_b = host_cipher.process_hello(hello_p1_b, peer_id="p1")
    client_cipher.process_welcome(welcome_p1_b, peer_id="p1")
    env_c2h_fresh = client_cipher.encrypt_message({"kind": "http_req", "req_id": "r-fresh"}, peer_id="p1")

    # Tampered AAD (mutating sequence s in envelope) fails GCM tag check AND does not advance seq.
    tampered_aad = json.loads(env_c2h_fresh)
    tampered_aad["s"] = 999
    with pytest.raises(WormholeCryptoError):
        host_cipher.decrypt_message(json.dumps(tampered_aad), peer_id="p1")

    # Tampered ciphertext/tag fails GCM check.
    tampered_ct = json.loads(env_c2h_fresh)
    raw_ct = bytearray(b64url_decode(tampered_ct["c"]))
    raw_ct[-1] ^= 0xFF
    tampered_ct["c"] = b64url_encode(bytes(raw_ct))
    with pytest.raises(WormholeCryptoError):
        host_cipher.decrypt_message(json.dumps(tampered_ct), peer_id="p1")

    # Unsupported v1 and bool versions fail.
    bad_ver = json.loads(env_c2h_fresh)
    bad_ver["v"] = 1
    with pytest.raises(WormholeCryptoError, match="version"):
        host_cipher.decrypt_message(json.dumps(bad_ver), peer_id="p1")

    bool_ver = json.loads(env_c2h_fresh)
    bool_ver["v"] = True
    with pytest.raises(WormholeCryptoError, match="version"):
        host_cipher.decrypt_message(json.dumps(bool_ver), peer_id="p1")

    # Legitimate s=1 still succeeds because failed tampered s=999 did not advance last_recv_seq.
    assert host_cipher.decrypt_message(env_c2h_fresh, peer_id="p1") == {
        "kind": "http_req",
        "req_id": "r-fresh",
    }


@pytest.mark.asyncio
async def test_wormhole_host_bridge_end_to_end_http_ws_and_peer_cleanup(
    tmp_path: Path, workspace: Path
) -> None:
    import base64
    import websockets

    from hypergravity_server.main import dispatch_ws_client_event
    from hypergravity_server.wormhole import (
        WormholeCipher,
        WormholeHostBridge,
        b64url_decode,
        derive_wormhole_keys,
    )

    turn_gate = asyncio.Event()
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        turn_gates={0: turn_gate},
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Working..."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
            [
                StreamEvent(kind="content_delta", text="Steered done."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )

    cfg = ServerConfig(
        token=TEST_TOKEN,
        port=8765,
        lm_studio_url="http://127.0.0.1:1234",
        default_model="muse-glimmer-1.5-30b-mlx",
        default_workspace=str(workspace),
    )
    host_keys = derive_wormhole_keys(
        b64url_decode(cfg.wormhole_key_b64),
        cfg.wormhole_room_id,
        host_secret=b64url_decode(cfg.wormhole_host_secret),
    )
    client_keys = derive_wormhole_keys(
        b64url_decode(cfg.wormhole_key_b64), cfg.wormhole_room_id
    )
    client_cipher = WormholeCipher(client_keys, cfg.wormhole_room_id, role="client")

    host_connected = asyncio.Event()
    received_headers: dict[str, str] = {}
    received_path: list[str] = []
    received_pings: list[str] = []
    host_ws_holder: list[Any] = []
    peer_inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    welcome_inbox: asyncio.Queue[tuple[str, str]] = asyncio.Queue()

    async def mock_relay_handler(ws: Any) -> None:
        req = ws.request
        received_path.append(req.path)
        for k, v in req.headers.items():
            received_headers[k.lower()] = v
        host_ws_holder.append(ws)
        host_connected.set()
        try:
            async for raw in ws:
                if raw == '{"type":"wormhole_ping"}':
                    received_pings.append(raw)
                    await ws.send('{"type":"wormhole_pong"}')
                    continue
                frame = json.loads(raw)
                if frame.get("type") == "wormhole_frame":
                    env_str = frame["envelope"]
                    env_obj = json.loads(env_str)
                    if env_obj.get("type") == "wormhole_welcome":
                        await welcome_inbox.put((frame["peer_id"], env_str))
                    else:
                        decrypted = client_cipher.decrypt_message(
                            env_str, peer_id=frame["peer_id"]
                        )
                        await peer_inbox.put(decrypted)
        except websockets.ConnectionClosed:
            pass

    async with websockets.serve(mock_relay_handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        cfg.wormhole_url = f"http://127.0.0.1:{port}"

        db = Database(tmp_path / "wormhole_e2e.db")
        app = create_app(
            config=cfg, db=db, lmstudio=mock_lm, enable_mdns=False, enable_wormhole=False
        )

        async with app.router.lifespan_context(app):
            bridge = WormholeHostBridge(
                app=app,
                config=cfg,
                dispatch_client_event=dispatch_ws_client_event,
                keepalive_interval=0.15,
            )
            app.state.wormhole = bridge
            bridge.start()

            try:
                await asyncio.wait_for(host_connected.wait(), timeout=3.0)
                for _ in range(20):
                    if bridge.connected:
                        break
                    await asyncio.sleep(0.01)

                assert bridge.connected is True
                assert received_path == [f"/v1/wormhole/{cfg.wormhole_room_id}"]
                assert received_headers.get("x-wormhole-role") == "host"
                assert received_headers.get("x-wormhole-host-auth") == host_keys.host_proof_b64
                assert received_headers.get("x-wormhole-client-auth") == host_keys.client_proof_b64
                assert "x-wormhole-auth" not in received_headers

                peer_id = "11111111-1111-4111-8111-111111111111"
                host_ws = host_ws_holder[0]

                async def handshake_peer(pid: str) -> None:
                    hello = client_cipher.create_hello(peer_id=pid)
                    await host_ws.send(
                        json.dumps(
                            {
                                "type": "wormhole_frame",
                                "peer_id": pid,
                                "envelope": hello,
                            },
                            separators=(",", ":"),
                        )
                    )
                    resp_pid, welcome_json = await asyncio.wait_for(
                        welcome_inbox.get(), timeout=3.0
                    )
                    assert resp_pid == pid
                    client_cipher.process_welcome(welcome_json, peer_id=pid)

                await handshake_peer(peer_id)

                async def send_from_ios(payload: dict[str, Any]) -> None:
                    env = client_cipher.encrypt_message(payload, peer_id=peer_id)
                    await host_ws.send(
                        json.dumps(
                            {
                                "type": "wormhole_frame",
                                "peer_id": peer_id,
                                "envelope": env,
                            },
                            separators=(",", ":"),
                        )
                    )

                async def recv_next(timeout: float = 3.0) -> dict[str, Any]:
                    return await asyncio.wait_for(peer_inbox.get(), timeout=timeout)

                async def recv_until(predicate, max_msgs: int = 40) -> list[dict[str, Any]]:
                    seen: list[dict[str, Any]] = []
                    for _ in range(max_msgs):
                        item = await recv_next()
                        seen.append(item)
                        if predicate(item):
                            return seen
                    raise AssertionError(f"Expected message not received. Saw: {seen}")

                # 1. Encrypted HTTP GET /health
                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-health",
                        "method": "GET",
                        "path": "/health",
                        "headers": {},
                        "body_b64": "",
                    }
                )
                health_resp = await recv_next()
                assert health_resp["kind"] == "http_resp"
                assert health_resp["req_id"] == "req-health"
                assert health_resp["status"] == 200
                health_body = json.loads(base64.b64decode(health_resp["body_b64"]))
                assert health_body["status"] == "ok"
                assert health_body["server_id"] == cfg.server_id

                # 2. Encrypted HTTP GET /api/status (verifies wormhole_connected=True & Bearer auth)
                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-status",
                        "method": "GET",
                        "path": "/api/status",
                        "headers": {"Authorization": f"Bearer {TEST_TOKEN}"},
                        "body_b64": "",
                    }
                )
                status_resp = await recv_next()
                assert status_resp["status"] == 200
                status_body = json.loads(base64.b64decode(status_resp["body_b64"]))
                assert status_body["wormhole_url"] == cfg.wormhole_url
                assert status_body["wormhole_connected"] is True

                # 3. Protocol-relative path rejected with 400
                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-bad-path",
                        "method": "GET",
                        "path": "//evil.example/steal",
                        "headers": {"Authorization": f"Bearer {TEST_TOKEN}"},
                        "body_b64": "",
                    }
                )
                bad_path_resp = await recv_next()
                assert bad_path_resp["req_id"] == "req-bad-path"
                assert bad_path_resp["status"] == 400

                # 4. Encrypted POST /api/sessions + GET /api/sessions
                create_body = json.dumps(
                    {"title": "Wormhole Session", "workspace_path": str(workspace)}
                ).encode("utf-8")
                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-create-sess",
                        "method": "POST",
                        "path": "/api/sessions",
                        "headers": {
                            "Authorization": f"Bearer {TEST_TOKEN}",
                            "Content-Type": "application/json",
                        },
                        "body_b64": base64.b64encode(create_body).decode("ascii"),
                    }
                )
                create_resp = await recv_next()
                assert create_resp["status"] == 200
                created_sess = json.loads(base64.b64decode(create_resp["body_b64"]))
                session_id = created_sess["id"]

                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-list-sess",
                        "method": "GET",
                        "path": "/api/sessions",
                        "headers": {"Authorization": f"Bearer {TEST_TOKEN}"},
                        "body_b64": "",
                    }
                )
                list_resp = await recv_next()
                assert list_resp["status"] == 200
                sessions_list = json.loads(base64.b64decode(list_resp["body_b64"]))["sessions"]
                assert any(s["id"] == session_id for s in sessions_list)

                # 5. Encrypted ws_open with invalid auth -> ws_closed 4401
                await send_from_ios(
                    {
                        "kind": "ws_open",
                        "channel_id": "chan-bad-auth",
                        "session_id": session_id,
                        "auth": "Bearer wrong-token",
                    }
                )
                unauth_msg = await recv_next()
                assert unauth_msg["kind"] == "ws_closed"
                assert unauth_msg["channel_id"] == "chan-bad-auth"
                assert unauth_msg["code"] == 4401

                # 6. Encrypted ws_open with valid auth -> ws_opened
                await send_from_ios(
                    {
                        "kind": "ws_open",
                        "channel_id": "chan-1",
                        "session_id": session_id,
                        "auth": f"Bearer {TEST_TOKEN}",
                    }
                )
                opened_msg = await recv_next()
                assert opened_msg == {
                    "kind": "ws_opened",
                    "channel_id": "chan-1",
                    "session_id": session_id,
                }
                assert len(app.state.broadcaster._subscribers.get(session_id, {})) == 1

                # 6b. Open files have a channel of their own, and hear when somebody else changes one.
                (workspace / "open.txt").write_text("one\n")
                await send_from_ios(
                    {"kind": "ws_open", "channel_id": "chan-files", "path": "/ws/files", "auth": f"Bearer {TEST_TOKEN}"}
                )
                assert (await recv_next())["kind"] == "ws_opened"
                await send_from_ios(
                    {
                        "kind": "ws_send",
                        "channel_id": "chan-files",
                        "payload": {"watch": [{"session": session_id, "path": "open.txt", "version": "old"}]},
                    }
                )
                first = await recv_next()
                assert first["channel_id"] == "chan-files" and first["payload"]["from"] == "old"
                (workspace / "open.txt").write_text("one\ntwo\n")
                heard = (await recv_next())["payload"]
                assert (heard["type"], heard["from"]) == ("changed", first["payload"]["version"])
                assert heard["changes"] == [{"line": 2, "count": 0, "lines": ["two"]}]
                save = json.dumps({"path": "open.txt", "text": "one\ntwo!\n", "based_on": heard["version"]}).encode()
                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-save",
                        "method": "PUT",
                        "path": f"/api/files/save?session={session_id}",
                        "headers": {"Authorization": f"Bearer {TEST_TOKEN}", "Content-Type": "application/json"},
                        "body_b64": base64.b64encode(save).decode("ascii"),
                    }
                )
                answers = {("ws" if one["kind"] == "ws_event" else "http"): one for one in [await recv_next(), await recv_next()]}
                assert json.loads(base64.b64decode(answers["http"]["body_b64"]))["state"] == "saved"
                assert answers["ws"]["payload"]["by"] == "person" and (workspace / "open.txt").read_text() == "one\ntwo!\n"
                await send_from_ios({"kind": "ws_close", "channel_id": "chan-files"})
                for _ in range(100):
                    if not app.state.files._watched:
                        break
                    await asyncio.sleep(0.01)
                assert not app.state.files._watched and app.state.files._watcher._queue is None

                # 7. ws_send ping -> ws_event pong
                await send_from_ios(
                    {
                        "kind": "ws_send",
                        "channel_id": "chan-1",
                        "payload": {"type": "ping"},
                    }
                )
                pong_msg = await recv_next()
                assert pong_msg == {
                    "kind": "ws_event",
                    "channel_id": "chan-1",
                    "payload": {"type": "pong"},
                }

                # 8. ws_send send_message + steer (full agent streaming through Wormhole!)
                await send_from_ios(
                    {
                        "kind": "ws_send",
                        "channel_id": "chan-1",
                        "payload": {"type": "send_message", "content": "Start work"},
                    }
                )
                await recv_until(
                    lambda m: m.get("kind") == "ws_event"
                    and m.get("payload", {}).get("type") == "content_delta"
                )
                await send_from_ios(
                    {
                        "kind": "ws_send",
                        "channel_id": "chan-1",
                        "payload": {
                            "type": "steer",
                            "content": "Also check tests",
                            "mode": "queue",
                        },
                    }
                )
                await recv_until(
                    lambda m: m.get("kind") == "ws_event"
                    and m.get("payload", {}).get("type") == "steer_queued"
                )
                turn_gate.set()
                done_events = await recv_until(
                    lambda m: m.get("kind") == "ws_event"
                    and m.get("payload", {}).get("type") == "status"
                    and m.get("payload", {}).get("state") == "idle"
                )
                assert any(
                    m.get("kind") == "ws_event"
                    and m.get("payload", {}).get("type") == "content_delta"
                    and "Steered done." in m.get("payload", {}).get("delta", "")
                    for m in done_events
                )

                # 9. ws_close cleans up virtual subscriber cleanly
                await send_from_ios({"kind": "ws_close", "channel_id": "chan-1"})
                for _ in range(20):
                    if not app.state.broadcaster._subscribers.get(session_id):
                        break
                    await asyncio.sleep(0.01)
                assert not app.state.broadcaster._subscribers.get(session_id)

                # 10. Peer disconnect (`wormhole_peer` online=false) cleans up all channels & resets cipher seq!
                await send_from_ios(
                    {
                        "kind": "ws_open",
                        "channel_id": "chan-2",
                        "session_id": session_id,
                        "auth": f"Bearer {TEST_TOKEN}",
                    }
                )
                assert (await recv_next())["kind"] == "ws_opened"
                assert len(app.state.broadcaster._subscribers.get(session_id, {})) == 1

                await host_ws.send(
                    json.dumps(
                        {
                            "type": "wormhole_peer",
                            "role": "client",
                            "online": False,
                            "peer_id": peer_id,
                        }
                    )
                )
                for _ in range(20):
                    if not app.state.broadcaster._subscribers.get(session_id):
                        break
                    await asyncio.sleep(0.01)
                assert not app.state.broadcaster._subscribers.get(session_id)

                # Fresh v2 handshake after peer disconnect reset starts back at s=1 cleanly!
                client_cipher.reset_peer(peer_id)
                await handshake_peer(peer_id)
                await send_from_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-after-reset",
                        "method": "GET",
                        "path": "/health",
                        "headers": {},
                        "body_b64": "",
                    }
                )
                # News about the session may still be on its way from before.
                after_reset = (await recv_until(lambda m: m.get("kind") == "http_resp"))[-1]
                assert after_reset["req_id"] == "req-after-reset"
                assert after_reset["status"] == 200

                # Keepalive ping was sent with exact wire format.
                for _ in range(20):
                    if received_pings:
                        break
                    await asyncio.sleep(0.02)
                assert '{"type":"wormhole_ping"}' in received_pings
            finally:
                await bridge.stop()
                app.state.wormhole = None

        # Verify FastAPI lifespan wiring auto-starts WormholeHostBridge and populates /api/pairing + /api/status.
        host_connected.clear()
        auto_app = create_app(
            config=cfg,
            db=Database(tmp_path / "wormhole_lifespan.db"),
            lmstudio=MockLMStudioClient(loaded_models=["muse-glimmer-1.5-30b-mlx"]),
            enable_mdns=False,
            enable_wormhole=True,
        )
        async with auto_app.router.lifespan_context(auto_app):
            await asyncio.wait_for(host_connected.wait(), timeout=3.0)
            for _ in range(20):
                if auto_app.state.wormhole and auto_app.state.wormhole.connected:
                    break
                await asyncio.sleep(0.01)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=auto_app),
                base_url="http://test.local",
            ) as client:
                pairing_resp = await client.get("/api/pairing", headers=_auth_headers())
                assert pairing_resp.status_code == 200
                pairing_json = pairing_resp.json()
                assert pairing_json["wormhole_url"] == cfg.wormhole_url
                assert pairing_json["wormhole_room_id"] == cfg.wormhole_room_id
                # Network /api/pairing must NEVER export ekey or wormhole_host_secret!
                assert "ekey=" not in pairing_json["pairing_uri"]
                assert cfg.wormhole_key_b64 not in json.dumps(pairing_json)
                assert cfg.wormhole_host_secret not in json.dumps(pairing_json)

                st_resp = await client.get("/api/status", headers=_auth_headers())
                assert st_resp.status_code == 200
                assert st_resp.json()["wormhole_url"] == cfg.wormhole_url
                assert st_resp.json()["wormhole_connected"] is True
        assert auto_app.state.wormhole is None


# ---------------------------------------------------------------------------
# Wormhole v2 Hardening, Chunking, Security & Turn Outcome Tests
# ---------------------------------------------------------------------------


def test_wormhole_url_normalization_atomic_rotation_and_disable_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.config import (
        DEFAULT_WORMHOLE_URL,
        ConfigError,
        normalize_wormhole_url,
    )
    from hypergravity_server.pairing import pairing_info_from_config

    # 1. URL normalization: bare hosts & wss -> https; loopback http/ws allowed; cleartext remote rejected.
    assert normalize_wormhole_url("relay.example.com") == "https://relay.example.com"
    assert normalize_wormhole_url("wss://relay.example.com:443/") == "https://relay.example.com"
    assert normalize_wormhole_url("https://relay.example.com:8443/") == "https://relay.example.com:8443"
    assert normalize_wormhole_url("http://127.0.0.1:8787/") == "http://127.0.0.1:8787"
    assert normalize_wormhole_url("ws://localhost:8787") == "http://localhost:8787"
    assert normalize_wormhole_url("http://[::1]:8787") == "http://[::1]:8787"
    assert normalize_wormhole_url("off") is None

    for bad_url in (
        "http://relay.example.com",
        "ws://relay.example.com",
        "https://user:pass@relay.example.com",
        "https://relay.example.com/extra/path",
        "https://relay.example.com?foo=bar",
        "https://relay.example.com#frag",
        "ftp://relay.example.com",
    ):
        with pytest.raises(ConfigError):
            normalize_wormhole_url(bad_url)

    # 2. First-launch creation with HYPERGRAVITY_DISABLE_WORMHOLE=1 or HYPERGRAVITY_WORMHOLE_URL=off
    #    must NOT bake disabled state into disk config, while omitting wormhole/room/ekey at runtime.
    monkeypatch.delenv("HYPERGRAVITY_WORMHOLE_URL", raising=False)
    monkeypatch.setenv("HYPERGRAVITY_DISABLE_WORMHOLE", "1")
    first_path = tmp_path / "first_disabled" / "config.json"
    cfg_disabled = load_or_create_config(first_path)
    assert cfg_disabled.wormhole_url is None
    info_disabled = pairing_info_from_config(
        cfg_disabled,
        lan_url="http://192.168.1.5:8765",
        tailscale_url=None,
        use_precomputed_urls=True,
    )
    assert info_disabled["wormhole_url"] is None
    assert info_disabled["wormhole_room_id"] is None
    assert "wormhole=" not in (info_disabled["pairing_uri"] or "")
    assert "room=" not in (info_disabled["pairing_uri"] or "")
    assert "ekey=" not in (info_disabled["pairing_uri"] or "")

    raw_disk = json.loads(first_path.read_text(encoding="utf-8"))
    assert raw_disk["wormhole_url"] == DEFAULT_WORMHOLE_URL

    monkeypatch.delenv("HYPERGRAVITY_DISABLE_WORMHOLE", raising=False)
    cfg_enabled = load_or_create_config(first_path)
    assert cfg_enabled.wormhole_url == DEFAULT_WORMHOLE_URL

    # Same first-launch protection for HYPERGRAVITY_WORMHOLE_URL=off.
    monkeypatch.setenv("HYPERGRAVITY_WORMHOLE_URL", "off")
    off_path = tmp_path / "first_off" / "config.json"
    cfg_off = load_or_create_config(off_path)
    assert cfg_off.wormhole_url is None
    assert json.loads(off_path.read_text(encoding="utf-8"))["wormhole_url"] == DEFAULT_WORMHOLE_URL
    monkeypatch.delenv("HYPERGRAVITY_WORMHOLE_URL", raising=False)

    # 3. Atomic trio rotation: clearing key OR missing host_secret rotates room_id, key, and host_secret together!
    partial_path = tmp_path / "partial" / "config.json"
    orig = load_or_create_config(partial_path)

    # Case A: clear wormhole_key_b64 (old room_id must NOT be kept with a new key!).
    disk_a = json.loads(partial_path.read_text(encoding="utf-8"))
    disk_a["wormhole_key_b64"] = ""
    partial_path.write_text(json.dumps(disk_a), encoding="utf-8")
    rotated_a = load_or_create_config(partial_path)
    assert rotated_a.wormhole_room_id != orig.wormhole_room_id
    assert rotated_a.wormhole_key_b64 != orig.wormhole_key_b64
    assert rotated_a.wormhole_host_secret != orig.wormhole_host_secret

    # Case B: v1 config having room_id + key_b64 but no wormhole_host_secret rotates all three atomically.
    disk_b = json.loads(partial_path.read_text(encoding="utf-8"))
    del disk_b["wormhole_host_secret"]
    partial_path.write_text(json.dumps(disk_b), encoding="utf-8")
    rotated_b = load_or_create_config(partial_path)
    assert rotated_b.wormhole_room_id != rotated_a.wormhole_room_id
    assert rotated_b.wormhole_key_b64 != rotated_a.wormhole_key_b64
    assert rotated_b.wormhole_host_secret != rotated_a.wormhole_host_secret


@pytest.mark.asyncio
async def test_wormhole_v2_chunking_isolation_non_ascii_token_and_asgi_client(
    tmp_path: Path, workspace: Path
) -> None:
    import base64
    import websockets
    from fastapi import Request
    from fastapi.responses import Response as FastAPIResponse

    from hypergravity_server.main import dispatch_ws_client_event
    from hypergravity_server.wormhole import (
        WORMHOLE_HTTP_CHUNK_BYTES,
        WORMHOLE_MAX_HTTP_RESPONSE_BYTES,
        WormholeCipher,
        WormholeHostBridge,
        b64url_decode,
        derive_wormhole_keys,
    )

    cfg = ServerConfig(
        token=TEST_TOKEN,
        port=8765,
        lm_studio_url="http://127.0.0.1:1234",
        default_model="muse-glimmer-1.5-30b-mlx",
        default_workspace=str(workspace),
    )
    client_keys = derive_wormhole_keys(
        b64url_decode(cfg.wormhole_key_b64), cfg.wormhole_room_id
    )
    client_cipher = WormholeCipher(client_keys, cfg.wormhole_room_id, role="client")

    host_connected = asyncio.Event()
    host_ws_holder: list[Any] = []
    welcome_inbox: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
    peer_inbox: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

    async def mock_relay(ws: Any) -> None:
        host_ws_holder.append(ws)
        host_connected.set()
        try:
            async for raw in ws:
                if raw == '{"type":"wormhole_ping"}':
                    await ws.send('{"type":"wormhole_pong"}')
                    continue
                frame = json.loads(raw)
                if frame.get("type") == "wormhole_frame":
                    pid = frame["peer_id"]
                    env_str = frame["envelope"]
                    env_obj = json.loads(env_str)
                    if env_obj.get("type") == "wormhole_welcome":
                        await welcome_inbox.put((pid, env_str))
                    else:
                        dec = client_cipher.decrypt_message(env_str, peer_id=pid)
                        await peer_inbox.put((pid, dec))
        except websockets.ConnectionClosed:
            pass

    large_payload = os.urandom(WORMHOLE_HTTP_CHUNK_BYTES * 2 + 12345)  # ~524 KiB -> 3 chunks
    seen_client_addrs: list[tuple[str, int] | None] = []

    async with websockets.serve(mock_relay, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        cfg.wormhole_url = f"http://127.0.0.1:{port}"
        db = Database(tmp_path / "wormhole_hardening.db")
        app = create_app(
            config=cfg,
            db=db,
            lmstudio=MockLMStudioClient(loaded_models=["muse-glimmer-1.5-30b-mlx"]),
            enable_mdns=False,
            enable_wormhole=False,
        )

        @app.get("/_test/large")
        async def test_large_route(request: Any) -> FastAPIResponse:
            seen_client_addrs.append(
                (request.client.host, request.client.port) if request.client else None
            )
            return FastAPIResponse(content=large_payload, media_type="application/octet-stream")

        # Register via Starlette route directly so FastAPI doesn't treat local-scoped Request as query param.
        app.routes.pop()
        from starlette.routing import Route

        async def _starlette_large(request: Request) -> FastAPIResponse:
            seen_client_addrs.append(
                (request.client.host, request.client.port) if request.client else None
            )
            return FastAPIResponse(content=large_payload, media_type="application/octet-stream")

        slow_started = asyncio.Event()
        slow_cancelled = asyncio.Event()

        async def _starlette_slow(request: Request) -> FastAPIResponse:
            slow_started.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                slow_cancelled.set()
                raise
            return FastAPIResponse(content=b"late", media_type="text/plain")

        app.router.routes.append(Route("/_test/large", _starlette_large, methods=["GET"]))
        app.router.routes.append(Route("/_test/slow", _starlette_slow, methods=["GET"]))

        @app.get("/_test/too-large")
        async def test_too_large_route() -> FastAPIResponse:
            return FastAPIResponse(
                content=b"x" * (WORMHOLE_MAX_HTTP_RESPONSE_BYTES + 1),
                media_type="application/octet-stream",
            )

        async def flaky_dispatcher(
            *, session_id: str, payload: Any, agent: Any, send_json: Any
        ) -> None:
            if isinstance(payload, dict) and payload.get("type") == "boom":
                raise RuntimeError("simulated channel crash")
            await dispatch_ws_client_event(
                session_id=session_id,
                payload=payload,
                agent=agent,
                send_json=send_json,
            )

        async with app.router.lifespan_context(app):
            sess = await db.create_session(
                title="Isolation Test",
                workspace_path=str(workspace),
                model_id="muse-glimmer-1.5-30b-mlx",
            )
            bridge = WormholeHostBridge(
                app=app,
                config=cfg,
                dispatch_client_event=flaky_dispatcher,
                keepalive_interval=5.0,
            )
            bridge.start()
            try:
                await asyncio.wait_for(host_connected.wait(), timeout=3.0)
                host_ws = host_ws_holder[0]
                peer_id = "22222222-2222-4222-8222-222222222222"

                hello = client_cipher.create_hello(peer_id=peer_id)
                await host_ws.send(
                    json.dumps({"type": "wormhole_frame", "peer_id": peer_id, "envelope": hello})
                )
                _, welcome = await asyncio.wait_for(welcome_inbox.get(), timeout=3.0)
                client_cipher.process_welcome(welcome, peer_id=peer_id)

                async def send_ios(payload: dict[str, Any]) -> None:
                    env = client_cipher.encrypt_message(payload, peer_id=peer_id)
                    await host_ws.send(
                        json.dumps({"type": "wormhole_frame", "peer_id": peer_id, "envelope": env})
                    )

                async def recv_ios() -> dict[str, Any]:
                    pid, msg = await asyncio.wait_for(peer_inbox.get(), timeout=5.0)
                    assert pid == peer_id
                    return msg

                # 1. Chunked HTTP response (> 256 KiB) reassembles identically & sees ("wormhole", 0) client.
                await send_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-large",
                        "method": "GET",
                        "path": "/_test/large",
                        "headers": {},
                        "body_b64": "",
                    }
                )
                chunks: list[bytes] = []
                for expected_idx in range(3):
                    chunk_msg = await recv_ios()
                    assert chunk_msg["kind"] == "http_resp_chunk"
                    assert chunk_msg["req_id"] == "req-large"
                    assert chunk_msg["status"] == 200
                    assert chunk_msg["idx"] == expected_idx
                    assert chunk_msg["total"] == 3
                    chunks.append(base64.b64decode(chunk_msg["body_b64"]))
                assert b"".join(chunks) == large_payload
                assert seen_client_addrs == [("wormhole", 0)]

                # 2. > 32 MiB HTTP response returns bounded encrypted 413 without killing host bridge!
                await send_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-413",
                        "method": "GET",
                        "path": "/_test/too-large",
                        "headers": {},
                        "body_b64": "",
                    }
                )
                resp_413 = await recv_ios()
                assert resp_413["kind"] == "http_resp"
                assert resp_413["req_id"] == "req-413"
                assert resp_413["status"] == 413
                assert bridge.connected is True

                # 3. Non-ASCII Bearer token in ws_open returns 4401 (never TypeError!) and keeps bridge alive.
                await send_ios(
                    {
                        "kind": "ws_open",
                        "channel_id": "chan-nonascii",
                        "session_id": sess.id,
                        "auth": "Bearer café-🚀-token",
                    }
                )
                nonascii_closed = await recv_ios()
                assert nonascii_closed["kind"] == "ws_closed"
                assert nonascii_closed["channel_id"] == "chan-nonascii"
                assert nonascii_closed["code"] == 4401

                # 4. Non-ASCII Bearer token over REST HTTP returns 401 cleanly.
                await send_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-nonascii-http",
                        "method": "GET",
                        "path": "/api/status",
                        "headers": {"Authorization": "Bearer café-🚀-token"},
                        "body_b64": "",
                    }
                )
                nonascii_http = await recv_ios()
                assert nonascii_http["status"] == 401

                # 5. ws_send on an unknown channel returns 1012 (NOT 4404!).
                await send_ios(
                    {
                        "kind": "ws_send",
                        "channel_id": "chan-missing",
                        "payload": {"type": "ping"},
                    }
                )
                missing_closed = await recv_ios()
                assert missing_closed["kind"] == "ws_closed"
                assert missing_closed["channel_id"] == "chan-missing"
                assert missing_closed["code"] == 1012

                # 6. Per-channel error isolation: one crashing channel closes only itself (1011);
                #    a sibling channel on the same host connection continues serving normally!
                for cid in ("chan-bad", "chan-good"):
                    await send_ios(
                        {
                            "kind": "ws_open",
                            "channel_id": cid,
                            "session_id": sess.id,
                            "auth": f"Bearer {TEST_TOKEN}",
                        }
                    )
                    assert (await recv_ios())["kind"] == "ws_opened"

                await send_ios({"kind": "ws_send", "channel_id": "chan-bad", "payload": {"type": "boom"}})
                bad_closed = await recv_ios()
                assert bad_closed["kind"] == "ws_closed"
                assert bad_closed["channel_id"] == "chan-bad"
                assert bad_closed["code"] == 1011

                await send_ios({"kind": "ws_send", "channel_id": "chan-good", "payload": {"type": "ping"}})
                good_pong = await recv_ios()
                assert good_pong == {
                    "kind": "ws_event",
                    "channel_id": "chan-good",
                    "payload": {"type": "pong"},
                }
                assert bridge.connected is True

                # 7. Peer disconnect cancels in-flight HTTP tasks for that peer.
                await send_ios(
                    {
                        "kind": "http_req",
                        "req_id": "req-slow",
                        "method": "GET",
                        "path": "/_test/slow",
                        "headers": {},
                        "body_b64": "",
                    }
                )
                await asyncio.wait_for(slow_started.wait(), timeout=3.0)
                await host_ws.send(
                    json.dumps(
                        {
                            "type": "wormhole_peer",
                            "role": "client",
                            "online": False,
                            "peer_id": peer_id,
                        }
                    )
                )
                await asyncio.wait_for(slow_cancelled.wait(), timeout=3.0)
            finally:
                await bridge.stop()


@pytest.mark.asyncio
async def test_wormhole_redirect_rejection_and_403_4009_parking(
    tmp_path: Path, workspace: Path
) -> None:
    import websockets
    from websockets.datastructures import Headers
    from websockets.http11 import Response as WsHttpResponse

    from hypergravity_server.main import dispatch_ws_client_event
    from hypergravity_server.wormhole import WormholeHostBridge

    cfg = ServerConfig(
        token=TEST_TOKEN,
        port=8765,
        lm_studio_url="http://127.0.0.1:1234",
        default_model="muse-glimmer-1.5-30b-mlx",
        default_workspace=str(workspace),
    )

    trap_hits: list[dict[str, str]] = []
    redirect_hits = 0

    async def trap_handler(ws: Any) -> None:
        trap_hits.append(dict(ws.request.headers.items()))
        await ws.close()

    async with websockets.serve(trap_handler, "127.0.0.1", 0) as trap_server:
        trap_port = trap_server.sockets[0].getsockname()[1]

        def redirect_process_request(connection: Any, request: Any) -> WsHttpResponse:
            nonlocal redirect_hits
            redirect_hits += 1
            return WsHttpResponse(
                302,
                "Found",
                Headers({"Location": f"ws://127.0.0.1:{trap_port}/steal"}),
            )

        async with websockets.serve(
            trap_handler,
            "127.0.0.1",
            0,
            process_request=redirect_process_request,
        ) as redir_server:
            redir_port = redir_server.sockets[0].getsockname()[1]
            cfg.wormhole_url = f"http://127.0.0.1:{redir_port}"
            app = create_app(
                config=cfg,
                db=Database(tmp_path / "redir.db"),
                lmstudio=MockLMStudioClient(loaded_models=[]),
                enable_mdns=False,
                enable_wormhole=False,
            )
            async with app.router.lifespan_context(app):
                bridge = WormholeHostBridge(
                    app=app,
                    config=cfg,
                    dispatch_client_event=dispatch_ws_client_event,
                    backoff_initial=0.05,
                    backoff_max=0.1,
                )
                bridge.start()
                try:
                    for _ in range(40):
                        if redirect_hits >= 1:
                            break
                        await asyncio.sleep(0.02)
                    await asyncio.sleep(0.1)
                    assert redirect_hits >= 1
                    # Trap server must NEVER have received any redirected connection or host credential!
                    assert trap_hits == []
                finally:
                    await bridge.stop()

    # Verify HTTP 403 parks the bridge cleanly without hot-looping.
    auth_403_hits = 0

    def reject_403(connection: Any, request: Any) -> WsHttpResponse:
        nonlocal auth_403_hits
        auth_403_hits += 1
        return WsHttpResponse(403, "Forbidden", Headers({}), b"Unauthorized for room")

    async with websockets.serve(
        trap_handler, "127.0.0.1", 0, process_request=reject_403
    ) as reject_server:
        reject_port = reject_server.sockets[0].getsockname()[1]
        cfg.wormhole_url = f"http://127.0.0.1:{reject_port}"
        app = create_app(
            config=cfg,
            db=Database(tmp_path / "reject403.db"),
            lmstudio=MockLMStudioClient(loaded_models=[]),
            enable_mdns=False,
            enable_wormhole=False,
        )
        async with app.router.lifespan_context(app):
            bridge = WormholeHostBridge(
                app=app,
                config=cfg,
                dispatch_client_event=dispatch_ws_client_event,
                backoff_initial=0.02,
            )
            bridge.start()
            try:
                for _ in range(40):
                    if bridge.parked_reason is not None:
                        break
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.1)
                assert bridge.parked_reason == "room_auth_mismatch"
                assert auth_403_hits == 1
            finally:
                await bridge.stop()

    # Verify close code 4009 ("Host superseded") parks the bridge cleanly without hot-looping.
    superseded_hits = 0

    async def supersede_handler(ws: Any) -> None:
        nonlocal superseded_hits
        superseded_hits += 1
        await ws.close(4009, "Host superseded")

    async with websockets.serve(supersede_handler, "127.0.0.1", 0) as sup_server:
        sup_port = sup_server.sockets[0].getsockname()[1]
        cfg.wormhole_url = f"http://127.0.0.1:{sup_port}"
        app = create_app(
            config=cfg,
            db=Database(tmp_path / "sup4009.db"),
            lmstudio=MockLMStudioClient(loaded_models=[]),
            enable_mdns=False,
            enable_wormhole=False,
        )
        async with app.router.lifespan_context(app):
            bridge = WormholeHostBridge(
                app=app,
                config=cfg,
                dispatch_client_event=dispatch_ws_client_event,
                backoff_initial=0.02,
            )
            bridge.start()
            try:
                for _ in range(40):
                    if bridge.parked_reason is not None:
                        break
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.1)
                assert bridge.parked_reason == "host_superseded"
                assert superseded_hits == 1
            finally:
                await bridge.stop()


@pytest.mark.asyncio
async def test_turn_completed_outcome_completed_stopped_and_error(
    tmp_path: Path, workspace: Path
) -> None:
    from hypergravity_server.agent import (
        AgentRunner,
        ApprovalManager,
        QuestionManager,
        SessionBroadcaster,
    )

    class _FakeSub:
        def __init__(self) -> None:
            self.events: list[dict[str, Any]] = []

        async def send_json(self, payload: dict[str, Any]) -> None:
            self.events.append(payload)

    # 1. Completed run -> outcome == "completed"
    db = Database(tmp_path / "outcome.db")
    await db.init()
    sess = await db.create_session(
        title="Outcome Test",
        workspace_path=str(workspace),
        model_id="muse-glimmer-1.5-30b-mlx",
    )

    lm_ok = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="All done."),
                StreamEvent(kind="done", finish_reason="stop"),
            ]
        ],
    )
    broadcaster = SessionBroadcaster()
    sub = _FakeSub()
    broadcaster.connect(sess.id, sub)
    agent = AgentRunner(
        db=db,
        lmstudio=lm_ok,
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    await agent.handle_user_message(sess.id, "Say hello")
    for _ in range(50):
        if any(e.get("type") == "status" and e.get("state") == "idle" for e in sub.events):
            break
        await asyncio.sleep(0.02)
    completed_evts = [e for e in sub.events if e.get("type") == "turn_completed"]
    assert len(completed_evts) == 1
    assert completed_evts[0]["outcome"] == "completed"

    # 2. Stopped run -> outcome == "stopped"
    gate = asyncio.Event()
    lm_stop = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        turn_gates={0: gate},
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Halfway..."),
                StreamEvent(kind="done", finish_reason="stop"),
            ]
        ],
    )
    sub.events.clear()
    agent_stop = AgentRunner(
        db=db,
        lmstudio=lm_stop,
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    await agent_stop.handle_user_message(sess.id, "Start long work")
    for _ in range(50):
        if any(e.get("type") == "content_delta" for e in sub.events):
            break
        await asyncio.sleep(0.02)
    await agent_stop.stop(sess.id)
    stopped_evts = [e for e in sub.events if e.get("type") == "turn_completed"]
    assert len(stopped_evts) == 1
    assert stopped_evts[0]["outcome"] == "stopped"

    # 3. Errored run -> outcome == "error"
    class _FailingLM(MockLMStudioClient):
        async def stream_chat_completion(self, *args: Any, **kwargs: Any):
            yield StreamEvent(kind="content_delta", text="Partial...")
            raise RuntimeError("LM Studio crashed")

    sub.events.clear()
    agent_err = AgentRunner(
        db=db,
        lmstudio=_FailingLM(loaded_models=["muse-glimmer-1.5-30b-mlx"]),
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    await agent_err.handle_user_message(sess.id, "Trigger failure")
    for _ in range(50):
        if any(e.get("type") == "status" and e.get("state") == "idle" for e in sub.events):
            break
        await asyncio.sleep(0.02)
    err_evts = [e for e in sub.events if e.get("type") == "turn_completed"]
    assert len(err_evts) == 1
    assert err_evts[0]["outcome"] == "error"


@pytest.mark.asyncio
async def test_pairing_endpoints_never_export_ekey_and_respect_disable_env(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hypergravity_server.main as main_mod

    cfg = ServerConfig(
        token=TEST_TOKEN,
        port=8765,
        lm_studio_url="http://127.0.0.1:1234",
        default_model="muse-glimmer-1.5-30b-mlx",
        default_workspace=str(workspace),
    )

    rendered_uris: list[str] = []
    orig_render = main_mod.render_qr_png

    def _spy_render(uri: str, scale: int = 8) -> bytes:
        rendered_uris.append(uri)
        return orig_render(uri, scale=scale)

    monkeypatch.setattr(main_mod, "render_qr_png", _spy_render)

    # 1. Even with Wormhole configured, /api/pairing and /api/pairing/qr.png MUST NOT export ekey.
    app_enabled = create_app(
        config=cfg,
        db=Database(tmp_path / "pair_en.db"),
        lmstudio=MockLMStudioClient(loaded_models=[]),
        enable_mdns=False,
        enable_wormhole=False,
    )
    async with app_enabled.router.lifespan_context(app_enabled):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_enabled),
            base_url="http://test.local",
        ) as client:
            p_resp = await client.get("/api/pairing", headers=_auth_headers())
            assert p_resp.status_code == 200
            p_body = p_resp.json()
            assert "ekey=" not in p_body["pairing_uri"]
            assert cfg.wormhole_key_b64 not in json.dumps(p_body)
            assert cfg.wormhole_host_secret not in json.dumps(p_body)

            qr_resp = await client.get("/api/pairing/qr.png", headers=_auth_headers())
            assert qr_resp.status_code == 200
            assert len(rendered_uris) == 1
            assert "ekey=" not in rendered_uris[0]
            assert cfg.wormhole_key_b64 not in rendered_uris[0]

    # 2. With HYPERGRAVITY_DISABLE_WORMHOLE=1, /api/status and /api/pairing omit wormhole metadata.
    monkeypatch.setenv("HYPERGRAVITY_DISABLE_WORMHOLE", "1")
    app_disabled = create_app(
        config=cfg,
        db=Database(tmp_path / "pair_dis.db"),
        lmstudio=MockLMStudioClient(loaded_models=[]),
        enable_mdns=False,
    )
    async with app_disabled.router.lifespan_context(app_disabled):
        assert app_disabled.state.wormhole is None
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_disabled),
            base_url="http://test.local",
        ) as client:
            st = (await client.get("/api/status", headers=_auth_headers())).json()
            assert st["wormhole_url"] is None
            assert st["wormhole_connected"] is False

            pr = (await client.get("/api/pairing", headers=_auth_headers())).json()
            assert pr["wormhole_url"] is None
            assert pr["wormhole_room_id"] is None
            assert "wormhole=" not in pr["pairing_uri"]
            assert "room=" not in pr["pairing_uri"]
            assert "ekey=" not in pr["pairing_uri"]


def test_sandbox_policy_crud_profiles_and_approval_invalidation(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.tools import (
        _build_sandbox_profile,
        is_shell_sandbox_enabled,
        preview_run_command,
    )

    # 1. is_shell_sandbox_enabled("unrestricted") is always False.
    monkeypatch.delenv("HYPERGRAVITY_DISABLE_SANDBOX", raising=False)
    monkeypatch.setattr("hypergravity_server.tools._probe_sandbox_exec", lambda: True)
    assert is_shell_sandbox_enabled("unrestricted") is False
    assert (
        preview_run_command(workspace, "echo hi", sandbox_policy="unrestricted").sandboxed
        is False
    )
    assert (
        build_tool_preview(
            workspace,
            "run_command",
            {"command": "echo hi"},
            sandbox_policy="unrestricted",
        ).sandboxed
        is False
    )

    # 2. Sandbox profile generation for read_only and workspace policies.
    ro_profile = _build_sandbox_profile(workspace, policy="read_only")
    assert "(allow default)" in ro_profile
    assert "(deny file-write*)" in ro_profile
    for dev_entry in (
        '(literal "/dev/null")',
        '(literal "/dev/zero")',
        '(literal "/dev/tty")',
        '(literal "/dev/stdout")',
        '(literal "/dev/stderr")',
        '(subpath "/dev/fd")',
    ):
        assert dev_entry in ro_profile
    assert str(workspace.resolve()) not in ro_profile
    assert '"/tmp"' not in ro_profile

    custom_tmpdir = tmp_path / "custom_tmpdir"
    custom_tmpdir.mkdir()
    monkeypatch.setenv("TMPDIR", f"{custom_tmpdir}/")
    ws_profile = _build_sandbox_profile(workspace, policy="workspace")
    home = Path.home().resolve()
    assert "(allow default)" in ws_profile
    assert "(deny file-write*)" in ws_profile
    for expected_subpath in (
        str(workspace.resolve()),
        "/tmp",
        "/private/tmp",
        "/var/folders",
        "/private/var/folders",
        str(custom_tmpdir),
        str(home / ".cache"),
        str(home / ".uv"),
        str(home / ".npm"),
        str(home / "Library" / "Caches"),
        str(home / "Library" / "Developer" / "Xcode" / "DerivedData"),
    ):
        assert f'(subpath "{expected_subpath}")' in ws_profile
    for dev_entry in (
        '(literal "/dev/null")',
        '(literal "/dev/zero")',
        '(literal "/dev/tty")',
        '(literal "/dev/stdout")',
        '(literal "/dev/stderr")',
        '(subpath "/dev/fd")',
    ):
        assert dev_entry in ws_profile

    # 3. Session CRUD with sandbox_policy + PATCH invalidation of pending approvals.
    marker = workspace / "sandbox_policy_marker.txt"
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_sb_cmd",
                            name="run_command",
                            arguments_json=json.dumps(
                                {"command": f"echo ran > '{marker.name}'"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            [
                StreamEvent(kind="content_delta", text="Sandbox change noted."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, _, _ = _make_test_app(tmp_path / "sb_app", workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        # Default policy is "workspace"
        default_resp = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        )
        assert default_resp.status_code == 200
        default_sess = default_resp.json()
        assert default_sess["sandbox_policy"] == "workspace"

        # Explicit policy creation and updates across all 3 valid policies
        ro_resp = client.post(
            "/api/sessions",
            json={
                "workspace_path": str(workspace),
                "sandbox_policy": "read_only",
            },
            headers=_auth_headers(),
        )
        assert ro_resp.status_code == 200
        sid = ro_resp.json()["id"]
        assert ro_resp.json()["sandbox_policy"] == "read_only"

        # Invalid policy rejected by Pydantic
        bad_resp = client.patch(
            f"/api/sessions/{sid}",
            json={"sandbox_policy": "invalid_policy"},
            headers=_auth_headers(),
        )
        assert bad_resp.status_code == 422

        # Update to unrestricted and back to workspace
        u_resp = client.patch(
            f"/api/sessions/{sid}",
            json={"sandbox_policy": "unrestricted"},
            headers=_auth_headers(),
        )
        assert u_resp.status_code == 200
        assert u_resp.json()["sandbox_policy"] == "unrestricted"

        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["session"]["sandbox_policy"] == "unrestricted"

        # Pending run_command approval is invalidated when sandbox_policy changes via PATCH
        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Run command"})
            ev = _receive_until(ws, lambda e: e.get("type") == "approval_required")
            approval = ev[-1]["approval"]
            aid = approval["id"]
            assert approval["sandboxed"] is False

            patch_resp = client.patch(
                f"/api/sessions/{sid}",
                json={"sandbox_policy": "read_only"},
                headers=_auth_headers(),
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["sandbox_policy"] == "read_only"

            after = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert any(
                e.get("type") == "approval_cancelled" and e.get("approval_id") == aid
                for e in after
            )
            assert (
                client.post(
                    f"/api/approvals/{aid}",
                    json={"decision": "approve"},
                    headers=_auth_headers(),
                ).status_code
                == 409
            )

        assert not marker.exists()


@pytest.mark.asyncio
async def test_steer_with_images_queue_drain_vision_and_start_fresh(
    tmp_path: Path, workspace: Path
) -> None:
    from hypergravity_server.agent import (
        AgentRunner,
        ApprovalManager,
        QuestionManager,
        SessionBroadcaster,
    )
    from hypergravity_server.models import ChatMessage

    img1 = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    img2 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA="

    # 1. _build_openai_messages handles steer messages with images for vision and non-vision models.
    db = Database(tmp_path / "steer_img_unit.db")
    await db.init()
    sess = await db.create_session(
        title="Steer Image Unit",
        workspace_path=str(workspace),
        model_id="muse-glimmer-1.5-30b-mlx",
    )
    runner = AgentRunner(
        db=db,
        lmstudio=MockLMStudioClient(loaded_models=["muse-glimmer-1.5-30b-mlx"]),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    history = [
        ChatMessage(
            id="m1",
            session_id=sess.id,
            role="steer",
            content="Check this screenshot",
            image_data_urls=[img1],
            created_at="2026-01-01T00:00:00Z",
        ),
        ChatMessage(
            id="m2",
            session_id=sess.id,
            role="steer",
            content="",
            image_data_urls=[img2],
            created_at="2026-01-01T00:00:01Z",
        ),
    ]
    vision_msgs = runner._build_openai_messages(sess, history, is_vision=True)
    assert vision_msgs[1] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "[User steering update]: Check this screenshot"},
            {"type": "image_url", "image_url": {"url": img1}},
        ],
    }
    assert vision_msgs[2] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "[User steering update]"},
            {"type": "image_url", "image_url": {"url": img2}},
        ],
    }

    non_vision_msgs = runner._build_openai_messages(sess, history, is_vision=False)
    assert non_vision_msgs[1]["role"] == "user"
    assert "[User steering update]: Check this screenshot" in non_vision_msgs[1]["content"]
    assert "[Omitted 1 image(s): active model does not support vision]" in non_vision_msgs[1]["content"]
    assert non_vision_msgs[2]["content"] == (
        "[User steering update]\n[Omitted 1 image(s): active model does not support vision]"
    )

    # 2. Active run queue + drain with image-only steer, plus start_fresh when idle, over WebSocket.
    gate = asyncio.Event()
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        turn_gates={0: gate},
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Working on turn 1."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
            [
                StreamEvent(kind="content_delta", text="Reviewed your steer photo."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
            [
                StreamEvent(kind="content_delta", text="Reviewed your fresh photo."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, _, app_db = _make_test_app(tmp_path / "steer_img_ws", workspace, mock_lm=mock_lm)
    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            # Empty content and empty images rejected
            ws.send_json({"type": "steer", "content": "   ", "mode": "queue", "images": []})
            err_ev = _receive_until(ws, lambda e: e.get("type") == "error")
            assert "can’t be empty" in err_ev[-1]["message"].lower()

            # Start turn 1 and wait until streaming pauses at gate
            ws.send_json({"type": "send_message", "content": "Initial prompt"})
            _receive_until(ws, lambda e: e.get("type") == "content_delta")

            # Send image-only queued steer while active
            ws.send_json(
                {
                    "type": "steer",
                    "content": "",
                    "mode": "queue",
                    "images": [img1, "", 123],
                }
            )
            queued_ev = _receive_until(ws, lambda e: e.get("type") == "steer_queued")
            assert queued_ev[-1]["steer"]["image_data_urls"] == [img1]
            assert queued_ev[-1]["steer"]["content"] == ""

            # Unblock turn 1 so steer drains and drives turn 2
            gate.set()
            turn2_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            applied_evts = [e for e in turn2_events if e.get("type") == "steer_applied"]
            assert len(applied_evts) == 1
            assert applied_evts[0]["message"]["role"] == "steer"
            assert applied_evts[0]["message"]["image_data_urls"] == [img1]

            # Turn 2 request to LM Studio contains the image_url part
            assert len(mock_lm.recorded_requests) == 2
            turn2_user_msgs = [
                m for m in mock_lm.recorded_requests[1]["messages"] if m["role"] == "user"
            ]
            assert any(
                isinstance(m.get("content"), list)
                and any(
                    p.get("type") == "image_url" and p["image_url"]["url"] == img1
                    for p in m["content"]
                )
                for m in turn2_user_msgs
            )

            # 3. When idle, steer with images triggers start_fresh via handle_user_message
            ws.send_json(
                {
                    "type": "steer",
                    "content": "Fresh image message",
                    "mode": "queue",
                    "images": [img2],
                }
            )
            fresh_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            created_user = [
                e["message"]
                for e in fresh_events
                if e.get("type") == "message_created"
                and e["message"]["role"] == "user"
            ]
            assert len(created_user) == 1
            assert created_user[0]["content"] == "Fresh image message"
            assert created_user[0]["image_data_urls"] == [img2]

            assert len(mock_lm.recorded_requests) == 3
            turn3_last = mock_lm.recorded_requests[2]["messages"][-1]
            assert turn3_last == {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Fresh image message"},
                    {"type": "image_url", "image_url": {"url": img2}},
                ],
            }

        # Persisted DB messages include both steer image and fresh user image
        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        steer_db_msgs = [m for m in detail["messages"] if m["role"] == "steer"]
        assert len(steer_db_msgs) == 1
        assert steer_db_msgs[0]["image_data_urls"] == [img1]


# ---------------------------------------------------------------------------
# Authoritative Run Timing, Live Session Runtime Status, and Thinking Duration
# ---------------------------------------------------------------------------


def test_runtime_status_started_at_and_thinking_seconds(
    tmp_path: Path, workspace: Path
) -> None:
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        stream_delay=0.03,
        scripted_turns=[
            # Turn 0: reasoning -> tool call requiring approval (no content_delta)
            [
                StreamEvent(kind="reasoning_delta", text="Planning the file write. "),
                StreamEvent(kind="reasoning_delta", text="Ready to call write_file."),
                StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(
                            id="call_timing_1",
                            name="write_file",
                            arguments_json=json.dumps(
                                {"path": "timing_note.txt", "content": "hello timing\n"}
                            ),
                        )
                    ],
                ),
                StreamEvent(kind="done", finish_reason="tool_calls"),
            ],
            # Turn 1: reasoning -> content_delta
            [
                StreamEvent(kind="reasoning_delta", text="Verifying write result."),
                StreamEvent(kind="content_delta", text="Created timing_note.txt."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
            # Turn 2 (separate run): no reasoning at all -> thinking_seconds stays None
            [
                StreamEvent(kind="content_delta", text="Plain reply."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ],
    )
    app, _, _ = _make_test_app(tmp_path / "run_timing", workspace, mock_lm=mock_lm)

    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace), "agent_mode": "agent"},
            headers=_auth_headers(),
        ).json()["id"]

        # Idle before any run
        list_idle = client.get("/api/sessions", headers=_auth_headers()).json()["sessions"]
        sess_idle = next(s for s in list_idle if s["id"] == sid)
        assert sess_idle["is_active"] is False
        assert sess_idle["active_state"] == "idle"
        assert sess_idle["active_started_at"] is None

        detail_idle = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail_idle["is_active"] is False
        assert detail_idle["active_state"] == "idle"
        assert detail_idle["active_started_at"] is None
        assert detail_idle["session"]["is_active"] is False
        assert detail_idle["session"]["active_state"] == "idle"
        assert detail_idle["session"]["active_started_at"] is None

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Write timing_note.txt"})

            # Wait until approval status is broadcast
            phase1_events = _receive_until(
                ws,
                lambda e: e.get("type") == "status"
                and e.get("state") == "waiting_approval",
            )
            approval_req = next(
                e["approval"]
                for e in phase1_events
                if e.get("type") == "approval_required"
            )
            phase1_statuses = [e for e in phase1_events if e.get("type") == "status"]
            assert phase1_statuses
            run_started_at = phase1_statuses[0]["started_at"]
            assert isinstance(run_started_at, str) and run_started_at.endswith("Z")
            assert all(e["started_at"] == run_started_at for e in phase1_statuses)

            # Live runtime status on GET /api/sessions, GET /api/sessions/{id}, PATCH /api/sessions/{id}
            list_active = client.get("/api/sessions", headers=_auth_headers()).json()[
                "sessions"
            ]
            sess_active = next(s for s in list_active if s["id"] == sid)
            assert sess_active["is_active"] is True
            assert sess_active["active_state"] == "waiting_approval"
            assert sess_active["active_started_at"] == run_started_at

            detail_active = client.get(
                f"/api/sessions/{sid}", headers=_auth_headers()
            ).json()
            assert detail_active["is_active"] is True
            assert detail_active["active_state"] == "waiting_approval"
            assert detail_active["active_started_at"] == run_started_at
            assert detail_active["session"]["is_active"] is True
            assert detail_active["session"]["active_state"] == "waiting_approval"
            assert detail_active["session"]["active_started_at"] == run_started_at

            patched = client.patch(
                f"/api/sessions/{sid}",
                json={"title": "Timing Session"},
                headers=_auth_headers(),
            ).json()
            assert patched["is_active"] is True
            assert patched["active_state"] == "waiting_approval"
            assert patched["active_started_at"] == run_started_at

            # Approve tool call and wait for run to complete
            ws.send_json(
                {
                    "type": "approval_decision",
                    "approval_id": approval_req["id"],
                    "decision": "approve",
                }
            )
            phase2_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            all_run_events = phase1_events + phase2_events
            all_statuses = [e for e in all_run_events if e.get("type") == "status"]
            non_idle_statuses = [e for e in all_statuses if e["state"] != "idle"]
            seen_states = {e["state"] for e in non_idle_statuses}
            assert {"thinking", "waiting_approval", "running_tool", "streaming"} <= seen_states
            assert all(e["started_at"] == run_started_at for e in non_idle_statuses)
            assert all_statuses[-1]["state"] == "idle"
            assert all_statuses[-1]["started_at"] is None

            # Both assistant turn_completed events carry thinking_seconds >= 0.1
            turn_completed = [
                e["message"]
                for e in all_run_events
                if e.get("type") == "turn_completed"
            ]
            assert len(turn_completed) == 2
            for msg in turn_completed:
                assert isinstance(msg["thinking_seconds"], float)
                assert msg["thinking_seconds"] >= 0.1

            # Second run with no reasoning deltas -> thinking_seconds is None
            ws.send_json({"type": "send_message", "content": "Say hi"})
            run2_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            run2_completed = [
                e["message"]
                for e in run2_events
                if e.get("type") == "turn_completed"
            ]
            assert len(run2_completed) == 1
            assert run2_completed[0]["thinking_seconds"] is None

        # After idle, both GET /api/sessions and GET /api/sessions/{id} clear runtime status
        list_after = client.get("/api/sessions", headers=_auth_headers()).json()[
            "sessions"
        ]
        sess_after = next(s for s in list_after if s["id"] == sid)
        assert sess_after["is_active"] is False
        assert sess_after["active_state"] == "idle"
        assert sess_after["active_started_at"] is None

        detail_after = client.get(
            f"/api/sessions/{sid}", headers=_auth_headers()
        ).json()
        assert detail_after["is_active"] is False
        assert detail_after["active_state"] == "idle"
        assert detail_after["active_started_at"] is None
        assert detail_after["session"]["is_active"] is False
        assert detail_after["session"]["active_state"] == "idle"
        assert detail_after["session"]["active_started_at"] is None

        assistant_msgs = [
            m for m in detail_after["messages"] if m["role"] == "assistant"
        ]
        assert len(assistant_msgs) == 3
        assert isinstance(assistant_msgs[0]["thinking_seconds"], float)
        assert assistant_msgs[0]["thinking_seconds"] >= 0.1
        assert isinstance(assistant_msgs[1]["thinking_seconds"], float)
        assert assistant_msgs[1]["thinking_seconds"] >= 0.1
        assert assistant_msgs[2]["thinking_seconds"] is None


def test_stop_mid_reasoning_records_thinking_seconds_and_clears_started_at(
    tmp_path: Path, workspace: Path
) -> None:
    gate = asyncio.Event()

    class BlockingReasoningLM(MockLMStudioClient):
        async def stream_chat_completion(
            self,
            *,
            model_id: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            temperature: float = 0.7,
        ) -> AsyncIterator[StreamEvent]:
            yield StreamEvent(kind="reasoning_delta", text="Thinking deeply...")
            await asyncio.sleep(0.05)
            await gate.wait()
            yield StreamEvent(kind="done", finish_reason="stop")

    mock_lm = BlockingReasoningLM(loaded_models=["muse-glimmer-1.5-30b-mlx"])
    app, _, _ = _make_test_app(tmp_path / "stop_reasoning", workspace, mock_lm=mock_lm)

    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"workspace_path": str(workspace)},
            headers=_auth_headers(),
        ).json()["id"]

        with client.websocket_connect(
            f"/ws/sessions/{sid}", headers=_auth_headers()
        ) as ws:
            ws.send_json({"type": "send_message", "content": "Think forever"})
            _receive_until(ws, lambda e: e.get("type") == "reasoning_delta")

            ws.send_json({"type": "stop_generation"})
            stop_events = _receive_until(
                ws, lambda e: e.get("type") == "status" and e.get("state") == "idle"
            )
            assert stop_events[-1]["started_at"] is None
            completed = [
                e["message"]
                for e in stop_events
                if e.get("type") == "turn_completed"
            ]
            assert len(completed) == 1
            assert isinstance(completed[0]["thinking_seconds"], float)
            assert completed[0]["thinking_seconds"] >= 0.1

        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["is_active"] is False
        assert detail["active_started_at"] is None
        assistant_msgs = [m for m in detail["messages"] if m["role"] == "assistant"]
        assert len(assistant_msgs) == 1
        assert isinstance(assistant_msgs[0]["thinking_seconds"], float)
        assert assistant_msgs[0]["thinking_seconds"] >= 0.1


@pytest.mark.asyncio
async def test_db_legacy_messages_thinking_seconds_migration(
    tmp_path: Path, workspace: Path
) -> None:
    db_path = tmp_path / "legacy_messages.db"
    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_path TEXT NOT NULL,
                model_id TEXT NOT NULL,
                reasoning_effort TEXT NOT NULL DEFAULT 'medium',
                agent_mode TEXT NOT NULL DEFAULT 'agent',
                sandbox_policy TEXT NOT NULL DEFAULT 'workspace',
                context_length INTEGER NOT NULL DEFAULT 32768,
                auto_approve INTEGER NOT NULL DEFAULT 0,
                plan_steps_json TEXT NOT NULL DEFAULT '[]',
                current_focus TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                reasoning_content TEXT,
                image_data_urls_json TEXT NOT NULL DEFAULT '[]',
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                seq INTEGER NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            )
            """
        )
        await conn.execute(
            """
            INSERT INTO sessions (id, title, workspace_path, model_id, created_at, updated_at)
            VALUES ('sess-1', 'Legacy', ?, 'muse-glimmer-1.5-30b-mlx', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (str(workspace),),
        )
        await conn.execute(
            """
            INSERT INTO messages (id, session_id, role, content, reasoning_content, image_data_urls_json, tool_calls_json, created_at, seq)
            VALUES ('msg-legacy', 'sess-1', 'assistant', 'Old reply', 'Old thought', '[]', '[]', '2026-01-01T00:00:01Z', 1)
            """
        )
        await conn.commit()

    db = Database(db_path)
    await db.init()

    msgs = await db.list_messages("sess-1")
    assert len(msgs) == 1
    assert msgs[0].id == "msg-legacy"
    assert msgs[0].content == "Old reply"
    assert msgs[0].reasoning_content == "Old thought"
    assert msgs[0].thinking_seconds is None

    new_msg = ChatMessage(
        id="msg-new",
        session_id="sess-1",
        role="assistant",
        content="New reply",
        reasoning_content="New thought",
        thinking_seconds=2.4,
        created_at="2026-01-01T00:00:02Z",
    )
    await db.add_message(new_msg)
    loaded = await db.list_messages("sess-1")
    assert len(loaded) == 2
    assert loaded[1].thinking_seconds == 2.4

    new_msg.thinking_seconds = 3.7
    await db.update_message(new_msg)
    reloaded = await db.list_messages("sess-1")
    assert reloaded[1].thinking_seconds == 3.7
