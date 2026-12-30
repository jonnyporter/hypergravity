"""Tests for `__main__.py`, `--stdio`, strict SSH transport, preflight, and remote bundles."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request, Response

from hypergravity_server import __version__, cli
from hypergravity_server.config import load_or_create_config
from hypergravity_server.lifecycle import CommandRegistry, InstanceLock
from hypergravity_server.places import (
    ESTIMATED_DISK_MB,
    ESTIMATED_DOWNLOAD_MB,
    MAX_FRAME_BYTES,
    SSH_BINARY,
    BundleError,
    BundleSpec,
    InstallCancelled,
    RemoveError,
    SshError,
    SshResult,
    SshStdioClient,
    build_install_command,
    build_preflight_command,
    build_remove_command,
    build_ssh_argv,
    build_stdio_command,
    check_archive_members,
    classify_ssh_error,
    encode_frame,
    install_confirm_facts,
    install_remote_helper,
    list_ssh_hosts,
    parse_preflight,
    read_frame,
    read_frame_sync,
    remote_helper_dir,
    remove_remote_helper,
    run_preflight,
    run_ssh,
    serve_stdio,
    sha256_bytes,
    sha256_file,
    ssh_env,
    validate_host,
    validate_version,
    verify_sha256,
    write_frame_sync,
)
from hypergravity_server.places.bundle import _CLAUDE_AUTH_PY
from hypergravity_server.places.ssh import FRAME_HEADER
from tests.support.programs import SHELL
from tests.support.programs import shell_program as _make_script

on_the_other_computer = pytest.mark.skipif(
    sys.platform == "win32", reason="What it starts runs on the other computer, which is a Mac or has Linux"
)


def _make_bundle(
    tmp_path: Path,
    *,
    name: str = "bundle.tar.gz",
    version: str = "2.0.0",
    os_name: str = "linux",
    arch: str = "x86_64",
    include_python: bool = True,
    python_marker: str = "ok",
    extra_member: tuple[str, str, str | None] | None = None,
) -> BundleSpec:
    archive_path = tmp_path / name
    with tarfile.open(archive_path, "w:gz") as archive:
        if include_python:
            script = f"#!/bin/sh\necho {python_marker}\n".encode()
            info = tarfile.TarInfo("bin/python")
            info.size = len(script)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(script))
        if extra_member is not None:
            member_name, kind, target = extra_member
            info = tarfile.TarInfo(member_name)
            if kind == "file":
                data = b"data"
                info.size = len(data)
                info.mode = 0o644
                archive.addfile(info, io.BytesIO(data))
            elif kind == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = target or ""
                archive.addfile(info)
            elif kind == "lnk":
                info.type = tarfile.LNKTYPE
                info.linkname = target or ""
                archive.addfile(info)
            elif kind == "dev":
                info.type = tarfile.CHRTYPE
                archive.addfile(info)
    return BundleSpec(
        version=version,
        os=os_name,
        arch=arch,
        archive_path=archive_path,
        sha256=sha256_file(archive_path),
    )


def _local_shell_runner(home: Path, *, fail_stderr: str | None = None, fail_code: int = 255):
    async def runner(
        host: str,
        command: str,
        *,
        stdin_data: bytes | None = None,
        timeout: float = 30.0,
    ) -> SshResult:
        if fail_stderr is not None:
            return SshResult(returncode=fail_code, stdout=b"", stderr=fail_stderr)
        env = {**os.environ, "HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        proc = await asyncio.create_subprocess_exec(
            SHELL,
            "-c",
            command,
            env=env,
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(stdin_data), timeout=timeout)
        return SshResult(
            returncode=proc.returncode or 0,
            stdout=out,
            stderr=err.decode("utf-8", "replace"),
        )

    return runner


# ------------------------------------------------------------ --stdio & __main__


def test_cli_stdio_skips_sockets_and_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {"sockets": 0, "uvicorn": 0, "app_kwargs": None, "token": None}

    def forbid_sockets(*_args: Any, **_kwargs: Any) -> Any:
        calls["sockets"] += 1
        raise AssertionError("open_listening_sockets must not be called with --stdio")

    def forbid_uvicorn(*_args: Any, **_kwargs: Any) -> Any:
        calls["uvicorn"] += 1
        raise AssertionError("uvicorn.Server must not be called with --stdio")

    class FakeApp:
        def __init__(self) -> None:
            self.state = type("State", (), {})()
            self.router = self

        def lifespan_context(self, _app: Any) -> Any:
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def ctx() -> Any:
                yield

            return ctx()

    def fake_create_app(**kwargs: Any) -> FakeApp:
        calls["app_kwargs"] = kwargs
        return FakeApp()

    async def fake_serve_stdio(
        _app: Any,
        *,
        token: str | None = None,
        reader: Any = None,
        writer: Any = None,
        stop_event: Any = None,
    ) -> int:
        calls["token"] = token
        return 0

    lock_events: list[dict[str, Any]] = []
    real_acquire = cli.InstanceLock.acquire

    def spy_acquire(self: cli.InstanceLock, **kwargs: Any) -> None:
        lock_events.append(kwargs)
        real_acquire(self, **kwargs)

    monkeypatch.setattr(cli, "open_listening_sockets", forbid_sockets)
    monkeypatch.setattr(cli.uvicorn, "Server", forbid_uvicorn)
    monkeypatch.setattr(cli, "create_app", fake_create_app)
    monkeypatch.setattr(cli, "serve_stdio", fake_serve_stdio)
    monkeypatch.setattr(cli.InstanceLock, "acquire", spy_acquire)

    code = cli.main(["--stdio"])
    assert code == 0
    assert calls["sockets"] == 0
    assert calls["uvicorn"] == 0
    assert calls["app_kwargs"]["network"] is None
    assert calls["app_kwargs"]["callers"] is None
    assert calls["app_kwargs"]["enable_mdns"] is False
    assert calls["app_kwargs"]["enable_wormhole"] is False
    assert calls["token"] == load_or_create_config().token
    assert lock_events == [
        {
            "port": 0,
            "server_id": load_or_create_config().server_id,
            "started_by": "stdio",
        }
    ]


def test_python_module_stdio_end_to_end() -> None:
    cfg = load_or_create_config()
    env = {
        **os.environ,
        "HYPERGRAVITY_DISABLE_MDNS": "1",
        "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "hypergravity_server", "--stdio"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        write_frame_sync(proc.stdin, {"id": 1, "type": "ping"})
        pong = read_frame_sync(proc.stdout)
        assert pong == {"id": 1, "type": "pong", "version": __version__}

        write_frame_sync(proc.stdin, {"id": 2, "type": "http", "method": "GET", "path": "/health"})
        health = read_frame_sync(proc.stdout)
        assert health is not None
        assert health["type"] == "http_response"
        assert health["status"] == 200
        body = json.loads(base64.b64decode(health["body_b64"]))
        assert body["server_id"] == cfg.server_id

        # Authenticated local-only route works in-process over stdio without passing the token.
        write_frame_sync(
            proc.stdin,
            {"id": 3, "type": "http", "method": "GET", "path": "/api/settings"},
        )
        settings = read_frame_sync(proc.stdout)
        assert settings is not None
        assert settings["type"] == "http_response"
        assert settings["status"] == 200
        settings_body = json.loads(base64.b64decode(settings["body_b64"]))
        assert settings_body["started_by"] == "stdio"

        write_frame_sync(proc.stdin, {"id": 4, "type": "shutdown"})
        stopped = read_frame_sync(proc.stdout)
        assert stopped == {"id": 4, "type": "shutdown_ok"}
        assert proc.wait(timeout=10) == 0
    finally:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)


async def _exchange_stdio(
    app: FastAPI,
    token: str | None,
    payloads: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    c2s_r, c2s_w = os.pipe()
    s2c_r, s2c_w = os.pipe()
    frames: dict[int, dict[str, Any]] = {}
    with (
        os.fdopen(c2s_r, "rb", buffering=0) as server_in,
        os.fdopen(c2s_w, "wb", buffering=0) as client_out,
        os.fdopen(s2c_r, "rb", buffering=0) as client_in,
        os.fdopen(s2c_w, "wb", buffering=0) as server_out,
    ):
        task = asyncio.create_task(
            serve_stdio(app, token=token, reader=server_in, writer=server_out)
        )
        for msg in payloads:
            await asyncio.to_thread(write_frame_sync, client_out, msg)
            reply = await asyncio.to_thread(read_frame_sync, client_in)
            assert reply is not None
            frames[reply["id"]] = reply
        assert await task == 0
    return frames


async def test_serve_stdio_auth_and_error_frames() -> None:
    app = FastAPI()

    def check_token(request: Request) -> None:
        if request.headers.get("authorization") != "Bearer secret-token":
            raise HTTPException(status_code=401, detail="Unauthorized")

    @app.get("/check", dependencies=[Depends(check_token)])
    async def check_route() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/big")
    async def big_route() -> Response:
        return Response(content=b"x" * MAX_FRAME_BYTES, media_type="application/octet-stream")

    frames = await _exchange_stdio(
        app,
        "secret-token",
        [
            {"id": 1, "type": "http", "method": "GET", "path": "/check", "headers": {"authorization": "Bearer wrong"}},
            {"id": 2, "type": "http", "method": "GET", "path": "no-leading-slash"},
            {"id": 3, "type": "http", "method": "POST", "path": "/check", "body_b64": "!!!bad!!!"},
            {"id": 4, "type": "mystery"},
            {"id": 5, "type": "http", "method": "GET", "path": "/big"},
            {"id": 6, "type": "shutdown"},
        ],
    )
    assert frames[1]["type"] == "http_response"
    assert frames[1]["status"] == 200
    assert frames[2]["type"] == "error"
    assert frames[3]["type"] == "error"
    assert frames[4]["type"] == "error"
    assert frames[5]["type"] == "error"
    assert frames[6] == {"id": 6, "type": "shutdown_ok"}

    # Without injected token, /check rejects unauthorized requests.
    no_auth_frames = await _exchange_stdio(
        app,
        None,
        [
            {"id": 1, "type": "http", "method": "GET", "path": "/check"},
            {"id": 2, "type": "shutdown"},
        ],
    )
    assert no_auth_frames[1]["status"] == 401


async def test_frame_validation() -> None:
    buf = io.BytesIO(encode_frame({"id": 7, "type": "ping"}))
    assert read_frame_sync(buf) == {"id": 7, "type": "ping"}
    assert read_frame_sync(buf) is None

    with pytest.raises(ValueError, match="Truncated"):
        read_frame_sync(io.BytesIO(b"\x00\x01"))
    with pytest.raises(ValueError, match="Invalid frame length"):
        read_frame_sync(io.BytesIO(FRAME_HEADER.pack(0)))
    with pytest.raises(ValueError, match="Invalid frame length"):
        read_frame_sync(io.BytesIO(FRAME_HEADER.pack(MAX_FRAME_BYTES + 1)))

    reader = asyncio.StreamReader()
    reader.feed_data(FRAME_HEADER.pack(5) + b"hi")
    reader.feed_eof()
    with pytest.raises(ValueError, match="Truncated"):
        await read_frame(reader)


# ------------------------------------------------------------ SSH transport


def test_ssh_argv_and_host_validation() -> None:
    argv = build_ssh_argv("build-box", "echo ok")
    assert argv == [
        SSH_BINARY,
        "-T",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ClearAllForwardings=yes",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "--",
        "build-box",
        "echo ok",
    ]
    assert "accept-new" not in argv
    assert "StrictHostKeyChecking=no" not in argv
    assert "UserKnownHostsFile=/dev/null" not in " ".join(argv)
    assert "-i" not in argv

    for valid in ("build-box", "dev@build-box.local", "192.168.1.20", "[::1]", "[fe80::1%en0]"):
        assert validate_host(valid) == valid
    for bad in ("", "-oProxyCommand=id", "user@-bad", "host;id", "host name", "host\nHost evil"):
        with pytest.raises(SshError) as exc:
            validate_host(bad)
        assert exc.value.kind == "invalid_host"

    assert build_stdio_command("2.0.0") == (
        "~/.hypergravity/remote/2.0.0/bin/python -m hypergravity_server --stdio"
    )
    for bad_ver in ("", "../evil", "2.0.0;id", ".hidden"):
        with pytest.raises(SshError):
            build_stdio_command(bad_ver)


def test_ssh_env_drops_secrets_and_keeps_agent() -> None:
    filtered = ssh_env(
        {
            "PATH": "/usr/bin:/bin",
            "HOME": "/Users/dev",
            "SSH_AUTH_SOCK": "/tmp/agent.sock",
            "LANG": "en_US.UTF-8",
            "HYPERGRAVITY_CONFIG": "/tmp/cfg",
            "OPENAI_API_KEY": "sk-secret",
            "ANTHROPIC_API_KEY": "sk-ant-secret",
            "DATABASE_PASSWORD": "pw-secret",
        }
    )
    assert filtered == {
        "PATH": "/usr/bin:/bin",
        "HOME": "/Users/dev",
        "SSH_AUTH_SOCK": "/tmp/agent.sock",
        "LANG": "en_US.UTF-8",
    }


def test_list_ssh_hosts_reads_only_config_aliases(tmp_path: Path) -> None:
    ssh_dir = tmp_path / ".ssh"
    conf_d = ssh_dir / "config.d"
    conf_d.mkdir(parents=True)
    outside = tmp_path / "outside.conf"
    outside.write_text("Host leaked-outside\n", encoding="utf-8")
    (ssh_dir / "id_ed25519").write_text("Host leaked-key\n", encoding="utf-8")
    (conf_d / "extra.conf").write_text("Host gpu-box build-box\n", encoding="utf-8")
    config = ssh_dir / "config"
    config.write_text(
        "\n".join(
            [
                "# comment",
                "Include config.d/*.conf",
                f"Include {outside}",
                "Include id_ed25519",
                "Host build-box *.example.com !skip",
                "  IdentityFile ~/.ssh/id_ed25519",
                "  ProxyCommand nc %h %p",
                "Host=studio mini",
                "Match host ignored-match",
                "Host *",
            ]
        ),
        encoding="utf-8",
    )
    assert list_ssh_hosts(config) == ["gpu-box", "build-box", "studio", "mini"]
    assert list_ssh_hosts(tmp_path / "missing" / "config") == []

    # Symlinked ~/.ssh/config and symlinked files inside ~/.ssh/config.d/ work;
    # links targeting keys or secret files and ../ includes stay rejected.
    dotfiles = tmp_path / "dotfiles"
    dot_ssh = dotfiles / "ssh"
    dot_ssh.mkdir(parents=True)
    real_config = dot_ssh / "config"
    real_config.write_text("Include config.d/*.conf\nInclude ../outside.conf\nHost home-box\n", encoding="utf-8")
    real_extra = dot_ssh / "extra.conf"
    real_extra.write_text("Host dot-box\n", encoding="utf-8")
    real_key = dotfiles / "id_ed25519"
    real_key.write_text("Host key-leak\n", encoding="utf-8")
    real_pem = dotfiles / "server.pem"
    real_pem.write_text("Host pem-leak\n", encoding="utf-8")

    sym_ssh_dir = tmp_path / "sym-ssh"
    sym_conf_d = sym_ssh_dir / "config.d"
    sym_conf_d.mkdir(parents=True)
    sym_config = sym_ssh_dir / "config"
    sym_config.symlink_to(real_config)
    (sym_conf_d / "dot.conf").symlink_to(real_extra)
    (sym_conf_d / "key.conf").symlink_to(real_key)
    (sym_conf_d / "pem.conf").symlink_to(real_pem)
    assert list_ssh_hosts(sym_config) == ["dot-box", "home-box"]


def test_classify_ssh_error_and_redaction() -> None:
    host_err = classify_ssh_error("build-box", 255, "Host key verification failed.")
    assert host_err.kind == "host_key"
    assert "Terminal" in str(host_err)

    changed = classify_ssh_error(
        "build-box",
        255,
        "@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n@ REMOTE HOST IDENTIFICATION HAS CHANGED! @",
    )
    assert changed.kind == "host_key"

    auth_err = classify_ssh_error("build-box", 255, "dev@build-box: Permission denied (publickey).")
    assert auth_err.kind == "auth"

    net_err = classify_ssh_error("build-box", 255, "ssh: Could not resolve hostname build-box")
    assert net_err.kind == "unreachable"

    secret_val = "sk_live_abc123def456ghi789"
    clean = classify_ssh_error(
        "build-box",
        1,
        f"\x1b[31mfailed\x1b[0m api_key={secret_val}",
    )
    assert "\x1b" not in str(clean)
    assert secret_val not in str(clean)


async def test_run_ssh_and_timeout(tmp_path: Path) -> None:
    log_file = tmp_path / "argv.txt"
    fake_ssh = _make_script(
        tmp_path / "ssh",
        f'printf "%s\\n" "$@" > "{log_file}"\ncat',
    )
    res = await run_ssh("build-box", "cat", stdin_data=b"hello", ssh_binary=str(fake_ssh))
    assert res.returncode == 0
    assert res.stdout == b"hello"
    recorded = log_file.read_text(encoding="utf-8").splitlines()
    assert recorded == [
        "-T",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ClearAllForwardings=yes",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "--",
        "build-box",
        "cat",
    ]

    slow_ssh = _make_script(tmp_path / "slow-ssh", "sleep 5")
    with pytest.raises(SshError) as exc:
        await run_ssh("build-box", "sleep 5", timeout=0.2, ssh_binary=str(slow_ssh))
    assert exc.value.kind == "timeout"

    # Long stderr banner must not drop host-key or auth markers or split secrets.
    secret_tail = "sk_live_tail987654321zyx"
    long_ssh = _make_script(
        tmp_path / "long-ssh",
        f'printf "%0700d\\nHost key verification failed. api_key={secret_tail}\\n" 0 >&2\nexit 255',
    )
    long_res = await run_ssh("build-box", "echo ok", ssh_binary=str(long_ssh))
    assert long_res.returncode == 255
    assert secret_tail not in long_res.stderr
    classified = classify_ssh_error("build-box", long_res.returncode, long_res.stderr)
    assert classified.kind == "host_key"
    assert secret_tail not in str(classified)


async def test_ssh_stdio_client_connects_and_reports_host_key_error(tmp_path: Path) -> None:
    argv_log = tmp_path / "client-argv.txt"
    # Re-apply the test sandbox env inside the fake ssh wrapper because ssh_env drops it.
    exports = [
        f"export {name}={shlex.quote(os.environ[name])}"
        for name in (
            "PYTHONPATH",
            "HYPERGRAVITY_CONFIG",
            "HYPERGRAVITY_DB",
            "HYPERGRAVITY_TRASH",
            "HYPERGRAVITY_ENGINE",
            "HYPERGRAVITY_AGENTS_IN",
        )
        if name in os.environ
    ]
    exports.extend(
        [
            "export HYPERGRAVITY_DISABLE_MDNS=1",
            "export HYPERGRAVITY_DISABLE_WORMHOLE=1",
        ]
    )
    fake_ssh = _make_script(
        tmp_path / "ssh-stdio",
        f'printf "%s\\n" "$@" > {shlex.quote(str(argv_log))}\n'
        + "\n".join(exports)
        + f"\nexec {shlex.quote(sys.executable)} -m hypergravity_server --stdio",
    )
    async with SshStdioClient("build-box", version="2.0.0", ssh_binary=str(fake_ssh)) as client:
        pong = await client.ping()
        assert pong["version"] == __version__
        status, _headers, body = await client.request("GET", "/health")
        assert status == 200
        assert json.loads(body)["server_id"] == load_or_create_config().server_id
    recorded = argv_log.read_text(encoding="utf-8").splitlines()
    assert recorded[-2:] == [
        "build-box",
        "~/.hypergravity/remote/2.0.0/bin/python -m hypergravity_server --stdio",
    ]
    assert "StrictHostKeyChecking=yes" in recorded
    assert "BatchMode=yes" in recorded

    refuse_ssh = _make_script(
        tmp_path / "ssh-refuse",
        'echo "Host key verification failed." >&2\nexit 255',
    )
    async with SshStdioClient("build-box", version="2.0.0", ssh_binary=str(refuse_ssh)) as bad:
        with pytest.raises(SshError) as exc:
            await bad.ping(timeout=5.0)
        assert exc.value.kind == "host_key"


# ------------------------------------------------------------ bundle & preflight


def test_version_and_confirm_facts() -> None:
    assert validate_version("2.0.0") == "2.0.0"
    assert remote_helper_dir("2.0.0") == "~/.hypergravity/remote/2.0.0"
    assert install_confirm_facts("build-box", "2.0.0") == {
        "host": "build-box",
        "version": "2.0.0",
        "path": "~/.hypergravity/remote/2.0.0",
        "download_mb": ESTIMATED_DOWNLOAD_MB,
        "disk_mb": ESTIMATED_DISK_MB,
        "opens_ports": False,
    }
    for bad in ("", "../2.0.0", "2.0.0/bin", ".staging"):
        with pytest.raises(BundleError):
            validate_version(bad)


def test_sha256_and_archive_member_safety(tmp_path: Path) -> None:
    good = _make_bundle(tmp_path, name="good.tar.gz")
    assert verify_sha256(good.archive_path, good.sha256.upper()) == good.sha256
    assert verify_sha256(b"abc", sha256_bytes(b"abc")) == sha256_bytes(b"abc")
    check_archive_members(good.archive_path)

    with pytest.raises(BundleError, match="checksum"):
        verify_sha256(good.archive_path, "0" * 64)
    with pytest.raises(BundleError, match="Invalid SHA-256"):
        verify_sha256(good.archive_path, "not-a-hash")

    traversal = _make_bundle(tmp_path, name="trav.tar.gz", extra_member=("../evil", "file", None))
    with pytest.raises(BundleError, match="Unsafe path"):
        check_archive_members(traversal.archive_path)

    abs_path = _make_bundle(tmp_path, name="abs.tar.gz", extra_member=("/etc/passwd", "file", None))
    with pytest.raises(BundleError, match="Unsafe path"):
        check_archive_members(abs_path.archive_path)

    bad_sym = _make_bundle(tmp_path, name="sym.tar.gz", extra_member=("bin/link", "sym", "../../etc/passwd"))
    with pytest.raises(BundleError, match="escapes"):
        check_archive_members(bad_sym.archive_path)

    bad_dev = _make_bundle(tmp_path, name="dev.tar.gz", extra_member=("bin/null", "dev", None))
    with pytest.raises(BundleError, match="Device"):
        check_archive_members(bad_dev.archive_path)

    # Multi-hop symlink chain, symlink traversal, loops, NUL targets, hardlinks, and conflicts.
    def _custom_tar(file_name: str, entries: list[tuple[str, int, str]]) -> Path:
        path = tmp_path / file_name
        with tarfile.open(path, "w:gz") as archive:
            for m_name, m_type, m_link in entries:
                info = tarfile.TarInfo(m_name)
                info.type = m_type
                info.linkname = m_link
                archive.addfile(info)
        return path

    with pytest.raises(BundleError, match="traverses symlink"):
        check_archive_members(
            _custom_tar(
                "chain.tar.gz",
                [
                    ("a/b", tarfile.SYMTYPE, ".."),
                    ("a/b/c", tarfile.SYMTYPE, ".."),
                ],
            )
        )
    with pytest.raises(BundleError, match="escapes"):
        check_archive_members(
            _custom_tar(
                "hop-escape.tar.gz",
                [
                    ("a/b", tarfile.SYMTYPE, ".."),
                    ("bin/escape", tarfile.SYMTYPE, "../a/b/../evil"),
                ],
            )
        )
    with pytest.raises(BundleError, match="Too many link hops"):
        check_archive_members(
            _custom_tar(
                "loop.tar.gz",
                [
                    ("bin/a", tarfile.SYMTYPE, "b"),
                    ("bin/b", tarfile.SYMTYPE, "a"),
                ],
            )
        )
    # Ustar headers truncate NUL-terminated C strings, so carry the embedded NUL in a PAX header.
    nul_path = tmp_path / "nul.tar.gz"
    with tarfile.open(nul_path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        pax_data = b"20 linkpath=ok\x00evil\n"
        pax_info = tarfile.TarInfo("PaxHeaders.0/nul")
        pax_info.type = tarfile.XHDTYPE
        pax_info.size = len(pax_data)
        archive.addfile(pax_info, io.BytesIO(pax_data))
        sym_info = tarfile.TarInfo("bin/nul")
        sym_info.type = tarfile.SYMTYPE
        sym_info.linkname = "safe"
        archive.addfile(sym_info)
    with pytest.raises(BundleError, match="Unsafe link target"):
        check_archive_members(nul_path)
    with pytest.raises(BundleError, match="escapes"):
        check_archive_members(
            _custom_tar("hard.tar.gz", [("bin/h", tarfile.LNKTYPE, "../outside")])
        )
    with pytest.raises(BundleError, match="Conflicting symlink"):
        check_archive_members(
            _custom_tar(
                "dup.tar.gz",
                [
                    ("bin/x", tarfile.SYMTYPE, "a"),
                    ("bin/x", tarfile.SYMTYPE, "b"),
                ],
            )
        )
    good_sym = _make_bundle(tmp_path, name="good-sym.tar.gz", extra_member=("bin/py", "sym", "python"))
    check_archive_members(good_sym.archive_path)


def test_parse_preflight_variants() -> None:
    mac_out = "\n".join(
        [
            "os=Darwin",
            "os_version=14.5",
            "arch=arm64",
            "python_path=/opt/homebrew/bin/python3.12",
            "python_version=3.12.7",
            "git_version=git version 2.45.1",
            "free_kb=47185920",
            "helper_versions=2.0.0",
            "engine_path=",
            "agent_path.claude=/usr/local/bin/claude",
            "agent_auth.claude=yes",
            "agent_path.codex=",
            "agent_path.antigravity=/usr/local/bin/agy",
        ]
    )
    report = parse_preflight(mac_out, expected_version="2.0.0")
    assert report.supported is True
    assert report.os == "darwin"
    assert report.arch == "arm64"
    assert report.python_version == "3.12.7"
    assert report.git_version == "2.45.1"
    assert report.free_disk_gb == 45.0
    assert report.has_engine is False
    assert report.to_dict()["git_facts"] is None
    assert report.helper_version == "2.0.0"
    assert report.missing == ["Codex"]

    linux_out = "\n".join(
        [
            "os=Linux",
            "arch=aarch64",
            "python_version=3.12.4",
            "git_version=git version 2.43.0",
            "free_kb=1048576",
            "engine_path=/home/dev/.hypergravity/remote/2.0.0/bin/hypergravity-engine",
            "agent_path.claude=/usr/bin/claude",
            "agent_auth.claude=no",
            "agent_path.codex=/usr/bin/codex",
            "agent_path.antigravity=/usr/bin/agy",
        ]
    )
    linux = parse_preflight(linux_out, expected_version="2.0.0")
    assert linux.supported is True
    assert linux.arch == "arm64"
    assert linux.has_engine is True
    assert "git_facts" not in linux.to_dict()
    assert linux.missing == ["Claude Code sign-in"]
    codex_status = next(a for a in linux.agents if a.id == "codex")
    assert codex_status.signed_in is None
    assert "hasn’t been checked" in (codex_status.detail or "")

    # Exact 45 MiB boundary uses raw KiB before rounding GB for display.
    at_45 = parse_preflight(
        "os=Linux\narch=x86_64\npython_version=3.12.4\ngit_version=git version 2.43.0\n"
        "free_kb=46080\nhelper_versions=2.9.0,2.10.0\n",
        expected_version="3.0.0",
    )
    assert at_45.supported is True
    assert "45 MB free disk space" not in at_45.missing
    assert at_45.helper_version == "2.10.0"

    below_45 = parse_preflight(
        "os=Linux\narch=x86_64\npython_version=3.12.4\ngit_version=git version 2.43.0\nfree_kb=46079\n"
    )
    assert below_45.supported is False
    assert "45 MB free disk space" in below_45.missing

    bad_out = "\n".join(
        [
            "os=Darwin",
            "os_version=13.6.7",
            "arch=x86_64",
            "python_version=3.11.9",
            "git_version=",
            "free_kb=10240",
        ]
    )
    bad = parse_preflight(bad_out)
    assert bad.supported is False
    assert "macOS 14+" in bad.missing
    assert "Python 3.12+" in bad.missing
    assert "git" in bad.missing
    assert f"{ESTIMATED_DISK_MB} MB free disk space" in bad.missing
    assert "Claude Code" in bad.missing
    assert "Codex" in bad.missing
    assert "Antigravity" in bad.missing


async def test_run_preflight_uses_ssh_runner() -> None:
    preflight_cmd = build_preflight_command(__version__)
    assert subprocess.run([SHELL, "-n", "-c", preflight_cmd], check=False).returncode == 0
    assert subprocess.run(
        [SHELL, "-n", "-c", build_install_command("2.0.0", "a" * 64, nonce="abcdef0123456789")],
        check=False,
    ).returncode == 0
    assert subprocess.run([SHELL, "-n", "-c", build_remove_command("2.0.0")], check=False).returncode == 0
    assert subprocess.run([SHELL, "-n", "-c", build_remove_command()], check=False).returncode == 0

    seen: list[str] = []

    async def runner(host: str, command: str, *, timeout: float = 20.0) -> SshResult:
        seen.append(command)
        return SshResult(
            returncode=0,
            stdout=b"os=Linux\narch=amd64\npython_version=3.12.2\ngit_version=git version 2.40.0\nfree_kb=2097152\n",
            stderr="",
        )

    report = await run_preflight("build-box", runner=runner)
    assert seen == [preflight_cmd]
    assert report.supported is True
    assert report.arch == "x86_64"
    assert '[ -x "$d/bin/python" ]' in preflight_cmd


def test_claude_auth_probe_reads_json_logged_in(tmp_path: Path) -> None:
    cases = [
        ('printf \'{"loggedIn": false}\\n\'; exit 0', "no"),
        ('printf \'{"loggedIn": true}\\n\'; exit 1', "yes"),
        ('printf \'not json\\n\'; exit 0', "yes"),
        ('printf \'not json\\n\'; exit 1', "no"),
    ]
    for index, (body, expected) in enumerate(cases):
        fake = _make_script(tmp_path / f"claude-{index}", body)
        proc = subprocess.run(
            [sys.executable, "-c", _CLAUDE_AUTH_PY, str(fake)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip() == expected


def test_stdio_sigterm_exits_cleanly_and_releases_lock() -> None:
    env = {
        **os.environ,
        "HYPERGRAVITY_DISABLE_MDNS": "1",
        "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "hypergravity_server", "--stdio"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        write_frame_sync(proc.stdin, {"id": 1, "type": "ping"})
        assert read_frame_sync(proc.stdout) == {"id": 1, "type": "pong", "version": __version__}
        if sys.platform == "win32":
            proc.stdin.close()  # Windows has no signal that asks. There the end of the connection does.
        else:
            proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
    lock = InstanceLock(Path(os.environ["HYPERGRAVITY_DB"]))
    lock.acquire(port=0, server_id="check", started_by="stdio")
    lock.release()


@on_the_other_computer
async def test_install_upgrade_signal_and_backup_cleanup(tmp_path: Path) -> None:
    home = tmp_path / "sig-home"
    home.mkdir()
    target = home / ".hypergravity" / "remote" / "2.0.0"
    v1 = _make_bundle(tmp_path, name="sig-v1.tar.gz", version="2.0.0", python_marker="v1")
    v2 = _make_bundle(tmp_path, name="sig-v2.tar.gz", version="2.0.0", python_marker="v2")
    shell_runner = _local_shell_runner(home)
    await install_remote_helper("build-box", v1, confirmed=True, runner=shell_runner)

    # SIGHUP between moving TARGET -> BACKUP and STAGE -> TARGET restores v1 and cleans staging.
    stub_hup = tmp_path / "stub-hup"
    stub_hup.mkdir()
    _make_script(
        stub_hup / "mv",
        'case "$2" in *.old-2.0.0-*) /bin/mv "$@"; kill -HUP $PPID; exit 0 ;; esac\nexec /bin/mv "$@"',
    )
    hup_cmd = build_install_command("2.0.0", v2.sha256, nonce="1111111122222222")
    hup_proc = await asyncio.create_subprocess_exec(
        SHELL,
        "-c",
        hup_cmd,
        env={**os.environ, "HOME": str(home), "PATH": f"{stub_hup}:{os.environ['PATH']}"},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await hup_proc.communicate(v2.archive_path.read_bytes())
    assert hup_proc.returncode == 129
    assert "v1" in (target / "bin" / "python").read_text(encoding="utf-8")
    assert sorted(p.name for p in (home / ".hypergravity" / "remote").iterdir()) == ["2.0.0"]

    # SIGTERM during upload exits with 143 and deletes staging without running later checks.
    term_cmd = build_install_command("2.0.0", v2.sha256, nonce="3333333344444444")
    term_proc = await asyncio.create_subprocess_exec(
        SHELL,
        "-c",
        term_cmd,
        env={**os.environ, "HOME": str(home), "PATH": os.environ["PATH"]},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stage_dir = home / ".hypergravity" / "remote" / ".staging-2.0.0-3333333344444444"
    deadline = time.monotonic() + 5.0
    while not stage_dir.exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert stage_dir.exists()
    term_proc.send_signal(signal.SIGTERM)
    _, term_err = await asyncio.wait_for(term_proc.communicate(), timeout=5.0)
    assert term_proc.returncode == 143
    assert b"checksum mismatch" not in term_err
    assert not stage_dir.exists()
    assert "v1" in (target / "bin" / "python").read_text(encoding="utf-8")

    # Failure deleting BACKUP after swap succeeds must still exit 0 with v2 live.
    stub_rm = tmp_path / "stub-rm"
    stub_rm.mkdir()
    _make_script(
        stub_rm / "rm",
        'for arg in "$@"; do case "$arg" in *.old-2.0.0-*) exit 1 ;; esac; done\nexec /bin/rm "$@"',
    )
    rm_cmd = build_install_command("2.0.0", v2.sha256, nonce="5555555566666666")
    rm_proc = await asyncio.create_subprocess_exec(
        SHELL,
        "-c",
        rm_cmd,
        env={**os.environ, "HOME": str(home), "PATH": f"{stub_rm}:{os.environ['PATH']}"},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await rm_proc.communicate(v2.archive_path.read_bytes())
    assert rm_proc.returncode == 0
    assert "v2" in (target / "bin" / "python").read_text(encoding="utf-8")


@on_the_other_computer
async def test_remove_stops_live_stdio_gracefully(tmp_path: Path) -> None:
    home = tmp_path / "live-home"
    ver_dir = home / ".hypergravity" / "remote" / "2.0.0"
    bin_dir = ver_dir / "bin"
    bin_dir.mkdir(parents=True)
    marker = tmp_path / "stopped.txt"
    ready = tmp_path / "ready"
    fake_py = _make_script(
        bin_dir / "python",
        f'trap \'echo graceful > {shlex.quote(str(marker))}; sleep 0.5; exit 0\' TERM\n'
        f'touch {shlex.quote(str(ready))}\n'
        "while :; do sleep 0.1; done",
    )
    proc = await asyncio.create_subprocess_exec(
        str(fake_py),
        "-m",
        "hypergravity_server",
        "--stdio",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(5):
            while not ready.is_file():
                await asyncio.sleep(0.01)
        await remove_remote_helper(
            "build-box",
            version="2.0.0",
            confirmed=True,
            runner=_local_shell_runner(home),
        )
        assert await asyncio.wait_for(proc.wait(), timeout=5.0) == 0
        assert marker.read_text(encoding="utf-8").strip() == "graceful"
        assert not ver_dir.exists()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def test_cancellation_cleans_registry_and_call_send_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entered = threading.Event()
    release = threading.Event()
    finished_pids: list[int] = []
    registry = CommandRegistry.shared()

    def slow_started(_pid: int) -> None:
        entered.set()
        release.wait(timeout=5.0)

    def spy_finished(pid: int) -> None:
        finished_pids.append(pid)

    monkeypatch.setattr(registry, "started", slow_started)
    monkeypatch.setattr(registry, "finished", spy_finished)

    sleep_ssh = _make_script(tmp_path / "sleep-ssh", "sleep 30")
    run_task = asyncio.create_task(run_ssh("build-box", "sleep 30", ssh_binary=str(sleep_ssh)))
    await asyncio.to_thread(entered.wait, 5.0)
    run_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run_task
    release.set()
    await asyncio.sleep(0.05)
    assert len(finished_pids) == 1

    entered.clear()
    release.clear()
    finished_pids.clear()
    client = SshStdioClient("build-box", version="2.0.0", ssh_binary=str(sleep_ssh))
    start_task = asyncio.create_task(client.start())
    await asyncio.to_thread(entered.wait, 5.0)
    start_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await start_task
    release.set()
    await asyncio.sleep(0.05)
    assert client._process is None
    assert len(finished_pids) == 1

    # Timeout during a blocked stdin drain must abort the connection and release _write_lock.
    monkeypatch.undo()
    class StuckStdin:
        def is_closing(self) -> bool:
            return False

        def write(self, _data: bytes) -> None:
            pass

        async def drain(self) -> None:
            await asyncio.sleep(30)

        def close(self) -> None:
            pass

    class DummyProc:
        pid = 99999999
        returncode: int | None = 0
        stdin = StuckStdin()

        async def wait(self) -> int:
            return 0

    stuck = SshStdioClient("build-box", version="2.0.0")
    stuck._process = DummyProc()  # type: ignore[assignment]
    with pytest.raises(SshError) as exc:
        await stuck.call({"type": "ping"}, timeout=0.1)
    assert exc.value.kind == "timeout"
    assert stuck._process is None
    with pytest.raises(SshError) as closed_exc:
        await stuck.call({"type": "ping"}, timeout=0.1)
    assert closed_exc.value.kind == "closed"


@on_the_other_computer
async def test_install_and_remove_remote_helper_atomic(tmp_path: Path) -> None:
    home = tmp_path / "remote-home"
    home.mkdir()
    bundle = _make_bundle(tmp_path, version="2.0.0", python_marker="v1")
    shell_runner = _local_shell_runner(home)

    # Requires explicit confirmation.
    with pytest.raises(BundleError, match="Confirm"):
        await install_remote_helper("build-box", bundle, confirmed=False, runner=shell_runner)

    # Rejects local checksum mismatch before invoking SSH.
    called = False

    async def never_called(*_args: Any, **_kwargs: Any) -> SshResult:
        nonlocal called
        called = True
        raise AssertionError("runner must not be called")

    tampered = BundleSpec(
        version="2.0.0",
        os="linux",
        arch="x86_64",
        archive_path=bundle.archive_path,
        sha256="f" * 64,
    )
    with pytest.raises(BundleError, match="checksum"):
        await install_remote_helper("build-box", tampered, confirmed=True, runner=never_called)
    assert not called

    # Rejects unsupported platforms before invoking SSH.
    win_bundle = BundleSpec(
        version="2.0.0",
        os="windows",
        arch="x86_64",
        archive_path=bundle.archive_path,
        sha256=bundle.sha256,
    )
    with pytest.raises(BundleError, match="Unsupported platform"):
        await install_remote_helper("build-box", win_bundle, confirmed=True, runner=never_called)
    assert not called

    # Successful atomic install extracts bin/python and leaves no staging folders.
    target_dir = home / ".hypergravity" / "remote" / "2.0.0"
    installed = await install_remote_helper("build-box", bundle, confirmed=True, runner=shell_runner)
    assert installed == "~/.hypergravity/remote/2.0.0"
    assert (target_dir / "bin" / "python").is_file()
    assert sorted(p.name for p in (home / ".hypergravity" / "remote").iterdir()) == ["2.0.0"]

    # Upgrade replaces existing version atomically and leaves no staging or backup folders.
    upgrade = _make_bundle(tmp_path, name="upgrade.tar.gz", version="2.0.0", python_marker="v2")
    await install_remote_helper("build-box", upgrade, confirmed=True, runner=shell_runner)
    assert sorted(p.name for p in (home / ".hypergravity" / "remote").iterdir()) == ["2.0.0"]
    assert "v2" in (target_dir / "bin" / "python").read_text(encoding="utf-8")

    # Remote checksum mismatch deletes staging folder and leaves existing install intact.
    bad_remote_cmd = build_install_command("2.0.0", "0" * 64, nonce="abcdef0123456789")
    bad_res = await shell_runner(
        "build-box",
        bad_remote_cmd,
        stdin_data=bundle.archive_path.read_bytes(),
    )
    assert bad_res.returncode == 13
    assert sorted(p.name for p in (home / ".hypergravity" / "remote").iterdir()) == ["2.0.0"]
    assert "v2" in (target_dir / "bin" / "python").read_text(encoding="utf-8")

    # Cancellation stops upload and cleans staging without touching existing version.
    cancel = asyncio.Event()
    started = asyncio.Event()
    cleanup_cmds: list[str] = []

    async def slow_runner(
        host: str,
        command: str,
        *,
        stdin_data: bytes | None = None,
        timeout: float = 30.0,
    ) -> SshResult:
        if command.startswith("rm -rf "):
            cleanup_cmds.append(command)
            return SshResult(returncode=0, stdout=b"", stderr="")
        started.set()
        await asyncio.sleep(10)
        return SshResult(returncode=0, stdout=b"", stderr="")

    task = asyncio.create_task(
        install_remote_helper(
            "build-box",
            bundle,
            confirmed=True,
            cancel_event=cancel,
            runner=slow_runner,
        )
    )
    await started.wait()
    cancel.set()
    with pytest.raises(InstallCancelled):
        await task
    assert len(cleanup_cmds) == 1
    assert ".staging-2.0.0-" in cleanup_cmds[0]

    # Remove requires confirmation.
    with pytest.raises(BundleError, match="Confirm"):
        await remove_remote_helper("build-box", confirmed=False, runner=shell_runner)

    # Remove failure raises RemoveError marked `needs_removal`.
    with pytest.raises(RemoveError) as rem_exc:
        await remove_remote_helper(
            "build-box",
            confirmed=True,
            runner=_local_shell_runner(home, fail_stderr="Host key verification failed."),
        )
    assert rem_exc.value.needs_removal is True

    # Remove one version, then remove the whole ~/.hypergravity/remote directory.
    assert "[p]ython" in build_remove_command("2.0.0")
    await remove_remote_helper("build-box", version="2.0.0", confirmed=True, runner=shell_runner)
    assert not target_dir.exists()
    assert (home / ".hypergravity" / "remote").exists()
    await remove_remote_helper("build-box", confirmed=True, runner=shell_runner)
    assert not (home / ".hypergravity" / "remote").exists()
