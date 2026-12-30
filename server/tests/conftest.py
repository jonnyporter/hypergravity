"""What holds for every test."""

from __future__ import annotations

import asyncio
import faulthandler
import secrets
import shutil
import signal
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from _pytest.faulthandler import fault_handler_stderr_fd_key
from starlette.testclient import TestClient

try:
    import uvloop
except ImportError:
    uvloop = None  # type: ignore[assignment]

# Every test calls from this Mac, as the app does: the key of the Mac counts from nowhere else. One that plays a stranger gives an address.
_USUAL = TestClient.__init__.__defaults__
assert _USUAL and _USUAL[-1] == ("testclient", 50000)
TestClient.__init__.__defaults__ = (*_USUAL[:-1], ("127.0.0.1", 50000))

if sys.platform != "darwin":
    # Before anything of ours is imported, which may look for the home folder right away.
    from support import own_home

    own_home.move_in()

if sys.platform == "win32":
    from support import on_windows

    on_windows.prepare()

# These work with sockets themselves, so they run on the loop that the real helper has.
_ON_THE_REAL_LOOP = {"test_attacks", "test_before", "test_channel", "test_relay"}


class DiskUsage(NamedTuple):
    total: int
    used: int
    free: int


@pytest.fixture(autouse=True)
def roomy_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    # Tests of a full disk supply their own reading.
    usage = DiskUsage(512 << 30, 256 << 30, 256 << 30)

    def reading(path: str | Path) -> DiskUsage:
        Path(path).stat()
        return usage

    monkeypatch.setattr(shutil, "disk_usage", reading)


# One that waits for something that never comes would hold up all the others.
_LONGEST_SECONDS = 180
# What a stuck test leaves behind can hang as well while it is put away, and there an exception helps nobody.
_LONGEST_CLEANING = 90
# Without that alarm the run ends at the first test that takes too long. Starting programs takes many times longer on Windows, so a
# test of whole sessions needs minutes there while the computer has other work.
_LONGEST_WITHOUT_ALARM = 900


def _end_the_run_soon(item: pytest.Item, seconds: int = _LONGEST_CLEANING) -> None:
    """Ends the whole run after that time, and says where every thread stands."""
    faulthandler.dump_traceback_later(seconds, exit=True, file=item.config.stash[fault_handler_stderr_fd_key])


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    if not hasattr(signal, "SIGALRM"):
        _end_the_run_soon(item, _LONGEST_WITHOUT_ALARM)
        try:
            return (yield)
        finally:
            faulthandler.cancel_dump_traceback_later()

    def too_long(*_: object) -> None:
        _end_the_run_soon(item)  # The test may be inside of a `with` that never ends either.
        raise TimeoutError(f"{item.name} was not done after {_LONGEST_SECONDS} seconds")

    before = signal.signal(signal.SIGALRM, too_long)
    signal.alarm(_LONGEST_SECONDS)
    try:
        return (yield)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, before)
        faulthandler.cancel_dump_traceback_later()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item) -> Iterator[None]:
    _end_the_run_soon(item, _LONGEST_CLEANING if hasattr(signal, "SIGALRM") else 3 * _LONGEST_CLEANING)
    try:
        return (yield)
    finally:
        faulthandler.cancel_dump_traceback_later()


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> dict[str, Callable[[], asyncio.AbstractEventLoop]]:
    if uvloop is not None and item.path.stem in _ON_THE_REAL_LOOP:
        return {"uvloop": uvloop.new_event_loop}
    return {"asyncio": asyncio.new_event_loop}


@pytest.fixture(autouse=True)
def _on_its_own(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test writes next to the database and the settings of a person, or into the Trash. The engine is only there for the tests that
    ask for it, so all others are quick and also show that everything goes on without it."""
    if sys.platform != "darwin":
        own_home.check()
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(home / "test.db"))
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(home / "config.json"))
    (home / "Trash").mkdir()
    monkeypatch.setenv("HYPERGRAVITY_TRASH", str(home / "Trash"))
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    if request.path.stem != "test_perigee_hip":
        # Models of the person take many gigabytes of memory, and no other test may wake them by chance.
        monkeypatch.setenv("HYPERGRAVITY_RUNTIME", str(home / "no-runtime"))
    monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", secrets.token_hex(32))
    if sys.platform == "win32":
        monkeypatch.setenv("HYPERGRAVITY_CONFIG_PLAINTEXT", "1")


@pytest.fixture(autouse=True)
def _secret_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resetting one test's secret sources must not remove another test's MCP protection."""
    from hypergravity_server import host_keys
    from hypergravity_server.files import net
    from hypergravity_server.files.hiding import Values

    # HostKeys keeps old values for the lifetime of a helper. A later test
    # starts a new helper and must not inherit another fixture's tracker token.
    monkeypatch.setattr(host_keys, "VALUES", Values())
    monkeypatch.setattr(net, "_GLOBAL_SOURCES", net._GLOBAL_SOURCES.copy())
    monkeypatch.setattr(net, "_GLOBAL_VALUES", net.get_global_values())


@pytest.fixture(autouse=True, scope="module")
def _mlx_as_it_was() -> Iterator[None]:
    """Some files test MLX on the processor. The next file finds it as if it was the first, or its tests for the graphics
    chip would fail, or be left out without anybody noticing."""
    mx = sys.modules.get("mlx.core")
    before = mx.default_device() if mx else None
    yield
    if mx:
        mx.set_default_device(before)
        mx.clear_cache()


@pytest.fixture(autouse=True)
def _without_the_models_of_this_mac(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """What a test says doesn't depend on the models somebody has downloaded. A test that wants some gives a home of its own."""
    from hypergravity_server.localmodels import fit
    from hypergravity_server.localmodels.library import Library

    # Nor on what else fills its memory just now.
    monkeypatch.setattr(fit, "is_memory_critical", lambda: False)

    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    real = Library.__init__

    def on_its_own(self: Library, folder: Path, **chosen: Any) -> None:
        if chosen.get("home") is None:
            chosen |= {"home": tmp_path_factory.mktemp("nobody"), "env": chosen.get("env") or {}, "use_spotlight": False}
        real(self, folder, **chosen)

    monkeypatch.setattr(Library, "__init__", on_its_own)


@pytest.fixture(autouse=True)
def _without_the_agents_of_this_mac(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Somebody works with them. No test finds or starts one, or opens a page in the browser."""
    from hypergravity_server.agents import programs

    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", str(tmp_path / "programs"))
    # Use the test runner's PATH. A login shell can put the system Git shim
    # first and leave it cached for every later test, even after HOME changes.
    # The shell discovery tests explicitly forget this value.
    monkeypatch.setattr(programs, "_login_path", "")
    monkeypatch.setattr(programs, "_login_path_lock", asyncio.Lock())


@pytest.fixture(autouse=True)
def _check_lock_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail at the wait that closes a cycle, while both stacks are still available."""
    acquire, release = asyncio.Lock.acquire, asyncio.Lock.release
    owners: dict[asyncio.Lock, asyncio.Task[object]] = {}
    waiting: dict[asyncio.Task[object], asyncio.Lock] = {}

    async def checked(lock: asyncio.Lock) -> bool:
        task = asyncio.current_task()
        if task is None:
            return await acquire(lock)
        owner = owners.get(lock)
        while owner is not None:
            if owner is task:
                raise AssertionError(f"Lock cycle involving {task.get_name()} on {lock}")
            other = waiting.get(owner)
            if other is None:
                break
            owner = owners.get(other)
        waiting[task] = lock
        try:
            result = await acquire(lock)
            owners[lock] = task
            return result
        finally:
            waiting.pop(task, None)

    def released(lock: asyncio.Lock) -> None:
        owners.pop(lock, None)
        release(lock)

    monkeypatch.setattr(asyncio.Lock, "acquire", checked)
    monkeypatch.setattr(asyncio.Lock, "release", released)
