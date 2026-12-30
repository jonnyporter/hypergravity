"""`hyg` in a terminal of its own, with a real helper and the fake model server."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import select
import shlex
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest
from support.programs import python_program, script_program
from support.shell import HELPER, ConsoleTerminal, needed, path_with, with_somebody
from test_agents import put_stand_in

from hypergravity_server import platform, tools, words as texts
from hypergravity_server.config import read_saved_config
from hypergravity_server.engine import find_engine
from hypergravity_server.hyg import words, work
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import (
    Desk as HygDesk,
    _spare_the_work,
    choose_worker,
    find_download,
    find_session,
    in_folder,
    with_piped,
)
from hypergravity_server.hyg.mac import APP_ID, HygProblem, Mac
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.lifecycle import lock_guard_path_for

if sys.platform != "win32":
    import pty

SUPPORT = Path(__file__).parent / "support"
ENGINE = find_engine()
# Use the test interpreter for fake_lms.py and the same Git as the test repositories.
TEST_PATH = path_with(Path(sys.executable).parent)
IS_WINDOWS = sys.platform == "win32"
_CODES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def until(true: Callable[[], Any], seconds: float = 60) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := true():
            return found
        time.sleep(0.03)
    raise AssertionError("Timed out")


def git(folder: Path, *args: str) -> str:
    who = ["-c", "user.name=Sam", "-c", "user.email=sam@example.com"]
    return subprocess.run(["git", *who, *args], cwd=folder, check=True, capture_output=True, text=True).stdout


# Runs a script, and is gone as soon as nobody holds its input any more, also when the tests are cut off.
ENDS_WITH_THE_TEST = """
import os, runpy, sys, threading
threading.Thread(target=lambda: (sys.stdin.buffer.read(), os._exit(0)), daemon=True).start()
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class Home:
    """A Mac of its own: settings, a helper, models, and a folder under Git."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.port, self.model_port = free_port(), free_port()
        self.state = root / "models.json"
        self.env = {
            **needed(root),
            "PATH": TEST_PATH,
            "SHELL": "/bin/false",
            "HOME": str(root),
            "TMPDIR": str(root),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
            "HYPERGRAVITY_CONFIG": str(root / "config.json"),
            "HYPERGRAVITY_DB": str(root / "helper.db"),
            "HYPERGRAVITY_AGENTS_IN": str(root / "programs"),
            "HYPERGRAVITY_ENGINES": str(root / "no-engines"),
            "HYPERGRAVITY_LMS_BIN": str(python_program(root / "fake_lms", SUPPORT / "fake_lms.py") if IS_WINDOWS else SUPPORT / "fake_lms.py"),
            "FAKE_LMS_STATE": str(self.state),
            "HYPERGRAVITY_HOST": "127.0.0.1",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
            "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_LM_STUDIO_URL": f"http://127.0.0.1:{self.model_port}",
            "GIT_AUTHOR_NAME": "Sam",
            "GIT_AUTHOR_EMAIL": "sam@example.com",
            "GIT_COMMITTER_NAME": "Sam",
            "GIT_COMMITTER_EMAIL": "sam@example.com",
        }
        # Keep the runner's private macOS temporary directory for the Git engine.
        if suffix := os.environ.get("DIRHELPER_USER_DIR_SUFFIX"):
            self.env["DIRHELPER_USER_DIR_SUFFIX"] = suffix
        if ENGINE is not None:
            self.env["HYPERGRAVITY_ENGINE"] = str(ENGINE)
        fake = [str(SUPPORT / "fake_lmstudio.py"), "--port", str(self.model_port), "--state", str(self.state), "--delay", "0.002"]
        self._running = [
            subprocess.Popen(
                [sys.executable, "-c", ENDS_WITH_THE_TEST, *fake], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ),
            subprocess.Popen(
                [*HELPER, "--port", str(self.port)],
                env=self.env, cwd=root, stdin=subprocess.PIPE, stdout=(root / "helper.log").open("wb"), stderr=subprocess.STDOUT,
            ),
        ]
        until(lambda: self._answers(self.port, "/health") and self._answers(self.model_port, "/v1/models"))
        self.token = read_saved_config(root / "config.json")["token"]

    @staticmethod
    def _answers(port: int, path: str) -> bool:
        try:
            return httpx.get(f"http://127.0.0.1:{port}{path}", timeout=1).status_code == 200
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        for process in self._running:
            process.terminate()
            process.wait(10)

    def folder(self, name: str) -> Path:
        folder = self.root / name
        folder.mkdir()
        git(folder, "init", "-q", "-b", "main")
        (folder / "days.py").write_text('def day_of(row):\n    day = row["date"]\n    return day\n')
        git(folder, "add", ".")
        git(folder, "commit", "-qm", "Start")
        return folder

    def api(self, method: str, path: str, **more: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        return httpx.request(method, f"http://127.0.0.1:{self.port}{path}", headers=headers, timeout=60, **more).json()

    def last(self) -> dict[str, Any]:
        return max(self.api("GET", "/api/sessions")["sessions"], key=lambda s: s["created_at"])

    def hyg(self, folder: Path, *args: str, given: str | None = None) -> subprocess.CompletedProcess[str]:
        """Without a terminal, as a script would start it."""
        # Wait for the command to exit. The suite watchdog bounds the whole test.
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *args], env=self.env, cwd=folder, text=True,
            input=given, stdin=None if given is not None else subprocess.DEVNULL, capture_output=True, start_new_session=True,
        )

    def terminal(self, folder: Path, *args: str) -> Terminal:
        return Terminal([sys.executable, "-m", "hypergravity_server.hyg", *args], self.env, folder)


class Terminal:
    def __init__(self, argv: list[str], env: dict[str, str], folder: Path) -> None:
        self.pid, self._handle = pty.fork()
        if self.pid == 0:
            # Tests that run in the background of a script are told to ignore Ctrl-C.
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            os.chdir(folder)
            os.execve(argv[0], argv, env)
        self.raw = ""
        self.seen = 0

    @property
    def text(self) -> str:
        return _CODES.sub("", self.raw).replace("\r\n", "\n")

    def _read(self, wait: float) -> bool:
        if not select.select([self._handle], [], [], wait)[0]:
            return True
        try:
            data = os.read(self._handle, 65536)
        except OSError:
            return False
        self.raw += data.decode("utf-8", "replace")
        return bool(data)

    def sees(self, words: str, seconds: float = 15) -> str:
        """Waits for words that came after the last ones it waited for."""
        end = time.monotonic() + seconds
        while words not in self.text[self.seen :]:
            if time.monotonic() > end or not self._read(0.1):
                raise AssertionError(f"{words!r} did not come up in:\n{self.text[self.seen :]}")
        self.seen = self.text.index(words, self.seen) + len(words)
        return self.text

    def look(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0 and self._read(left):
            pass

    def press(self, key: str) -> None:
        self.look(0.75)  # A key in the first moment does not count.
        self.type(key)

    def type(self, text: str) -> None:
        os.write(self._handle, text.encode())

    def ends(self, seconds: float = 15) -> int:
        end = time.monotonic() + seconds
        while time.monotonic() < end and self._read(0.05):
            pass
        for _ in range(100):
            pid, code = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                os.close(self._handle)
                return os.waitstatus_to_exitcode(code)
            time.sleep(0.05)
        os.kill(self.pid, signal.SIGKILL)
        os.close(self._handle)  # Its end waits until what it wrote is read, or cannot be any more.
        os.waitpid(self.pid, 0)
        raise AssertionError(f"Still running:\n{self.text}")


if IS_WINDOWS:
    Terminal = ConsoleTerminal  # type: ignore[misc,assignment]


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Home]:
    made = Home(tmp_path_factory.mktemp("home").resolve())
    yield made
    made.close()


# ---------------------------------------------------------------- the whole way


def test_side_answer_stays_out_of_session(home: Home) -> None:
    folder = home.folder("side")
    assert home.hyg(folder, "cobalt").returncode == 0
    path = f"/api/sessions/{home.last()['id']}"
    before = home.api("GET", path)["messages"]
    answer = home.hyg(folder, "side", "which color?")
    assert answer.returncode == 0, answer.stderr
    assert "cobalt" in answer.stdout and "which color?" in answer.stdout
    assert before == home.api("GET", path)["messages"]


def test_the_answer_alone_goes_to_the_output(home: Home) -> None:
    done = home.hyg(home.folder("answer"), "what is this")
    assert done.returncode == 0, done.stderr
    assert done.stdout == "You wrote: what is this\n"
    assert "Muse Glimmer 1.5 30B. Auto: works on its own with automatic review" in done.stderr
    assert "Done" in done.stderr
    assert "\x1b" not in done.stdout + done.stderr


def test_what_is_piped_in_goes_along(home: Home) -> None:
    done = home.hyg(home.folder("piped"), "look", given="one\ntwo\n")
    assert done.returncode == 0, done.stderr
    said = home.api("GET", f"/api/sessions/{home.last()['id']}")["messages"][0]["content"]
    assert said == "look\n\n```\none\ntwo\n```"


def test_approve_a_change_with_a_key(home: Home) -> None:
    folder = home.folder("change")
    there = home.terminal(folder, "--mode", "agent", "[edit days.py]")
    there.sees("Read target file")
    there.sees("Edit days.py?")
    there.sees('+    day = row.get("date")')
    there.sees("y yes  n no  r no, say why  a allow all file changes in this session")
    there.press("y")
    there.sees("Changed days.py +1 -1")
    there.sees("Updated days.py")
    there.sees("Uncommitted changes in 1 file, +1 -1. View them with hyg diff")
    assert there.ends() == 0
    assert 'row.get("date")' in (folder / "days.py").read_text()

    shown = home.hyg(folder, "diff").stdout
    assert shown.splitlines()[0] == "days.py  +1 -1"
    assert '-    day = row["date"]' in shown
    assert home.hyg(folder, "diff", "--names").stdout == "days.py  +1 -1\n"
    declined = home.hyg(folder, "commit", "-m", "Rows without a date")
    assert declined.returncode == 3 and "--yes" in declined.stderr
    assert len(declined.stderr.splitlines()) == 1
    made = home.hyg(folder, "commit", "--yes", "-m", "Rows without a date")
    assert made.stdout == "Committed: Rows without a date\n", made.stderr
    assert git(folder, "log", "-1", "--format=%s").strip() == "Rows without a date"
    assert home.hyg(folder, "commit", "--yes").returncode == 1


def test_say_no_to_a_command(home: Home) -> None:
    folder = home.folder("refuse")
    there = home.terminal(folder, "--mode", "agent", "[run touch made.txt]")
    there.sees("Run this command?")
    there.sees("touch made.txt")
    there.press("a")  # Not offered for commands.
    there.press("n")
    there.sees("Denied `touch made.txt`")
    assert there.ends() == 0
    assert not (folder / "made.txt").exists()


def test_say_no_and_why(home: Home) -> None:
    folder = home.folder("reason")
    there = home.terminal(folder, "--mode", "agent", "[run touch made.txt]")
    there.sees("Run this command?")
    there.press("r")
    there.sees("What should the agent do instead?")
    there.type("\r")
    there.sees("y yes  n no")
    there.press("r")
    there.sees("What should the agent do instead?")
    there.type("[run echo better]\r")
    there.sees("Run this command?")
    there.sees("echo better")
    there.press("y")
    assert there.ends() == 0
    assert not (folder / "made.txt").exists()


def test_a_key_that_came_too_early_does_not_count(home: Home) -> None:
    folder = home.folder("early")
    there = home.terminal(folder, "--mode", "agent", "[run touch made.txt]")
    there.sees("Run this command?")
    there.type("y")
    there.look(1)
    assert not (folder / "made.txt").exists()
    there.type("yy")  # Two at once were not one key.
    there.look(0.3)
    assert not (folder / "made.txt").exists()
    there.type("y")
    there.sees("Ran touch made.txt")
    assert there.ends() == 0
    assert (folder / "made.txt").exists()


@pytest.mark.parametrize("word", ["confirm", "agent"])
def test_the_third_stop_is_confirm_and_its_old_word_still_works(home: Home, word: str) -> None:
    repo = home.folder(f"Confirm {word}")
    done = home.hyg(repo, "--mode", word, "hello")
    assert done.returncode == 0, done.stderr
    assert "Confirm: asks before editing files or running commands" in done.stderr
    assert home.last()["agent_mode"] == "agent"
    assert home.hyg(repo, "mode", "ask").returncode == 0
    assert home.hyg(repo, "mode", word).returncode == 0
    assert home.last()["agent_mode"] == "agent"
    refused = home.hyg(repo, "--mode", "careful", "hello")
    assert refused.returncode != 0
    assert "confirm" in refused.stderr and "agent" not in refused.stderr


def test_help_starts_with_ten_commands(capsys: pytest.CaptureFixture[str]) -> None:
    from hypergravity_server.hyg.__main__ import HELP, main

    for flag in ("help", "-h", "--help"):
        assert main([flag]) == 0
        first = capsys.readouterr().out
        assert len([line for line in first.splitlines() if line.startswith("  hyg ")]) == 10
        assert "hyg help all" in first and "hyg ls" in first
        assert "hyg doc info" not in first
    assert main(["help", "all"]) == 0
    assert capsys.readouterr().out == HELP


def test_auto_explains_automatic_review(home: Home) -> None:
    repo = home.folder("Auto")
    help_text = home.hyg(repo, "--help")
    assert help_text.returncode == 0
    assert "ask, plan, confirm, auto or bypass" in help_text.stdout
    done = home.hyg(repo, "--mode", "auto", "hello")
    assert done.returncode == 0
    assert "Auto: works on its own with automatic review" in done.stderr


def test_saved_bypass_is_only_for_new_sessions_on_this_mac(home: Home) -> None:
    import plistlib

    folder = home.folder("saved-bypass")
    path = home.root / "Library/Preferences/net.oovra.hypergravity.mac.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    server = home.api("GET", "/api/status")["server_id"]
    try:
        path.write_bytes(plistlib.dumps({"BypassDefault": "another", "LastMode": "plan"}))
        assert home.hyg(folder, "hello").returncode == 0
        assert home.last()["agent_mode"] == "plan"
        path.write_bytes(plistlib.dumps({"BypassDefault": server}))
        assert home.hyg(folder, "hello", given="yes\n").returncode != 0
        start = home.terminal(folder, "hello")
        start.sees("Bypass: works without asking")
        assert start.ends() == 0 and "Type yes" not in start.text
        assert home.last()["bypass"]
        assert home.hyg(folder, "--mode", "auto", "hello").returncode == 0
        assert not home.last()["bypass"]
        explicit = home.terminal(folder, "mode", "bypass")
        explicit.sees("Type yes")
        explicit.press("no\r")
        assert explicit.ends() != 0 and not home.last()["bypass"]
    finally:
        path.unlink(missing_ok=True)


def test_bypass_requires_a_terminal_and_a_written_yes(home: Home) -> None:
    folder = home.folder("Bypass")
    before = home.api("GET", "/api/sessions")["sessions"]
    refused = home.hyg(folder, "--mode", "bypass", "hello", given="yes\n")
    assert refused.returncode and "terminal" in refused.stderr
    assert home.api("GET", "/api/sessions")["sessions"] == before

    declined = home.terminal(folder, "--mode", "bypass", "hello")
    declined.sees("Type yes")
    declined.press("y\r")
    assert declined.ends() != 0
    assert home.api("GET", "/api/sessions")["sessions"] == before

    start = home.terminal(folder, "--mode", "bypass", "hello")
    start.sees(str(folder.resolve()))
    start.sees("Type yes")
    start.press("yes\r")
    start.sees("Bypass: works without asking")
    assert start.ends() == 0
    assert start.text.count("Type yes") == 1
    session = home.last()
    assert session["agent_mode"] == "auto" and session["bypass"]
    path = f"/api/sessions/{session['id']}"
    assert home.hyg(folder, "mode", "auto").returncode == 0
    assert not home.api("GET", path)["session"]["bypass"]
    for flags in ([], ["--yes"]):
        refused = home.hyg(folder, "mode", "bypass", *flags, given="yes\n")
        assert refused.returncode and "terminal" in refused.stderr
        assert not home.api("GET", path)["session"]["bypass"]
    change = home.terminal(folder, "mode", "bypass")
    change.sees("Type yes")
    change.press("yes\r")
    assert change.ends() == 0
    assert change.text.count("Type yes") == 1
    assert home.api("GET", path)["session"]["bypass"]
    assert home.hyg(folder, "mode", "plan", session["id"]).returncode == 0
    assert home.api("GET", path)["session"]["agent_mode"] == "plan"
    assert not home.api("GET", path)["session"]["bypass"]


@pytest.mark.parametrize("mode", ["auto", "bypass"])
def test_mode_resumes_waiting_edit(home: Home, mode: str) -> None:
    folder = home.folder(f"pending-{mode}")
    work = home.terminal(folder, "--mode", "agent", "[edit days.py]")
    work.sees("Edit days.py?")
    session = home.last()
    switch = home.terminal(folder, "mode", mode)
    if mode == "bypass":
        switch.sees("Type yes")
        switch.press("yes\r")
    assert switch.ends() == 0
    work.sees("Changed days.py")
    assert work.ends() == 0
    assert 'row.get("date")' in (folder / "days.py").read_text()
    assert not home.api("GET", f"/api/sessions/{session['id']}")["pending_approvals"]


def test_a_command_cannot_hide_behind_escape_codes(home: Home) -> None:
    state = json.loads(home.state.read_text())
    command = "echo safe\u202e\x1b[2K\x1b[1Atouch bad.txt"
    state["scripts"] = {"hide it": [{"tools": [{"name": "run_command", "arguments": {"command": command}}]}]}
    home.state.write_text(json.dumps(state))
    there = home.terminal(home.folder("hidden"), "--mode", "agent", "hide it")
    there.sees("echo safe\\u202e\\u001b[2K\\u001b[1Atouch bad.txt")
    there.press("n")
    assert there.ends() == 0


def test_an_answer_from_the_phone_ends_the_question(home: Home) -> None:
    folder = home.folder("phone")
    # Inside another macOS sandbox the helper must refuse shell commands.
    can_run = sys.platform != "darwin" or tools._probe_sandbox_exec()
    there = home.terminal(folder, "--mode", "agent", "[edit days.py]")
    there.sees("Edit days.py?")
    waiting = home.api("GET", f"/api/sessions/{home.last()['id']}")["pending_approvals"][0]
    home.api("POST", f"/api/approvals/{waiting['id']}", json={"decision": "approve"})
    there.sees("Answered on another device.")
    there.sees("Changed days.py +1 -1")
    assert there.ends() == 0
    assert 'row.get("date")' in (folder / "days.py").read_text()

    there = home.terminal(folder, "--mode", "agent", "[run touch made.txt]")
    there.sees("Run this command?")
    waiting = home.api("GET", f"/api/sessions/{home.last()['id']}")["pending_approvals"][0]
    home.api("POST", f"/api/approvals/{waiting['id']}", json={"decision": "approve"})
    there.sees("Answered on another device.")
    there.sees("Ran touch made.txt" if can_run else "Didn’t run touch made.txt, not allowed")
    assert there.ends() == 0
    assert (folder / "made.txt").exists() == can_run

    # Also while the command still runs.
    there = home.terminal(folder, "--mode", "agent", "[run sleep 4]")
    there.sees("Run this command?")
    waiting = home.api("GET", f"/api/sessions/{home.last()['id']}")["pending_approvals"][0]
    home.api("POST", f"/api/approvals/{waiting['id']}", json={"decision": "approve"})
    there.sees("Answered on another device.", seconds=3)
    there.sees("Ran sleep 4" if can_run else "Didn’t run sleep 4, not allowed")
    assert there.ends() == 0


def test_a_stop_from_the_phone_is_no_answer(home: Home) -> None:
    folder = home.folder("phone-stops")
    there = home.terminal(folder, "--mode", "agent", "[run touch made.txt]")
    there.sees("Run this command?")
    assert home.hyg(folder, "stop").returncode == 0
    there.sees("touch made.txt, stopped")
    there.ends()
    assert "Answered on another device" not in there.text


async def test_names_everyone_whose_model_goes() -> None:
    for titles, expected in (
        (("Plums",), "“Plums” is using the loaded model and will stop. Continue?"),
        (("Plums", "Pears", "Figs"), "“Plums”, “Pears”, and “Figs” are using the loaded model and will stop. Continue?"),
    ):
        asked = []

        class Desk:
            async def sessions(self) -> list[dict[str, Any]]:
                return [{"title": title, "is_active": True, "agent_id": "local"} for title in titles]

            async def confirm(self, question: str) -> bool:
                asked.append(question)
                return False

        with pytest.raises(HygProblem):
            await _spare_the_work(Desk())  # type: ignore[arg-type]
        assert asked == [expected]


def test_answer_a_question_with_its_number(home: Home) -> None:
    there = home.terminal(home.folder("question"), "[ask]")
    there.sees("Which output format do you prefer?")
    there.sees("2 CSV")
    there.sees("then press Return.")
    there.type("2\n")
    there.sees("You answered: CSV.")
    assert there.ends() == 0


def test_ctrl_c_ends_the_work(home: Home) -> None:
    there = home.terminal(home.folder("stop"), "[run sleep 30]", "--mode", "auto")
    there.sees("Running sleep 30")
    there.type("\x03")
    there.sees("Stopped by you")
    assert there.ends() == 130
    assert not home.last()["is_active"]


def test_watching_only_looks_on(home: Home) -> None:
    folder = home.folder("watch")
    # The next `hyg` has to start while it still runs, which takes longer on Windows.
    seconds = 30 if IS_WINDOWS else 2
    left = home.hyg(folder, "-d", "--mode", "auto", f"[run sleep {seconds}]")
    assert left.returncode == 0, left.stderr
    session = home.last()
    assert left.stdout.strip() == session["id"][:4]
    there = home.terminal(folder, "watch")
    there.sees(f"sleep {seconds}")
    there.type("\x03")
    there.sees("Session keeps running")
    assert there.ends() == 0
    assert home.api("GET", f"/api/sessions/{session['id']}")["is_active"]
    again = home.terminal(folder, "watch", session["id"][:4])
    again.sees(f"Ran sleep {seconds}")
    again.sees("The command finished with exit code 0.")
    assert again.ends() == 0


def test_stop_from_somewhere_else(home: Home) -> None:
    folder = home.folder("elsewhere")
    assert home.hyg(folder, "stop").returncode == 1
    # A refused shell command can finish before the second terminal connects.
    message = "[run sleep 30]"
    if sys.platform == "darwin" and not tools._probe_sandbox_exec():
        message = "Wait for my reply"
        state = json.loads(home.state.read_text())
        state["scripts"] = {message: [{"wait": 30, "content": "Finished"}]}
        home.state.write_text(json.dumps(state))
    started = home.hyg(folder, "-d", "--mode", "auto", message)
    assert started.returncode == 0, started.stderr
    until(lambda: home.last()["is_active"])
    done = home.hyg(folder, "stop")
    assert done.stdout == f"Stopped {message}.\n", done.stderr
    assert not home.last()["is_active"]


def test_goes_on_in_the_same_session(home: Home) -> None:
    folder = home.folder("again")
    home.hyg(folder, "first")
    first = home.last()["id"]
    done = home.hyg(folder, "go", "second", "--mode", "plan")
    assert done.stdout == "You wrote: second\n", done.stderr
    session = home.api("GET", f"/api/sessions/{first}")
    assert session["session"]["agent_mode"] == "plan"
    assert [m["content"] for m in session["messages"] if m["role"] == "user"] == ["first", "second"]


def test_a_copy_of_its_own_and_back(home: Home) -> None:
    folder = home.folder("copied")
    done = home.hyg(folder, "--copy", "--edits", "[edit days.py]")
    assert done.returncode == 0, done.stderr
    assert "in its own copy" in done.stderr
    assert 'row["date"]' in (folder / "days.py").read_text()
    # The folder it came from finds the session, although the work is somewhere else.
    committed = home.hyg(folder, "commit", "-m", "In the copy")
    assert committed.returncode == 0, committed.stderr
    refused = home.hyg(folder, "merge")
    assert refused.returncode == 3, refused.stderr
    assert 'row["date"]' in (folder / "days.py").read_text()
    merged = home.hyg(folder, "merge", "--yes")
    assert merged.returncode == 0, merged.stderr
    assert merged.stdout.startswith("Merged 1 commit into main in "), merged.stderr
    assert 'row.get("date")' in (folder / "days.py").read_text()


def test_one_task_needs_a_yes_before_landing(home: Home) -> None:
    folder = home.folder("single")
    done = home.hyg(folder, "--copy", "--edits", "[write new.txt]")
    assert done.returncode == 0, done.stderr
    copy = Path(home.last()["workspace_path"])
    assert home.hyg(folder, "land").returncode == 3
    assert not (folder / "new.txt").exists()
    tty = home.terminal(folder, "land")
    tty.sees("main")
    tty.sees("[y/N]")
    tty.press("\r")
    assert tty.ends() == 1 and not (folder / "new.txt").exists()
    landed = home.hyg(folder, "land", "--yes")
    assert landed.returncode == 0, landed.stdout + landed.stderr
    # Git for Windows gives the lines of what it checks out the ends that are usual there.
    read = Path.read_text if IS_WINDOWS else Path.read_bytes
    assert read(folder / "new.txt") == read(copy / "new.txt")
    assert home.hyg(folder, "land").returncode == 0
    assert home.hyg(folder, "clean-up").returncode == 3 and copy.is_dir()
    assert home.hyg(folder, "clean-up", "--yes").returncode == 0 and not copy.exists()


def test_puts_the_files_back(home: Home) -> None:
    folder = home.folder("undone")
    home.hyg(folder, "--edits", "[write new.txt]")
    assert (folder / "new.txt").exists()
    there = home.terminal(folder, "back")
    there.sees("1 [write new.txt]")
    there.press("1")
    there.sees("new.txt  removed")
    there.sees("n no")
    there.press("y")
    there.sees("Files restored")
    assert there.ends() == 0
    assert not (folder / "new.txt").exists()
    assert home.hyg(folder, "back", "--undo", "--yes").returncode == 0
    assert (folder / "new.txt").exists()


def test_events_for_scripts(home: Home) -> None:
    done = home.hyg(home.folder("json"), "--json", "[run echo hi]", "--mode", "auto")
    events = [json.loads(line) for line in done.stdout.splitlines()]
    assert done.stderr == ""
    assert {"message_created", "tool_call_updated", "content_delta", "turn_completed"} <= {e["type"] for e in events}
    assert events[-1] == {"type": "ended", "session_id": home.last()["id"], "outcome": "completed", "exit_code": 0}


def test_watch_all_json_leaves_the_conversation_private(home: Home) -> None:
    folder = home.folder("event-stream")
    watcher = subprocess.Popen(
        [sys.executable, "-m", "hypergravity_server.hyg", "watch", "--all", "--json", "--since", "999999999",
         "--kind", "finished", "--project", str(folder)],
        env=home.env, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,
    )

    def event() -> dict[str, Any]:
        assert watcher.stdout
        if IS_WINDOWS:  # Only sockets can be waited for there.
            line = reading.submit(watcher.stdout.readline).result(120)
        else:
            assert select.select([watcher.stdout], [], [], 15)[0]
            line = watcher.stdout.readline()
        assert line, watcher.communicate(timeout=3)[1]
        return json.loads(line)

    reading = ThreadPoolExecutor(1)
    try:
        start = event()
        assert start["missed"]
        sent = home.hyg(folder, "private conversation text")
        assert sent.returncode == 0, sent.stderr
        item = event()
        assert item["number"] > start["cursor"] and item["kind"] == "finished"
        assert item["session_id"] == home.last()["id"] and item["title"] == ""
        assert set(item) == {"number", "kind", "title", "session_id", "state"}
        assert "private conversation" not in json.dumps(item)
    finally:
        watcher.terminate()
        watcher.wait(timeout=10)
        reading.shutdown()


def test_only_the_selected_reference_sends_to_a_worker(home: Home) -> None:
    folder = home.folder("directed")
    worker = "@codex:gpt-6-luna: low, medium, high, xhigh, max · Codex · GPT-6-Luna"
    (folder / "luna.md").write_text("notes")
    there = home.terminal(folder)
    try:
        there.sees("Ctrl-D to exit.")
        there.type("@Codex hello\n")
        there.sees("Done")
        put_stand_in(home.root / "programs" / "codex")
        home.api("GET", "/api/agents?again=true")
        until(lambda: any(a["id"] == "codex" and a["state"] == "ready" for a in home.api("GET", "/api/agents")["agents"]))
        there.type("/ref @luna\n")
        there.sees(f"1  Only this message  {worker}")
        there.sees("Document  @luna.md")
        there.type("/ref 1\n")
        there.sees(f"Only this message · {worker}")
        there.type("review\n")
        there.sees("Done with review.")
        there.sees("Done")
        there.type("after\n")
        there.sees("You wrote: after")
        there.sees("Done")
        detail = home.api("GET", f"/api/sessions/{home.last()['id']}")
        assert detail["session"]["agent_id"] == "local"
        users = [m for m in detail["messages"] if m["role"] == "user"]
        assert [m["content"] for m in users] == ["@Codex hello", "review", "after"]
        assert [(u.get("worker") or {}).get("model_id") for u in users] == [None, "gpt-6-luna", None]
        there.type("/new\n")
        there.sees("The next message starts a new session.")
        there.type("/ref @luna\n")
        there.sees(f"1  Only this message  {worker}")
        there.type("/ref 1\n")
        there.sees(f"Only this message · {worker}")
        there.type("first\n")
        there.sees("Done with first.")
        there.sees("Done")
        assert home.last()["agent_id"] == "local"
    finally:
        there.type("/exit\n")
        assert there.ends() == 0


def test_document_in_the_next_message(home: Home) -> None:
    folder = home.folder("refs")
    (folder / "roadmap.md").write_text("Long document")
    there = home.terminal(folder)
    there.sees("Ctrl-D to exit.")
    there.type("begin\n")
    there.sees("Done")
    there.type("/ref @roadmap\n")
    there.sees("Document  @roadmap.md")
    there.type("/ref 1\n")
    there.sees("@roadmap.md")
    there.type("read this\n")
    there.sees("Done")
    messages = home.api("GET", f"/api/sessions/{home.last()['id']}")["messages"]
    assert [m["content"] for m in messages if m["role"] == "user"] == [
        "begin", "@roadmap.md\n\nread this"
    ]
    there.type("\x04")
    assert there.ends() == 0


def test_quote_in_the_next_message(home: Home) -> None:
    there = home.terminal(home.folder("quote"))
    there.sees("Ctrl-D to exit.")
    there.type("hello again\n")
    there.sees("Done")
    path = f"/api/sessions/{home.last()['id']}"
    source = home.api("GET", path)["messages"][-1]["id"]
    there.type("/quote absent\n")
    there.sees("Choose words")
    there.type("/quote hello\n")
    there.sees(f"[message {source}]")
    there.type("why?\n")
    there.sees("Done")
    messages = home.api("GET", path)["messages"]
    assert [m["content"] for m in messages if m["role"] == "user"] == [
        "hello again", f"> [message {source}]\n> hello\n\nwhy?"
    ]
    there.type("\x04")
    assert there.ends() == 0


def test_prompt_history(home: Home) -> None:
    there = home.terminal(home.folder("history"))
    there.sees("Ctrl-D to exit.")
    there.type("first\n")
    there.sees("Done")
    there.type("second\n")
    there.sees("Done")
    there.sees("> ")
    there.type("/unquote\n")
    there.sees("> ")
    there.type("unsent\x01\x1b[A\x1b[B\n")
    there.sees("Done")
    there.type("\x1b[A\x1b[A\n")
    there.sees("Done")
    path = f"/api/sessions/{home.last()['id']}"
    assert [m["content"] for m in home.api("GET", path)["messages"] if m["role"] == "user"] == [
        "first", "second", "unsent", "second"
    ]
    there.type("/new\n")
    there.sees("starts a new session")
    there.type("\x1b[Aclean\n")
    there.sees("Done")
    path = f"/api/sessions/{home.last()['id']}"
    assert home.api("GET", path)["messages"][0]["content"] == "clean"
    there.type("\x04")
    assert there.ends() == 0


def test_a_conversation(home: Home) -> None:
    there = home.terminal(home.folder("talk"))
    there.sees("Ctrl-D to exit.")
    there.type("hello\n")
    there.sees("You wrote: hello")
    there.sees("Done")
    there.type("/diff\n")
    there.sees("No uncommitted changes in talk")
    there.type("and again\n")
    there.sees("You wrote: and again")
    there.sees("Done")
    said = home.api("GET", f"/api/sessions/{home.last()['id']}")["messages"]
    assert [m["content"] for m in said if m["role"] == "user"] == ["hello", "and again"]
    there.type("one\ntwo\nthree")
    if IS_WINDOWS:  # Beside other work half a second is too short there, and the return would belong to the paste.
        there.sees("three")
    there.look(0.5)
    there.type("\n")
    there.sees("You wrote: one")
    there.sees("Done")
    said = home.api("GET", f"/api/sessions/{home.last()['id']}")["messages"]
    assert [m["content"] for m in said if m["role"] == "user"][-1] == "one\ntwo\nthree"
    there.type("\x04")
    assert there.ends() == 0


def test_lists_and_state(home: Home) -> None:
    folder = home.folder("listed")
    home.hyg(folder, "name me")
    listed = home.hyg(folder, "ls", "--here").stdout
    assert "name me" in listed and f"listed, {texts.ANSWERED_UNREAD}" in listed and listed.startswith(texts.STATES["ready"])
    assert json.loads(home.hyg(folder, "ls", "--here", "--json").stdout)[0]["title"] == "name me"
    state = home.hyg(folder, "status").stdout
    assert "Muse Glimmer 1.5 30B loaded" in state
    assert "GB memory free." in state
    models = home.hyg(folder, "models").stdout
    assert models.startswith("● Muse Glimmer 1.5 30B")
    assert "Coder Small 8B" in models


def test_who_can_work_here_and_signing_in(home: Home) -> None:
    programs, here = home.root / "programs", home.folder("agents")
    for name in ("claude", "codex", "open"):
        put_stand_in(programs / name)
    for name in ("claude", "codex"):
        (programs / f"signed-out-{name}").touch()
    listed = home.hyg(here, "agents").stdout
    assert "Claude Code  isn’t signed in. Run hyg agents sign-in claude.\n" in listed
    assert "Codex  isn’t signed in. Run hyg agents sign-in codex.\n" in listed
    assert "Antigravity  hyg agents install antigravity" in listed.splitlines()
    assert "curl " not in listed
    refused = home.hyg(here, "-a", "codex", "hello")
    assert refused.returncode == 1 and "hyg agents sign-in codex" in refused.stderr

    # Whoever changes their mind leaves nothing that waits.
    left = home.terminal(here, "agents", "sign-in", "codex")
    left.sees("Sign in on the OpenAI page")
    left.sees("Waiting")
    assert home.api("GET", "/api/agents")["agents"][1]["sign_in"]["state"] == "waiting"
    left.press("\x03")
    assert left.ends() == 130
    assert home.api("GET", "/api/agents")["agents"][1]["sign_in"] is None

    # From another computer the code comes by itself.
    far = {"SSH_CONNECTION": "10.0.0.2 50000 10.0.0.1 22"}
    page, code = "https://auth.openai.com/oauth/authorize", "ABCD-1234"
    for choice, env, shows in (([], {}, page), (["--code"], {}, code), ([], far, code)):
        (programs / "signed-out-codex").touch()
        home.api("GET", "/api/agents?again=true")
        argv = [sys.executable, "-m", "hypergravity_server.hyg", "agents", "sign-in", "codex", *choice]
        terminal = Terminal(argv, home.env | env, here)
        terminal.sees(shows)
        (programs / "person").write_text("signs in")
        terminal.sees("Codex  ready")
        assert terminal.ends() == 0
    assert "Codex  ready, Plus plan, Week: 84% used" in home.hyg(here, "agents").stdout
    assert (programs / "notes.jsonl").read_text().count('"page"') == 2, "with a code no page opens here"
    # Claude Code signs in by its own program, and that opens the page on this Mac.
    assert "Sign in to Claude Code on your computer" in home.hyg(here, "agents", "sign-in", "claude", "--code").stderr
    terminal = home.terminal(here, "agents", "sign-in", "claude")
    terminal.sees("Sign in on the Anthropic page")
    (programs / "person").write_text("signs in")
    terminal.sees("Claude Code  ready")
    assert terminal.ends() == 0
    assert (programs / "notes.jsonl").read_text().count('"page"') == 3, "its page opens in the stand-in, never in a real browser"
    assert "Unknown agent “somebody”. Choose" in home.hyg(here, "agents", "sign-in", "somebody").stderr
    assert "To sign in, run: hyg agents sign-in codex" in home.hyg(here, "agents", "codex").stderr


@pytest.mark.skipif(ENGINE is None, reason="The engine is not built: swift build --package-path engine")
@pytest.mark.parametrize("rounds", [3, 0])
def test_from_the_checks_to_main(home: Home, rounds: int) -> None:
    folder = home.folder(f"landing-{rounds}")
    if not rounds:
        home.api("PATCH", "/api/project", params={"path": str(folder)}, json={"rounds": 0})
    (folder / "check.sh").write_text("grep -q get days.py && ! test -e broken || { echo '1 is not 2'; exit 1; }\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "A check")
    # Nobody has chosen a check yet. A script cannot do that, a person can.
    done = home.hyg(folder, "--copy", "--edits", "[edit days.py]")
    assert done.returncode == 0 and f"{texts.merge_into('main')}: hyg land" in done.stderr, done.stderr
    assert home.hyg(folder, "check").stderr.strip().endswith(texts.CHOOSE_IN_A_TERMINAL)
    there = home.terminal(folder, "check", "--add", "sh check.sh")
    there.sees("sh check.sh")
    there.sees(texts.RUN_THIS_BY_ITSELF)
    there.press("y")
    there.sees(texts.check_passed("sh check.sh"))
    assert there.ends() == 0
    again = home.hyg(folder, "check")
    assert again.returncode == 0 and texts.PASSED_BEFORE in again.stderr
    assert home.hyg(folder, "ls", "--here").stdout.startswith(texts.STATES["ready"])

    # A failed one never looks ready, not even right after the run, and never gets into main.
    done = home.hyg(folder, "go", "--edits", "[write broken]")
    assert done.returncode == 1 and f"{texts.FIX_CHECKS}: hyg fix" in done.stderr, done.stderr
    assert not home.last()["is_active"]
    assert ("failed checks, round 1\n" in done.stderr) == bool(rounds)
    assert "1 is not 2" in home.hyg(folder, "check").stdout
    assert home.hyg(folder, "land", "--yes").returncode == 1
    assert home.hyg(folder, "ls", "--here").stdout.startswith(texts.STATES["needs_you"])
    listed = json.loads(home.hyg(folder, "check", "--list", "--json").stdout)
    assert [check["result"]["state"] for check in listed["checks"] if check["is_chosen"]] == ["failed"]
    copy = Path(home.last()["workspace_path"])
    (copy / "broken").unlink()

    assert home.hyg(folder, "land").returncode == 3
    assert (folder / "days.py").read_text() != (copy / "days.py").read_text()
    landed = home.hyg(folder, "land", "--yes", "-m", "Rows without a date")
    assert landed.returncode == 0 and f"{texts.REMOVE_COPY}: hyg clean-up" in landed.stdout, landed.stdout + landed.stderr
    assert 'row.get("date")' in (folder / "days.py").read_text() and not (folder / "broken").exists()
    assert home.hyg(folder, "land").returncode == 0
    assert home.hyg(folder, "clean-up").returncode == 3 and copy.exists()
    assert home.hyg(folder, "clean-up", "--yes").returncode == 0 and not copy.exists()


@pytest.mark.skipif(ENGINE is None, reason="The engine is not built: swift build --package-path engine")
def test_project_permissions(home: Home) -> None:
    folder = home.folder("allowed")
    picture = home.api("PATCH", "/api/project", params={"path": str(folder)}, json={"add_always_allowed": ["npm test"]})
    since = picture["allowed_since"]["npm test"]
    rows = json.loads(home.hyg(folder, "project", "--allowed", "--json").stdout)
    assert rows == [{"command": "npm test", "project": picture["path"], "since": since}]
    assert "npm test" in home.hyg(folder, "project", "--allowed").stdout
    assert home.hyg(folder, "project", "--revoke", "npm test").returncode == 3
    assert "npm test" in home.hyg(folder, "project", "--allowed").stdout
    assert home.hyg(folder, "project", "--revoke", "npm test", "--yes").returncode == 0
    assert json.loads(home.hyg(folder, "project", "--allowed", "--json").stdout) == []


def test_the_project_and_what_runs(home: Home) -> None:
    folder = home.folder("whole")
    home.hyg(folder, "--copy", "--edits", "[edit days.py]")
    copy = Path(home.last()["workspace_path"])
    (folder / "days.py").write_text((folder / "days.py").read_text().replace('row["date"]', 'row["day"]'))
    git(folder, "commit", "-qam", "Another name")
    until(lambda: home.last()["work"]["why"] == "clash")
    assert home.hyg(folder, "ls", "--here").stdout.startswith(texts.STATES["needs_you"])
    sides = home.hyg(folder, "clash")
    assert sides.returncode == 1 and '<     day = row.get("date")' in sides.stdout and '>     day = row["day"]' in sides.stdout, sides.stdout
    shown = home.hyg(folder, "project")
    assert shown.returncode == 0 and texts.on_their_way(1, 0, "main") in shown.stdout, shown.stdout + shown.stderr
    assert "Another name" in shown.stdout and texts.has_arrived("main") in shown.stdout
    assert json.loads(home.hyg(folder, "project", "--json").stdout)["name"] == "whole"

    code = f"import socket, time; s = socket.create_server(('127.0.0.1', {(port := free_port())})); time.sleep(120)"
    server = subprocess.Popen([sys.executable if IS_WINDOWS else "/usr/bin/python3", "-c", code], cwd=copy)
    try:
        until(lambda: f"port {port}" in home.hyg(folder, "running").stdout)
        assert home.hyg(folder, "running", "--stop", "1").returncode == 1
        assert home.hyg(folder, "running", "--stop", str(port)).returncode == 3
        assert server.poll() is None
        stopped = home.hyg(folder, "running", "--stop", str(port), "--yes")
        assert stopped.returncode == 0 and str(port) in stopped.stdout, stopped.stderr
        assert server.wait(5) != 0 and str(port) not in home.hyg(folder, "running").stdout
    finally:
        server.kill()


def test_the_code_for_a_phone_stays_in_the_terminal(home: Home) -> None:
    done = home.hyg(home.root, "pair")
    assert done.returncode == 3
    assert home.hyg(home.root, "pair", "--yes").returncode == 3
    assert home.token not in done.stdout + done.stderr
    there = home.terminal(home.root, "pair")
    there.sees("[y/N]")
    there.press("y")
    there.sees("Anyone with this QR code can use this computer.")
    assert there.ends() == 0


def test_a_failure_says_why(home: Home) -> None:
    done = home.hyg(home.folder("failure"), "[fail]")
    assert done.returncode == 1
    assert "Stopped with an error" in done.stderr


def test_another_program_on_the_port_does_not_get_the_key(home: Home, tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    seen: list[str] = []

    class Other(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen.append(self.headers.get("Authorization") or "")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "ok", "server_id": "someone else"}')

        def log_message(self, *_: Any) -> None: ...

    other = HTTPServer(("127.0.0.1", 0), Other)
    Thread(target=other.serve_forever, daemon=True).start()
    settings = {"token": "t" * 32, "server_id": "mine", "port": other.server_port}
    (tmp_path / "config.json").write_text(json.dumps(settings))
    env = {**home.env, "HYPERGRAVITY_CONFIG": str(tmp_path / "config.json"), "HYPERGRAVITY_DB": str(tmp_path / "x.db"), "HYPERGRAVITY_APP": "/nowhere.app"}
    done = subprocess.run([sys.executable, "-m", "hypergravity_server.hyg", "status"], env=env, capture_output=True, text=True, timeout=20)
    other.shutdown()
    assert done.returncode == 1
    assert "isn’t installed on this computer" in done.stderr
    assert seen == [""]


# ------------------------------------------------------------------- small parts


def test_words_that_begin_like_a_command() -> None:
    assert read(["fix", "it"])[0] == "run"
    assert read(["fix", "it"])[1].text == "fix it"
    assert read(["check", "why", "it", "is", "slow"])[1].text == "check why it is slow"
    assert read(["fix"])[0] == "fix" and read(["fix", "712a"])[1].session == ["712a"]
    assert read(["check", "--again", "712a"])[1].session == ["712a"] and read(["checks"])[0] == "check"
    assert read(["run", "stop", "the", "timer"])[1].text == "stop the timer"
    assert read(["--mode", "plan", "how", "-C", "/tmp"])[1].text == "how"
    assert read(["stop", "the", "timer"])[1].session == ["the", "timer"]
    with pytest.raises(HygProblem, match="Unrecognized arguments"):
        read(["ls", "--what"])
    assert read(["list"])[0] == "ls"
    asked = read(["ask", "why", "is", "it", "slow?"])[1]
    assert (asked.mode, asked.text) == ("ask", "why is it slow?")
    assert read(["plan", "-m", "small", "the week"])[1].mode == "plan"
    assert read(["hello"])[1].text == "hello"
    with pytest.raises(HygProblem, match="Did you mean hyg status"):
        read(["statsu"])
    assert read(["run", "statsu"])[1].text == "statsu"


def test_finds_sessions() -> None:
    def made(id: str, title: str, folder: str, copy_of: str | None = None) -> dict[str, Any]:
        return {"id": id, "title": title, "workspace_path": folder, "copy_of": copy_of}

    sessions = [
        made("abcd1", "Fix the importer", "/w/copy", "/w/app"),
        made("abce2", "Fix the export", "/w/app"),
        made("f00d3", "Docs", "/w"),
    ]
    assert find_session(sessions, "abcd")["id"] == "abcd1"
    assert find_session(sessions, "docs")["id"] == "f00d3"
    with pytest.raises(HygProblem, match="2 sessions match"):
        find_session(sessions, "fix")
    with pytest.raises(HygProblem, match="No session matches"):
        find_session(sessions, "nothing")
    assert [s["id"] for s in in_folder(sessions, Path("/w/app/src"))] == ["abcd1", "abce2"]
    assert [s["id"] for s in in_folder(sessions, Path("/w/other"))] == ["f00d3"]
    assert in_folder(sessions, Path("/elsewhere")) == []


def test_which_download_is_meant() -> None:
    rows = [{"id": n, "display_name": f"Model {n}", "state": state} for n, state in zip("abc", ("running", "paused", "done"), strict=True)]
    # Only one of them can be paused, and only one can go on.
    assert find_download(rows, "pause", "") is rows[0] and find_download(rows, "resume", "") is rows[1]
    assert find_download(rows, "cancel", "model B") is rows[1] and find_download(rows, "pause", "model c") is None
    with pytest.raises(HygProblem, match="Model a, Model b.*hyg downloads cancel Model a$"):
        find_download(rows, "cancel", "")
    assert find_download(rows[2:], "cancel", "") is None


def test_piped_text_cannot_leave_its_fence() -> None:
    assert with_piped("look", "") == "look"
    assert with_piped("", "a") == "```\na\n```"
    assert with_piped("look", "```\nx") == "look\n\n````\n```\nx\n````"


@pytest.mark.parametrize(
    ("seconds", "said"),
    [(0.4, "0 s"), (59, "59 s"), (60, "1 min"), (130, "2 min 10 s"), (3600, "1 h"), (3725, "1 h 2 min")],
)
def test_spans(seconds: float, said: str) -> None:
    assert words.span(seconds) == said


def test_steps_in_words() -> None:
    def step(name: str, status: str = "completed", output: str = "", diff: str | None = None, **args: Any) -> str:
        return str(words.step_of({"name": name, "status": status, "output": output, "diff_preview": diff, "arguments_json": json.dumps(args)}))

    assert step("run_command", command="cd app && npm test") == "Ran npm test"
    assert step("run_command", "running", command="npm test") == "Running npm test"
    assert step("run_command", "error", "3 failed, 2 passed", command="npm test") == "Ran npm test, 3 failed"
    assert step("run_command", "rejected", "Rejected by user", command="rm x") == "Denied `rm x`"
    assert step("run_command", "rejected", "Skipped due to user steering interrupt.", command="x") == "Didn’t run x, skipped"
    assert step("run_command", "rejected", "Cancelled by user.", command="npm test") == "Didn’t finish npm test, stopped"
    assert step("web_fetch", "rejected", "Rejected by user.", url="https://example.com/a") == "Denied example.com/a"
    assert step("list_dir", "rejected", "Skipped due to user steering update.", path="src") == "Didn’t look in src, skipped"
    assert step("other_tool", "rejected", "Rejected by user.", tool="Sheets") == "Denied Sheets"
    assert step("write_file", path="a/new.py", diff="@@ -0,0 +1 @@\n+x") == "Wrote new.py"
    assert step("edit_file", path="a/b.py", diff="@@ -1 +1 @@\n-x\n+y") == "Changed b.py"
    assert step("other_tool", tool="Sheets") == "Used Sheets"
    assert step("read_file") == "Read a file"


def test_a_command_blocked_before_launch_does_not_say_it_ran() -> None:
    tool = {"name": "run_command", "arguments_json": '{"command":"echo hello"}', "status": "error"}
    step = words.step_of({**tool, "stop_reason": "Blocked"})
    assert step.is_bad and str(step) == "Didn’t run echo hello, not allowed"
    assert str(words.step_of({**tool, "output": "Blocked"})) == "Ran echo hello, failed"


def test_counts_lines_that_look_like_headers() -> None:
    assert words.lines_changed("--- a\n+++ b\n@@ -1,2 +1,2 @@\n--- not a header\n+++ nor this\n x") == (1, 1)
    assert words.lines_changed(None) == (0, 0)


def test_nothing_moves_the_cursor() -> None:
    assert words.plain("a\x1b[2Jb\r\n") == "a\\u001b[2Jb\n"
    assert words.plain("naïve 日本\t🙂") == "naïve 日本\t🙂"
    assert words.plain("a\u202eb", strict=True) == "a\\u202eb"


class _FakeMac:
    def __init__(
        self,
        *,
        agents: list[dict[str, Any]] | None = None,
        models: list[dict[str, Any]] | None = None,
        settings_default_model: str | None = None,
        settings_error: Exception | None = None,
    ) -> None:
        self.agents = agents or []
        self.models = models or []
        self.settings_default_model = settings_default_model
        self.settings_error = settings_error
        self.calls: list[str] = []

    async def get(self, path: str, **_: Any) -> dict[str, Any]:
        self.calls.append(path)
        if path == "/api/agents":
            return {"agents": self.agents}
        if path == "/api/models":
            return {"models": self.models}
        if path == "/api/settings":
            if self.settings_error is not None:
                raise self.settings_error
            return {"default_model": self.settings_default_model} if self.settings_default_model else {}
        raise AssertionError(f"Unexpected path: {path}")


def test_empty_mac_prints_guidance_and_exits_1(tmp_path: Path) -> None:
    empty_root = tmp_path.resolve()
    (empty_root / "models.json").write_text(json.dumps({"models": [], "loaded": []}))
    empty = Home(empty_root)
    try:
        done = empty.hyg(empty.folder("first"), "hello")
    finally:
        empty.close()
    assert done.returncode == 1
    assert done.stdout == ""
    assert words.FIRST_START_NO_WORKER in done.stderr
    assert "hyg agents" in done.stderr and "hyg get" in done.stderr


async def test_choose_worker_zero_sessions_prefers_ready_agent_in_order() -> None:
    ready_local = {"id": "coder-8b", "state": "ready", "loaded": False, "fit": "yes", "fits_in_memory": True}
    cases = (
        (
            [
                {"id": "antigravity", "state": "ready"},
                {"id": "codex", "state": "ready"},
                {"id": "claude", "state": "ready"},
            ],
            ("claude", None),
        ),
        (
            [
                {"id": "antigravity", "state": "ready"},
                {"id": "codex", "state": "ready"},
                {"id": "claude", "state": "signed_out"},
            ],
            ("codex", None),
        ),
        (
            [
                {"id": "antigravity", "state": "ready"},
                {"id": "codex", "state": "missing"},
                {"id": "claude", "state": "signed_out"},
            ],
            ("antigravity", None),
        ),
        (
            [
                {"id": "opencode", "state": "ready"},
                {"id": "claude", "state": "signed_out"},
            ],
            ("opencode", None),
        ),
    )
    for agents, expected in cases:
        mac = _FakeMac(agents=agents, models=[ready_local])
        assert await choose_worker(mac, None, None, []) == expected  # type: ignore[arg-type]
        assert "/api/settings" not in mac.calls


async def test_choose_worker_skips_unusable_local_models() -> None:
    unusable = [
        {"id": "m-downloading", "state": "downloading", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "download:abc", "state": "loaded", "loaded": True, "fit": "yes", "fits_in_memory": True},
        {"id": "m-incomplete", "state": "incomplete", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "m-drive", "state": "drive_missing", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "m-access", "state": "no_access", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "m-large", "state": "too_large", "loaded": False, "fit": "no", "fits_in_memory": False},
        {"id": "m-unsup", "state": "unsupported", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "m-loading", "state": "loading", "loaded": True, "fit": "yes", "fits_in_memory": True},
        {"id": "m-fit-no", "state": "ready", "loaded": False, "fit": "no", "fits_in_memory": False},
    ]
    agents = [{"id": "claude", "state": "signed_out"}, {"id": "codex", "state": "missing"}]
    mac = _FakeMac(agents=agents, models=unusable, settings_default_model="m-downloading")
    with pytest.raises(HygProblem, match=re.escape(words.FIRST_START_NO_WORKER)):
        await choose_worker(mac, None, None, [])  # type: ignore[arg-type]

    stale = [{"agent_id": "local", "model_id": "download:abc"}]
    mac_with_codex = _FakeMac(agents=[{"id": "codex", "state": "ready"}], models=unusable)
    assert await choose_worker(mac_with_codex, None, None, stale) == ("codex", None)  # type: ignore[arg-type]

    with pytest.raises(HygProblem, match="hyg models.*hyg get"):
        await choose_worker(mac, "local", None, [])  # type: ignore[arg-type]

    ready_only = [{"id": "coder-8b", "state": "ready", "loaded": False, "fit": "yes", "fits_in_memory": True}]
    mac_ready = _FakeMac(agents=agents, models=ready_only)
    assert await choose_worker(mac_ready, "local", None, []) == ("local", "coder-8b")  # type: ignore[arg-type]

    loaded_and_ready = [
        *ready_only,
        {"id": "muse-30b", "state": "loaded", "loaded": True, "fit": "yes", "fits_in_memory": True},
    ]
    mac_loaded = _FakeMac(agents=agents, models=loaded_and_ready)
    assert await choose_worker(mac_loaded, "local", None, []) == ("local", "muse-30b")  # type: ignore[arg-type]


async def test_choose_worker_explicit_model_ignores_downloads_and_unrunnable() -> None:
    downloading = {"id": "download:abc", "display_name": "Qwen3.5 9B", "state": "downloading"}
    unrunnable = [
        downloading,
        {"id": "qwen-inc", "display_name": "Qwen Incomplete", "state": "incomplete"},
        {"id": "qwen-drive", "display_name": "Qwen Drive", "state": "drive_missing"},
        {"id": "qwen-access", "display_name": "Qwen Access", "state": "no_access"},
        {"id": "qwen-unsup", "display_name": "Qwen Unsupported", "state": "unsupported"},
    ]
    mac_only_bad = _FakeMac(agents=[], models=unrunnable)
    with pytest.raises(HygProblem, match="No model matches"):
        await choose_worker(mac_only_bad, None, "qwen", [])  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="No model on this computer matches"):
        await choose_worker(mac_only_bad, "local", "qwen", [])  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="No model on this computer matches"):
        await choose_worker(mac_only_bad, "local", "download:abc", [])  # type: ignore[arg-type]

    installed = {"id": "qwen-9b", "display_name": "Qwen3.5 9B", "state": "ready", "fit": "yes", "fits_in_memory": True}
    mac_both = _FakeMac(agents=[], models=[downloading, installed])
    assert await choose_worker(mac_both, None, "qwen", []) == ("local", "qwen-9b")  # type: ignore[arg-type]
    assert await choose_worker(mac_both, "local", "qwen", []) == ("local", "qwen-9b")  # type: ignore[arg-type]

    codex = {"id": "codex", "state": "ready", "models": [{"id": "qwen-code", "name": "Qwen"}]}
    mac_agent = _FakeMac(agents=[codex], models=[downloading])
    assert await choose_worker(mac_agent, None, "qwen", []) == ("codex", "qwen-code")  # type: ignore[arg-type]

    big = {"id": "big-70b", "display_name": "Big 70B", "state": "too_large", "fit": "no", "fits_in_memory": False}
    mac_big = _FakeMac(agents=[], models=[big])
    assert await choose_worker(mac_big, "local", "big", []) == ("local", "big-70b")  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="No model matches"):
        await choose_worker(mac_big, None, "big", [])  # type: ignore[arg-type]


async def test_choose_worker_handles_old_helper_without_agents() -> None:
    seen_timeouts: dict[str, float | None] = {}

    def make_mac(handler: Callable[[httpx.Request], httpx.Response]) -> Mac:
        client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(handler))
        return Mac("http://127.0.0.1", "tok", client=client)

    def old_helper(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/agents":
            return httpx.Response(404, json={"detail": "Not Found"})
        if request.url.path == "/api/models":
            return httpx.Response(200, json={"models": [{"id": "coder-8b", "loaded": False, "fits_in_memory": True}]})
        if request.url.path == "/api/settings":
            seen_timeouts["settings"] = request.extensions.get("timeout", {}).get("read")
            return httpx.Response(403, json={"detail": "This can only be done on your computer."})
        raise AssertionError(f"Unexpected path: {request.url.path}")

    async with make_mac(old_helper) as mac:
        assert await choose_worker(mac, None, None, []) == ("local", "coder-8b")
        assert await choose_worker(mac, None, None, [{"agent_id": "codex", "model_id": "default"}]) == (
            "local",
            "coder-8b",
        )
    assert seen_timeouts["settings"] is not None and seen_timeouts["settings"] <= 5.0

    def old_empty(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/agents":
            return httpx.Response(404, json={"detail": "Not Found"})
        return httpx.Response(200, json={"models": []})

    async with make_mac(old_empty) as mac:
        with pytest.raises(HygProblem, match=re.escape(words.FIRST_START_NO_WORKER)):
            await choose_worker(mac, None, None, [])

    def auth_error(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/agents":
            return httpx.Response(401, json={"detail": "Unauthorized"})
        return httpx.Response(200, json={"models": [{"id": "coder-8b", "state": "ready", "fit": "yes"}]})

    async with make_mac(auth_error) as mac:
        with pytest.raises(HygProblem, match="key changed"):
            await choose_worker(mac, None, None, [])

    def settings_auth_error(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/agents":
            return httpx.Response(200, json={"agents": []})
        if request.url.path == "/api/settings":
            return httpx.Response(401, json={"detail": "Unauthorized"})
        return httpx.Response(200, json={"models": [{"id": "coder-8b", "state": "ready", "fit": "yes"}]})

    async with make_mac(settings_auth_error) as mac:
        with pytest.raises(HygProblem, match="key changed"):
            await choose_worker(mac, None, None, [])

    def agents_timeout(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/agents":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"models": [{"id": "coder-8b", "state": "ready", "fit": "yes"}]})

    async with make_mac(agents_timeout) as mac:
        with pytest.raises(HygProblem, match="timed out"):
            await choose_worker(mac, None, None, [])


async def test_choose_worker_loaded_local_model_wins_over_ready_agent() -> None:
    models = [
        {"id": "coder-8b", "state": "ready", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "muse-30b", "state": "loaded", "loaded": True, "fit": "yes", "fits_in_memory": True},
    ]
    agents = [{"id": "claude", "state": "ready"}, {"id": "codex", "state": "ready"}]
    mac = _FakeMac(agents=agents, models=models)
    assert await choose_worker(mac, None, None, []) == ("local", "muse-30b")  # type: ignore[arg-type]
    assert "/api/agents" not in mac.calls

    signed_out_last = [{"agent_id": "antigravity", "model_id": "default"}]
    agents_with_out = [{"id": "antigravity", "state": "signed_out"}, {"id": "codex", "state": "ready"}]
    mac_after_out = _FakeMac(agents=agents_with_out, models=models)
    assert await choose_worker(mac_after_out, None, None, signed_out_last) == ("local", "muse-30b")  # type: ignore[arg-type]

    ready_last = [{"agent_id": "codex", "model_id": "default"}]
    assert await choose_worker(mac, None, None, ready_last) == ("codex", "default")  # type: ignore[arg-type]

    local_last = [{"agent_id": "local", "model_id": "coder-8b"}]
    assert await choose_worker(mac, None, None, local_last) == ("local", "coder-8b")  # type: ignore[arg-type]


async def test_choose_worker_ready_local_model_fallback_order() -> None:
    models = [
        {"id": "m-downloading", "state": "downloading", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "m-tight", "state": "ready", "loaded": False, "fit": "tight", "fits_in_memory": True},
        {"id": "m-yes-a", "state": "ready", "loaded": False, "fit": "yes", "fits_in_memory": True},
        {"id": "m-yes-b", "state": "ready", "loaded": False, "fit": "yes", "fits_in_memory": True},
    ]
    agents = [{"id": "claude", "state": "missing"}]

    mac_settings_default = _FakeMac(agents=agents, models=models, settings_default_model="m-yes-b")
    assert await choose_worker(mac_settings_default, None, None, []) == ("local", "m-yes-b")  # type: ignore[arg-type]

    older_sessions = [
        {"agent_id": "claude", "model_id": "default"},
        {"agent_id": "local", "model_id": "m-yes-b"},
    ]
    mac_unusable_default = _FakeMac(agents=agents, models=models, settings_default_model="m-downloading")
    assert await choose_worker(mac_unusable_default, None, None, older_sessions) == ("local", "m-yes-b")  # type: ignore[arg-type]

    mac_no_default = _FakeMac(agents=agents, models=models)
    assert await choose_worker(mac_no_default, None, None, []) == ("local", "m-yes-a")  # type: ignore[arg-type]

    tool_models = [
        {"id": "alpha-chat-2b", "state": "ready", "loaded": False, "fit": "yes", "uses_tools": False, "size_bytes": 2_000},
        {"id": "zeta-coder-14b", "state": "ready", "loaded": False, "fit": "yes", "uses_tools": True, "size_bytes": 14_000},
    ]
    assert await choose_worker(_FakeMac(agents=agents, models=tool_models), None, None, []) == (  # type: ignore[arg-type]
        "local",
        "zeta-coder-14b",
    )

    size_models = [
        {"id": "alpha-coder-4b", "state": "ready", "loaded": False, "fit": "yes", "uses_tools": True, "size_bytes": 4_000},
        {"id": "zeta-coder-14b", "state": "ready", "loaded": False, "fit": "yes", "uses_tools": True, "size_bytes": 14_000},
    ]
    assert await choose_worker(_FakeMac(agents=agents, models=size_models), None, None, []) == (  # type: ignore[arg-type]
        "local",
        "zeta-coder-14b",
    )

    tight_vs_yes = [
        {"id": "tight-coder-14b", "state": "ready", "loaded": False, "fit": "tight", "uses_tools": True, "size_bytes": 14_000},
        {"id": "yes-chat-2b", "state": "ready", "loaded": False, "fit": "yes", "uses_tools": False, "size_bytes": 2_000},
    ]
    assert await choose_worker(_FakeMac(agents=agents, models=tight_vs_yes), None, None, []) == (  # type: ignore[arg-type]
        "local",
        "yes-chat-2b",
    )

    tight_only = [{"id": "m-tight", "state": "ready", "loaded": False, "fit": "tight", "fits_in_memory": True}]
    mac_tight = _FakeMac(agents=agents, models=tight_only)
    assert await choose_worker(mac_tight, None, None, []) == ("local", "m-tight")  # type: ignore[arg-type]

    legacy_loaded = [{"id": "legacy-on", "loaded": True}, {"id": "legacy-off", "loaded": False}]
    mac_legacy_loaded = _FakeMac(agents=agents, models=legacy_loaded)
    assert await choose_worker(mac_legacy_loaded, None, None, []) == ("local", "legacy-on")  # type: ignore[arg-type]

    legacy_ready = [{"id": "legacy-off", "loaded": False}]
    mac_legacy_ready = _FakeMac(agents=agents, models=legacy_ready)
    assert await choose_worker(mac_legacy_ready, None, None, []) == ("local", "legacy-off")  # type: ignore[arg-type]


# ------------------------------------------------------------------ project CLI

_CAPTURE_STDOUT = f"""\
import pathlib, subprocess, sys
out = pathlib.Path(sys.argv[1])
done = subprocess.run([*{with_somebody([sys.executable, "-m", "hypergravity_server.hyg"])!r}, *sys.argv[2:]], stdout=subprocess.PIPE, text=True)
out.write_text(done.stdout, encoding="utf-8")
sys.exit(done.returncode)
"""


def _make_fake_open(folder: Path) -> tuple[Path, Path]:
    log = folder / "opened.jsonl"
    script = script_program(
        folder / "fake_open",
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"with open({str(log)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
    )
    return script, log


def _assert_no_secret_in_store_and_refs(store: Path, repo: Path, markers: list[str]) -> None:
    assert store.exists()
    for item in store.rglob("*"):
        if not item.is_file():
            continue
        data = item.read_bytes()
        for marker in markers:
            assert marker.encode() not in data, f"Found secret marker in {item}"

    raw_refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/deckel/checkpoints", "refs/oovra/cp")
    refs = [line for line in raw_refs.splitlines() if line]
    assert any(ref.startswith("refs/deckel/checkpoints/") for ref in refs)
    assert any(ref.startswith("refs/oovra/cp/") for ref in refs)
    objects = [line.split(" ", 1)[0] for line in git(repo, "rev-list", "--objects", *refs).splitlines() if line]
    assert objects
    batch = subprocess.run(
        ["git", "cat-file", "--batch"], cwd=repo, input=("\n".join(objects) + "\n").encode(),
        capture_output=True, check=True,
    ).stdout
    for marker in markers:
        assert marker.encode() not in batch, "Found secret marker in checkpoint ref objects"


def test_project_open_opens_encoded_url(home: Home, tmp_path: Path) -> None:
    site = home.root / "open site + a&b=c#d"
    site.mkdir()
    named_init = home.root / "init"
    named_init.mkdir()
    fake_open, log = _make_fake_open(tmp_path)
    env = {**home.env, "HYPERGRAVITY_OPEN": str(fake_open)}

    def run_open(cwd: Path, *args: str, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "project", *args],
            env=env | (extra or {}), cwd=cwd, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=30, start_new_session=True,
        )

    expected = f"hypergravity://project?path={quote(str(site.resolve()), safe='')}"
    assert run_open(site, "--open").returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, expected]

    # Round-trips spaces, +, &, =, and # unambiguously.
    assert run_open(home.root, "--open", str(site)).returncode == 0
    opened_url = json.loads(log.read_text().splitlines()[-1])[-1]
    parts = urlsplit(opened_url)
    assert (parts.scheme, parts.netloc) == ("hypergravity", "project")
    assert parse_qs(parts.query, strict_parsing=True) == {"path": [str(site.resolve())]}
    assert "+" not in parts.query

    # Works with -C, with a folder literally named "init", and with HYPERGRAVITY_APP.
    assert run_open(home.root, "--open", "-C", str(site)).returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, expected]
    assert run_open(home.root, "--open", "init").returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == [
        "-b", APP_ID, f"hypergravity://project?path={quote(str(named_init.resolve()), safe='')}",
    ]
    assert run_open(site, "--open", extra={"HYPERGRAVITY_APP": "/Applications/Hypergravity.app"}).returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-a", "/Applications/Hypergravity.app", expected]

    # Works without a running helper.
    cold = {
        "HYPERGRAVITY_CONFIG": str(tmp_path / "missing-config.json"),
        "HYPERGRAVITY_DB": str(tmp_path / "missing.db"),
    }
    assert run_open(site, "--open", extra=cold).returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, expected]

    # A stale lock file left after a crash does not block --open.
    stale_db = tmp_path / "stale.db"
    stale_config = tmp_path / "stale-config.json"
    stale_config.write_text(json.dumps({"token": "t" * 32, "server_id": "stale", "port": free_port()}))
    stale_db.with_name(stale_db.name + ".lock").write_text(json.dumps({"pid": 999999, "port": free_port()}))
    stale_env = {"HYPERGRAVITY_CONFIG": str(stale_config), "HYPERGRAVITY_DB": str(stale_db)}
    assert run_open(site, "--open", extra=stale_env).returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, expected]

    # A live flock still triggers the caller check and refuses to open when unreachable.
    count_before = len(log.read_text().splitlines())
    live_db = tmp_path / "live.db"
    live_lock = lock_guard_path_for(live_db)
    lock_fd = os.open(live_lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        platform.lock_file(lock_fd, exclusive=True, nonblocking=True)
        os.write(lock_fd, json.dumps({"pid": os.getpid(), "port": free_port()}).encode("utf-8"))
        live_env = {"HYPERGRAVITY_CONFIG": str(stale_config), "HYPERGRAVITY_DB": str(live_db)}
        blocked = run_open(site, "--open", extra=live_env)
        assert blocked.returncode == 1 and "isn’t running" in blocked.stderr
    finally:
        os.close(lock_fd)

    # Missing path, regular file, and invalid flags fail without invoking open.
    note = tmp_path / "note.txt"
    note.write_text("hi\n")
    assert run_open(home.root, "--open", str(tmp_path / "missing")).returncode == 1
    assert run_open(home.root, "--open", str(note)).returncode == 1
    assert run_open(home.root, "--open", "").returncode == 1
    for bad in (
        ("--open", "--json"), ("--open", "--all"), ("--open", "--file", "a.txt"),
        ("--open", "--undo"), ("--open", "-C", str(site), str(named_init)),
    ):
        assert run_open(home.root, *bad).returncode == 2
    assert len(log.read_text().splitlines()) == count_before


@pytest.mark.skipif(ENGINE is None, reason="The engine is not built: swift build --package-path engine")
def test_project_init_and_checkpoints(home: Home, tmp_path: Path) -> None:
    # Refuses HOME itself without initializing Git.
    refused = home.hyg(home.root, "project", "init")
    assert refused.returncode == 1 and texts.CANNOT_INIT_HERE in refused.stderr

    plain_dir = home.root / "init_plain"
    plain_dir.mkdir()
    started = home.hyg(plain_dir, "project", "init")
    assert started.returncode == 0, started.stderr
    assert words.project_git_started("init_plain") in started.stdout
    assert git(plain_dir, "rev-parse", "--git-dir").strip()
    assert subprocess.run(["git", "rev-list", "--count", "--all"], cwd=plain_dir, capture_output=True, text=True).stdout.strip() == "0"

    already = home.hyg(plain_dir, "project", "init")
    assert already.returncode == 1 and texts.ALREADY_HAS_GIT in already.stderr

    json_dir = home.root / "init_json"
    json_dir.mkdir()
    started_json = home.hyg(home.root, "project", "init", str(json_dir), "--json")
    assert started_json.returncode == 0, started_json.stderr
    body = json.loads(started_json.stdout)
    assert body["has_git"] is True and body["headline"] == texts.NOTHING_COMMITTED_HERE

    # Checkpoints lifecycle, secret isolation, confirmation, and --json.
    repo = home.folder("cp_repo")
    empty_list = home.hyg(repo, "project", "checkpoints")
    assert empty_list.returncode == 0 and words.PROJECT_NO_CHECKPOINTS in empty_list.stdout
    assert json.loads(home.hyg(repo, "project", "checkpoints", "--json").stdout) == {"checkpoints": []}

    secret_one = "HYG_CP_SECRET_ONE_49102"
    secret_two = "HYG_CP_SECRET_TWO_88310"
    (repo / "a.txt").write_text("saved a\n")
    (repo / "b.txt").write_text("saved b\n")
    (repo / ".env").write_text(f"TOKEN={secret_one}\n")

    saved = home.hyg(repo, "project", "save", "Before refactor")
    assert saved.returncode == 0, saved.stderr
    assert words.project_checkpoint_saved("Before refactor") in saved.stdout
    cp_id = saved.stdout.splitlines()[1].strip()
    assert cp_id

    saved_json = home.hyg(repo, "project", "save", "--json")
    assert saved_json.returncode == 0, saved_json.stderr
    second = json.loads(saved_json.stdout)
    assert second["kind"] == "by_hand" and second["id"]

    listed = home.hyg(repo, "project", "checkpoints")
    assert listed.returncode == 0 and "Before refactor" in listed.stdout and cp_id in listed.stdout
    listed_json = json.loads(home.hyg(repo, "project", "checkpoints", "--json").stdout)["checkpoints"]
    assert cp_id in [item["id"] for item in listed_json]

    # Explicit -C "" fails instead of falling back to cwd.
    empty_save = home.hyg(repo, "project", "save", "nope", "-C", "")
    assert empty_save.returncode == 1 and 'Folder not found: "".' in empty_save.stderr
    empty_restore = home.hyg(repo, "project", "restore", cp_id, "-C", "")
    assert empty_restore.returncode == 1 and 'Folder not found: "".' in empty_restore.stderr

    (repo / "a.txt").write_text("edited a\n")
    (repo / "b.txt").write_text("edited b\n")
    (repo / "extra.txt").write_text("new file\n")
    (repo / ".env").write_text(f"TOKEN={secret_two}\n")

    # Without a terminal, restore refuses before modifying anything.
    no_tty = home.hyg(repo, "project", "restore", cp_id)
    assert no_tty.returncode == 3 and "Needs confirmation in a terminal." in no_tty.stderr
    assert (repo / "a.txt").read_text() == "edited a\n"

    # Declining confirmation leaves every file untouched.
    declined = home.terminal(repo, "project", "restore", cp_id, "--file", "a.txt")
    declined.sees("n no")
    assert "a.txt" in declined.text and words.PROJECT_RESTORE_FATES["changed"] in declined.text
    declined.press("n")
    assert declined.ends() == 1
    assert (repo / "a.txt").read_text() == "edited a\n"

    # Confirming a single-file restore touches only that file and prints a scoped undo command.
    single = home.terminal(repo, "project", "restore", cp_id, "--file", "a.txt")
    single.sees("n no")
    assert "a.txt" in single.text
    single.press("y")
    single.sees(words.PROJECT_RESTORED)
    assert single.ends() == 0
    assert (repo / "a.txt").read_text() == "saved a\n"
    assert (repo / "b.txt").read_text() == "edited b\n"
    assert (repo / "extra.txt").exists()
    assert (repo / ".env").read_text() == f"TOKEN={secret_two}\n"
    assert "Undo with: hyg project restore " in single.text
    assert "--undo" in single.text and "--file=a.txt" in single.text

    # Full restore with --json prints pure JSON to stdout while confirming on /dev/tty.
    out_file = tmp_path / "restore.json"
    full = Terminal(
        [sys.executable, "-c", _CAPTURE_STDOUT, str(out_file), "project", "restore", cp_id, "--json"],
        home.env, repo,
    )
    full.sees("n no")
    assert "b.txt" in full.text and "extra.txt" in full.text
    assert words.PROJECT_RESTORE_FATES["removed"] in full.text
    full.press("y")
    assert full.ends() == 0
    restored = json.loads(out_file.read_text(encoding="utf-8"))
    assert restored["files"] == ["b.txt"]
    assert restored["moved_aside"] == ["extra.txt"]
    assert restored["before"]["kind"] == "before"
    assert (repo / "b.txt").read_text() == "saved b\n"
    assert not (repo / "extra.txt").exists()
    assert (repo / ".env").read_text() == f"TOKEN={secret_two}\n"

    # Single-file restore with --json outputs only that file.
    (repo / "a.txt").write_text("edited a2\n")
    single_json_file = tmp_path / "single.json"
    single_json = Terminal(
        [sys.executable, "-c", _CAPTURE_STDOUT, str(single_json_file), "project", "restore", cp_id, "--file", "a.txt", "--json"],
        home.env, repo,
    )
    single_json.sees("n no")
    single_json.press("y")
    assert single_json.ends() == 0
    assert json.loads(single_json_file.read_text(encoding="utf-8"))["files"] == ["a.txt"]
    assert (repo / "a.txt").read_text() == "saved a\n"

    # Non-JSON restore after HEAD moved displays branch_moved, moved_aside, and scoped undo.
    (repo / "extra2.txt").write_text("later file\n")
    git(repo, "commit", "--allow-empty", "-qm", "Move HEAD")
    full_plain = home.terminal(repo, "project", "restore", cp_id)
    full_plain.sees("n no")
    assert words.PROJECT_BRANCH_MOVED in full_plain.text
    assert "extra2.txt" in full_plain.text and words.PROJECT_RESTORE_FATES["removed"] in full_plain.text
    full_plain.press("y")
    full_plain.sees(words.PROJECT_RESTORED)
    assert full_plain.ends() == 0
    assert "Moved 1 new file to " in full_plain.text
    assert "Undo with: hyg project restore " in full_plain.text
    assert "--undo" in full_plain.text and "--file=extra2.txt" in full_plain.text

    # Neither secret marker appears in CLI output, JSON payloads, engine store, or checkpoint refs.
    combined = "".join([
        saved.stdout, saved.stderr, saved_json.stdout, saved_json.stderr,
        listed.stdout, listed.stderr, single.text, full.text, json.dumps(restored),
        single_json.text, full_plain.text,
    ])
    for marker in (secret_one, secret_two):
        assert marker not in combined
    _assert_no_secret_in_store_and_refs(home.root / "engine", repo, [secret_one, secret_two])

    # Restoring when nothing differs reports no changes cleanly.
    same_file = tmp_path / "same.json"
    same = Terminal(
        [sys.executable, "-c", _CAPTURE_STDOUT, str(same_file), "project", "restore", cp_id, "--json"],
        home.env, repo,
    )
    assert same.ends() == 0
    assert json.loads(same_file.read_text(encoding="utf-8")) == {
        "files": [], "moved_aside": [], "moved_to": None, "before": None,
    }

    missing = home.terminal(repo, "project", "restore", "does-not-exist")
    missing.sees(texts.NO_SUCH_CHECKPOINT)
    assert missing.ends() == 1


@pytest.mark.skipif(ENGINE is None, reason="The engine is not built: swift build --package-path engine")
def test_project_restore_subdir_expand_and_drift(home: Home) -> None:
    # --file resolves relative to the current directory, and the printed undo command works from there.
    sub_repo = home.folder("cp_sub_repo")
    sub = sub_repo / "sub"
    sub.mkdir()
    (sub_repo / "same.txt").write_text("root v1\n")
    (sub / "same.txt").write_text("sub v1\n")
    sub_cp = json.loads(home.hyg(sub_repo, "project", "save", "Sub base", "--json").stdout)["id"]
    (sub_repo / "same.txt").write_text("root v2\n")
    (sub / "same.txt").write_text("sub v2\n")

    scoped = home.terminal(sub, "project", "restore", sub_cp, "--file", "same.txt")
    scoped.sees("n no")
    assert "sub/same.txt" in scoped.text and "cp_sub_repo" in scoped.text
    scoped.press("y")
    scoped.sees(words.PROJECT_RESTORED)
    assert scoped.ends() == 0
    assert (sub / "same.txt").read_text() == "sub v1\n"
    assert (sub_repo / "same.txt").read_text() == "root v2\n"

    undo_line = next(line for line in scoped.text.splitlines() if "Undo with: " in line)
    undo_cmd = undo_line.split("Undo with: ", 1)[1].strip()
    undo_tokens = shlex.split(undo_cmd)
    assert undo_tokens[:3] == ["hyg", "project", "restore"]
    assert "--undo" in undo_tokens and "-C" in undo_tokens
    assert str(sub_repo.resolve()) in undo_tokens and "--file=sub/same.txt" in undo_tokens

    (sub_repo / "unrelated.txt").write_text("keep me\n")
    undone = home.terminal(sub, *undo_tokens[1:])
    undone.sees("n no")
    undone.press("y")
    assert undone.ends() == 0
    assert (sub / "same.txt").read_text() == "sub v2\n"
    assert (sub_repo / "same.txt").read_text() == "root v2\n"
    assert (sub_repo / "unrelated.txt").read_text() == "keep me\n"

    # Previews over 20 files show moved-aside files first and let the person press v for the rest.
    many_repo = home.folder("cp_many")
    for idx in range(1, 21):
        (many_repo / f"a{idx:02d}.txt").write_text("v1\n")
    many_id = json.loads(home.hyg(many_repo, "project", "save", "Many", "--json").stdout)["id"]
    for idx in range(1, 21):
        (many_repo / f"a{idx:02d}.txt").write_text("v2\n")
    for idx in range(1, 6):
        (many_repo / f"z{idx:02d}.txt").write_text("new\n")

    many = home.terminal(many_repo, "project", "restore", many_id)
    many.sees("view 5 more files")
    for idx in range(1, 6):
        assert f"z{idx:02d}.txt" in many.text
    assert words.PROJECT_RESTORE_FATES["removed"] in many.text
    assert "5 more" in many.text and "n no" in many.text
    assert "a20.txt" not in many.text
    many.press("v")
    many.sees("n no")
    for idx in range(16, 21):
        assert f"a{idx:02d}.txt" in many.text
    many.press("n")
    assert many.ends() == 1
    assert (many_repo / "a01.txt").read_text() == "v2\n"
    assert (many_repo / "z01.txt").exists()

    # Same path and change kind, but the content changed while the question was visible.
    (sub / "same.txt").write_text("sub v3\n")
    changed = home.terminal(sub, "project", "restore", sub_cp, "--file", "same.txt")
    changed.sees("n no")
    (sub / "same.txt").write_text("sub v4\n")
    changed.press("y")
    changed.sees(words.PROJECT_PREVIEW_CHANGED)
    changed.press("n")
    assert changed.ends() == 1
    assert (sub / "same.txt").read_text() == "sub v4\n"

    # Changes made while waiting at the prompt trigger a re-preview before restoring.
    drift_repo = home.folder("cp_drift")
    (drift_repo / "a.txt").write_text("v1\n")
    (drift_repo / "b.txt").write_text("v1\n")
    drift_id = json.loads(home.hyg(drift_repo, "project", "save", "Drift", "--json").stdout)["id"]
    (drift_repo / "a.txt").write_text("v2\n")

    drift = home.terminal(drift_repo, "project", "restore", drift_id)
    drift.sees("n no")
    (drift_repo / "b.txt").write_text("v2\n")
    drift.press("y")
    drift.sees(words.PROJECT_PREVIEW_CHANGED)
    drift.sees("n no")
    assert "b.txt" in drift.text
    assert (drift_repo / "a.txt").read_text() == "v2\n"
    assert (drift_repo / "b.txt").read_text() == "v2\n"
    drift.press("n")
    assert drift.ends() == 1
    assert (drift_repo / "a.txt").read_text() == "v2\n"
    assert (drift_repo / "b.txt").read_text() == "v2\n"


async def test_project_checkpoints_pagination_and_missing_fields(tmp_path: Path) -> None:
    folder = tmp_path / "repo"
    folder.mkdir()

    class _FakeKeyboard:
        async def key(self, allowed: str) -> str:
            return "y"

    class _FakeProjectMac:
        def __init__(self, answers: dict[str, Any]) -> None:
            self.answers = answers

        async def get(self, path: str, **_: Any) -> Any:
            return self.answers[path]

        async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> Any:
            return self.answers[path]

    def make_desk(answers: dict[str, Any], *argv: str, with_key: bool = False) -> tuple[HygDesk, io.StringIO]:
        out, err = io.StringIO(), io.StringIO()
        _, args, _ = read(["project", *argv])
        keyboard = _FakeKeyboard() if with_key else None
        return HygDesk(_FakeProjectMac(answers), Screen(out=out, err=err), keyboard, args), out  # type: ignore[arg-type]

    failed = {"is_looking": False, "is_complete": False, "pieces": []}
    incomplete, output = make_desk({"/api/project": failed}, "--json")
    assert await work.project(incomplete) == 1
    assert json.loads(output.getvalue()) == failed

    picture = {
        "is_looking": False, "pieces": [], "name": "Apple", "path": str(folder),
        "headline": "Everything is in main", "detail": None, "target": "main",
        "programs": [], "more_landed": 0, "checks": [],
    }
    older, old_output = make_desk({"/api/project": picture})
    assert await work.project(older) == 0
    assert "Everything is in main" in old_output.getvalue()
    unavailable, output = make_desk({"/api/project": {**picture, "running_problem": "Scan unavailable"}})
    assert await work.project(unavailable) == 0
    assert "Scan unavailable" in output.getvalue()

    sixteen = [{"id": f"cp-{i}", "title": f"Snap {i}"} for i in range(16)]
    desk_short, out_short = make_desk({"/api/project/checkpoints": {"checkpoints": sixteen}}, "checkpoints", str(folder))
    assert await work._checkpoints(desk_short) == 0
    assert "cp-14" in out_short.getvalue() and "cp-15" not in out_short.getvalue()
    assert "1 more: hyg project checkpoints --all" in out_short.getvalue()

    desk_all, out_all = make_desk({"/api/project/checkpoints": {"checkpoints": sixteen}}, "checkpoints", str(folder), "--all")
    assert await work._checkpoints(desk_all) == 0
    assert "cp-15" in out_all.getvalue() and "more:" not in out_all.getvalue()

    # Optional fields omitted by an older or newer helper do not raise KeyError.
    desk_init, _ = make_desk({"/api/project/init": {}}, "init", str(folder))
    assert await work._init_project(desk_init) == 0
    desk_list, _ = make_desk({"/api/project/checkpoints": {"checkpoints": [{"id": "c1"}]}}, "checkpoints", str(folder))
    assert await work._checkpoints(desk_list) == 0
    desk_save, _ = make_desk({"/api/project/checkpoints": {"id": "c2"}}, "save", "-C", str(folder))
    assert await work._save_checkpoint(desk_save) == 0
    desk_empty, _ = make_desk({"/api/project/checkpoints/c1/preview": {}}, "restore", "c1", "-C", str(folder), with_key=True)
    assert await work._restore_checkpoint(desk_empty, "c1") == 0
    desk_min, _ = make_desk(
        {
            "/api/project/checkpoints/c1/preview": {"changes": [{"path": "x.py"}]},
            "/api/project/checkpoints/c1/restore": {"files": ["x.py"]},
        },
        "restore", "c1", "-C", str(folder), with_key=True,
    )
    assert await work._restore_checkpoint(desk_min, "c1") == 0


def test_project_argument_parsing(home: Home) -> None:
    assert read(["project"])[0] == "project"
    assert read(["project", "--open"])[1].open is True
    assert read(["project", "--open", "/tmp/a"])[1].where == ["/tmp/a"]
    assert read(["project", "--open", "-C", "/tmp/a"])[1].folder == "/tmp/a"
    assert read(["project", "init", "/tmp/a", "--json"])[1].where == ["init", "/tmp/a"]
    assert read(["project", "checkpoints", "--all", "--json"])[1].all is True
    assert read(["project", "save", "Before", "refactor", "--json"])[1].where == ["save", "Before", "refactor"]
    parsed = read(["project", "restore", "8F2A", "--undo", "--file", "a.py", "--file", "b.py", "-C", "/tmp/a", "--json"])[1]
    assert (parsed.where, parsed.undo, parsed.file, parsed.folder, parsed.json) == (
        ["restore", "8F2A"], True, ["a.py", "b.py"], "/tmp/a", True,
    )
    drive, shown = ("C:", "C%3A%5Ctmp%5Cmy%20app%5C") if IS_WINDOWS else ("", "%2Ftmp%2Fmy%20app%2F")
    assert work.project_url(Path(f"{drive}/tmp/my app/a+b&c=d#e")) == f"hypergravity://project?path={shown}a%2Bb%26c%3Dd%23e"
    with pytest.raises(HygProblem):
        work.project_url(Path(f"{drive}/tmp/bad\nname"))

    for bad in (
        ["project", "--file", "a.py"],
        ["project", "--undo"],
        ["project", "init", "--file", "a.py"],
        ["project", "init", "--undo"],
        ["project", "save", "x", "--file", "a.py"],
        ["project", "save", "x", "--undo"],
        ["project", "checkpoints", "--file", "a.py"],
        ["project", "checkpoints", "--undo"],
        ["project", "--open", "--file", "a.py"],
        ["project", "--open", "--undo"],
        ["project", "--open", "--json"],
        ["project", "--open", "--all"],
        ["project", "init", "--all"],
        ["project", "save", "--all"],
        ["project", "restore", "8F2A", "--all"],
        ["project", "restore"],
        ["project", "restore", "8F2A", "extra"],
        ["project", "restore", "../bad"],
        ["project", "restore", "a/b"],
        ["project", "restore", "8F2A", "--file", "../out"],
        ["project", "restore", "8F2A", "--file", "/abs"],
        ["project", "restore", "8F2A", "--file", "."],
        ["project", "restore", "8F2A", "--file", ""],
        ["project", "init", "-C", "/a", "/b"],
        ["project", "checkpoints", "-C", "/a", "/b"],
        ["project", "--open", "-C", "/a", "/b"],
        ["project", "save", "x" * 121],
    ):
        with pytest.raises(HygProblem):
            read(bad)

    helped = home.hyg(home.root, "help", "all")
    assert helped.returncode == 0
    for text in ("--open [FOLDER]", "init", "checkpoints", "save [LABEL]", "restore ID [--file PATH] [--undo]"):
        assert text in helped.stdout


@pytest.mark.skipif(ENGINE is None, reason="The engine is not built")
def test_project_all_names_every_lost_line(home: Home) -> None:
    repo = home.folder("Über main")
    for i in range(6):
        branch = f"topic-{i}"
        copy = home.root / branch
        git(repo, "worktree", "add", "-qb", branch, str(copy))
        name = f"Größe {i}.txt"
        (copy / name).write_text(f"keep {i}\nmissing {i}\n")
        git(copy, "add", name)
        git(copy, "commit", "-qm", f"Add size {i}")
        git(repo, "merge", "--no-ff", "--no-commit", branch)
        (repo / name).write_text(f"keep {i}\n")
        git(repo, "commit", "-qam", f"Drop size {i}")
    shown = home.hyg(repo, "project", "--all")
    assert shown.returncode == 1, shown.stdout + shown.stderr
    for i in range(6):
        assert f"Größe {i}.txt" in shown.stdout, shown.stdout
        assert f"missing {i}" in shown.stdout
        assert f"Drop size {i}" in shown.stdout


def test_undo_single_merge(home: Home) -> None:
    folder = home.folder("one")
    assert home.hyg(folder, "--copy", "--edits", "[write new.txt]").returncode == 0
    copy = Path(home.last()["workspace_path"])
    assert home.hyg(folder, "land", "--yes").returncode == 0
    assert home.hyg(folder, "land", "--undo").returncode == 3
    assert (folder / "new.txt").exists()
    result = home.hyg(folder, "land", "--undo", "--yes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (folder / "new.txt").exists()
    assert (copy / "new.txt").exists()


def test_diff_ranges(home: Home) -> None:
    folder = home.folder("which")
    (folder / "already.txt").write_text("already")
    done = home.hyg(folder, "--edits", "[write new.txt]")
    assert done.returncode == 0, done.stderr
    turn = home.hyg(folder, "diff", "--turn", "--names")
    assert "new.txt" in turn.stdout and "already.txt" not in turn.stdout, turn.stderr
    assert "already.txt" in home.hyg(folder, "diff", "--main", "--names").stdout
    tip = git(folder, "rev-parse", "HEAD").strip()
    commit = home.hyg(folder, "diff", "--commit", tip, "--names")
    assert "days.py" in commit.stdout and "new.txt" not in commit.stdout, commit.stderr


@pytest.mark.skipif(ENGINE is None, reason="The engine is not built: swift build --package-path engine")
def test_project_copy_folder(home: Home) -> None:
    repo = home.folder("warm")
    (repo / ".gitignore").write_text("cache/\n")
    saved = home.hyg(repo, "project", "--copy-folder", "cache", "--json")
    assert saved.returncode == 0, saved.stderr
    assert json.loads(saved.stdout)["copy_folders"] == ["cache"]
    assert home.hyg(repo, "project", "--copy-folder", "../cache").returncode != 0
    assert home.hyg(repo, "project", "--copy-folder", ".env").returncode != 0
    cleared = home.hyg(repo, "project", "--no-copy-folders", "--json")
    assert json.loads(cleared.stdout)["copy_folders"] == []


def test_project_keep_ignored(home: Home) -> None:
    repo = home.folder("chosen")
    (repo / ".gitignore").write_text("data\n")
    (repo / "data").write_text("sample")
    saved = home.hyg(repo, "project", "save", "--keep-ignored", "data", "--json")
    assert saved.returncode == 0, saved.stderr
    assert json.loads(saved.stdout)["ignored"] == ["data"]
    cleared = home.hyg(repo, "project", "save", "--no-ignored", "--json")
    assert json.loads(cleared.stdout)["ignored"] == []


def test_review_large_paste_before_sending(monkeypatch):
    from hypergravity_server.hyg.__main__ import _review_paste, Screen
    replies = iter(["r", "e", "2", "changed", "f", "t", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    result = _review_paste("one\ntwo", Screen())
    assert result.startswith("~~~Paste-") and ".txt\none\nchanged\n~~~End-" in result
    assert _review_paste("one", Screen()) == "one"
    assert not _review_paste("cancel", Screen())


def test_plain_folder_shows_the_change_it_announces(home: Home) -> None:
    folder = home.root / "plain-changes"
    folder.mkdir()
    (folder / "already").write_text("here")
    (folder / ".gitignore").write_text("local.bin\n")
    (folder / "local.bin").write_text("left out")
    (folder / ".env").write_text("API_KEY=never-show-this-secret")
    made = home.hyg(folder, "--mode", "auto", "[write fresh.txt]")
    assert made.returncode == 0, made.stderr
    for flags in [(), ("--turn",)]:
        change = home.hyg(folder, "diff", *flags)
        assert change.returncode == 0 and "fresh.txt" in change.stdout, change.stderr
        assert "already" not in change.stdout and "never-show" not in change.stdout
    (folder / ".gitignore").unlink()
    assert "local.bin" not in home.hyg(folder, "diff", "--names").stdout
    assert home.hyg(folder, "go", "hello").returncode == 0
    assert "fresh.txt" in home.hyg(folder, "diff", "--names").stdout
    latest = home.hyg(folder, "diff", "--turn")
    assert latest.returncode == 0 and "fresh.txt" not in latest.stdout
    assert not (folder / ".git").exists()


def test_file_paste_preserves_indentation_and_final_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.hyg.__main__ import _one_message, _review_paste

    middle = "x\n" * 201
    source = io.StringIO(middle)
    monkeypatch.setattr(sys, "stdin", source)
    monkeypatch.setattr(select, "select", lambda *_: ([source] if source.tell() < len(middle) else [], [], []))
    replies = iter(["    start", "end  ", "e", "2", "    replacement", "f"])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    draft = _one_message()
    assert draft == "    start\n" + middle + "end  "
    file = _review_paste(draft, Screen())
    assert "\n    start\n    replacement\n" in file and "end  \n~~~End-" in file


def test_no_project_and_retitle(home: Home) -> None:
    folder = home.folder("retitle")
    result = home.hyg(folder, "ask", "--no-project", "why blue?")
    assert result.returncode == 0, result.stderr
    session = home.last()
    assert session["workspace_path"] != str(folder)
    renamed = home.hyg(folder, "retitle", session["id"])
    assert renamed.returncode == 0, renamed.stderr
    assert renamed.stdout.strip() == home.last()["title"] != session["title"]


def test_work_without_a_project(home: Home) -> None:
    beside = home.folder("beside")
    made = home.hyg(beside, "--no-project", "--mode", "auto", "[write list.md]", "a packing list")
    assert made.returncode == 0, made.stderr
    session = home.last()
    folder = Path(session["workspace_path"])
    assert session["without_project"] and session["agent_mode"] == "auto"
    assert folder.parent == home.root / "Hypergravity" and folder.name.endswith(" Write list md a packing list")
    assert (folder / "list.md").is_file() and not (beside / "list.md").exists()
    # A question about nothing leaves nothing, and the conversation goes on in the same place.
    asked = home.hyg(beside, "plan", "--no-project", "a week in Kyoto")
    assert asked.returncode == 0, asked.stderr
    trip = home.last()
    assert trip["agent_mode"] == "plan" and trip["without_project"] and not Path(trip["workspace_path"]).exists()
    assert home.hyg(beside, "go", "-s", trip["id"], "--mode", "auto", "[write kyoto.md]").returncode == 0
    assert (Path(trip["workspace_path"]) / "kyoto.md").is_file()

    done = home.hyg(beside, "project", "make", session["id"])
    assert done.returncode == 0 and folder.name in done.stdout, done.stderr
    assert "without_project" not in home.api("GET", f"/api/sessions/{session['id']}")["session"]
    again = home.hyg(beside, "project", "make", session["id"])
    assert again.returncode == 1 and words.HAS_PROJECT in again.stderr


async def test_an_older_helper_is_not_asked_to_work_without_a_project() -> None:
    from types import SimpleNamespace

    from hypergravity_server.hyg import commands

    seen: list[str] = []

    def before(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"bypass_modes": True})

    client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(before))
    async with Mac("http://127.0.0.1", "tok", client=client) as mac:
        desk: Any = SimpleNamespace(mac=mac, folder=Path("/x"), args=SimpleNamespace(no_project=True, mode=None, text="a table"))
        with pytest.raises(HygProblem, match=re.escape(str(words.NO_PROJECT_OLD))):
            await commands.place_for_new(desk)
        # It has always known questions.
        desk.args.mode = "ask"
        assert await commands.place_for_new(desk) == {"workspace_path": "hypergravity://question"}
    assert seen == ["/api/status"]


async def test_quiet_steps_persist_and_keep_failures(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from hypergravity_server.hyg import commands
    from hypergravity_server.hyg.follow import Follower
    from hypergravity_server.hyg.screen import Screen
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    tool = {"id": "1", "name": "run_command", "status": "completed", "output": "",
            "diff_preview": None, "arguments_json": '{"command":"npm test"}'}
    for setting in ("on", "off"):
        await commands.quiet(SimpleNamespace(args=SimpleNamespace(setting=setting)))
        follower = Follower(None, Screen(), None, "session")
        notes = []
        follower._note = lambda line, kind: notes.append(line)
        follower._step(tool)
        assert bool(notes) == (setting == "off")
        follower._step(tool | {"id": "2", "status": "error", "output": "3 failed, 2 passed"})
        assert "3 failed" in notes[-1]


def test_empty_folder_title_and_quiet(home: Home) -> None:
    folder = home.folder("no-project")
    first = home.hyg(folder, "ask", "--no-project", "explain this")
    assert first.returncode == 0, first.stderr
    original = home.last()
    other = home.hyg(folder, "ask", "--no-project", "one more")
    assert other.returncode == 0, other.stderr
    second = home.last()
    left, right = Path(original["workspace_path"]), Path(second["workspace_path"])
    assert left != right and left != folder and right != folder
    assert left.parent == right.parent == home.root / "Questions"
    assert not list(left.iterdir()) and not list(right.iterdir())
    changed = home.hyg(left, "go", "Now plan a garden")
    assert changed.returncode == 0, changed.stderr
    named = home.hyg(left, "retitle")
    assert named.returncode == 0, named.stderr
    assert "garden" in home.api("GET", f"/api/sessions/{original['id']}")["session"]["title"]
    assert home.hyg(folder, "quiet", "on").returncode == 0
    try:
        assert (home.root / "hyg-quiet").is_file()
    finally:
        assert home.hyg(folder, "quiet", "off").returncode == 0
    assert not (home.root / "hyg-quiet").exists()

def test_shared_snippets(home: Home) -> None:
    folder = home.folder("snippets")
    assert home.hyg(folder, "snip", "review", "--save", "Check both apps").returncode == 0
    assert home.api("GET", "/api/snippets") == {"review": "Check both apps"}
    assert "Check both apps" in home.hyg(folder, "snip", "review").stdout
    for name, text in [("review", "overwrite"), ("bad", "/stop"), ("space here", "test")]:
        home.api("POST", "/api/snippets", json={"name": name, "text": text})
    assert home.api("GET", "/api/snippets") == {"review": "Check both apps"}
    assert home.api("POST", "/api/snippets", json={"name": "review", "text": "Check both apps", "remove": True}) == {}


def test_project_icon(home: Home) -> None:
    import base64
    from hypergravity_server.project_icons import discover

    folder = home.folder("art")
    encoded = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
    png = base64.b64decode(encoded)
    (folder / "logo.png").write_bytes(b"<svg><script/></svg>")
    (folder / "favicon.png").write_bytes(png * 5000)
    (folder / "private.png").write_bytes(png)
    (folder / "logo.jpg").symlink_to(folder / "private.png")
    assert not discover(str(folder))
    mark = folder / "App/Assets.xcassets/AppIcon.appiconset/Icon.png"
    mark.parent.mkdir(parents=True)
    mark.write_bytes(png)
    home.api("POST", "/api/sessions", json={"workspace_path": str(folder)})
    route = "/api/project/icon"
    query = {"path": str(folder)}
    expected = {"image": "data:image/png;base64," + encoded}
    assert home.api("GET", route, params=query) == expected
    mark.unlink()
    assert home.api("GET", route, params=query) == expected
    assert home.api("POST", route, params=query, json={"image": ""}) == {"image": ""}
    mark.write_bytes(png)
    assert home.api("GET", route, params=query) == {"image": ""}
    assert home.api("POST", route, params=query, json={"image": encoded}) == expected


def test_project_icon_refresh_and_choice(home: Home) -> None:
    import base64
    import sqlite3

    blue = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPgUMoGAADLAJbUldPAAAAAAElFTkSuQmCC"
    orange = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4n8YAAAPNAWbDbP9aAAAAAElFTkSuQmCC"
    prefix = "data:image/png;base64,"
    folder = home.folder("orbit")
    path = str(folder)
    home.api("POST", "/api/sessions", json={"workspace_path": path})
    route = "/api/project/icon"
    query = {"path": path}

    def view(known: str = "") -> dict:
        return home.api("GET", route, params={**query, "known": known})

    def change(**body: str) -> dict:
        return home.api("POST", route, params=query, json=body)

    mark = folder / "logo.png"
    mark.write_bytes(base64.b64decode(blue))
    assert home.api("GET", route, params=query) == {"image": prefix + blue}
    mark.write_bytes(base64.b64decode(orange))
    assert home.api("GET", route, params=query) == {"image": prefix + orange}
    first = view()
    assert first["source"] == "automatic"
    assert "image" not in view(first["revision"])
    assert change(image=blue) == {"image": prefix + blue}
    assert view(first["revision"])["image"] == prefix + blue
    assert view()["source"] == "custom"
    assert change(source="automatic") == {"image": prefix + orange}
    assert change(image="") == {"image": ""}
    assert view()["source"] == "hidden"
    assert "detail" in change(source="automatic", image=blue)
    assert "detail" in change()
    assert view()["image"] == ""
    assert change(source="automatic") == {"image": prefix + orange}
    mark.unlink()
    assert view()["image"] == prefix + orange

    # Old records didn't distinguish project art from a chosen file.
    with sqlite3.connect(home.root / "helper.db") as db:
        db.execute("INSERT OR REPLACE INTO project_icons(path, picture) VALUES (?, ?)", (path, prefix + blue))
    mark.write_bytes(base64.b64decode(orange))
    assert view()["image"] == prefix + orange
    assert view()["can_restore"]
    assert change(source="saved") == {"image": prefix + blue}
    assert view()["source"] == "custom" and view()["image"] == prefix + blue
    with sqlite3.connect(home.root / "helper.db") as db:
        db.execute("INSERT OR REPLACE INTO project_icons(path, picture) VALUES (?, '')", (path,))
    assert view()["image"] == ""
    assert not view()["can_restore"]


def test_doctor(home: Home) -> None:
    folder = home.folder("doctor")
    for flags in ([], ["--fix"]):
        result = home.hyg(folder, "doctor", *flags)
        assert "Hypergravity on this computer is responding." in result.stdout, result.stderr
        assert "Conversations passed the storage check." in result.stdout
        assert "The relay is off." in result.stdout
        assert home.token not in result.stdout
