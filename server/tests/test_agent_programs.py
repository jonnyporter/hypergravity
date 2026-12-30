"""How the programs of others are found, started and ended, above all on Windows."""

from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hypergravity_server import git_run, platform, starting
from hypergravity_server.agents import keychain
from tests.support.programs import script_program

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="How Windows finds and ends programs")
# As npm writes them, with the program or the script of a package behind it.
SHIM = """@ECHO off\r
GOTO start\r
:find_dp0\r
SET dp0=%~dp0\r
EXIT /b\r
:start\r
SETLOCAL\r
CALL :find_dp0\r
\r
IF EXIST "%dp0%\\node.exe" (\r
  SET "_prog=%dp0%\\node.exe"\r
) ELSE (\r
  SET "_prog=node"\r
  SET PATHEXT=%PATHEXT:;.JS;=;%\r
)\r
\r
endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r
"""
NEEDS = {key: os.environ[key] for key in ("SystemRoot", "PATHEXT", "TEMP") if key in os.environ}


@pytest.fixture
def npm(tmp_path: Path) -> Path:
    """A folder on the PATH as npm leaves it: one file for Git Bash, one for cmd, and node beside it."""
    folder = tmp_path / "npm"
    script = folder / "node_modules/@openai/codex/bin/codex.js"
    script.parent.mkdir(parents=True)
    script.touch()
    (folder / "codex").write_text("#!/bin/sh\n")
    (folder / "codex.cmd").write_bytes(SHIM.encode())
    (folder / "node.exe").touch()
    return folder


@on_windows
def test_what_npm_installs_starts_without_its_batch_file(npm: Path, tmp_path: Path) -> None:
    script = npm / "node_modules/@openai/codex/bin/codex.js"
    path = str(npm)
    assert starting.find_program("codex", path) == str(npm / "codex.cmd")
    assert starting.startable(["codex", "a & b", "two\nlines", "50%"], path) == [str(npm / "node.exe"), str(script), "a & b", "two\nlines", "50%"]
    assert starting.real_program(str(npm / "codex.cmd")) == script.resolve()

    (npm / "node.exe").unlink()
    elsewhere = tmp_path / "nodejs"
    elsewhere.mkdir()
    (elsewhere / "node.exe").touch()
    assert starting.startable(["codex"], f"{path};{elsewhere}") == [str(elsewhere / "node.exe"), str(script)]


@on_windows
def test_a_batch_file_is_not_given_what_it_would_take_for_a_command(npm: Path) -> None:
    own = npm / "own.cmd"
    own.write_text("@echo off\r\nset TOKEN=1\r\nsomething.exe %*\r\n")
    assert starting.startable(["own", "--version"], str(npm)) == [str(own), "--version"]
    for bad in ("a&calc", "two\nlines", "%PATH%", 'say "x"'):
        with pytest.raises(OSError, match="batch file"):
            starting.startable(["own", bad], str(npm))


@on_windows
def test_only_the_path_counts(npm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows would take a `git.exe` that lies in the folder of the project."""
    (tmp_path / "git.exe").touch()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        starting.startable(["git", "status"], str(npm))
    assert starting.find_program("..\\git", str(npm)) is None
    assert starting.can_start(str(npm / "codex.cmd")) and not starting.can_start(str(npm / "codex"))


@on_windows
def test_what_was_installed_since_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(starting, "path_in_registry", lambda: r"C:\New;C:\Windows\System32")
    monkeypatch.setenv("PATH", r"c:\windows\system32\;C:\Ours")
    assert starting.newest_path() == r"C:\New;C:\Windows\System32;C:\Ours"


def _is_over(pid: int) -> bool:
    until = time.monotonic() + 10
    while platform.is_process_alive(pid) and time.monotonic() < until:
        time.sleep(0.05)
    return not platform.is_process_alive(pid)


@on_windows
def test_the_whole_tree_ends(tmp_path: Path) -> None:
    told = tmp_path / "pid"
    child = "import time; time.sleep(60)"
    script = f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {child!r}]); open({str(told)!r}, 'w').write(str(p.pid)); p.wait()"
    program = subprocess.Popen([sys.executable, "-c", script], **starting.own_group())
    try:
        until = time.monotonic() + 20
        while not (told.exists() and told.read_text()) and time.monotonic() < until:
            time.sleep(0.05)
        assert starting.works_in(program.pid)
        starting.end_shell(program.pid)
        assert _is_over(program.pid) and _is_over(int(told.read_text()))
    finally:
        platform.kill_process_tree(program.pid)
        program.wait(10)


@on_windows
def test_what_stays_behind_ends_too(tmp_path: Path) -> None:
    told = tmp_path / "pid"
    child = "import time; time.sleep(60)"
    between = f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {child!r}]); open({str(told)!r}, 'w').write(str(p.pid))"
    script = f"import subprocess, sys, time; time.sleep(1); subprocess.run([sys.executable, '-c', {between!r}])"
    program = subprocess.Popen([sys.executable, "-c", script], **starting.own_group())
    job = platform.WindowsJobObject(kill_on_close=False)
    try:
        assert job.assign_pid(program.pid)
        assert program.wait(30) == 0
        left = int(told.read_text())
        assert platform.is_process_alive(left)
        starting.end_command(program.pid, job)
        assert _is_over(left)
    finally:
        job.terminate()
        job.close()


@on_windows
def test_an_app_with_windows_is_known_by_its_file() -> None:
    system = Path(os.environ["SystemRoot"], "System32")
    assert starting._opens_windows(str(system / "mspaint.exe")) or starting._opens_windows(str(system.parent / "explorer.exe"))
    assert not starting._opens_windows(str(system / "cmd.exe")) and not starting._opens_windows(str(system / "nothing.exe"))


def test_a_folder_of_git_goes_whole(tmp_path: Path) -> None:
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "file").touch()
    folder = tmp_path / "repo"
    (folder / "objects").mkdir(parents=True)
    (folder / "objects" / "ab").touch()
    (folder / "objects" / "ab").chmod(0o444)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(kept), str(folder / "link"))
    else:
        (folder / "link").symlink_to(kept)
    starting.remove_folder(folder)
    assert not folder.exists() and (kept / "file").exists()


def test_folders_that_git_names() -> None:
    both = "worktree C:/a b/c\nHEAD 12\nbranch refs/heads/hyg/1\n\nworktree C:/d\0"
    assert git_run._own_paths(["git", "worktree", "list", "--porcelain"], both) == both.replace("C:/a b/c", r"C:\a b\c").replace("C:/d", r"C:\d")
    assert git_run._own_paths(["git", "rev-parse", "--show-toplevel"], "C:/a/b\n") == "C:\\a\\b\n"
    assert git_run._own_paths(["git", "rev-parse", "--abbrev-ref", "HEAD"], "feature/x\n") == "feature/x\n"
    assert git_run._own_paths(["git", "log"], "C:/a/b") == "C:/a/b"


@on_windows
async def test_a_git_that_was_stopped_leaves_no_lock(tmp_path: Path) -> None:
    assert (await git_run.run(["git", "init", "-q"], tmp_path))[0] == 0
    lock = tmp_path / ".git" / "index.lock"
    lock.touch()
    await git_run._without_its_locks(tmp_path, None, time.time() + 60)
    assert lock.exists()  # It was there before, so it belongs to another git.
    await git_run._without_its_locks(tmp_path, None, time.time() - 60)
    assert not lock.exists()


@pytest.mark.parametrize("is_there", [True, False])
async def test_the_keyring_of_linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_there: bool) -> None:
    store = tmp_path / "store"
    script_program(tmp_path / "secret-tool", (
        f"#!{sys.executable}\nimport sys, pathlib\nfile = pathlib.Path({str(store)!r})\nwhat, *more = sys.argv[1:]\n"
        "assert more[-4:] == ['service', 'the service', 'account', 'mine']\n"
        "if what == 'store': file.write_bytes(sys.stdin.buffer.read())\n"
        "elif what == 'clear': file.unlink()\n"
        "elif not file.exists(): sys.exit(1)\n"
        "else: sys.stdout.buffer.write(file.read_bytes())\n"
    ))  # fmt: skip
    monkeypatch.setenv("PATH", str(tmp_path) if is_there else str(tmp_path / "nothing"))
    for key, value in NEEDS.items():
        monkeypatch.setenv(key, value)
    ring = keychain._Keyring()
    if not is_there:
        with pytest.raises(keychain.KeychainError, match="secret-tool"):
            ring.get("the service", "mine")
        return

    def use() -> None:
        assert ring.get("the service", "mine") is None and not ring.delete("the service", "mine")
        ring.set("the service", "mine", "sk-é-1")
        assert ring.get("the service", "mine") == "sk-é-1" and ring.has("the service", "mine")
        assert ring.delete("the service", "mine") and not ring.has("the service", "mine")

    await asyncio.to_thread(use)


@on_windows
def test_other_spellings_of_a_name(tmp_path: Path) -> None:
    from hypergravity_server import tools

    for name in ("AGENTS.md.", "agents.md::$DATA", "docs\\CLAUDE.md ", ".hypergravity.\\rules\\a.toml"):
        assert tools.is_rule_protected_path(name, tmp_path), name
    for name in (".git.\\hooks\\post-commit", ".claude \\settings.json", ".GIT::$INDEX_ALLOCATION\\config"):
        assert tools.starts_programs(name, tmp_path), name
    assert not tools.starts_programs("src\\app.py", tmp_path) and not tools.is_rule_protected_path("src\\app.py", tmp_path)


def test_names_that_mean_something_else_on_windows() -> None:
    for name in ("../a", "a\\b", "C:/x", "a.txt:more", ".git.", "x/.git /config", "GIT~1/config", "a./b"):
        assert git_run.is_plain(name) == (sys.platform != "win32"), name
    assert all(map(git_run.is_plain, ("a/b.txt", "./a", ".gitignore", "git~x", "a b/.env")))


@on_windows
def test_nothing_is_written_through_a_junction(tmp_path: Path) -> None:
    import _winapi

    from hypergravity_server import multi_repos, tools

    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    project.mkdir()
    elsewhere.mkdir()
    _winapi.CreateJunction(str(elsewhere), str(project / "way"))
    assert multi_repos.leads_away(project / "way") and not multi_repos.leads_away(project)
    with pytest.raises(tools.WorkspaceSecurityError):
        tools.write_file(project, "way/new.txt", "x")
    with pytest.raises(tools.WorkspaceSecurityError):
        tools._verify_parent_inside_workspace(project.resolve(), project.resolve() / "way" / "new.txt")
    assert not list(elsewhere.iterdir())


def test_who_reads_a_command() -> None:
    """The one that judges a command reads it as sh does, unless it says that PowerShell runs it."""
    long = shlex.join([r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-Command", "Get-Content 'a b.txt'"])
    here = sys.platform == "win32"
    assert starting.of_powershell(starting.as_powershell("ri 'it''s'\nls")) == ("ri 'it''s'\nls" if here else None)
    assert starting.of_powershell(long) == ("Get-Content 'a b.txt'" if here else None)
    for other in ("git status", "powershell -File a.ps1", "powershell -EncodedCommand abc", "echo 'a", "", None):
        assert starting.of_powershell(other) is None
    for command in (r"rm ..\other\a.txt", "Get-Content a | Select-Object -First 3", "$env:PATH", "echo a; del b"):
        assert starting.of_powershell(starting.as_agent_runs_it(command)) == (command if here else None), command
    for command in ("npm test", "git add -A && git commit -m x", "ls src/a", "python3 -c 'print(1)'", starting.as_powershell("ls")):
        assert starting.as_agent_runs_it(command) == command


@on_windows
def test_what_claude_code_is_told_on_windows() -> None:
    """It writes paths in rules in its own way, and has PowerShell beside Bash. What only one of them hears is no limit."""
    from hypergravity_server.agents import claude_code

    assert claude_code._in_rules(r"C:\Users\Sam Fox\.hypergravity\config.json") == "/c/Users/Sam Fox/.hypergravity/config.json"
    assert claude_code._in_rules(r"\\server\share\x") == "//server/share/x"
    assert claude_code._SHELLS == ("Bash", "PowerShell")


@on_windows
def test_removals_that_powershell_knows() -> None:
    from hypergravity_server.agents.turn import _REMOVES

    for command, what in {
        r"Remove-Item conf\local.txt": r"conf\local.txt", "del a.txt": "a.txt", "ri -Force a.txt": "a.txt", "Remove-Item -Path a.txt -Force": "a.txt",
    }.items():  # fmt: skip
        assert _REMOVES.fullmatch(command)[1] == what  # type: ignore[index]
    for command in ("Remove-Item -Recurse a", "del a b", "del *.txt", "Remove-Item 'a b'"):
        assert not _REMOVES.fullmatch(command)
