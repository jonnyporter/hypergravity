"""Unit, security/protocol-bounds (Astra Test #12), and live-hardware tests for Perigee-HIP."""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from hypergravity_server.config import GIB
from hypergravity_server.localmodels import (
    drives,
    find,
    fit,
    library,
    listing,
    mac,
    perigee_hip,
    process,
    sandbox,
)
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.perigee_hip import (
    EngineProtocolError,
    PerigeeHipEngine,
    child_env,
    discover_perigee_exe,
    opaque_slot_id,
    rocm_dll_dirs,
    supports_model,
    validate_context_length,
    validate_model_path,
)
from hypergravity_server.localmodels.process import (
    Child,
    ConversationTooLong,
    EngineError,
    EngineStopped,
    Helper,
)
from hypergravity_server.localmodels.service import Installed, LocalModels

# ---------------------------------------------------------------------------
# Synthetic GGUF & Mock `--stdio` Child Helpers
# ---------------------------------------------------------------------------

_CHATS = "{% if tools %}{{ tools }}{% endif %}<think>{{ messages }}"


def _gguf_text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack("<Q", len(raw)) + raw


def _gguf_val(value: Any) -> bytes:
    if isinstance(value, bool):
        return struct.pack("<I?", 7, value)
    if isinstance(value, int):
        return struct.pack("<IQ", 10, value)
    if isinstance(value, float):
        return struct.pack("<If", 6, value)
    if isinstance(value, str):
        return struct.pack("<I", 8) + _gguf_text(value)
    if value and isinstance(value[0], str):
        return struct.pack("<IIQ", 9, 8, len(value)) + b"".join(map(_gguf_text, value))
    if value and isinstance(value[0], bool):
        return struct.pack(f"<IIQ{len(value)}?", 9, 7, len(value), *value)
    return struct.pack(f"<IIQ{len(value)}I", 9, 4, len(value), *value)


def make_gguf(path: Path, family: str = "muse-glimmer", name: str = "", **more: Any) -> Path:
    keys: dict[str, Any] = {
        "general.architecture": family,
        "tokenizer.chat_template": _CHATS,
        f"{family}.context_length": 131072,
        f"{family}.block_count": 4,
        f"{family}.embedding_length": 6656,
        f"{family}.attention.head_count": 32,
        f"{family}.attention.head_count_kv": 2,
    }
    if name:
        keys["general.name"] = name
    keys.update({k.replace("__", "."): v for k, v in more.items()})
    body = b"".join(_gguf_text(k) + _gguf_val(v) for k, v in keys.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, len(keys)) + body + b"\0" * 64)
    return path


_MOCK_PERIGEE_SCRIPT = r'''
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

args = sys.argv[1:]
def arg_val(flag, default=""):
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            return args[idx + 1]
    return default

cache_dir_str = arg_val("--cache-dir", "")
cache_dir = Path(cache_dir_str) if cache_dir_str else None
if cache_dir is not None:
    cache_dir.mkdir(parents=True, exist_ok=True)
ctx_len = int(arg_val("--ctx", "32768"))
kv_q8 = "--kv-q8" in args
has_draft = "--draft" in args and "--no-draft" not in args
log_path = os.environ.get("MOCK_PERIGEE_LOG", "")
fail_load = os.environ.get("MOCK_PERIGEE_FAIL_LOAD", "")
grandchild_pid_file = os.environ.get("MOCK_GRANDCHILD_PID_FILE", "")

def log_record(obj):
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")

def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

def emit_raw(line):
    sys.stdout.write(line + "\n")
    sys.stdout.flush()

log_record({"argv": args, "has_draft": has_draft, "kv_q8": kv_q8, "ctx": ctx_len, "has_cache_dir": cache_dir is not None})

if grandchild_pid_file:
    try:
        gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        pid = gc.pid
    except PermissionError:
        # The Mac engine sandbox prevents the process from being created.
        if sys.platform != "darwin":
            raise
        pid = 0
    Path(grandchild_pid_file).write_text(str(pid), encoding="utf-8")

if fail_load == "oom":
    sys.stderr.write("Perigee-HIP fatal error: hipErrorOutOfMemory\n")
    sys.stderr.flush()
    emit({"event": "error", "message": "failed to load model"})
    sys.exit(1)

if fail_load == "stall_startup":
    emit({"event": "loading", "progress": 0.1, "detail": "Stalled..."})
    time.sleep(60)
    sys.exit(0)

emit({"event": "loading", "progress": 0.25, "detail": "Loading target weights..."})
emit({"event": "loading", "progress": 0.75, "detail": "Loading DFlash-2..."})
emit({"event": "loading", "progress": 0.96, "detail": "Warming up RDNA3 HIP graphs..."})
emit({
    "event": "ready",
    "engine": "perigee-hip",
    "model": "Muse-Glimmer-1.5-30B-INT4-Q4_K",
    "dflash": has_draft,
    "context": ctx_len,
    "kv_q8": kv_q8,
    "vram_mib": 17408,
    "gpu": "AMD Radeon RX 7900 XTX (Mock)",
})

stop_event = threading.Event()
quit_event = threading.Event()
queue = []
queue_cv = threading.Condition()
slots = {}
projects = {}

def safe_slot(name):
    return "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "_" for c in name)

def reader():
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            emit({"event": "error", "message": "invalid JSON order"})
            continue
        cmd = msg.get("cmd") or msg.get("do") or ""
        log_record({"rx": msg})
        if cmd == "quit":
            stop_event.set()
            quit_event.set()
            with queue_cv:
                queue_cv.notify_all()
            return
        if cmd == "stop":
            stop_event.set()
            continue
        with queue_cv:
            queue.append(msg)
            queue_cv.notify()
    stop_event.set()
    quit_event.set()
    with queue_cv:
        queue_cv.notify_all()

t = threading.Thread(target=reader, daemon=True)
t.start()

while True:
    with queue_cv:
        while not queue and not quit_event.is_set():
            queue_cv.wait(timeout=0.05)
        if not queue:
            break
        order = queue.pop(0)

    cmd = order.get("cmd") or order.get("do") or ""
    oid = order.get("id")

    if cmd == "ahead":
        continue

    if cmd == "project":
        proj = order.get("project", "default")
        files = order.get("files") or []
        projects[proj] = len(files)
        emit({"event": "project_indexed", "id": oid, "project": proj, "files": len(files), "tokens": sum(len(x[1]) for x in files)})
        continue

    if cmd == "save":
        slot = order.get("slot", "default")
        disk = bool(order.get("disk", False))
        slots[slot] = 128
        if disk and cache_dir is not None:
            (cache_dir / f"{safe_slot(slot)}.pkv").write_bytes(b"PKV2" + slot.encode("utf-8"))
        emit({"event": "saved", "id": oid, "slot": slot, "tokens": 128, "ms": 14.2})
        continue

    if cmd == "restore":
        slot = order.get("slot", "default")
        pkv = (cache_dir / f"{safe_slot(slot)}.pkv") if cache_dir is not None else None
        if slot in slots or (pkv is not None and pkv.is_file()):
            slots[slot] = slots.get(slot, 128)
            emit({"event": "restored", "id": oid, "slot": slot, "tokens": slots[slot], "ms": 12.5})
        else:
            emit({"event": "error", "id": oid, "message": f"slot not found: {slot}"})
        continue

    if cmd == "forget":
        slot = order.get("slot", "default")
        slots.pop(slot, None)
        if cache_dir is not None:
            pkv = cache_dir / f"{safe_slot(slot)}.pkv"
            if pkv.exists():
                pkv.unlink()
        emit({"event": "forgotten", "id": oid, "slot": slot})
        continue

    if cmd == "answer":
        stop_event.clear()
        msgs = order.get("messages") or []
        last_user = ""
        for m in reversed(msgs):
            if m.get("role") == "user":
                last_user = str(m.get("content") or "")
                break

        if "FAULT_OVERSIZED" in last_user:
            emit_raw('{"event":"text","id":' + str(oid) + ',"delta":"' + ("A" * 16384) + '"}')
            continue

        if "FAULT_MALFORMED_JSON" in last_user:
            emit_raw("{not valid json")
            continue

        if "FAULT_NAN" in last_user:
            emit_raw('{"event":"done","id":' + str(oid) + ',"why":"stop","tok_s":NaN}')
            continue

        if "FAULT_INFINITY" in last_user:
            emit_raw('{"event":"done","id":' + str(oid) + ',"why":"stop","tok_s":Infinity}')
            continue

        if "FAULT_WRONG_ID" in last_user:
            emit({"event": "text", "id": 999999, "delta": "wrong id"})
            continue

        if "FAULT_STALL" in last_user:
            emit({"event": "text", "id": oid, "delta": "before-stall"})
            time.sleep(60)
            continue

        if "FAULT_HANG_ON_STOP" in last_user:
            emit({"event": "text", "id": oid, "delta": "ignoring-stop"})
            # Deliberately ignore stop_event to test stop-ack timeout -> force tree termination
            time.sleep(60)
            continue

        if "FAULT_CRASH" in last_user:
            emit({"event": "text", "id": oid, "delta": "about-to-crash"})
            os._exit(139)

        if "TOO_LONG" in last_user:
            emit({"event": "error", "id": oid, "message": "prompt exceeds context limit"})
            continue

        emit({"event": "reading", "id": oid, "kept": 32, "done": 64, "total": 64, "seconds": 0.025})

        if "SLOW_STOP" in last_user:
            emit({"event": "text", "id": oid, "delta": "part-1 "})
            for _ in range(200):
                if stop_event.is_set() or quit_event.is_set():
                    break
                time.sleep(0.01)
            emit({
                "event": "done",
                "id": oid,
                "why": "stopped" if stop_event.is_set() else "stop",
                "kept": 32, "read": 32, "read_seconds": 0.025,
                "written": 5, "write_seconds": 0.05,
                "tok_s": 100.0, "ttft_ms": 25.0,
                "accepted": 4, "proposed": 5, "lookup_accepted": 0,
            })
            continue

        if "CALL_TOOL" in last_user:
            emit({"event": "thought", "id": oid, "delta": "I should call the tool."})
            emit({
                "event": "call",
                "id": oid,
                "call_id": "call_1",
                "name": "read_file",
                "arguments": json.dumps({"path": "README.md"}),
            })
            emit({
                "event": "done",
                "id": oid,
                "why": "tool_calls",
                "kept": 32, "read": 32, "read_seconds": 0.02,
                "written": 24, "write_seconds": 0.2,
                "tok_s": 115.0, "ttft_ms": 20.0,
                "accepted": 18, "proposed": 22, "lookup_accepted": 6,
            })
            continue

        emit({"event": "thought", "id": oid, "delta": "Checking request. "})
        hint = order.get("hint", "")
        proj = order.get("project", "")
        emit({"event": "text", "id": oid, "delta": f"echo:{last_user}"})
        if hint:
            emit({"event": "text", "id": oid, "delta": f" [hint:{len(hint)}]"})
        if proj:
            emit({"event": "text", "id": oid, "delta": f" [proj:{proj}]"})
        emit({
            "event": "done",
            "id": oid,
            "why": "stop",
            "kept": 32, "read": 32, "read_seconds": 0.03,
            "written": 20, "write_seconds": 0.16,
            "tok_s": 118.8, "ttft_ms": 30.0,
            "accepted": 16, "proposed": 20, "lookup_accepted": 4,
        })
        continue

    emit({"event": "error", "id": oid, "message": f"unknown cmd: {cmd}"})

t.join(timeout=1.0)
'''


@pytest.fixture(autouse=True)
def _mock_engine_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The Windows test double runs Python and writes a protocol log in pytest's folder."""
    if sys.platform != "darwin":
        return
    original = sandbox.profile

    def profile(program: Path, **options: Any) -> str:
        if any(path.is_relative_to(tmp_path) and (path.parent / "mock_perigee.py").is_file()
               for path in options["files"]):
            options["folders"] = [*options["folders"], Path(sys.base_prefix)]
            options["built"] = [*options.get("built", ()), tmp_path]
        return original(program, **options)

    monkeypatch.setattr(sandbox, "profile", profile)


def _make_mock_engine(
    tmp_path: Path,
    *,
    context_length: int = 32768,
    helper: Helper | None = None,
    cache_dir: Path | None = None,
    extra_env: dict[str, str] | None = None,
    **engine_kwargs: Any,
) -> tuple[PerigeeHipEngine, Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "mock_perigee.py"
    script.write_text(_MOCK_PERIGEE_SCRIPT, encoding="utf-8")
    model = make_gguf(tmp_path / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf", "muse-glimmer", "Muse Glimmer 1.5 30B")
    found = find.describe_gguf(model)
    assert found is not None
    log_file = tmp_path / "mock_log.jsonl"
    engine = PerigeeHipEngine(
        Path(sys.executable),
        found,
        context_length,
        base=tmp_path / "run",
        helper=helper,
        cache_dir=cache_dir,
        prefix_args=[str(script)],
        **engine_kwargs,
    )
    assert engine.child is not None
    engine.child._env["MOCK_PERIGEE_LOG"] = str(log_file)
    if extra_env:
        engine.child._env.update(extra_env)
    return engine, log_file


# ---------------------------------------------------------------------------
# 1. Discovery Precedence, ROCm Child Env Isolation, Validation & CLI Flags
# ---------------------------------------------------------------------------


def test_discover_perigee_exe_precedence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    blood = tmp_path / "blood" / "perigee" / "bin" / "perigee.exe"
    runtime = tmp_path / "runtime"
    env_exe = tmp_path / "custom" / "perigee.exe"

    repo_exe = repo / "engines" / "perigee-hip" / "bin" / "perigee.exe"
    runtime_exe = runtime / "perigee" / "perigee.exe"

    assert discover_perigee_exe(repo_root=repo, blood_perigee=blood, runtime_root=runtime, env={}) is None

    runtime_exe.parent.mkdir(parents=True)
    runtime_exe.write_bytes(b"MZ-rt")
    assert discover_perigee_exe(repo_root=repo, blood_perigee=blood, runtime_root=runtime, env={}) == runtime_exe

    blood.parent.mkdir(parents=True)
    blood.write_bytes(b"MZ-blood")
    assert discover_perigee_exe(repo_root=repo, blood_perigee=blood, runtime_root=runtime, env={}) == blood

    repo_exe.parent.mkdir(parents=True)
    repo_exe.write_bytes(b"MZ-repo")
    assert discover_perigee_exe(repo_root=repo, blood_perigee=blood, runtime_root=runtime, env={}) == repo_exe

    env_exe.parent.mkdir(parents=True)
    env_exe.write_bytes(b"MZ-env")
    found = discover_perigee_exe(
        repo_root=repo,
        blood_perigee=blood,
        runtime_root=runtime,
        env={"HYPERGRAVITY_PERIGEE": str(env_exe)},
    )
    assert found == env_exe

    # Zero-byte file is ignored and falls back to next valid candidate
    env_exe.write_bytes(b"")
    fallback = discover_perigee_exe(
        repo_root=repo,
        blood_perigee=blood,
        runtime_root=runtime,
        env={"HYPERGRAVITY_PERIGEE": str(env_exe)},
    )
    assert fallback == repo_exe


def test_packaged_perigee_precedes_developer_copies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = tmp_path / "Program Files" / "Hypergravity" / "server"
    packed = server / "engines" / "perigee.exe"
    local = tmp_path / "engines" / "perigee-hip" / "bin" / "perigee.exe"
    selected = tmp_path / "chosen.exe"
    for path in (packed, local, selected):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"MZ-test")
    monkeypatch.setattr(sys, "executable", str(server / "hypergravity-helper.exe"))
    assert discover_perigee_exe(repo_root=tmp_path, env={}) == packed
    assert discover_perigee_exe(
        repo_root=tmp_path, env={"HYPERGRAVITY_PERIGEE": str(selected)}
    ) == selected
    packed.write_bytes(b"")
    assert discover_perigee_exe(repo_root=tmp_path, env={}) == local
    packed.write_bytes(b"MZ-test")
    monkeypatch.setattr(sys, "executable", str(server / "python.exe"))
    assert discover_perigee_exe(repo_root=tmp_path, env={}) == local


def test_packaged_perigee_checks_driver_and_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.localmodels import mac

    server = tmp_path / "server"
    native = server / "engines" / "perigee.exe"
    native.parent.mkdir(parents=True)
    native.write_bytes(b"MZ-test")
    monkeypatch.setattr(sys, "executable", str(server / "hypergravity-helper.exe"))
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
    monkeypatch.delenv("HYPERGRAVITY_PERIGEE", raising=False)
    monkeypatch.setattr(perigee_hip, "rocm_dll_dirs", lambda: [])
    monkeypatch.setattr(mac, "_dxgi_gpu_memory", lambda *, perigee: (24 << 30, None))
    assert perigee_hip.local_perigee() is None
    (native.parent / "amdhip64_7.dll").write_bytes(b"test")
    assert perigee_hip.local_perigee() == native
    monkeypatch.setattr(mac, "_dxgi_gpu_memory", lambda *, perigee: (0, None))
    assert perigee_hip.local_perigee() is None
    monkeypatch.setenv("HYPERGRAVITY_PERIGEE", str(tmp_path / "missing.exe"))
    assert perigee_hip.local_perigee() is None
    selected = tmp_path / "selected.exe"
    selected.write_bytes(b"MZ")
    monkeypatch.setenv("HYPERGRAVITY_PERIGEE", str(selected))
    assert perigee_hip.local_perigee() == selected


def test_perigee_rejects_other_tensor_layouts() -> None:
    model = Found(path="Muse-1.5.gguf", form="gguf", family="muse-glimmer", params="30B", quant="Q4_K")
    assert supports_model(model)
    assert not supports_model(replace(model, quant="Q4_K_M"))
    assert not supports_model(replace(model, quant="Q8_0"))
    assert not supports_model(replace(model, params="7B"))


def test_rocm_dll_path_injected_into_child_env_only(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    rocm_core = tmp_path / "rocm_core_bin"
    rocm_lib = tmp_path / "rocm_lib_bin"
    rocm_sdk = tmp_path / "rocm_sdk"
    (rocm_sdk / "bin").mkdir(parents=True)
    rocm_core.mkdir()
    rocm_lib.mkdir()
    runtime.mkdir()
    (runtime / "executables.json").write_text(
        json.dumps({"rocm_core": str(rocm_core), "rocm_lib": str(rocm_lib)}),
        encoding="utf-8",
    )

    parent_path_before = os.environ.get("PATH", "")
    dirs = rocm_dll_dirs(runtime_root=runtime, env={"ROCM_PATH": str(rocm_sdk)})
    assert dirs[0] == str(rocm_core)
    assert dirs[1] == str(rocm_lib)
    assert str(rocm_sdk / "bin") in dirs

    exe = tmp_path / "bin" / "perigee.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    cenv = child_env(exe, runtime_root=runtime, env={"ROCM_PATH": str(rocm_sdk)})
    parts = cenv["PATH"].split(os.pathsep)
    assert parts[0] == str(rocm_core)
    assert parts[1] == str(rocm_lib)
    assert str(exe.parent) in parts
    assert os.environ.get("PATH", "") == parent_path_before


def test_context_and_model_path_validation(tmp_path: Path) -> None:
    assert validate_context_length(1024) == 1024
    assert validate_context_length(32768) == 32768
    assert validate_context_length(131072) == 131072
    for bad_ctx in (0, 512, 1023, 131073, 1_000_000, -1, True):
        with pytest.raises(ValueError):
            validate_context_length(bad_ctx)  # type: ignore[arg-type]

    good = make_gguf(tmp_path / "ok" / "Muse-Glimmer-1.5.gguf", "muse-glimmer")
    assert validate_model_path(good, allowed_roots=[tmp_path / "ok"]) == good.resolve()

    # Non-GGUF magic header rejected
    bad_magic = tmp_path / "ok" / "fake.gguf"
    bad_magic.write_bytes(b"NOPE0123456789")
    with pytest.raises(ValueError, match="GGUF magic"):
        validate_model_path(bad_magic)

    # Path escape outside allowed_roots rejected
    outside = make_gguf(tmp_path / "outside" / "Muse-Glimmer-1.5.gguf", "muse-glimmer")
    with pytest.raises(ValueError, match="approved model roots"):
        validate_model_path(outside, allowed_roots=[tmp_path / "ok"])

    # Alternate data stream, UNC, traversal, reserved DOS device name, and control chars rejected
    for bad_path in (
        f"{good}:hidden_stream",
        r"\\evil-host\share\model.gguf",
        r"\\?\C:\model.gguf",
        str(tmp_path / "ok" / ".." / "outside" / "Muse-Glimmer-1.5.gguf"),
        str(tmp_path / "CON.gguf"),
        f"{good}\n--extra",
    ):
        with pytest.raises(ValueError):
            validate_model_path(bad_path)


def test_model_path_rejects_linked_directories(tmp_path: Path) -> None:
    good = make_gguf(tmp_path / "ok" / "Muse-Glimmer-1.5.gguf", "muse-glimmer")
    # Windows can create a directory junction even when a file link needs elevation.
    folder = tmp_path / "linked"
    if sys.platform == "win32":
        import _winapi

        try:
            _winapi.CreateJunction(str(good.parent), str(folder))
        except PermissionError:
            pytest.skip("This test environment cannot create a directory junction.")
    else:
        folder.symlink_to(good.parent, target_is_directory=True)
    with pytest.raises(ValueError, match="reparse"):
        validate_model_path(folder / good.name)


def test_model_path_rejects_linked_files(tmp_path: Path) -> None:
    good = make_gguf(tmp_path / "ok" / "Muse-Glimmer-1.5.gguf", "muse-glimmer")
    link_path = good.with_name("link.gguf")
    try:
        link_path.symlink_to(good)
    except OSError:
        pytest.skip("This test environment cannot create a file link.")
    with pytest.raises(ValueError, match="reparse"):
        validate_model_path(link_path)


def test_kv_q8_flag_draft_and_default_no_cache_dir(tmp_path: Path) -> None:
    model = make_gguf(tmp_path / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf", "muse-glimmer")
    draft = make_gguf(tmp_path / "dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf", "dflash")
    found = find.describe_gguf(model)
    assert found is not None
    exe = tmp_path / "perigee.exe"
    exe.write_bytes(b"MZ")

    # 32K without draft and default cache_dir=None -> --no-draft, NO --kv-q8, NO --cache-dir!
    eng_32k = PerigeeHipEngine(exe, found, 32768, base=tmp_path / "run1", helper=None)
    args_32k = eng_32k._arguments(tmp_path / "own1")
    assert "--stdio" in args_32k
    assert "--no-draft" in args_32k
    assert "--draft" not in args_32k
    assert "--kv-q8" not in args_32k
    assert "--cache-dir" not in args_32k
    assert "--cache-budget-mib" not in args_32k
    assert args_32k[args_32k.index("--ctx") + 1] == "32768"
    assert eng_32k.pkv_path_for("conv-a") is None

    # 128K with DFlash-2 draft and explicit opt-in cache_dir -> --draft, --kv-q8, --cache-dir!
    kv_dir = tmp_path / "explicit_kv"
    helper = Helper(path=str(draft), kind="draft-dflash", size=draft.stat().st_size, ahead=15)
    eng_128k = PerigeeHipEngine(exe, found, 131072, base=tmp_path / "run2", helper=helper, cache_dir=kv_dir)
    args_128k = eng_128k._arguments(tmp_path / "own2")
    assert "--draft" in args_128k
    assert args_128k[args_128k.index("--draft") + 1] == str(draft.resolve())
    assert "--no-draft" not in args_128k
    assert "--kv-q8" in args_128k
    assert "--cache-dir" in args_128k
    assert args_128k[args_128k.index("--cache-dir") + 1] == str(kv_dir)
    assert args_128k[args_128k.index("--ctx") + 1] == "131072"
    assert eng_32k.identity != eng_128k.identity
    assert "--cache-budget-mib" not in args_128k

    # Slot filenames on disk must be opaque (never containing plaintext session name)
    pkv = eng_128k.pkv_path_for("secret-conversation-title")
    assert pkv is not None
    assert "secret-conversation-title" not in pkv.name
    assert pkv.name == f"{opaque_slot_id('secret-conversation-title')}.pkv"


def test_prompt_block_size_and_prepared_header(tmp_path: Path) -> None:
    default, _ = _make_mock_engine(tmp_path)
    command = default._arguments(tmp_path)
    assert "--prefill-chunk" not in command and "--warm-prefix" not in command
    for chunk in (512, 1024, 2048):
        # Reuse the same model. Its modification time also participates in the identity.
        engine = PerigeeHipEngine(
            Path(sys.executable), default.found, 32768, base=tmp_path / "run", prefill_chunk=chunk, warm_prefix="medium"
        )
        cmd = engine._arguments(tmp_path)
        assert cmd[cmd.index("--prefill-chunk") + 1] == str(chunk)
        assert "--warm-prefix" in cmd and cmd[cmd.index("--effort") + 1] == "medium"
        assert (default.identity == engine.identity) == (chunk == 512)
    for bad in (True, 1024.0, 256, 768, 4096, "1024"):
        with pytest.raises(ValueError, match="prefill_chunk"):
            _make_mock_engine(tmp_path, prefill_chunk=bad)
    with pytest.raises(ValueError, match="prefill_chunk"):
        _make_mock_engine(tmp_path, prefill_chunk=2048, context_length=1024)
    for bad in (True, [], "off"):
        with pytest.raises(ValueError, match="warm_prefix"):
            _make_mock_engine(tmp_path, warm_prefix=bad)
    ready = {
        "event": "ready", "context": 1024, "prefill_chunk": 1024, "warmed_tokens": 143, "gumbel_default": False,
    }
    perigee_hip._validate_event_schema(ready, ready_seen=False)
    for change in (
        {"prefill_chunk": 2048}, {"prefill_chunk": True}, {"warmed_tokens": 1025},
        {"warmed_tokens": -1}, {"gumbel_default": 1},
    ):
        with pytest.raises(perigee_hip.EngineProtocolError):
            perigee_hip._validate_event_schema(ready | change, ready_seen=False)


def test_optional_pkv_budget(tmp_path: Path) -> None:
    engine, _ = _make_mock_engine(tmp_path, cache_dir=tmp_path / "cache", cache_budget_mib=4096)
    argv = engine._arguments(tmp_path / "own")
    assert argv[argv.index("--cache-budget-mib") + 1] == "4096"
    with pytest.raises(ValueError, match="cache_budget_mib"):
        _make_mock_engine(tmp_path, cache_budget_mib=8)
    for value in (0, -1, 1.5, True, 2**31):
        with pytest.raises(ValueError, match="cache_budget_mib"):
            _make_mock_engine(tmp_path, cache_dir=tmp_path / "cache", cache_budget_mib=value)


# ---------------------------------------------------------------------------
# 2. Backend Selection, Fallback, Windows Discovery, and VRAM Fit
# ---------------------------------------------------------------------------


def test_long_context_layout_and_protocol_bounds(tmp_path: Path) -> None:
    model = make_gguf(tmp_path / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf")
    found = find.describe_gguf(model)
    assert found is not None
    exe = tmp_path / "perigee.exe"

    def make(length: int, item: Found, **kwargs: Any) -> PerigeeHipEngine:
        return PerigeeHipEngine(exe, item, length, base=tmp_path / "run", **kwargs)

    with pytest.raises(ValueError):
        make(131073, found)
    long = replace(found, context=1_048_576)
    for length, fmt, flag in [
        (262144, "Q8_0", "--kv-q8"),
        (262145, "Q6", "--kv-q6"),
        (524288, "Q6", "--kv-q6"),
        (524289, "Q4", "--kv-q4"),
        (1048576, "Q4", "--kv-q4"),
    ]:
        engine = make(length, long)
        args = engine._arguments(tmp_path)
        assert engine.kv_format == fmt and flag in args
        assert ("--host-embeddings" in args) == (length > 524288)
    assert "--kv-fp16" in make(262144, long, kv_q8=False)._arguments(tmp_path)
    assert make(32768, long, kv_format="Q4").identity != make(32768, long, kv_format="Q6").identity
    with pytest.raises(ValueError):
        make(1048577, long)
    assert "--rewind-slots" not in make(32768, long)._arguments(tmp_path)
    for slots in (0, 4, 16):
        args = make(32768, long, rewind_slots=slots)._arguments(tmp_path)
        assert args[args.index("--rewind-slots")+1] == str(slots)
    for bad_slots in (-1, True, 17, 1.5):
        with pytest.raises(ValueError):
            make(32768, long, rewind_slots=bad_slots)
    for bad_draft in (-1, False, 16, 3.5):
        with pytest.raises(ValueError):
            make(32768, long, n_draft=bad_draft)
    for kwargs in ({"kv_format": "Q2"}, {"kv_format": "Q4", "kv_q8": True}):
        with pytest.raises(ValueError):
            make(32768, long, **kwargs)

    validate = perigee_hip._validate_event_schema
    validate({"event": "reading", "done": 1047552, "total": 1047552}, ready_seen=True)
    validate({"event": "done", "read": 1047552, "proposed": 21_000_000, "format_ms": 0.1}, ready_seen=True)
    validate({"event": "done", "rewind_bytes": 590 * 1024**2, "restore_ms": 11.4}, ready_seen=True)
    for bad in (
        {"read": 1048577}, {"proposed": 32 * 1048576}, {"format_ms": -1.0},
        {"rewind_bytes": True}, {"rewind_bytes": 2**32}, {"restore_ms": -1.0},
    ):
        with pytest.raises(EngineProtocolError):
            validate({"event": "done", **bad}, ready_seen=True)
    with pytest.raises(EngineProtocolError):
        validate({"event": "ready", "kv_format": "Q0"}, ready_seen=False)


def test_backend_selection_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    models_dir = tmp_path / "models"
    muse_path = make_gguf(models_dir / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf", "muse-glimmer", "Muse Glimmer 1.5 30B")
    qwen_path = make_gguf(models_dir / "Qwen3-32B-Q4_K_M.gguf", "qwen3", "Qwen3 32B")

    perigee_exe = tmp_path / "perigee.exe"
    llama_exe = tmp_path / "llama-server.exe"
    perigee_exe.write_bytes(b"MZ")
    llama_exe.write_bytes(b"MZ")

    monkeypatch.setenv("HYPERGRAVITY_MODELS_DIR", str(models_dir))
    monkeypatch.delenv("HYPERGRAVITY_BACKEND", raising=False)
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")

    inst = Installed(llama=llama_exe, mlx=None, perigee_hip=perigee_exe)
    assert inst.any is True
    about = inst.about()
    assert about["perigee_hip"]["there"] is True
    assert about["llama"]["there"] is True

    lib = library.Library(
        tmp_path / "settings",
        home=tmp_path / "empty_home",
        env={"HYPERGRAVITY_MODELS_DIR": str(models_dir)},
        engines=inst.for_library(),
        use_spotlight=False,
    )
    lib.look()
    lm = LocalModels(lib, inst, base_url="http://127.0.0.1:9")

    muse_entry = next(e for e in lib.entries() if Path(e.found.path) == muse_path)
    qwen_entry = next(e for e in lib.entries() if Path(e.found.path) == qwen_path)

    if sys.platform == "win32":
        assert lm.engine_for(muse_entry) == "perigee_hip"
    else:
        monkeypatch.setenv("HYPERGRAVITY_BACKEND", "perigee_hip")
        assert lm.engine_for(muse_entry) == "perigee_hip"
    assert lm.engine_for(qwen_entry) == "llama"
    assert lm.is_ours(muse_entry.id) is True
    assert lm.is_ours(qwen_entry.id) is True

    # HYPERGRAVITY_BACKEND=llama forces clean fallback to llama
    monkeypatch.setenv("HYPERGRAVITY_BACKEND", "llama")
    assert lm.engine_for(muse_entry) == "llama"
    assert lm.engine_for(qwen_entry) == "llama"

    # Perigee-only install (no llama-server.exe)
    monkeypatch.delenv("HYPERGRAVITY_BACKEND", raising=False)
    inst_only_perigee = Installed(llama=None, mlx=None, perigee_hip=perigee_exe)
    lib2 = library.Library(
        tmp_path / "settings2",
        home=tmp_path / "empty_home",
        env={"HYPERGRAVITY_MODELS_DIR": str(models_dir)},
        engines=inst_only_perigee.for_library(),
        use_spotlight=False,
    )
    lib2.look()
    lm2 = LocalModels(lib2, inst_only_perigee, base_url="http://127.0.0.1:9")
    muse2 = next(e for e in lib2.entries() if Path(e.found.path) == muse_path)
    qwen2 = next(e for e in lib2.entries() if Path(e.found.path) == qwen_path)
    assert muse2.why == ""
    assert lm2.engine_for(muse2) == "perigee_hip"
    assert qwen2.why == "no_engine"
    assert lm2.engine_for(qwen2) == ""


def test_supports_model_matching() -> None:
    assert supports_model(Found(path="Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf", form="gguf", family="muse-glimmer"))
    assert supports_model(Found(path="muse.gguf", form="gguf", family="muse_glimmer", name="Muse Glimmer 1.5"))
    assert not supports_model(Found(path="Muse-Glimmer-1.5-MLX", form="mlx", family="muse_glimmer"))
    assert not supports_model(Found(path="Qwen3-32B.gguf", form="gguf", family="qwen3"))
    assert not supports_model(Found(path="Muse-Glimmer-2.0-30B.gguf", form="gguf", family="muse-glimmer"))


def _muse_profiles() -> tuple[Found, Found]:
    muse_found = Found(
        path="Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
        form="gguf",
        family="muse-glimmer",
        size=15_686_273_440,
        context=1_048_576,
        uses_tools=True,
        shape={"per_token": 13312, "windows": {"2048": 39936}, "fixed": 0, "width": 6656},
    )
    dflash_found = Found(
        path="dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
        form="gguf",
        family="dflash",
        size=1_883_980_192,
        shape={"per_token": 0, "windows": {"2048": 20480}, "fixed": 0, "width": 6656, "for_width": 6656, "ahead": 15},
    )
    return muse_found, dflash_found


async def test_perigee_loader_preserves_requested_context_and_optional_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    muse, draft = _muse_profiles()
    entry = library.Entry("muse", muse, "Muse")
    helper = Helper(draft.path, "draft-dflash", draft.size, 15, draft)
    inst = Installed(llama=None, mlx=None, perigee_hip=tmp_path / "perigee.exe")
    lib = library.Library(tmp_path, home=tmp_path, env={}, engines=inst.for_library(), use_spotlight=False)
    lm = LocalModels(lib, inst, base_url="http://127.0.0.1:9")
    monkeypatch.setattr(lm, "engine_for", lambda entry: "perigee_hip")
    monkeypatch.setattr(lm, "_helper_for", lambda found: helper)
    monkeypatch.setattr(lm, "_end_engine", AsyncMock())
    monkeypatch.setattr(lm, "_start", AsyncMock())
    monkeypatch.setattr(fit, "is_memory_critical", lambda: False)
    make = Mock()
    monkeypatch.setattr(lm, "_make", make)
    for requested, free, capacity, uses in (
        (0, 20000, 196608, True),
        (524288, 21334, 524288, True),
        (1048576, 21334, 1048576, True),
        (1048576, 20900, 1048576, False),
    ):
        room = fit.Room(24 * GIB, free * fit.MIB)
        monkeypatch.setattr(lm, "_room", AsyncMock(return_value=room))
        await lm._load_ourselves(entry, requested, AsyncMock())
        model = perigee_hip.with_helper_at(muse, draft if uses else None, capacity)
        expected = room.free - fit.needed(model, capacity)
        make.assert_called_once_with(entry, capacity, expected, helper if uses else None, False)
        make.reset_mock()
    # With enough host memory the draft model can remain active as the
    # desktop approaches its dedicated memory budget. Keep explicit lengths.
    monkeypatch.setattr(fit, "windows_memory_status", lambda: (32 * GIB, 10 * GIB, 69))
    room = fit.Room(24 * GIB, 18500 * fit.MIB)
    monkeypatch.setattr(lm, "_room", AsyncMock(return_value=room))
    for requested in (0, 32768, 65536):
        await lm._load_ourselves(entry, requested, AsyncMock())
        length = requested or fit.USEFUL
        model = perigee_hip.with_helper_at(muse, draft, length, host_embeddings=True)
        make.assert_called_once_with(entry, length, room.free - fit.needed(model, length), helper, True)
        make.reset_mock()
    monkeypatch.setattr(fit, "windows_memory_status", lambda: (32 * GIB, 3 * GIB, 91))
    await lm._load_ourselves(entry, 0, AsyncMock())
    cost = fit.needed(perigee_hip.planning_model(muse, 786432), 786432)
    make.assert_called_once_with(entry, 786432, room.free - cost, None, False)
    with pytest.raises(EngineError, match="doesn"):
        lm._load_plan(entry, 1048576, fit.Room(18500 * fit.MIB, 18500 * fit.MIB))


def test_host_fallback_retains_helper_and_accounts_for_both_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    muse, draft = _muse_profiles()
    entry = library.Entry("muse", muse, "Muse")
    helper = Helper(draft.path, "draft-dflash", draft.size, 15, draft)
    default, _ = _make_mock_engine(tmp_path)
    compact = PerigeeHipEngine(default._program, default.found, 32768, base=tmp_path, host_embeddings=True)
    assert "--host-embeddings" in compact._arguments(tmp_path)
    assert "--host-embeddings" not in default._arguments(tmp_path)
    with pytest.raises(ValueError, match="host_embeddings"):
        _make_mock_engine(tmp_path, host_embeddings=1)
    monkeypatch.setattr(fit, "windows_memory_status", lambda: (32 * GIB, 10 * GIB, 69))
    length = fit.USEFUL
    normal = perigee_hip.with_helper_at(muse, draft, length)
    mapped = perigee_hip.with_helper_at(muse, draft, length, host_embeddings=True)
    assert normal.size - mapped.size == 963_364_864
    need = fit.needed(mapped, length)
    room = fit.Room(need, need)
    assert perigee_hip.automatic_length(muse, draft, room) == length
    assert perigee_hip.automatic_length(muse, draft, replace(room, free=need - 1)) == 0
    info = listing.describe(entry, "perigee_hip", room, helper=helper)
    # 32K FP16 fits exactly. Above 32K the row size drops from 256 to 144 bytes.
    assert info.context_auto == length
    assert info.context_possible == (length * 256 // 144) // 1024 * 1024
    assert info.memory_bytes == need == next(p.bytes for p in info.context_memory if p.tokens == length)
    assert not perigee_hip.use_host_fallback(muse, draft, length, fit.Room(24 * GIB, 23 * GIB))
    assert not perigee_hip.use_host_fallback(muse, None, length, room)
    for status in ((0, 0, 0), (32 * GIB, 3 * GIB, 70), (64 * GIB, 5 * GIB, 91)):
        monkeypatch.setattr(fit, "windows_memory_status", lambda status=status: status)
        assert perigee_hip.automatic_length(muse, draft, room) == 0


def test_vram_counts_the_desktop_and_preserves_exhaustion(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.localmodels import mac

    assert mac._available_vram(24, 23, 6) == 18
    assert mac._available_vram(24, 20, 1) == 20
    assert mac._available_vram(24, 0, 1) == 0
    assert mac._available_vram(24, 20, 25) == 0
    assert mac._available_vram(24, None, 6) == 18
    assert mac._available_vram(24, 21, None) == 21
    assert mac._available_vram(24, None, None) is None
    monkeypatch.setattr(fit, "_limit", 24 * GIB)
    monkeypatch.setattr(fit.sys, "platform", "win32")
    monkeypatch.setattr(fit, "windows_gpu_memory", lambda: (24 * GIB, 0))
    assert fit.room_now().free == 0
    assert fit.room_now(4 * GIB).free == 4 * GIB
    monkeypatch.setattr(fit, "windows_gpu_memory", lambda: (24 * GIB, None))
    assert fit.room_now().free == 23 * GIB


def test_adapter_usage_matches_luid_and_closes_query(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.localmodels import mac

    api = Mock()
    api.PdhOpenQueryW.return_value = 0
    api.PdhAddEnglishCounterW.return_value = 0
    api.PdhCollectQueryData.return_value = 0

    def read(handle: Any, fmt: int, kind: Any, result: Any) -> int:
        assert fmt == 0x400
        result._obj.status = 1
        result._obj.bytes = 6 * GIB
        return 0

    api.PdhGetFormattedCounterValue.side_effect = read
    monkeypatch.setattr(mac.ctypes, "WinDLL", lambda _: api, raising=False)
    assert mac._dedicated_usage(-1, 0x321) == 6 * GIB
    assert api.PdhAddEnglishCounterW.call_args.args[1] == (
        r"\GPU Adapter Memory(luid_0xffffffff_0x00000321_phys_0)\Dedicated Usage"
    )
    assert api.PdhCloseQuery.call_count == 1
    api.PdhGetFormattedCounterValue.side_effect = OSError("counters unavailable")
    assert mac._dedicated_usage(0, 0x123) is None
    api.PdhAddEnglishCounterW.return_value = -1
    assert mac._dedicated_usage(0, 0x123) is None
    assert api.PdhCloseQuery.call_count == 3


def test_windows_discovery_and_vram_fit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    (home / ".lmstudio" / "models").mkdir(parents=True)
    (home / ".ollama" / "models").mkdir(parents=True)
    custom_dir = tmp_path / "custom_models"
    custom_dir.mkdir()

    places = find.known_places(home=home, env={"HYPERGRAVITY_MODELS_DIR": str(custom_dir)})
    folders = {p.folder for p in places}
    assert custom_dir in folders
    assert (home / ".lmstudio" / "models") in folders
    assert (home / ".ollama" / "models") in folders

    muse_found, dflash_found = _muse_profiles()
    room = fit.Room(24 * GIB, 23 * GIB)
    assert perigee_hip.planning_model(muse_found, 0) is muse_found
    live_and_backup = 2 * (2048 + 512) + 512
    assert perigee_hip.planning_model(muse_found, 32768).size == muse_found.size + live_and_backup * 39 * 2 * 2 * 256
    helper_profile = perigee_hip.planning_helper(dflash_found, 32768)
    assert helper_profile and helper_profile.size == dflash_found.size + live_and_backup * 5 * 8 * 2 * 256
    assert perigee_hip.planning_model(muse_found, 32768).shape["per_token"] == 13312
    assert perigee_hip.planning_model(muse_found, 32769).shape["per_token"] == 7488
    assert perigee_hip.automatic_length(muse_found, dflash_found, room) == 1048576
    assert perigee_hip.automatic_length(muse_found, None, room, preferred=131072) == 131072
    assert fit.fits(muse_found, 1048576, room) == "no"
    for length, row in ((262144, 144), (524288, 104), (1048576, 72)):
        profile = perigee_hip.planning_model(muse_found, length)
        assert profile.shape["per_token"] == 52 * row
        draft = perigee_hip.planning_helper(dflash_found, length)
        free = fit.Room(24 * GIB, 21334 * fit.MIB)
        assert fit.length_with_helper(profile, draft, length, free) == length
        need = fit.needed(fit.together(profile, draft), length)
        assert 20000 * fit.MIB < need < free.free
        assert fit.length_with_helper(profile, draft, length, replace(free, free=need - 1)) == 0

    entry = library.Entry("muse", muse_found, "Muse")
    helper = Helper(dflash_found.path, "draft-dflash", dflash_found.size, 15, dflash_found)
    info = listing.describe(entry, "perigee_hip", room, helper=helper)
    assert info.context_auto == 1048576
    fixed = listing.describe(entry, "perigee_hip", room, helper=helper, default_context_length=131072)
    assert fixed.context_auto == 131072
    assert info.context_possible == 1048576
    points = {point.tokens: point.bytes for point in info.context_memory}
    assert points[131072] < points[262144]
    for t in (32768, 262144, 524288):
        assert points[t + 1] < points[t]
    assert points[1048576] == need
    # Larger windows can use less memory when the runner switches cache formats.
    budget = fit.Room(points[524288] - 1, points[524288] - 1)
    assert 0 < perigee_hip.automatic_length(muse_found, dflash_found, budget, preferred=524288) < 524288
    assert info.memory_bytes == points[1048576]
    assert fixed.memory_bytes == points[131072]
    llama = listing.describe(entry, "llama", room, helper=helper)
    assert llama.context_possible and llama.context_possible < info.context_possible
    assert llama.context_auto == 262144
    assert not any(point.tokens == 262145 for point in llama.context_memory)
    assert perigee_hip.context_limit(replace(muse_found, context=0)) == 131072
    tight = fit.Room(20000 * fit.MIB, 20000 * fit.MIB)
    assert perigee_hip.automatic_length(muse_found, dflash_found, tight) == 196608
    assert perigee_hip.automatic_length(muse_found, dflash_found, tight, preferred=131072) == 131072
    assert perigee_hip.automatic_length(muse_found, dflash_found, replace(tight, free=GIB)) == 0
    for ceiling in (32768, 131072, 262144, 524288, 1048576):
        actual = perigee_hip.possible_context(muse_found, dflash_found, tight, ceiling=ceiling)
        expected = max((t for t in range(1024, ceiling + 1, 1024)
                        if fit.needed(perigee_hip.with_helper_at(muse_found, dflash_found, t), t) <= tight.limit),
                       default=0)
        assert actual == expected
    assert perigee_hip.possible_context(muse_found, dflash_found, fit.Room(GIB, GIB)) == 0
    assert muse_found.shape["per_token"] == 13312
    monkeypatch.setattr(fit, "_limit", None)
    monkeypatch.setattr(fit, "windows_gpu_memory", lambda: (24 * GIB, 23 * GIB))
    if sys.platform == "win32":
        assert fit.graphics_limit() == 24 * GIB
        room = fit.room_now()
        assert room.limit == 24 * GIB
        assert room.free == 23 * GIB
        assert fit.longest(muse_found, room) == 393216
        assert fit.longest(muse_found, room, preferred=131072) == 131072
        assert fit.length_with_helper(muse_found, dflash_found, 131072, room) == 131072
        assert process.own_memory(os.getpid()) > 0
        assert sandbox.built_by_macos(Path("perigee.exe")) == []
        assert drives.name_of(tmp_path) == ""


# ---------------------------------------------------------------------------
# 3. Mock `--stdio` End-to-End Protocol Unit Tests
# ---------------------------------------------------------------------------


async def test_stdio_loading_streaming_telemetry_tools_and_project(tmp_path: Path) -> None:
    engine, log_file = _make_mock_engine(tmp_path, context_length=65536)
    shares: list[float] = []

    async def on_progress(share: float) -> None:
        shares.append(share)

    try:
        await engine.start(on_progress)
        assert shares == [0.25, 0.75, 0.96, 1.0]
        assert engine.alive is True
        assert engine.vram_bytes == 17408 * 1024 * 1024
        assert engine.memory_bytes() == 17408 * 1024 * 1024
        assert engine.kv_q8 is True
        assert "7900 XTX" in engine.gpu_name

        indexed = await engine.index_project("my-repo", [("a.py", "def add(a, b): return a + b\n")])
        assert indexed is not None and indexed["files"] == 1
        engine._conversation_project["conv-1"] = "my-repo"
        engine.hint("conv-1", "a.py", "def add(a, b): return a + b\n")

        events = [
            ev async for ev in engine.answer(
                [{"role": "user", "content": "hello world"}],
                tools=None,
                temperature=0.0,
                conversation="conv-1",
                effort="high",
            )
        ]
        kinds = [e.kind for e in events]
        assert kinds == ["reading", "reasoning_delta", "content_delta", "content_delta", "content_delta", "speed", "done"]
        assert events[1].text == "Checking request. "
        combined_text = "".join(e.text for e in events if e.kind == "content_delta")
        assert "echo:hello world" in combined_text
        assert "[hint:28]" in combined_text
        assert "[proj:my-repo]" in combined_text

        speed_ev = next(e for e in events if e.kind == "speed")
        assert speed_ev.figures["tok_s"] == 118.8
        assert speed_ev.figures["ttft_ms"] == 30.0
        assert speed_ev.figures["kept"] == 32
        assert speed_ev.figures["read"] == 32
        assert speed_ev.figures["written"] == 20
        assert speed_ev.figures["accepted"] == 16
        assert speed_ev.figures["proposed"] == 20
        assert speed_ev.figures["lookup_accepted"] == 4
        assert speed_ev.figures["guessed"] == 16
        assert events[-1].finish_reason == "stop"

        tools = [{
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
            },
        }]
        tc_events = [
            ev async for ev in engine.answer(
                [{"role": "user", "content": "CALL_TOOL"}],
                tools=tools,
                temperature=0.0,
                conversation="conv-1",
                effort="medium",
            )
        ]
        assert any(e.kind == "tool_draft" and e.tool_name == "read_file" for e in tc_events)
        assembled_ev = next(e for e in tc_events if e.kind == "tool_calls")
        assert len(assembled_ev.tool_calls) == 1
        assert assembled_ev.tool_calls[0].id == "call_1"
        assert assembled_ev.tool_calls[0].name == "read_file"
        assert json.loads(assembled_ev.tool_calls[0].arguments_json) == {"path": "README.md"}
        assert tc_events[-1].finish_reason == "tool_calls"

        with pytest.raises(ConversationTooLong):
            async for _ in engine.answer(
                [{"role": "user", "content": "TOO_LONG"}],
                tools=None,
                temperature=0.0,
                conversation="conv-1",
            ):
                pass
    finally:
        await engine.stop()
        assert not engine.alive
        assert engine.child and engine.child.exit_code == 0

    records = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert records[0]["kv_q8"] is True
    assert records[0]["has_cache_dir"] is False
    assert any(r.get("rx", {}).get("cmd") == "quit" for r in records)


async def test_stdio_save_restore_forget_and_opt_in_opaque_pkv(tmp_path: Path) -> None:
    # 1) Default (no cache_dir): RAM snapshots work, disk persistence disabled (`save()` -> None)
    engine_ram, _ = _make_mock_engine(tmp_path / "ram_only")

    async def noop(_: float) -> None:
        return

    try:
        await engine_ram.start(noop)
        saved_ram = await engine_ram.save_slot("private-chat-name", disk=True)
        assert saved_ram is not None and saved_ram["tokens"] == 128
        assert await engine_ram.save("private-chat-name") is None
        assert (await engine_ram.restore_slot("private-chat-name")) is not None
        assert await engine_ram.forget_slot("private-chat-name") is True
    finally:
        await engine_ram.stop()

    # 2) Explicit opt-in cache_dir: opaque hashed `.pkv` files on disk, never raw conversation names
    cache_dir = tmp_path / "kv_cache"
    engine, _ = _make_mock_engine(tmp_path / "disk_opt_in", cache_dir=cache_dir)
    try:
        await engine.start(noop)
        saved = await engine.save_slot("session-alpha", disk=True)
        assert saved is not None and saved["tokens"] == 128
        pkv_file = engine.pkv_path_for("session-alpha")
        assert pkv_file is not None and pkv_file.is_file()
        assert "session-alpha" not in pkv_file.name

        restored = await engine.restore_slot("session-alpha")
        assert restored is not None and restored["tokens"] == 128
        assert engine.holds("session-alpha")

        # An older executable cannot export a different session from RAM.
        assert await engine.save("other-session") is None
        staged_path = await engine.save("session-alpha")
        assert staged_path is not None and staged_path.is_file()
        kept_copy = tmp_path / "kept_backup.pkv"
        kept_copy.write_bytes(staged_path.read_bytes())

        assert await engine.forget_slot("session-alpha") is True
        assert not pkv_file.exists()
        assert not engine.holds("session-alpha")
        assert await engine.restore_slot("session-alpha") is None

        assert await engine.restore("session-alpha", kept_copy) is True
        assert engine.holds("session-alpha")
    finally:
        await engine.stop()


async def test_optional_sampling_controls(tmp_path: Path) -> None:
    engine, log_file = _make_mock_engine(tmp_path)

    async def noop(_: float) -> None:
        pass

    async def run(**kwargs: Any) -> None:
        messages = [{"role": "user", "content": "Name a tree."}]
        async for _ in engine.answer(messages, None, .7, "sample", **kwargs):
            pass

    try:
        await engine.start(noop)
        with pytest.raises(EngineError, match="Gumbel"):
            await run(gumbel=True)
        engine.ready_info["gumbel_default"] = False
        for bad in ({"top_k": 65}, {"top_k": 0}, {"top_k": True}, {"top_p": 1.1},
                    {"top_p": 0}, {"top_p": float("nan")}, {"gumbel": 1}):
            with pytest.raises(ValueError):
                await run(**bad)
        await run(gumbel=True, top_k=20, top_p=.95)
        await run()
    finally:
        await engine.stop()
    orders = [json.loads(line).get("rx", {}) for line in log_file.read_text(encoding="utf-8").splitlines()]
    a, b = [x for x in orders if x.get("cmd") == "answer"]
    assert a["gumbel"] is True and a["top_k"] == 20 and a["top_p"] == .95
    assert not {"top_k", "top_p", "gumbel"}.intersection(b)


async def test_stdio_uses_opaque_session_ids(tmp_path: Path) -> None:
    engine, log_file = _make_mock_engine(tmp_path)

    async def noop(_: float) -> None:
        pass

    try:
        await engine.start(noop)
        engine.ready_info["session_cache"] = True
        messages = [{"role": "user", "content": "Please respond."}]
        name = "private/session name"
        _ = [e async for e in engine.read_ahead(messages, None, name)]
        _ = [e async for e in engine.answer(messages, None, 0, name)]
        assert await engine.save_slot(name, owned=True)
        assert await engine.restore_slot(name)
        await engine.erase(name)
        assert not engine.holds(name)
    finally:
        await engine.stop()
    data = log_file.read_text(encoding="utf-8")
    assert name not in data
    orders = [json.loads(line).get("rx", {}) for line in data.splitlines()]
    tags = [o.get("session") for o in orders if o.get("cmd") in {"ahead", "answer", "save", "restore"}]
    assert tags == [opaque_slot_id(name)] * 4
    for field, value in (("resident", [False]), ("resident", ["x"] * 513), ("stash_ms", -1),
                         ("pool_bytes", 8 * GIB + 1), ("current", 1), ("stash_failed", "yes")):
        with pytest.raises(EngineProtocolError):
            perigee_hip._validate_event_schema({"event": "done", field: value}, ready_seen=True)


async def test_stdio_ahead_instant_stop_and_graceful_quit(tmp_path: Path) -> None:
    engine, log_file = _make_mock_engine(tmp_path)

    async def noop(_: float) -> None:
        return

    try:
        await engine.start(noop)

        ahead_events = [
            ev async for ev in engine.read_ahead(
                [{"role": "user", "content": "prefill me"}],
                tools=None,
                conversation="conv-warm",
                effort="low",
            )
        ]
        assert ahead_events == []

        gen = engine.answer(
            [{"role": "user", "content": "SLOW_STOP"}],
            tools=None,
            temperature=0.0,
            conversation="conv-warm",
        )
        seen = []
        async for ev in gen:
            seen.append(ev)
            if ev.kind == "content_delta":
                break
        await gen.aclose()  # type: ignore[attr-defined]
        assert any(e.kind == "content_delta" and "part-1" in e.text for e in seen)
        assert engine.alive is True  # Model stays warm in VRAM!

        follow = [
            ev async for ev in engine.answer(
                [{"role": "user", "content": "still warm?"}],
                tools=None,
                temperature=0.0,
                conversation="conv-warm",
            )
        ]
        assert "".join(e.text for e in follow if e.kind == "content_delta") == "echo:still warm?"
        assert follow[-1].finish_reason == "stop"
    finally:
        await engine.stop()
        assert engine.child and engine.child.exit_code == 0
        assert not engine.child.own.exists()

    records = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    rx_cmds = [r["rx"]["cmd"] for r in records if "rx" in r]
    assert "ahead" in rx_cmds
    assert "stop" in rx_cmds
    assert rx_cmds[-1] == "quit"


async def test_stdio_oom_load_failure(tmp_path: Path) -> None:
    engine, _ = _make_mock_engine(tmp_path, extra_env={"MOCK_PERIGEE_FAIL_LOAD": "oom"})

    async def noop(_: float) -> None:
        return

    try:
        with pytest.raises(EngineError, match="out of memory"):
            await engine.start(noop)
    finally:
        await engine.stop()


async def test_child_strict_minimal_env_and_windows_job_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform != "win32":
        pytest.skip("Windows-specific Child Job Object and scrubbed env check")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-must-not-leak")
    monkeypatch.setenv("HYPERGRAVITY_BEARER_TOKEN", "bearer-must-not-leak")
    code = (
        "import json, os; "
        "print(json.dumps({"
        "'api_key_leaked': 'OPENAI_API_KEY' in os.environ, "
        "'bearer_leaked': 'HYPERGRAVITY_BEARER_TOKEN' in os.environ, "
        "'userprofile_leaked': 'USERPROFILE' in os.environ, "
        "'custom': os.environ.get('PERIGEE_CUSTOM_FLAG', ''), "
        "'has_sys32': 'system32' in os.environ.get('PATH', '').lower(), "
        "'temp_is_own': os.environ.get('TEMP', '') == os.getcwd()"
        "}), flush=True)"
    )
    child = Child(
        Path(sys.executable),
        lambda own: ["-I", "-B", "-S", "-c", code],
        base=tmp_path / "run",
        env={"PERIGEE_CUSTOM_FLAG": "ok", "PATH": str(tmp_path)},
        strict_env=True,
    )
    try:
        await child.start()
        assert child._job_handle is not None
        lines = [line async for line in child.lines()]
        await child.wait()
        info = json.loads(lines[0])
        assert info == {
            "api_key_leaked": False,
            "bearer_leaked": False,
            "userprofile_leaked": False,
            "custom": "ok",
            "has_sys32": True,
            "temp_is_own": True,
        }
    finally:
        await child.end()
        assert child._job_handle is None
        assert not child.own.exists()


# ---------------------------------------------------------------------------
# 4. Astra Test #12: Protocol Limits, Cancellation, Crash & Descendant Cleanup
# ---------------------------------------------------------------------------


async def test_perigee_hip_protocol_limits_and_crash_cleanup(tmp_path: Path) -> None:
    """Astra Security Blueprint Test #12:
    Exercises oversized lines, malformed JSON, NaN/Infinity constants, wrong request IDs,
    stalled output, unresponsive stop cancellation, unexpected crash exit, startup deadline,
    waiter wakeups, private scratch removal, and Windows Job Object descendant teardown.
    """

    async def noop(_: float) -> None:
        return

    # A) Protocol frame violations: oversized line, malformed JSON, NaN, Infinity, wrong request id
    for fault_name, prompt, kwargs in (
        ("oversized", "FAULT_OVERSIZED", {"max_event_bytes": 4096}),
        ("malformed", "FAULT_MALFORMED_JSON", {}),
        ("nan", "FAULT_NAN", {}),
        ("infinity", "FAULT_INFINITY", {}),
        ("wrong_id", "FAULT_WRONG_ID", {}),
    ):
        case_dir = tmp_path / f"fault_{fault_name}"
        case_dir.mkdir()
        engine, _ = _make_mock_engine(case_dir, shutdown_patience=0.5, **kwargs)
        assert engine.child is not None
        scratch_dir = engine.child.own
        try:
            await engine.start(noop)
            with pytest.raises(EngineProtocolError):
                async for _ in engine.answer(
                    [{"role": "user", "content": prompt}],
                    tools=None,
                    temperature=0.0,
                    conversation=f"conv-{fault_name}",
                ):
                    pass
        finally:
            await engine.stop()
        assert not engine.alive
        assert not scratch_dir.exists()

    # B) Stalled output -> silence timeout kills engine and cleans scratch
    stall_dir = tmp_path / "fault_stall"
    stall_dir.mkdir()
    eng_stall, _ = _make_mock_engine(stall_dir, silence_timeout=0.4, shutdown_patience=0.4)
    assert eng_stall.child is not None
    stall_scratch = eng_stall.child.own
    try:
        await eng_stall.start(noop)
        with pytest.raises(EngineError, match="didn’t respond"):
            async for _ in eng_stall.answer(
                [{"role": "user", "content": "FAULT_STALL"}],
                tools=None,
                temperature=0.0,
                conversation="conv-stall",
            ):
                pass
    finally:
        await eng_stall.stop()
    assert not eng_stall.alive
    assert not stall_scratch.exists()

    # C) Startup deadline timeout -> cleans up hung startup process
    start_stall_dir = tmp_path / "fault_start_stall"
    start_stall_dir.mkdir()
    eng_start, _ = _make_mock_engine(
        start_stall_dir,
        startup_timeout=0.4,
        shutdown_patience=0.4,
        extra_env={"MOCK_PERIGEE_FAIL_LOAD": "stall_startup"},
    )
    assert eng_start.child is not None
    start_scratch = eng_start.child.own
    with pytest.raises(EngineError, match="didn’t respond"):
        await eng_start.start(noop)
    assert not eng_start.alive
    assert not start_scratch.exists()

    # D) Unresponsive stop cancellation -> stop-ack timeout forces full tree termination (including grandchild!)
    hang_dir = tmp_path / "fault_hang_stop"
    hang_dir.mkdir()
    gc_pid_file = hang_dir / "grandchild.pid"
    eng_hang, _ = _make_mock_engine(
        hang_dir,
        stop_ack_timeout=0.4,
        shutdown_patience=0.4,
        extra_env={"MOCK_GRANDCHILD_PID_FILE": str(gc_pid_file)},
    )
    assert eng_hang.child is not None
    hang_scratch = eng_hang.child.own
    try:
        await eng_hang.start(noop)
        assert gc_pid_file.is_file()
        grandchild_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())
        if sys.platform == "darwin":
            assert grandchild_pid == 0
        if sys.platform == "win32":
            assert mac.windows_is_running(grandchild_pid) is True
        gen = eng_hang.answer(
            [{"role": "user", "content": "FAULT_HANG_ON_STOP"}],
            tools=None,
            temperature=0.0,
            conversation="conv-hang",
        )
        ev = await anext(gen)
        assert ev.kind == "content_delta" and ev.text == "ignoring-stop"
        # Closing early triggers stop -> engine ignores stop -> stop_ack_timeout forces TerminateJobObject!
        await gen.aclose()  # type: ignore[attr-defined]
        assert not eng_hang.alive
        assert not hang_scratch.exists()
        if sys.platform == "win32":
            await asyncio.sleep(0.05)
            assert mac.windows_is_running(grandchild_pid) is False
    finally:
        await eng_hang.stop()

    # E) Unexpected crash exit mid-generation -> pending waiter wakes with EngineStopped, grandchild & scratch cleaned
    crash_dir = tmp_path / "fault_crash"
    crash_dir.mkdir()
    crash_gc_file = crash_dir / "crash_grandchild.pid"
    eng_crash, _ = _make_mock_engine(
        crash_dir,
        shutdown_patience=0.4,
        extra_env={"MOCK_GRANDCHILD_PID_FILE": str(crash_gc_file)},
    )
    assert eng_crash.child is not None
    crash_scratch = eng_crash.child.own
    try:
        await eng_crash.start(noop)
        crash_gc_pid = int(crash_gc_file.read_text(encoding="utf-8").strip())
        if sys.platform == "darwin":
            assert crash_gc_pid == 0
        with pytest.raises(EngineStopped):
            async for _ in eng_crash.answer(
                [{"role": "user", "content": "FAULT_CRASH"}],
                tools=None,
                temperature=0.0,
                conversation="conv-crash",
            ):
                pass
    finally:
        await eng_crash.stop()
    assert not eng_crash.alive
    assert not crash_scratch.exists()
    assert not eng_crash._orders
    if sys.platform == "win32":
        await asyncio.sleep(0.05)
        assert mac.windows_is_running(crash_gc_pid) is False


# ---------------------------------------------------------------------------
# 5. Live Hardware Smoke Test on AMD Radeon RX 7900 XTX
# ---------------------------------------------------------------------------

_LIVE_EXE = Path(__file__).resolve().parents[2] / "engines" / "perigee-hip" / "bin" / "perigee.exe"
_LIVE_MODEL = Path(r"C:\Developer\hypergravity-runtime\models\Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf")
_LIVE_DRAFT = Path(r"C:\Developer\hypergravity-runtime\models\dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf")


@pytest.mark.skipif(
    sys.platform != "win32" or not (_LIVE_EXE.is_file() and _LIVE_MODEL.is_file() and _LIVE_DRAFT.is_file()),
    reason="Requires Windows RX 7900 XTX with engines/perigee-hip/bin/perigee.exe and Muse-Glimmer-1.5 + DFlash-2 GGUFs",
)
async def test_live_perigee_hip_rx7900xtx_smoke(tmp_path: Path) -> None:
    """Loads real Muse-Glimmer-1.5-30B + DFlash-2 via PerigeeHipEngine on RX 7900 XTX and verifies:
    - loading progress -> ready (VRAM + DFlash-2 active, strict minimal env + Job Object)
    - real streamed response + telemetry (tok_s, accepted, ttft_ms)
    - real tool call assembly (<atem:function_calls> -> tool_calls event)
    - KV snapshot save/restore/forget with opaque slot IDs + warm prefix-reusing follow-up + ahead
    - graceful quit with exit code 0 and scratch cleanup
    """
    found = find.describe_gguf(_LIVE_MODEL)
    draft_found = find.describe_gguf(_LIVE_DRAFT)
    assert found is not None and draft_found is not None
    helper = Helper(
        path=str(_LIVE_DRAFT),
        kind="draft-dflash",
        size=draft_found.size,
        ahead=15,
        found=draft_found,
    )
    cache_dir = tmp_path / "live_kv"
    engine = PerigeeHipEngine(
        _LIVE_EXE,
        found,
        32768,
        base=tmp_path / "live_run",
        helper=helper,
        cache_dir=cache_dir,
        cache_budget_mib=512,
        prefill_chunk=1024,
        warm_prefix="medium",
        host_embeddings=True,
    )
    assert engine.child is not None
    scratch = engine.child.own
    progress_steps: list[float] = []

    async def on_progress(share: float) -> None:
        progress_steps.append(share)

    try:
        await engine.start(on_progress)
        assert engine.alive is True
        assert progress_steps and progress_steps[-1] == 1.0
        assert engine.has_dflash is True
        assert engine.vram_bytes > 10 * GIB
        assert engine.ready_info["prefill_chunk"] == 1024 and engine.ready_info["warmed_tokens"] > 0
        assert engine.ready_info["host_embeddings"] is True
        assert engine.gpu_name

        # 1) Real streamed coding response
        turn1_msgs: list[dict[str, Any]] = [
            {"role": "system", "content": "You are a concise coding assistant."},
            {
                "role": "user",
                "content": (
                    "Write a Python function named add(a, b) that returns a + b. "
                    "Reply with only the function definition."
                ),
            },
        ]
        ev1 = [
            ev async for ev in engine.answer(
                turn1_msgs,
                tools=None,
                temperature=0.0,
                conversation="live-1",
                effort="low",
                max_tokens=256,
                seed=19770423,
            )
        ]
        reply1 = "".join(e.text for e in ev1 if e.kind == "content_delta")
        speed1 = next(e for e in ev1 if e.kind == "speed")
        assert "def add" in reply1
        assert speed1.figures["written"] > 0
        assert speed1.figures["tok_s"] > 15.0
        assert speed1.figures["accepted"] > 0
        assert ev1[-1].finish_reason == "stop"

        # Save KV snapshot of turn 1 (RAM + opaque NVMe .pkv)
        saved = await engine.save_slot("live-turn1", disk=True)
        assert saved is not None and saved["tokens"] > 0
        pkv_file = engine.pkv_path_for("live-turn1")
        assert pkv_file is not None and pkv_file.is_file()
        assert "live-turn1" not in pkv_file.name

        # 2) Warm follow-up reusing prefix KV!
        turn2_msgs = [
            *turn1_msgs,
            {"role": "assistant", "content": reply1},
            {"role": "user", "content": "What does add(2, 3) return? Answer with just the number."},
        ]
        ev2 = [
            ev async for ev in engine.answer(
                turn2_msgs,
                tools=None,
                temperature=0.0,
                conversation="live-1",
                effort="low",
                max_tokens=128,
                seed=19770423,
            )
        ]
        reply2 = "".join(e.text for e in ev2 if e.kind == "content_delta")
        speed2 = next(e for e in ev2 if e.kind == "speed")
        assert "5" in reply2
        assert speed2.figures["kept"] > 0

        # 3) Real tool call streaming + assembly
        tools = [{
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get the current weather for a city.",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string", "description": "City name"}},
                    "required": ["city"],
                },
            },
        }]
        tc_msgs = [
            {"role": "system", "content": "You are a helpful assistant. Use get_weather when asked for weather."},
            {"role": "user", "content": "Call get_weather for Tokyo."},
        ]
        ev3 = [
            ev async for ev in engine.answer(
                tc_msgs,
                tools=tools,
                temperature=0.0,
                conversation="live-tools",
                effort="low",
                max_tokens=256,
                seed=19770423,
            )
        ]
        tc_ev = next((e for e in ev3 if e.kind == "tool_calls"), None)
        assert tc_ev is not None and len(tc_ev.tool_calls) >= 1
        assert tc_ev.tool_calls[0].name == "get_weather"
        args_obj = json.loads(tc_ev.tool_calls[0].arguments_json)
        assert "tokyo" in str(args_obj.get("city", "")).lower()
        assert ev3[-1].finish_reason == "tool_calls"

        # Switch back automatically. The RAM copy belongs to the question
        # boundary, even when saving while another conversation is live.
        assert engine.ready_info["session_cache"] and engine.holds("live-1")
        assert engine.last_telemetry["stash_ms"] > 0 and engine.last_telemetry["pool_bytes"] > 0
        inactive = engine.pkv_path_for("live-1")
        assert inactive is not None and not inactive.exists()
        assert await engine.save("live-1") is not None
        assert inactive.is_file()
        replay = [ev async for ev in engine.answer(
            turn2_msgs, tools=None, temperature=0.0, conversation="live-1",
            effort="low", max_tokens=128, seed=19770423,
        )]
        assert "".join(e.text for e in replay if e.kind == "content_delta") == reply2
        assert engine.last_telemetry["read"] == 0 and engine.last_telemetry["restore_ms"] > 0
        await engine.erase("live-tools")
        assert not engine.holds("live-tools")
        await engine.erase("live-1")
        assert not inactive.exists()

        # 4) Verify restore + forget + non-blocking ahead
        restored = await engine.restore_slot("live-turn1")
        assert restored is not None and restored["tokens"] > 0
        assert await engine.forget_slot("live-turn1") is True
        assert not pkv_file.exists()

        _ = [ev async for ev in engine.read_ahead(turn1_msgs, None, "live-1", "low")]
    finally:
        await engine.stop()
        assert engine.child is not None
        assert engine.child.exit_code == 0
        assert not scratch.exists()
