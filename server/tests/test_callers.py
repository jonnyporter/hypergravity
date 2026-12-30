"""Who calls from this Mac: the person's programs, or something an agent has started."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from hypergravity_server import platform
from hypergravity_server.callers import FROM_AN_AGENT, UNKNOWN, Callers, _Linux, _Mac
from hypergravity_server.starting import own_group
from tests.support.programs import SHELL

HERE = "127.0.0.1"
CALL = "import socket, sys, time; s = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); time.sleep(20)"
# Leaves its parent, as a server that goes into the background does.
LEAVE = "import os, sys\nif os.fork(): sys.exit()\nos.setsid()\nif os.fork(): os._exit(0)\nexec(sys.argv[2])"


@pytest.fixture
def server() -> Iterator[socket.socket]:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(10)
        yield listener


def _callers(server: socket.socket, *, started_by_app: bool = False) -> Callers:
    callers = Callers.when_possible(server.getsockname()[1], started_by_app=started_by_app)
    assert callers is not None, "macOS answers in another way now"
    return callers


async def _problem_with(server: socket.socket, *command: str) -> str | None:
    """What is said to this program, which is ended afterwards wherever it hangs."""
    program = subprocess.Popen(command, **own_group())
    try:
        there, (_, port) = await asyncio.to_thread(server.accept)
        with there:
            return await _callers(server).problem(HERE, port)
    finally:
        platform.kill_process_tree(program.pid)
        program.wait()


@pytest.mark.parametrize("command", [
    (sys.executable, "-c", CALL),
    (SHELL, "-c", f'"{sys.executable}" -c "{CALL}" $1; true', "sh"),
], ids=["child", "grandchild"])
async def test_what_the_helper_has_started_is_sent_away(server: socket.socket, command: tuple[str, ...]) -> None:
    assert await _problem_with(server, *command, str(server.getsockname()[1])) == FROM_AN_AGENT


@pytest.mark.skipif(sys.platform != "darwin", reason="Asks for what macOS keeps together")
async def test_what_has_left_its_parent_is_still_from_the_app(
    server: socket.socket, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = str(server.getsockname()[1])
    subprocess.run([sys.executable, "-c", LEAVE, port, CALL.replace("sleep(20)", "sleep(2)")], check=True)
    there, (_, theirs) = await asyncio.to_thread(server.accept)
    with there:
        # Started in Terminal, or by an app from there, the helper has its coalition in common with the
        # person's own programs.
        assert await _callers(server).problem(HERE, theirs) is None
        assert await _callers(server, started_by_app=True).problem(HERE, theirs) is None
        # As if this process were a helper of an app that macOS has started. It counts from the first moment on.
        parent = _Mac.parent
        monkeypatch.setattr(_Mac, "parent", lambda mac, pid: 1 if pid == os.getppid() else parent(mac, pid))
        assert await _callers(server, started_by_app=True).problem(HERE, theirs) == FROM_AN_AGENT
        assert await _callers(server).problem(HERE, theirs) is None


def _be_the_app(callers: Callers) -> None:
    callers._app = os.getpid()
    if sys.platform == "win32":
        callers._win._supervisor = platform.ProcessIdentity(os.getpid())


def test_screen_decisions_require_the_apps_own_loopback_socket(server: socket.socket) -> None:
    callers = _callers(server)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        assert not callers.is_app(HERE, port)
        _be_the_app(callers)
        assert callers.is_app(HERE, port)
        assert not callers.is_app(HERE, 1)
        assert not callers.is_app("127.0.0.2", port)
    assert not callers.is_app(HERE, port)


async def test_the_app_itself_and_nobody_at_all(server: socket.socket) -> None:
    assert await _callers(server).problem(HERE, 1) == UNKNOWN
    callers = _callers(server, started_by_app=True)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        _be_the_app(callers)
        # As on a macOS that doesn't show the connections of the app. Then the token alone counts.
        # Windows shows them to everybody.
        assert await callers.problem(HERE, 1) == (UNKNOWN if sys.platform == "win32" else None)
        assert await callers.problem(HERE, port) is None
    assert await callers.problem(HERE, port) == UNKNOWN
    assert await callers.problem(HERE, 1) == UNKNOWN


async def test_the_same_ports_between_other_addresses(server: socket.socket) -> None:
    """A program may take a port that the app has too, on another address of this Mac, and call from there."""
    callers = _callers(server)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        _be_the_app(callers)
        assert await callers.problem(HERE, port) is None
        assert await callers.problem("192.168.1.8", port) == UNKNOWN
    with socket.create_server(("::1", 0), family=socket.AF_INET6) as other:
        with socket.create_connection(other.getsockname()[:2]) as here:
            assert not callers._mac.holds(os.getpid(), here.getsockname()[1], other.getsockname()[1])


async def test_other_programs_of_the_person(server: socket.socket) -> None:
    """The helper is the child here, and this process calls it. So does a program that the helper has started."""
    script = (
        "import asyncio, socket, subprocess, sys\n"
        "from hypergravity_server.callers import Callers\n"
        "server = socket.create_server(('127.0.0.1', 0)); port = server.getsockname()[1]\n"
        "callers = Callers.when_possible(port, started_by_app=False); print(port, flush=True)\n"
        "first = server.accept(); print(asyncio.run(callers.problem(*first[1])), flush=True)\n"
        f"child = subprocess.Popen([sys.executable, '-c', {CALL!r}, str(port)])\n"
        "second = server.accept(); print(asyncio.run(callers.problem(*second[1])), flush=True); child.kill()\n"
    )
    helper = subprocess.Popen([sys.executable, "-X", "utf8", "-c", script], stdout=subprocess.PIPE, encoding="utf-8")
    assert helper.stdout is not None
    try:
        with socket.create_connection(("127.0.0.1", int(helper.stdout.readline()))):
            assert helper.stdout.readline() == "None\n"
            assert helper.stdout.readline() == f"{FROM_AN_AGENT}\n"
    finally:
        helper.kill()
        helper.wait()
        helper.stdout.close()


APP_HELPER = f"""
import asyncio, os, socket, subprocess, sys, time
from hypergravity_server import platform
from hypergravity_server.callers import Callers
server = socket.create_server(('127.0.0.1', 0)); port = server.getsockname()[1]
callers = Callers.when_possible(port, started_by_app=True, supervisor_pid=int(sys.argv[1]))
if len(sys.argv) > 2:
    platform.win_callers.query_pid_image_path = lambda pid: sys.argv[2]
print(port, flush=True)
def answer():
    there, address = server.accept()
    print(asyncio.run(callers.problem(*address)), flush=True)
    there.close()
for line in sys.stdin:
    if line.strip() == 'child':
        subprocess.Popen([sys.executable, '-c', {CALL!r}, str(port)])
    elif line.strip() == 'left':
        leave = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]], creationflags=0x208)"
        subprocess.run([sys.executable, '-c', leave, {("import time; time.sleep(1); " + CALL)!r}, str(port)], check=True)
    answer()
"""


@pytest.mark.skipif(sys.platform != "win32", reason="The Mac asks for the coalition, Linux for the control group")
def test_an_app_on_windows_lets_in_other_programs_of_the_person() -> None:
    """This process is the app here. What it starts next to the helper is like `hyg` in a terminal."""

    def helper(*extra: str) -> tuple[subprocess.Popen[str], int]:
        program = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", APP_HELPER, str(os.getpid()), *extra],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
        )  # fmt: skip
        assert program.stdout is not None
        return program, int(program.stdout.readline())

    def ask(program: subprocess.Popen[str], what: str) -> str:
        assert program.stdin is not None and program.stdout is not None
        program.stdin.write(f"{what}\n")
        program.stdin.flush()
        return program.stdout.readline().strip()

    started = []
    try:
        first, port = helper()
        started.append(first)
        with socket.create_connection((HERE, port)):
            assert ask(first, "app") == "None"
        started.append(subprocess.Popen([sys.executable, "-c", CALL, str(port)]))
        assert ask(first, "person") == "None"
        assert ask(first, "child") == FROM_AN_AGENT
        # Its parent has gone by the time it calls, and it has a console and a group of its own.
        assert ask(first, "left") == FROM_AN_AGENT
        # A page in one of the windows of the app, such as a preview of what an agent has made.
        second, port = helper(r"C:\Program Files (x86)\Microsoft\EdgeWebView\msedgewebview2.exe")
        started.append(second)
        started.append(subprocess.Popen([sys.executable, "-c", CALL, str(port)]))
        assert ask(second, "page") == FROM_AN_AGENT
    finally:
        for program in started:
            platform.kill_process_tree(program.pid)
            program.wait()
            for pipe in (program.stdin, program.stdout):
                if pipe is not None:
                    pipe.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has jobs")
async def test_without_a_job_only_the_app_is_let_in(server: socket.socket, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.platform import win_callers

    monkeypatch.setattr(win_callers, "_kept_together", lambda: None)
    callers = _callers(server, started_by_app=True)
    program = subprocess.Popen([sys.executable, "-c", CALL, str(server.getsockname()[1])])
    try:
        there, (_, port) = await asyncio.to_thread(server.accept)
        with there:
            assert await callers.problem(HERE, port) == FROM_AN_AGENT
    finally:
        platform.kill_process_tree(program.pid)
        program.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no ps, and tells the parents of all programs at once")
def test_the_parents_of_everybody_are_known(server: socket.socket) -> None:
    """Between Terminal and a shell is `login`, which belongs to root."""
    mac, seen = _callers(server)._mac, 0
    told = subprocess.run(["ps", "-axo", "pid=,ppid=,uid="], capture_output=True, text=True, check=True).stdout
    for pid, parent, uid in (map(int, line.split()) for line in told.splitlines()):
        if uid == 0 and (found := mac.parent(pid)) is not None:
            assert found == parent
            seen += 1
    assert seen > 10


async def test_it_takes_no_time_that_somebody_would_notice(server: socket.socket) -> None:
    callers = _callers(server)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        best = 1.0
        for _ in range(20):
            began = time.perf_counter()
            callers._known = []
            callers._look(port)
            best = min(best, time.perf_counter() - began)
        print(f"MEASURED {best * 1000:.1f} ms to find a program among all")
        assert best < 0.1


def test_what_linux_keeps_about_programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As its files look: 40 is a terminal, 41 an app that the desktop has started, and 42 comes from that app."""
    links = {}
    for pid, name, parent, group in ((40, "bash", 4, "vte-1"), (41, "Hyper) (g 7", 4, "app-1"), (42, "python3", 41, "app-1"), (4, "systemd", 1, "init")):
        folder = tmp_path / str(pid)
        (folder / "fd").mkdir(parents=True)
        (folder / "stat").write_text(f"{pid} ({name}) S {parent} {pid} 0 0 -1\n")
        (folder / "cgroup").write_text(f"0::/user.slice/{group}.scope\n")
        (folder / "fd" / "3").touch()
        links[str(folder / "fd" / "3")] = f"socket:[{pid}00]"
    (tmp_path / "self" / "net").mkdir(parents=True)
    (tmp_path / "self" / "stat").touch()
    head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    rest = "00000000:00000000 00:00000000 00000000  1000        0"
    (tmp_path / "self" / "net" / "tcp").write_text(
        f"{head}   0: 0100007F:1F90 00000000:0000 0A {rest} 4000 1\n"
        f"   1: 0100007F:C001 0100007F:1F90 01 {rest} 4100 1\n"
        f"   2: 0100007F:C003 0100007F:1F90 06 {rest} 4000 1\n"
        f"   3: 0801A8C0:C004 0801A8C0:1F90 01 {rest} 4000 1\n"
    )
    (tmp_path / "self" / "net" / "tcp6").write_text(
        f"{head}   0: 0000000000000000FFFF00000100007F:C002 0000000000000000FFFF00000100007F:1F90 01 {rest} 4200 1\n"
    )
    monkeypatch.setattr(os, "readlink", lambda place: links[str(Path(place))])
    linux = _Linux(tmp_path.as_posix())
    assert linux.programs() == [42, 41, 40, 4]
    assert [linux.parent(pid) for pid in (41, 42, 43)] == [4, 41, None]
    assert linux.is_apart(41) and not linux.is_apart(42) and not linux.is_apart(43)
    assert linux.coalition(42) == linux.coalition(41) != linux.coalition(40)
    assert linux.holds(41, 0xC001, 8080) and not linux.holds(42, 0xC001, 8080)
    assert linux.holds(42, 0xC002, 8080) and not linux.holds(41, 0xC002, 8080)
    # Not one that is over, and not between other addresses.
    assert not linux.holds(40, 0xC003, 8080) and not linux.holds(40, 0xC004, 8080)
