"""Smoke checks for the Windows host without needing a PC."""

import subprocess
import sys
from pathlib import Path

import pytest

from hypergravity_server import tools
from hypergravity_server.system import windows


def test_import_without_unix_modules() -> None:
    subprocess.run([sys.executable, "-c", """
import importlib
import os
from pathlib import Path
import sys

for name in ("fcntl", "pty", "termios", "resource", "tty", "pwd"):
    sys.modules[name] = None
for name in ("getuid", "killpg", "O_NOFOLLOW", "O_CLOEXEC", "pread", "pwrite"):
    if hasattr(os, name):
        delattr(os, name)
import select
for name in tuple(vars(select)):
    if name.startswith("KQ_") or name == "kqueue":
        delattr(select, name)
platform = sys.platform
sys.platform = "win32"
from hypergravity_server.system import host
sys.platform = platform
assert host.__name__.endswith(".windows")

for path in sorted(Path("hypergravity_server").rglob("*.py")):
    if path.parts[1:3] in (("localmodels", "mlx_worker"), ("voices", "worker"), ("system", "mac.py")):
        continue
    parts = path.with_suffix("").parts
    importlib.import_module(".".join(parts[:-1] if path.stem == "__init__" else parts))
"""], cwd=Path(__file__).resolve().parents[1], check=True)


@pytest.mark.parametrize("policy", ["workspace", "read_only", "unrestricted"])
async def test_no_command_without_windows_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str,
) -> None:
    monkeypatch.setattr(tools, "native", windows)
    monkeypatch.setenv("HYPERGRAVITY_DISABLE_SANDBOX", "1")
    for bypass, rule in ((True, False), (False, True), (False, False)):
        with pytest.raises(tools.WorkspaceSecurityError, match="Windows cannot isolate"):
            await tools.run_command_detailed(tmp_path, "echo no", sandbox_policy=policy, bypass=bypass, is_rule_run=rule)


async def test_windows_blocks_other_launches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import actions_api, copy_setup, terminal
    from hypergravity_server.agents import process
    from hypergravity_server.files.hiding import Values

    for module in (actions_api, copy_setup, terminal, process):
        monkeypatch.setattr(module, "native", windows)
    with pytest.raises(PermissionError, match="Windows cannot isolate"):
        actions_api._spawn_detached("echo no", str(tmp_path), {})
    with pytest.raises(process.AgentProblem, match="Windows cannot isolate"):
        await process.AgentProcess.start(["echo"], cwd=str(tmp_path), env={})
    with pytest.raises(terminal.TerminalError, match="Windows cannot isolate"):
        await terminal.TerminalManager(logs_dir=tmp_path).create("test", tmp_path)
    outcome = await copy_setup._run_shell_command(
        "echo no", cwd=str(tmp_path), project_root="", copy_path="", label="setup", values=Values(), timeout=1,
    )
    assert outcome.error == windows.command_problem


def test_windows_never_signals_an_unknown_pid() -> None:
    with pytest.raises(ProcessLookupError):
        windows.signal_tree(123, windows.force)


def test_job_owns_one_handle_until_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes
    from unittest.mock import Mock

    api = Mock()
    api.CreateJobObjectW.return_value = 2**34
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: api, raising=False)
    windows.register_tree(41, 2**35)
    windows.signal_tree(41, 0)
    api.CloseHandle.assert_not_called()
    job, kind, limits, length = api.SetInformationJobObject.call_args.args
    assert job.value == 2**34 and kind == 9 and length == 144
    assert limits._obj.flags == 0x2000
    assert api.AssignProcessToJobObject.call_args.args[1].value == 2**35
    windows.signal_tree(41, windows.force)
    api.CloseHandle.assert_called_once_with(job)
    with pytest.raises(ProcessLookupError):
        windows.signal_tree(41, 0)


def test_console_coordinates_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes
    from unittest.mock import Mock

    api = Mock()
    api.CreatePseudoConsole.return_value = api.ResizePseudoConsole.return_value = 0
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: api, raising=False)
    console = windows.Console(51, 52, 24, 80)
    assert api.CreatePseudoConsole.call_args.args[0] == 24 * 65536 + 80
    console.handle.value = 42
    console.resize(36, 120)
    api.ResizePseudoConsole.assert_called_once_with(console.handle, 36 * 65536 + 120)
    with pytest.raises(ValueError):
        console.resize(32768, 10)
    console.close()
    console.close()
    api.ClosePseudoConsole.assert_called_once()


def test_lock_keeps_metadata_readable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import errno
    import os
    from unittest.mock import Mock

    crt = Mock()
    monkeypatch.setitem(sys.modules, "msvcrt", crt)
    with (tmp_path / "lock").open("w+b", buffering=0) as file:
        file.write(b"info")
        offsets = []
        crt.locking.side_effect = lambda *args: offsets.append(file.tell())
        windows.lock(file.fileno(), shared=True)
        windows.unlock(file.fileno())
        assert offsets == [4096, 4096] and file.tell() == 4
        crt.locking.side_effect = OSError(errno.EACCES, "busy")
        with pytest.raises(BlockingIOError):
            windows.lock(file.fileno())
        assert os.lseek(file.fileno(), 0, os.SEEK_CUR) == 4


async def test_windows_blocks_project_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import git_run, mcp_client
    from hypergravity_server.places import ssh

    for module in (git_run, mcp_client, ssh):
        monkeypatch.setattr(module, "native", windows)
    with pytest.raises(git_run.GitProblem, match="Windows cannot isolate"):
        await git_run.start(["git", "status"], ".")
    with pytest.raises(ssh.SshError, match="Windows cannot isolate"):
        await ssh.run_ssh("example.org", "echo no")
    with pytest.raises(mcp_client.McpError, match="Windows cannot isolate"):
        await mcp_client.StdioMcpClient("echo").connect()


def test_login_uses_only_current_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    registry = MagicMock()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    program = tmp_path / "test app.exe"
    program.touch()
    windows.open_at_login(program)
    registry.CreateKey.assert_called_once_with(
        registry.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
    )
    key = registry.CreateKey.return_value.__enter__.return_value
    registry.SetValueEx.assert_called_once_with(key, "Hypergravity", 0, registry.REG_SZ, f'"{program.resolve()}"')
    windows.open_at_login(None)
    registry.DeleteValue.assert_called_once_with(key, "Hypergravity")
