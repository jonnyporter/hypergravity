"""Who calls from this Mac: the person's programs, or something an agent has started."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator

import pytest

from hypergravity_server.callers import FROM_AN_AGENT, UNKNOWN, Callers, _Mac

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
    program = subprocess.Popen(command, start_new_session=True)
    try:
        there, (_, port) = await asyncio.to_thread(server.accept)
        with there:
            return await _callers(server).problem(HERE, port)
    finally:
        os.killpg(program.pid, signal.SIGKILL)
        program.wait()


@pytest.mark.parametrize("command", [
    (sys.executable, "-c", CALL),
    ("/bin/sh", "-c", f'"{sys.executable}" -c "{CALL}" $1; true', "sh"),
], ids=["child", "grandchild"])
async def test_what_the_helper_has_started_is_sent_away(server: socket.socket, command: tuple[str, ...]) -> None:
    assert await _problem_with(server, *command, str(server.getsockname()[1])) == FROM_AN_AGENT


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


def test_screen_decisions_require_the_apps_own_loopback_socket(server: socket.socket) -> None:
    callers = _callers(server)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        assert not callers.is_app(HERE, port)
        callers._app = os.getpid()
        assert callers.is_app(HERE, port)
        assert not callers.is_app(HERE, 1)
        assert not callers.is_app("127.0.0.2", port)
    assert not callers.is_app(HERE, port)


async def test_the_app_itself_and_nobody_at_all(server: socket.socket) -> None:
    assert await _callers(server).problem(HERE, 1) == UNKNOWN
    callers = _callers(server, started_by_app=True)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        callers._app = os.getpid()
        # As on a macOS that doesn't show the connections of the app. Then the token alone counts.
        assert await callers.problem(HERE, 1) is None
        assert await callers.problem(HERE, port) is None
    assert await callers.problem(HERE, port) == UNKNOWN
    assert await callers.problem(HERE, 1) == UNKNOWN


async def test_the_same_ports_between_other_addresses(server: socket.socket) -> None:
    """A program may take a port that the app has too, on another address of this Mac, and call from there."""
    callers = _callers(server)
    with socket.create_connection(server.getsockname()) as here:
        port = here.getsockname()[1]
        callers._app = os.getpid()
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
    helper = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    assert helper.stdout is not None
    try:
        with socket.create_connection(("127.0.0.1", int(helper.stdout.readline()))):
            assert helper.stdout.readline() == "None\n"
            assert helper.stdout.readline() == f"{FROM_AN_AGENT}\n"
    finally:
        helper.kill()
        helper.wait()
        helper.stdout.close()


def test_the_parents_of_everybody_are_known(server: socket.socket) -> None:
    """Between Terminal and a shell is `login`, which belongs to root."""
    mac, seen = _callers(server)._mac, 0
    told = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,uid="], capture_output=True, text=True, check=True).stdout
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
