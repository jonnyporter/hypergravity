"""Windows security regression test suite (Astra Section 4 tests 1-8, 10-11)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows security APIs")


# ---------------------------------------------------------------------------
# Test 1: LockFileEx shared, exclusive, crash release & metadata separation
# ---------------------------------------------------------------------------


def test_lockfileex_shared_exclusive_and_crash_release(tmp_path: Path) -> None:
    from hypergravity_server import platform
    from hypergravity_server.lifecycle import AlreadyRunningError, InstanceLock

    guard = tmp_path / "resource.lock.guard"
    fd_sh1 = os.open(guard, os.O_RDWR | os.O_CREAT | platform.O_BINARY, 0o600)
    fd_sh2 = os.open(guard, os.O_RDWR | platform.O_BINARY, 0o600)
    fd_ex = os.open(guard, os.O_RDWR | platform.O_BINARY, 0o600)
    try:
        # Two shared holders succeed concurrently.
        platform.lock_file(fd_sh1, exclusive=False, nonblocking=True)
        platform.lock_file(fd_sh2, exclusive=False, nonblocking=True)

        # Exclusive contention fails with BlockingIOError (EWOULDBLOCK).
        with pytest.raises(BlockingIOError):
            platform.lock_file(fd_ex, exclusive=True, nonblocking=True)

        platform.unlock_file(fd_sh1)
        platform.unlock_file(fd_sh2)

        # Exclusive succeeds once shared holders release; shared contention fails.
        platform.lock_file(fd_ex, exclusive=True, nonblocking=True)
        with pytest.raises(BlockingIOError):
            platform.lock_file(fd_sh1, exclusive=False, nonblocking=True)
        platform.unlock_file(fd_ex)
    finally:
        for fd in (fd_sh1, fd_sh2, fd_ex):
            os.close(fd)

    # Terminating a child process owning InstanceLock releases its lease immediately.
    db_path = tmp_path / "crash.db"
    ready_file = tmp_path / "locked.flag"
    holder_script = (
        "import pathlib, time\n"
        "from hypergravity_server.lifecycle import InstanceLock\n"
        f"lock = InstanceLock(pathlib.Path({str(db_path)!r}))\n"
        "lock.acquire(port=19111, server_id='crash-srv', started_by='app')\n"
        f"pathlib.Path({str(ready_file)!r}).write_text('ok')\n"
        "time.sleep(60)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", holder_script])
    try:
        deadline = time.monotonic() + 8.0
        while not ready_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready_file.exists()

        contender = InstanceLock(db_path)
        with pytest.raises(AlreadyRunningError) as exc_info:
            contender.acquire(port=19112, server_id="s2", started_by="app")
        assert exc_info.value.info["port"] == 19111

        # Hard-kill holder tree (including venv launcher child) -> Windows kernel releases LockFileEx immediately.
        platform.kill_process_tree(proc.pid, grace_seconds=1.0)
        proc.wait(timeout=5.0)

        contender.acquire(port=19112, server_id="s2", started_by="app")
        contender.update_port(19113)
        # Updating metadata file must preserve the active guard lock.
        contender2 = InstanceLock(db_path)
        with pytest.raises(AlreadyRunningError) as exc_info2:
            contender2.acquire(port=19114, server_id="s3", started_by="app")
        assert exc_info2.value.info["port"] == 19113
        contender.release()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3.0)


# ---------------------------------------------------------------------------
# Test 2: DPAPI round-trip, entropy scoping, tamper fail-closed, no plaintext
# ---------------------------------------------------------------------------


def test_dpapi_roundtrip_scope_and_account_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import platform
    from hypergravity_server.config import ConfigError, load_or_create_config

    secret = b"synthetic-pairing-secret-0123456789abcdef"
    blob = platform.protect(secret, service="svc.alpha", account="acct.one")
    assert blob.startswith(platform.DPAPI_MAGIC)
    assert secret not in blob
    assert platform.unprotect(blob, service="svc.alpha", account="acct.one") == secret

    # Wrong service or account entropy fails closed.
    with pytest.raises(platform.SecretProtectionError):
        platform.unprotect(blob, service="svc.beta", account="acct.one")
    with pytest.raises(platform.SecretProtectionError):
        platform.unprotect(blob, service="svc.alpha", account="acct.two")

    # Bad magic or tampered ciphertext fails closed.
    with pytest.raises(platform.SecretProtectionError):
        platform.unprotect(b"BAD!\x01" + blob[5:], service="svc.alpha", account="acct.one")
    tampered = bytearray(blob)
    tampered[-1] ^= 0xFF
    with pytest.raises(platform.SecretProtectionError):
        platform.unprotect(bytes(tampered), service="svc.alpha", account="acct.one")

    # Persistent config.json on Windows is DPAPI-protected with no plaintext secrets on disk.
    monkeypatch.delenv("HYPERGRAVITY_CONFIG_PLAINTEXT", raising=False)
    cfg_path = tmp_path / "secure" / "config.json"
    cfg = load_or_create_config(cfg_path)
    raw_text = cfg_path.read_text(encoding="utf-8")
    raw_json = json.loads(raw_text)
    assert raw_json["format"] == platform.CONFIG_DPAPI_FORMAT
    assert raw_json["version"] == 1
    assert cfg.token not in raw_text
    assert cfg.mac_key not in raw_text

    # Round-trip reload preserves exact identity and keys.
    cfg2 = load_or_create_config(cfg_path)
    assert cfg2.server_id == cfg.server_id
    assert cfg2.mac_key == cfg.mac_key
    assert cfg2.token == cfg.token

    # Tampering with protected config MUST fail closed and NEVER silently regenerate pairing keys.
    bad_payload = bytearray(base64.b64decode(raw_json["protected"]))
    bad_payload[-1] ^= 0x55
    tampered_text = json.dumps({**raw_json, "protected": base64.b64encode(bytes(bad_payload)).decode("ascii")})
    cfg_path.write_text(tampered_text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_or_create_config(cfg_path)
    assert cfg_path.read_text(encoding="utf-8") == tampered_text


# ---------------------------------------------------------------------------
# Test 3: Owner-only protected DACLs and atomic private replacement
# ---------------------------------------------------------------------------


def test_private_acl_and_atomic_replace(tmp_path: Path) -> None:
    from hypergravity_server import platform

    priv_dir = platform.create_private_dir(tmp_path / "private_state")
    assert platform.verify_private_acl(priv_dir) is True

    target = priv_dir / "state.json"
    v1 = b'{"version":1,"payload":"' + (b"A" * 8192) + b'"}'
    v2 = b'{"version":2,"payload":"' + (b"B" * 8192) + b'"}'
    platform.atomic_write_private(target, v1)
    assert platform.verify_private_acl(target) is True
    assert platform.read_shared_bytes(target) == v1

    # Concurrent shared readers never observe partial/corrupt writes while atomic_write_private runs.
    errors: list[Exception] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            try:
                data = platform.read_shared_bytes(target)
                if data not in (v1, v2):
                    errors.append(AssertionError(f"Observed torn write of len {len(data)}"))
                    return
            except FileNotFoundError:
                errors.append(AssertionError("Destination disappeared during atomic replace"))
                return
            except OSError as exc:
                errors.append(exc)
                return

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    try:
        for i in range(25):
            platform.atomic_write_private(target, v2 if i % 2 == 0 else v1)
    finally:
        stop.set()
        t.join(timeout=3.0)
    assert errors == []
    assert platform.verify_private_acl(target) is True

    # Forced sharing violation preserves existing destination and cleans up sibling temp file.
    platform.atomic_write_private(target, v1)
    # Open destination exclusively without FILE_SHARE_DELETE to force replacement failure.
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.CreateFileW(str(target), 0x80000000, 0x00000001, None, 3, 0x80, None)
    assert handle not in (0, ctypes.c_void_p(-1).value)
    try:
        with pytest.raises(PermissionError):
            platform.atomic_write_private(target, v2, replace_retries=2, base_delay=0.005)
    finally:
        k32.CloseHandle(handle)
    assert platform.read_shared_bytes(target) == v1
    assert list(priv_dir.glob("*.tmp")) == []


# ---------------------------------------------------------------------------
# Test 4: Reject reparse points, junctions, hardlinks, ADS, DOS names, escapes
# ---------------------------------------------------------------------------


def test_reject_reparse_hardlink_ads_and_path_escape(tmp_path: Path) -> None:
    from hypergravity_server import platform

    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("do-not-read", encoding="utf-8")

    # Valid regular file inside root passes.
    good = root / "ok.txt"
    good.write_text("hello", encoding="utf-8")
    assert platform.validate_windows_relative_path(root, "ok.txt") == good.resolve()

    # Reject UNC, device namespace, drive-relative, ADS, reserved DOS names, trailing space/dot, traversal.
    bad_paths = [
        r"\\server\share\file.txt",
        r"\\?\C:\Windows\System32\cmd.exe",
        r"\\.\NUL",
        "C:relative.txt",
        str(outside / "secret.txt"),
        "ok.txt:hidden_stream",
        "CON",
        "NUL.txt",
        "COM1",
        "LPT9.log",
        "sub/AUX.py",
        "trailing_space ",
        "trailing_dot.",
        "../outside/secret.txt",
        "a/../../outside/secret.txt",
        "bad\x00name.txt",
    ]
    for bad in bad_paths:
        with pytest.raises(ValueError, match="."):
            platform.validate_windows_relative_path(root, bad)

    # Reject NTFS directory junction (requires no elevation via mklink /J).
    junction = root / "linked_dir"
    res = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0 and junction.exists():
        assert platform.is_reparse_point(junction) is True
        with pytest.raises(ValueError, match="reparse"):
            platform.validate_windows_relative_path(root, "linked_dir/secret.txt")

    # Reject hardlink (multi-link file with st_nlink > 1).
    hardlink = root / "hardlinked.txt"
    os.link(outside / "secret.txt", hardlink)
    with pytest.raises(ValueError, match="hardlink"):
        platform.validate_windows_relative_path(root, "hardlinked.txt", reject_hardlinks=True)


# ---------------------------------------------------------------------------
# Test 5: Job Object kills child + grandchild with race-free suspended spawn
# ---------------------------------------------------------------------------


def test_job_object_kills_all_descendants(tmp_path: Path) -> None:
    from hypergravity_server import platform

    pid_file = tmp_path / "grandchild.pid"
    child_script = (
        "import subprocess, sys, time\n"
        f"gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(gc.pid))\n"
        "time.sleep(60)\n"
    )
    managed = platform.spawn_in_job([sys.executable, "-c", child_script], cwd=tmp_path)
    try:
        assert managed.job.contains_pid(managed.pid) is True
        deadline = time.monotonic() + 5.0
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_file.exists()
        gc_pid = int(pid_file.read_text().strip())
        assert managed.job.contains_pid(gc_pid) is True
        assert managed.job.active_process_count() >= 2

        managed.terminate_tree(exit_code=9, wait_timeout=3.0)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and managed.job.active_process_count() > 0:
            time.sleep(0.05)
        assert managed.job.active_process_count() == 0
        assert not platform.is_process_alive(managed.pid)
        assert not platform.is_process_alive(gc_pid)
    finally:
        managed.close()

    # Closing the job handle alone (simulating supervisor crash) also kills surviving descendants.
    pid_file2 = tmp_path / "grandchild2.pid"
    child_script2 = (
        "import subprocess, sys, time\n"
        f"gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file2)!r}, 'w').write(str(gc.pid))\n"
        "sys.exit(0)\n"  # Leader exits while grandchild stays alive!
    )
    managed2 = platform.spawn_in_job([sys.executable, "-c", child_script2], cwd=tmp_path)
    deadline = time.monotonic() + 5.0
    while not pid_file2.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file2.exists()
    gc2_pid = int(pid_file2.read_text().strip())
    managed2.wait(timeout=3.0)
    assert platform.is_process_alive(gc2_pid) is True
    # Closing the job terminates the orphaned grandchild automatically via KILL_ON_JOB_CLOSE!
    managed2.close()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and platform.is_process_alive(gc2_pid):
        time.sleep(0.05)
    assert not platform.is_process_alive(gc2_pid)


# ---------------------------------------------------------------------------
# Test 6 (P0): Agent child & grandchild with VALID bearer are REJECTED (403 / 4403)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_child_cannot_use_valid_bearer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0 release blocker: child and grandchild holding valid bearer MUST receive 403 / WS 4403."""
    from hypergravity_server.callers import Callers
    from hypergravity_server.config import load_or_create_config
    from hypergravity_server.db import Database
    from hypergravity_server.main import create_app

    cfg_path = tmp_path / "config.json"
    db_path = tmp_path / "hypergravity.db"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(db_path))

    cfg = load_or_create_config(cfg_path)
    cfg.wormhole_url = None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    cfg.port = port

    # Register THIS process as the app supervisor (just as Tauri supervisor is parent of helper).
    callers = Callers.when_possible(port, started_by_app=True, supervisor_pid=os.getpid())
    assert callers is not None

    app = create_app(
        config=cfg,
        db=Database(db_path),
        enable_mdns=False,
        enable_wormhole=False,
        network=None,
        callers=callers,
    )
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, log_level="error")
    )
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        deadline = time.monotonic() + 10.0
        while not server.started and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert server.started

        headers = {"Authorization": f"Bearer {cfg.token}"}
        # 1. Registered supervisor process succeeds with 200.
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
            assert (await client.get("/api/devices", headers=headers)).status_code == 200
            assert (await client.get("/api/settings", headers=headers)).status_code == 200

        # 2. Spawned child process holding the EXACT valid bearer MUST be rejected with 403 on HTTP and rejected on WS.
        probe_code = r"""
import asyncio, json, sys, httpx, websockets
port = int(sys.argv[1])
token = sys.argv[2]
headers = {"Authorization": f"Bearer {token}"}
async def main():
    out = {}
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as c:
        out["settings"] = (await c.get("/api/settings", headers=headers)).status_code
        out["devices"] = (await c.get("/api/devices", headers=headers)).status_code
    try:
        async with websockets.connect(
            f"ws://127.0.0.1:{port}/ws/events",
            additional_headers=headers,
            open_timeout=5.0,
        ) as ws:
            try:
                await asyncio.wait_for(ws.recv(), timeout=1.0)
                out["ws_authorized"] = True
            except websockets.exceptions.ConnectionClosed as closed:
                out["ws_authorized"] = False
                out["ws_code"] = closed.code
    except Exception as exc:
        out["ws_authorized"] = False
        out["ws_error"] = type(exc).__name__
    print(json.dumps(out))
asyncio.run(main())
"""
        child_proc = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-c", probe_code, str(port), cfg.token],
            capture_output=True,
            text=True,
            timeout=15.0,
            check=True,
        )
        child_res = json.loads(child_proc.stdout.strip())
        assert child_res["settings"] == 403
        assert child_res["devices"] == 403
        assert child_res["ws_authorized"] is False

        # 3. Grandchild process holding the EXACT valid bearer MUST ALSO be rejected.
        wrapper_code = (
            "import subprocess, sys\n"
            "r = subprocess.run([sys.executable, '-c', sys.argv[1], sys.argv[2], sys.argv[3]], "
            "capture_output=True, text=True, check=True)\n"
            "print(r.stdout.strip())\n"
        )
        grandchild_proc = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-c", wrapper_code, probe_code, str(port), cfg.token],
            capture_output=True,
            text=True,
            timeout=15.0,
            check=True,
        )
        gc_res = json.loads(grandchild_proc.stdout.strip())
        assert gc_res["settings"] == 403
        assert gc_res["devices"] == 403
        assert gc_res["ws_authorized"] is False
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=10.0)
        sock.close()


# ---------------------------------------------------------------------------
# Test 7: Unknown, ambiguous, exited, or mismatched ProcessIdentity fails closed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unknown_or_reused_process_identity_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.callers import FROM_AN_AGENT, UNKNOWN, Callers
    from hypergravity_server.platform import win_callers

    with socket.create_server(("127.0.0.1", 0)) as srv:
        srv_port = int(srv.getsockname()[1])
        callers = Callers.when_possible(srv_port, started_by_app=True, supervisor_pid=os.getpid())
        assert callers is not None

        # Non-loopback host fails closed.
        assert await callers.problem("192.168.1.50", 12345) == UNKNOWN

        # Missing TCP row fails closed (NO pre-first-request bypass on Windows!).
        assert await callers.problem("127.0.0.1", 1) == UNKNOWN

        # Ambiguous TCP ownership (multiple matching rows) fails closed.
        monkeypatch.setattr(win_callers, "tcp_connection_owners", lambda **_: [os.getpid(), 99999])
        assert await callers.problem("127.0.0.1", 50000) == UNKNOWN

        # Different owning PID rejected: as FROM_AN_AGENT when this helper has started it, and when it can't be opened.
        started = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
        monkeypatch.setattr(win_callers, "tcp_connection_owners", lambda **_: [started.pid])
        assert await callers.problem("127.0.0.1", 50000) == FROM_AN_AGENT
        started.kill()
        started.wait(timeout=5.0)
        for nobody in (os.getpid() + 1, 0, 4, 2**31):
            monkeypatch.setattr(win_callers, "tcp_connection_owners", lambda nobody=nobody, **_: [nobody])
            assert await callers.problem("127.0.0.1", 50000) == UNKNOWN

        # Mismatched creation timestamp fails closed even if PID matches.
        monkeypatch.setattr(win_callers, "tcp_connection_owners", lambda **_: [os.getpid()])
        bad_id = win_callers.ProcessIdentity(os.getpid(), expected_creation_time=123456789)
        bad_callers = win_callers.WindowsCallers(port=srv_port, supervisor=bad_id)
        assert await bad_callers.problem("127.0.0.1", 50000) == UNKNOWN

        # Exited supervisor process fails closed.
        short_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
        sup_id = win_callers.ProcessIdentity(short_proc.pid)
        exited_callers = win_callers.WindowsCallers(port=srv_port, supervisor=sup_id)
        short_proc.wait(timeout=5.0)
        monkeypatch.setattr(win_callers, "tcp_connection_owners", lambda **_: [short_proc.pid])
        assert await exited_callers.problem("127.0.0.1", 50000) == UNKNOWN
        sup_id.close()
        bad_id.close()


# ---------------------------------------------------------------------------
# Test 8: ConPTY env allowlist, cwd containment, resize bounds, scrubbing & cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_conpty_environment_cwd_resize_and_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server import platform
    from hypergravity_server.terminal import MAX_COLS, MAX_ROWS, TerminalManager, terminal_env

    # Inject synthetic sensitive env vars that MUST NOT leak into ConPTY child.
    monkeypatch.setenv("HYPERGRAVITY_TOKEN", "canary-hg-token-999")
    monkeypatch.setenv("VITE_HG_TOKEN", "canary-vite-token-888")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-canary-openai-777")
    monkeypatch.setenv("MY_CUSTOM_SECRET", "canary-custom-secret-666")
    monkeypatch.setenv("PYTHONPATH", r"C:\evil\pythonpath")
    monkeypatch.setenv("NODE_OPTIONS", "--require=evil.js")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9999")

    work = tmp_path / "work"
    work.mkdir()
    env = terminal_env(work, work)
    upper_keys = {k.upper() for k in env}
    for forbidden in (
        "HYPERGRAVITY_TOKEN",
        "VITE_HG_TOKEN",
        "OPENAI_API_KEY",
        "MY_CUSTOM_SECRET",
        "PYTHONPATH",
        "NODE_OPTIONS",
        "HTTP_PROXY",
    ):
        assert forbidden not in upper_keys
    assert "SYSTEMROOT" in upper_keys
    assert "T3CODE_PROJECT_ROOT" in upper_keys

    # Reparse-point cwd is rejected.
    outside = tmp_path / "outside"
    outside.mkdir()
    junction = tmp_path / "junc_cwd"
    res = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        check=False,
    )
    manager = TerminalManager(logs_dir=tmp_path / "logs")
    try:
        if res.returncode == 0 and junction.exists():
            with pytest.raises(ValueError, match="reparse"):
                await manager.create("s-sec", junction)

        # Live ConPTY: secret scrubbing, resize clamping, env isolation, and clean process teardown.
        secret_val = "sk_live_conpty_split_secret_0123456789"
        (work / ".env").write_text(f"API_KEY={secret_val}\n", encoding="utf-8")

        term = await manager.create(
            "s-sec",
            work,
            project_root=work,
            cols=9999,
            rows=9999,
            shell=os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"),
        )
        assert (term.cols, term.rows) == (MAX_COLS, MAX_ROWS)
        term.resize(0, -10)
        assert (term.cols, term.rows) == (1, 1)
        term.resize(100, 30)
        assert (term.cols, term.rows) == (100, 30)

        queue = term.subscribe()
        pid = term._win_pid
        assert pid is not None and platform.is_process_alive(pid)

        term.write(
            f"echo CANARY=%HYPERGRAVITY_TOKEN%_%OPENAI_API_KEY%_%VITE_HG_TOKEN% & "
            f"echo SEC={secret_val} & echo MARK_DONE\r\n".encode("ascii")
        )
        collected: list[str] = []
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                frame = await asyncio.wait_for(queue.get(), max(0.05, deadline - time.monotonic()))
            except TimeoutError:
                break
            if frame["type"] == "output":
                collected.append(base64.b64decode(str(frame["data"])).decode("utf-8", errors="replace"))
                if "MARK_DONE" in "".join(collected):
                    break
        out = "".join(collected)
        assert "MARK_DONE" in out
        assert "canary-hg-token-999" not in out
        assert "sk-canary-openai-777" not in out
        assert "canary-vite-token-888" not in out
        assert secret_val not in out
        assert "(hidden: API_KEY)" in out

        await manager.close_session("s-sec", remove_logs=True)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and platform.is_process_alive(pid):
            time.sleep(0.05)
        assert not platform.is_process_alive(pid)
    finally:
        await manager.close_all()


# ---------------------------------------------------------------------------
# Test 10: Exclusive loopback binding & Neon #3 app-owned bootstrap wire contract
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_loopback_exclusive_binding_and_phone_firewall(tmp_path: Path) -> None:
    from hypergravity_server.lifecycle import PortInUseError, open_listening_socket

    # 1. Exclusive socket binding (SO_EXCLUSIVEADDRUSE) rejects preoccupied ports.
    sock1 = open_listening_socket("127.0.0.1", 0)
    try:
        port = int(sock1.getsockname()[1])
        sock1.listen(16)
        with pytest.raises(PortInUseError):
            open_listening_socket("127.0.0.1", port)
    finally:
        sock1.close()

    from hypergravity_server.config import read_saved_config

    # 2. End-to-end Neon #3 Windows app-owned bootstrap wire contract over stdin/stdout pipes.
    cfg_path = tmp_path / "boot" / "config.json"
    db_path = tmp_path / "boot" / "hypergravity.db"
    ephemeral_bearer = secrets.token_urlsafe(32)
    app_secret = base64.b64encode(os.urandom(32)).decode("ascii")
    nonce = secrets.token_hex(16)

    env = {
        **os.environ,
        "HYPERGRAVITY_CONFIG": str(cfg_path),
        "HYPERGRAVITY_DB": str(db_path),
        "HYPERGRAVITY_BOOTSTRAP_PIPE": "1",
        "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
        "HYPERGRAVITY_LMS_BIN": "none",
        "HYPERGRAVITY_ENGINE": "none",
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "hypergravity_server.cli",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--no-qr",
            "--no-lms-autostart",
            "--app-owned",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        frame = (
            json.dumps(
                {"version": 1, "bearer": ephemeral_bearer, "app_secret": app_secret, "nonce": nonce},
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        proc.stdin.write(frame)
        proc.stdin.flush()

        # Read the single JSON ready line emitted on stdout.
        ready_raw = await asyncio.wait_for(asyncio.to_thread(proc.stdout.readline), timeout=15.0)
        assert ready_raw, f"Helper exited early (rc={proc.poll()}): {proc.stderr.read().decode(errors='replace') if proc.stderr else ''}"
        ready = json.loads(ready_raw.decode("utf-8"))
        assert ready["version"] == 1
        assert ready["ready"] is True
        assert ready["nonce"] == nonce
        bound_port = int(ready["port"])
        assert 1 <= bound_port <= 65535

        # Ephemeral bootstrap bearer MUST NOT be persisted to config.json.
        assert ephemeral_bearer not in cfg_path.read_text(encoding="utf-8")

        # Supervisor (this process) authenticates with ephemeral bearer -> 200!
        headers = {"Authorization": f"Bearer {ephemeral_bearer}"}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{bound_port}", timeout=5.0) as client:
            assert (await client.get("/health")).status_code == 200
            status = await client.get("/api/status", headers=headers)
            assert status.status_code == 200
            assert status.json()["memory_total_gb"] > 0

        # A different child process holding the SAME ephemeral bearer MUST be rejected with 403!
        other_probe = (
            "import httpx, sys\n"
            "r = httpx.get(f'http://127.0.0.1:{sys.argv[1]}/api/devices', "
            "headers={'Authorization': f'Bearer {sys.argv[2]}'}, timeout=5.0)\n"
            "print(r.status_code)\n"
        )
        other_res = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-c", other_probe, str(bound_port), ephemeral_bearer],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=True,
        )
        assert other_res.stdout.strip() == "403"

        # With the key from the settings file it is `hyg`, which the person may start in any terminal.
        saved = str(read_saved_config(cfg_path)["token"])
        assert saved != ephemeral_bearer
        for key, status_code in ((saved, "200"), ("x" * len(saved), "401")):
            asked = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-c", other_probe, str(bound_port), key],
                capture_output=True,
                text=True,
                timeout=10.0,
                check=True,
            )
            assert asked.stdout.strip() == status_code

        # Closing stdin triggers clean graceful shutdown via watch_owner.
        proc.stdin.close()
        rc = await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=12.0)
        assert rc == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3.0)


# ---------------------------------------------------------------------------
# Test 11: Night Shift power lease & memory fail-safe (never assumes 36 GiB)
# ---------------------------------------------------------------------------


def test_night_power_and_memory_fail_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import config, night_power, platform
    from hypergravity_server.platform import windows as win_plat

    # 1. KeepAwakeGuard acquires once, is idempotent, and releases cleanly.
    guard = platform.KeepAwakeGuard("Hypergravity test lease")
    assert guard.active is False
    assert guard.set_enabled(True) is True
    assert guard.active is True
    assert guard.set_enabled(True) is True
    assert guard.set_enabled(False) is True
    assert guard.active is False
    guard.close()

    # 2. Unknown thermal/idle samples remain conservative (capped to 1 parallel).
    status = night_power.probe_power(
        data_dir=str(Path.home()),
        disk_reader=lambda _: 50.0,
        memory_reader=lambda: {
            "memory_total_gb": 64.0,
            "memory_used_gb": 16.0,
            "memory_available_gb": 48.0,
            "swap_used_gb": 0.0,
        },
        battery_reader=lambda: "Now drawing from 'AC Power'\n",
        thermal_reader=lambda: "unknown",
        idle_reader=lambda: None,
    )
    assert status.can_start is True
    assert status.max_parallel == 1

    # A previous call can have cached a valid result. Exercise the first OS read.
    monkeypatch.setattr(config, "_TOTAL_MEMORY_CACHE", None)
    monkeypatch.setattr(
        win_plat._kernel32,
        "GlobalMemoryStatusEx",
        lambda _ptr: 0,
    )
    with pytest.raises((OSError, RuntimeError)):
        config.get_total_memory_bytes()
    with pytest.raises((OSError, RuntimeError)):
        config.get_memory_telemetry()
