"""Comprehensive Windows platform port tests for Hypergravity server."""

from __future__ import annotations

import asyncio
import base64
import importlib
import ipaddress
import json
import os
import pkgutil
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

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only platform tests")


def test_import_audit_zero_posix_failures() -> None:
    """Every server module outside localmodels/ and macOS-only voices/worker/ imports cleanly."""
    import hypergravity_server

    failures: list[tuple[str, str, str]] = []
    imported = 0
    for mod in pkgutil.walk_packages(hypergravity_server.__path__, hypergravity_server.__name__ + "."):
        if ".voices.worker" in mod.name or ".localmodels." in mod.name or mod.name.endswith(".localmodels"):
            continue
        try:
            importlib.import_module(mod.name)
            imported += 1
        except Exception as exc:
            failures.append((mod.name, type(exc).__name__, str(exc)))
    assert imported > 200
    assert failures == [], f"Unexpected Windows import failures: {failures}"


def test_user_home_owner_and_update_paths_without_pwd() -> None:
    from hypergravity_server import platform, update_paths

    assert platform.IS_WINDOWS is True
    assert platform.current_username()
    assert platform.user_home_dir().is_dir()
    assert platform.current_user_id_str()
    roots = update_paths.roots()
    assert len(roots) >= 2
    assert update_paths.shelves()
    assert update_paths.required() is False


def test_instance_lock_guard_and_metadata_separation(tmp_path: Path) -> None:
    from hypergravity_server.lifecycle import (
        AlreadyRunningError,
        InstanceLock,
        lock_guard_path_for,
        lock_path_for,
    )

    db_path = tmp_path / "hypergravity.db"
    lock1 = InstanceLock(db_path)
    lock2 = InstanceLock(db_path)

    lock1.acquire(port=18765, server_id="srv-win-1", started_by="terminal")
    try:
        assert lock_guard_path_for(db_path).exists()
        assert lock_path_for(db_path).exists()
        assert lock_guard_path_for(db_path) != lock_path_for(db_path)

        with pytest.raises(AlreadyRunningError) as exc_info:
            lock2.acquire(port=18766, server_id="srv-win-2", started_by="terminal")
        assert exc_info.value.info["pid"] == os.getpid()
        assert exc_info.value.info["port"] == 18765
        assert exc_info.value.info["server_id"] == "srv-win-1"
        assert exc_info.value.info["creation_time"]

        # Updating ephemeral port replaces metadata without losing guard lock.
        lock1.update_port(19999)
        with pytest.raises(AlreadyRunningError) as exc_info2:
            lock2.acquire(port=18766, server_id="srv-win-2", started_by="terminal")
        assert exc_info2.value.info["port"] == 19999
    finally:
        lock1.release()

    # Re-acquiring succeeds after release.
    lock2.acquire(port=18766, server_id="srv-win-2", started_by="terminal")
    lock2.release()


def test_process_tree_teardown_kills_parent_and_grandchild(tmp_path: Path) -> None:
    from hypergravity_server import platform

    pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        f"c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(c.pid))\n"
        "time.sleep(60)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script], **platform.new_session_kwargs())
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not pid_file.exists():
            time.sleep(0.05)
        assert pid_file.exists()
        child_pid = int(pid_file.read_text().strip())
        assert platform.is_process_alive(proc.pid)
        assert platform.is_process_alive(child_pid)
        assert platform.process_start_time(proc.pid) is not None

        platform.kill_process_tree(proc.pid, grace_seconds=1.0)
        proc.wait(timeout=3.0)

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and platform.is_process_alive(child_pid):
            time.sleep(0.05)
        assert not platform.is_process_alive(proc.pid)
        assert not platform.is_process_alive(child_pid)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)


def test_dpapi_keychain_host_keys_and_mcp_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import platform
    from hypergravity_server.agents.keychain import KeychainError, KeychainStore
    from hypergravity_server.mcp_secrets import McpSecrets

    monkeypatch.delenv("HYPERGRAVITY_KEYCHAIN", raising=False)
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "hypergravity.db"))

    # KeychainStore delegates to DPAPI on Windows when not in memory mode.
    store = KeychainStore(service="net.oovra.hypergravity.test-win")
    assert "dpapi" in repr(store)
    assert store.get("acct1") is None
    assert store.has("acct1") is False
    store.set("acct1", "win-secret-token-value-12345")
    assert store.has("acct1") is True
    assert store.get("acct1") == "win-secret-token-value-12345"
    # Verify no plaintext secret on disk in dpapi-secrets folder.
    dpapi_files = list((tmp_path / "dpapi-secrets").glob("*.dpapi"))
    assert len(dpapi_files) == 1
    assert b"win-secret-token-value-12345" not in dpapi_files[0].read_bytes()
    assert store.delete("acct1") is True
    assert store.get("acct1") is None

    # Corrupt file fails closed as KeychainError.
    store.set("acct2", "secret-to-tamper")
    dpapi_file = next((tmp_path / "dpapi-secrets").glob("*.dpapi"))
    dpapi_file.write_bytes(b"HGDP\x01" + b"\x00" * 32)
    with pytest.raises(KeychainError):
        store.get("acct2")
    store.delete("acct2")

    # McpSecrets works end-to-end on Windows with LockFileEx + binary DirHandle + AES-GCM.
    key_bytes = os.urandom(32)
    mcp = McpSecrets(tmp_path / "mcp-secrets", key=lambda: key_bytes)
    mcp.set_web_key("sk_live_windows_mcp_web_key_999")
    assert mcp.has_web_key() is True
    assert mcp.get_web_key() == "sk_live_windows_mcp_web_key_999"
    assert mcp.set_server_header("srv1", "Authorization", "Bearer tok_windows_123456") == ["Authorization"]
    assert mcp.get_server_secrets("srv1") == {"headers": {"Authorization": "Bearer tok_windows_123456"}}
    assert mcp.delete_server_secrets("srv1") is True
    assert mcp.get_server_secrets("srv1") is None
    assert platform.IS_WINDOWS is True


def test_real_memory_telemetry_power_disk_and_network() -> None:
    from hypergravity_server import platform
    from hypergravity_server.config import (
        clear_network_cache,
        get_lan_ip,
        get_memory_telemetry,
        get_tailscale_ip,
        get_total_memory_bytes,
    )
    from hypergravity_server.night_power import read_hid_idle_seconds, read_pmset_batt, statvfs_free_gb

    total = get_total_memory_bytes()
    assert total >= 4 * (1024**3)
    mem = get_memory_telemetry()
    assert mem["memory_total_gb"] > 0
    assert 0.0 <= mem["memory_used_gb"] <= mem["memory_total_gb"]
    assert 0.0 <= mem["memory_available_gb"] <= mem["memory_total_gb"]
    assert mem["swap_used_gb"] >= 0.0

    # Disk space, power status, and idle probe work natively on Windows.
    free_gb = statvfs_free_gb(Path.home())
    assert free_gb is not None and free_gb > 0
    assert read_pmset_batt() is not None
    idle = read_hid_idle_seconds()
    assert idle is not None and idle >= 0.0

    # Network adapter discovery returns valid IPv4 (and Tailscale only if verified Tailscale adapter).
    clear_network_cache()
    lan = get_lan_ip(use_cache=False)
    ipaddress.IPv4Address(lan)
    ts = get_tailscale_ip(use_cache=False)
    if ts is not None:
        assert ipaddress.IPv4Address(ts) in ipaddress.IPv4Network("100.64.0.0/10")

    # Non-Tailscale CGNAT adapter is NOT misidentified as Tailscale.
    fake_adapters = [(6, "Ethernet", "Realtek PCIe", "100.64.1.2")]
    orig = platform.windows._enumerate_ipv4_adapters
    try:
        platform.windows._enumerate_ipv4_adapters = lambda: fake_adapters  # type: ignore[assignment]
        assert platform.discover_tailscale_ip() is None
        platform.windows._enumerate_ipv4_adapters = lambda: [
            (53, "Tailscale", "Tailscale Tunnel", "100.100.1.2")
        ]  # type: ignore[assignment]
        assert platform.discover_tailscale_ip() == "100.100.1.2"
    finally:
        platform.windows._enumerate_ipv4_adapters = orig  # type: ignore[assignment]


def test_sleep_inhibition_and_win32_clipboard() -> None:
    from hypergravity_server import platform

    # KeepAwakeGuard acquires and cleanly releases on a single thread.
    with platform.KeepAwakeGuard("Hypergravity test") as guard:
        assert guard.active is True
    assert guard.active is False

    # Win32 clipboard round-trip (restores prior text afterwards).
    previous = platform.read_from_clipboard()
    marker = "Hypergravity-Windows-Clipboard-Test-✓-42"
    try:
        assert platform.copy_to_clipboard(marker) is True
        assert platform.read_from_clipboard() == marker
    finally:
        if previous is not None:
            platform.copy_to_clipboard(previous)


@pytest.mark.asyncio
async def test_conpty_terminal_session_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.terminal import TerminalManager

    monkeypatch.setenv("HYPERGRAVITY_TOKEN", "hg-top-secret-never-leak-token")
    work = tmp_path / "work"
    work.mkdir()
    logs = tmp_path / "logs"

    manager = TerminalManager(logs_dir=logs)
    try:
        term = await manager.create(
            "win-s1",
            work,
            cols=90,
            rows=30,
            shell=os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"),
        )
        queue = term.subscribe()
        term.resize(110, 35)
        assert (term.cols, term.rows) == (110, 35)

        term.write(b"echo WIN_CONPTY_OK & echo TOK=%HYPERGRAVITY_TOKEN% & exit 5\r\n")
        chunks: list[str] = []
        exit_code: int | None = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            left = max(0.05, deadline - time.monotonic())
            try:
                frame = await asyncio.wait_for(queue.get(), left)
            except TimeoutError:
                break
            if frame["type"] == "output":
                chunks.append(base64.b64decode(str(frame["data"])).decode("utf-8", errors="replace"))
            elif frame["type"] == "exit":
                exit_code = frame.get("code")
                break
        output = "".join(chunks)
        assert "WIN_CONPTY_OK" in output
        assert "hg-top-secret-never-leak-token" not in output
        assert exit_code == 5
        assert term.info().status == "exited"
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_real_uvicorn_fastapi_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Boot real FastAPI app via uvicorn in isolated temp dir and verify core REST endpoints."""
    from hypergravity_server.config import get_hostname, load_or_create_config
    from hypergravity_server.db import Database
    from hypergravity_server.main import create_app

    cfg_path = tmp_path / "config.json"
    db_path = tmp_path / "hypergravity.db"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(db_path))

    cfg = load_or_create_config(cfg_path)
    cfg.wormhole_url = None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    cfg.port = port

    app = create_app(
        config=cfg,
        db=Database(db_path),
        enable_mdns=False,
        enable_wormhole=False,
        network=None,
        callers=None,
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
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            status_res = await client.get("/api/status", headers=headers)
            assert status_res.status_code == 200
            body = status_res.json()
            assert body["hostname"] == get_hostname()
            assert body["memory_total_gb"] > 0
            assert body["memory_available_gb"] > 0

            pairing_res = await client.post("/api/pairing", headers=headers)
            assert pairing_res.status_code == 200
            assert "pairing_uri" in pairing_res.json()

            sessions_res = await client.get("/api/sessions", headers=headers)
            assert sessions_res.status_code == 200
            assert isinstance(sessions_res.json().get("sessions"), list)
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=10.0)
        sock.close()
