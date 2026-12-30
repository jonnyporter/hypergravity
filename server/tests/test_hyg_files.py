"""`hyg env` and `hyg edit` in a terminal of their own, with a real helper."""

from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
import time
import zlib
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
import pytest
from support.programs import python_program, script_program
from support.shell import HELPER, interruptible, needed, press_ctrl_c, with_somebody
from test_hyg import IS_WINDOWS, SUPPORT, TEST_PATH, Terminal, free_port

from support.rights import has_rights
from hypergravity_server.config import read_saved_config
from hypergravity_server.hyg import files, words
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.mac import APP_ID, HygProblem

SERVER_DIR = Path(__file__).resolve().parents[1]

SECRET = "sk_live_9ZqHYGsecret0123456789xyz"
OTHER = "sk_live_7YyHYGsecond9876543210abc"
REFUSED = "sk_live_5XxHYGrefused1122334455def"
PEM = "-----BEGIN PRIVATE KEY-----\nMIIabc+/=line1\nMIIdef+/=line2\n-----END PRIVATE KEY-----"

# Runs `hyg` in the same PTY while checking termios and unread bytes before and after, even across Ctrl-C.
_PTY_CHECKER = """\
import json, select, signal, subprocess, sys, termios

before = termios.tcgetattr(0)
signal.signal(signal.SIGINT, signal.SIG_IGN)
done = subprocess.run(
    [sys.executable, "-m", "hypergravity_server.hyg", *sys.argv[1:]],
    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
)
after = termios.tcgetattr(0)
unread = bool(select.select([0], [], [], 0.05)[0])
result = {
    "code": done.returncode,
    "same": after == before,
    "echo": bool(after[3] & termios.ECHO),
    "unread": unread,
}
if after != before:
    sys.stderr.write(f"\\nTERMIOS_DIFF: before={before!r} after={after!r}\\n")
    sys.stderr.flush()
sys.stdout.write("\\nTERMIOS_RESULT:" + json.dumps(result) + "\\n")
sys.stdout.flush()
"""

# Runs `hyg` in a background process group attached to the PTY so SIGTTOU would stop it if it touched termios.
_BG_CHECKER = """\
import json, subprocess, sys, termios

before = termios.tcgetattr(0)
done = subprocess.run(
    [sys.executable, "-m", "hypergravity_server.hyg", *sys.argv[1:]],
    stdin=0, capture_output=True, text=True, process_group=0, timeout=15,
)
after = termios.tcgetattr(0)
result = {
    "code": done.returncode,
    "same": after == before,
    "echo": bool(after[3] & termios.ECHO),
    "stderr": done.stderr,
}
sys.stdout.write("\\nBG_RESULT:" + json.dumps(result) + "\\n")
sys.stdout.flush()
"""

# The same on Windows, where the console keeps how it is set, and what was typed.
if IS_WINDOWS:
    _PTY_CHECKER = """\
import ctypes, json, signal, subprocess, sys

def about(ask):
    number = ctypes.c_uint()
    assert ask(ctypes.c_void_p(ctypes.windll.kernel32.GetStdHandle(-10)), ctypes.byref(number))
    return number.value

mode, waiting = ctypes.windll.kernel32.GetConsoleMode, ctypes.windll.kernel32.GetNumberOfConsoleInputEvents
before = about(mode)
signal.signal(signal.SIGINT, signal.SIG_IGN)
done = subprocess.run([*HYG, *sys.argv[1:]])
after = about(mode)
result = {"code": done.returncode, "same": after == before, "echo": bool(after & 4), "unread": bool(about(waiting))}
sys.stdout.write("\\nTERMIOS_RESULT:" + json.dumps(result) + "\\n")
sys.stdout.flush()
""".replace("HYG", repr(with_somebody([sys.executable, "-m", "hypergravity_server.hyg"])))


class Home:
    """Isolated helper, fake model server, and Git folders with PYTHONPATH preserved for subprocesses."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.port, self.model_port = free_port(), free_port()
        self.state = root / "models.json"
        (root / "Trash").mkdir()
        pythonpath = os.environ.get("PYTHONPATH")
        paths = [str(SERVER_DIR), *(pythonpath.split(os.pathsep) if pythonpath else [])]
        self.env = {
            **needed(root),
            "PATH": TEST_PATH,
            "SHELL": "/bin/false",
            "HOME": str(root),
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
            "PYTHONPATH": os.pathsep.join(dict.fromkeys(paths)),
            "HYPERGRAVITY_CONFIG": str(root / "config.json"),
            "HYPERGRAVITY_DB": str(root / "helper.db"),
            "HYPERGRAVITY_TRASH": str(root / "Trash"),
            "HYPERGRAVITY_ENGINE": "none",
            "HYPERGRAVITY_AGENTS_IN": str(root / "programs"),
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
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        fake = [
            str(SUPPORT / "fake_lmstudio.py"), "--port", str(self.model_port),
            "--state", str(self.state), "--delay", "0.002",
        ]
        helper = [*HELPER, "--port", str(self.port)]
        fake_log = root / "fake.log"
        helper_log = root / "helper.log"
        with fake_log.open("wb") as fake_out, helper_log.open("wb") as helper_out:
            self._running = [
                subprocess.Popen([sys.executable, *fake], stdout=fake_out, stderr=subprocess.STDOUT),
                subprocess.Popen(
                    helper, env=self.env, cwd=root, stdin=subprocess.PIPE,
                    stdout=helper_out, stderr=subprocess.STDOUT,
                ),
            ]
        try:
            self._wait_ready(helper_log, fake_log)
        except BaseException:
            self.close()
            raise
        self.token = read_saved_config(root / "config.json")["token"]

    def _wait_ready(self, helper_log: Path, fake_log: Path) -> None:
        end = time.monotonic() + 30
        while time.monotonic() < end:
            for name, proc, log in (("fake", self._running[0], fake_log), ("helper", self._running[1], helper_log)):
                if (code := proc.poll()) is not None:
                    raise AssertionError(f"{name} exited with {code}:\n{log.read_text(errors='replace')}")
            if self._answers(self.port, "/health") and self._answers(self.model_port, "/v1/models"):
                return
            time.sleep(0.05)
        raise AssertionError(
            f"Timed out waiting for helper.\nhelper.log:\n{helper_log.read_text(errors='replace')}\n"
            f"fake.log:\n{fake_log.read_text(errors='replace')}"
        )

    @staticmethod
    def _answers(port: int, path: str) -> bool:
        try:
            return httpx.get(f"http://127.0.0.1:{port}{path}", timeout=1, trust_env=False).status_code == 200
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        for process in self._running:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(5)

    def git(self, folder: Path, *args: str) -> str:
        who = ["-c", "user.name=Sam", "-c", "user.email=sam@example.com"]
        return subprocess.run(
            ["git", *who, *args], cwd=folder, env=self.env, check=True, capture_output=True, text=True
        ).stdout

    def folder(self, name: str) -> Path:
        folder = self.root / name
        folder.mkdir()
        self.git(folder, "init", "-q", "-b", "main")
        (folder / "days.py").write_text('def day_of(row):\n    day = row["date"]\n    return day\n')
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-qm", "Start")
        return folder

    def api(self, method: str, path: str, **more: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        return httpx.request(
            method, f"http://127.0.0.1:{self.port}{path}", headers=headers, timeout=20, trust_env=False, **more
        ).json()

    def hyg(self, folder: Path, *args: str, given: str | None = None) -> subprocess.CompletedProcess[str]:
        """Without a terminal, as a script would start it."""
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *args], env=self.env, cwd=folder, text=True,
            input=given, stdin=None if given is not None else subprocess.DEVNULL,
            capture_output=True, timeout=40, start_new_session=True,
        )


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Home]:
    made = Home(tmp_path_factory.mktemp("hyg_files").resolve())
    yield made
    made.close()


def project(home: Home, name: str) -> Path:
    """A Git folder registered as a known project in the helper."""
    folder = home.folder(name)
    home.api("POST", "/api/sessions", json={"workspace_path": str(folder), "title": name})
    return folder


def pty_checked(home: Home, folder: Path, *args: str) -> Terminal:
    """Starts `hyg` inside a PTY wrapper that reports exit code and terminal state afterwards."""
    return Terminal([sys.executable, "-c", _PTY_CHECKER, *args], home.env, folder)


def termios_result(terminal: Terminal) -> dict[str, Any]:
    terminal.sees("TERMIOS_RESULT:")
    assert terminal.ends() == 0
    line = next(line for line in terminal.text.splitlines() if line.startswith("TERMIOS_RESULT:"))
    return dict(json.loads(line.removeprefix("TERMIOS_RESULT:")))


def all_of(file: Path) -> bytes:
    try:
        return file.read_bytes()
    except PermissionError:
        if not IS_WINDOWS:
            raise
        # The helper holds some of its files by their first byte, and on Windows nobody else can read that one.
        with file.open("rb", buffering=0) as open_file:
            open_file.seek(1)
            return open_file.read()


def places_with(folder: Path, *values: str) -> list[str]:
    """Every file under `folder` containing any value or half of one."""
    found: list[str] = []
    for path in filter(Path.is_file, folder.rglob("*")):
        data = all_of(path)
        try:
            data += zlib.decompress(data)
        except zlib.error:
            pass
        if any(half.encode() in data for value in values for half in (value[: len(value) // 2 + 1], value[-18:])):
            found.append(path.relative_to(folder).as_posix())
    return sorted(found)


def make_fake_open(folder: Path) -> tuple[Path, Path]:
    """A stand-in for `/usr/bin/open` that records every invocation and opens no window."""
    log = folder / "opened.jsonl"
    script = script_program(
        folder / "fake_open",
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"with open({str(log)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
    )
    return script, log


def test_env_lists_names_and_missing(home: Home) -> None:
    folder = project(home, "listed")
    (folder / ".env.example").write_text("# From Stripe\nSTRIPE_KEY=\nEXAMPLE_ONLY=\nNODE_OPTIONS=--inspect\n")
    (folder / "src").mkdir()
    (folder / "src" / "billing.ts").write_text("const k = process.env.STRIPE_KEY!\nconst m = process.env.MAIL_KEY!\n")
    home.git(folder, "add", ".env.example", "src/billing.ts")
    home.git(folder, "commit", "-qm", "Add example and code")
    (folder / ".env").write_text(
        "\n".join([
            "# Dashboard key",
            f"STRIPE_KEY={SECRET}",
            "PORT=3000",
            "PORT=4000",
            "EMPTY=",
            f"VITE_SECRET={OTHER}",
            "NODE_OPTIONS=--inspect",
            "unreadable line",
        ]) + "\n"
    )

    done = home.hyg(folder, "env")
    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert ".env" in out
    assert "STRIPE_KEY" in out and words.ENV_HIDDEN in out and "Dashboard key" in out
    assert "PORT" in out and "4000" in out and words.ENV_TWICE in out
    assert "EMPTY" in out and words.ENV_EMPTY in out
    assert "VITE_SECRET" in out and words.ENV_PUBLIC in out
    assert "NODE_OPTIONS" in out and words.ENV_RISKY in out
    assert "Unreadable line: 8" in out
    assert words.ENV_MISSING in out
    assert "MAIL_KEY" in out and "src/billing.ts:2" in out
    assert "EXAMPLE_ONLY" in out and ".env.example" in out
    # Secret values never appear in stdout or stderr.
    for value in (SECRET, OTHER):
        assert value not in out + done.stderr

    # Works from a subdirectory and via -C.
    from_sub = home.hyg(folder / "src", "env")
    assert from_sub.returncode == 0 and "STRIPE_KEY" in from_sub.stdout
    from_elsewhere = home.hyg(home.root, "env", "-C", str(folder))
    assert from_elsewhere.returncode == 0 and "STRIPE_KEY" in from_elsewhere.stdout

    # A project with no `.env` files and no missing names says so cleanly.
    empty = project(home, "empty")
    none = home.hyg(empty, "env")
    assert none.returncode == 0 and words.ENV_NONE in none.stdout


def test_env_refuses_value_on_command_line_before_sending(home: Home, tmp_path: Path) -> None:
    seen: list[str] = []

    class Spy(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen.append(f"GET {self.path}")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def do_POST(self) -> None:  # noqa: N802
            seen.append(f"POST {self.path}")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), Spy)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        config = {"token": "t" * 32, "server_id": "spy", "port": server.server_port}
        (tmp_path / "config.json").write_text(json.dumps(config))
        env = {
            **home.env,
            "HYPERGRAVITY_CONFIG": str(tmp_path / "config.json"),
            "HYPERGRAVITY_DB": str(tmp_path / "spy.db"),
            "HYPERGRAVITY_APP": "/nowhere.app",
        }
        attempts = [
            ["env", "set", "STRIPE_KEY", REFUSED],
            ["env", "set", f"STRIPE_KEY={REFUSED}"],
            ["env", f"STRIPE_KEY={REFUSED}"],
            ["env", "set", "STRIPE_KEY", f"-{REFUSED}"],
            ["env", "set", "STRIPE_KEY", "--", f"-{REFUSED}"],
            ["env", "set", "STRIPE_KEY", ""],
            ["env", "-f", "set", "STRIPE_KEY", f"-{REFUSED}"],
        ]
        for argv in attempts:
            done = subprocess.run(
                [sys.executable, "-m", "hypergravity_server.hyg", *argv],
                env=env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
            )
            assert done.returncode == 2, argv
            assert "history" in done.stderr.lower(), done.stderr
            assert REFUSED not in done.stdout + done.stderr, argv
            assert seen == [], f"sent requests for {argv}: {seen}"

        # Dash-prefixed secrets and unknown flags never echo raw argv or reach the helper.
        pem_no_equals = "-----BEGIN PRIVATE KEY-----\nMIIabcNoEquals\n-----END PRIVATE KEY-----"
        other_bad = [
            (["env", f"-{REFUSED}"], REFUSED),
            (["env", pem_no_equals], "MIIabcNoEquals"),
            (["env", "set", f"-{REFUSED}"], REFUSED),
            (["env", "-C", f"-{REFUSED}"], REFUSED),
            (["env", "-C"], ""),
        ]
        for argv, secret in other_bad:
            done = subprocess.run(
                [sys.executable, "-m", "hypergravity_server.hyg", *argv],
                env=env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
            )
            assert done.returncode == 2, argv
            if secret:
                assert secret not in done.stdout + done.stderr, argv
            assert seen == [], f"sent requests for {argv}: {seen}"
    finally:
        server.shutdown()


def test_env_set_prompts_without_echo_and_restores_terminal(home: Home) -> None:
    folder = project(home, "prompted")
    there = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
    there.sees(words.env_prompt("STRIPE_KEY"))
    there.type(f"{SECRET}\n")
    result = termios_result(there)
    assert result == {"code": 0, "same": True, "echo": True, "unread": False}, there.text
    assert words.env_saved("STRIPE_KEY", ".env", 0) in there.text
    assert SECRET not in there.raw and SECRET[:14] not in there.raw and SECRET[-14:] not in there.raw

    env_file = folder / ".env"
    assert env_file.read_text() == f"STRIPE_KEY={SECRET}\n"
    assert has_rights(env_file, 0o600)
    assert home.git(folder, "status", "--porcelain") == ""

    # Updating preserves comments and other entries, and Backspace works without echo.
    env_file.write_text(f"# Keep this\nPORT=3000\nSTRIPE_KEY={SECRET}\n")
    again = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
    again.sees(words.env_prompt("STRIPE_KEY"))
    again.type(f"xx\x7f\x7f{OTHER}\n")
    again.sees("[y/N]")
    again.press("y")
    assert termios_result(again) == {"code": 0, "same": True, "echo": True, "unread": False}, again.text
    assert OTHER not in again.raw
    assert env_file.read_text() == f"# Keep this\nPORT=3000\nSTRIPE_KEY={OTHER}\n"

    # Multi-line paste is captured whole, never echoed, and leaves zero unread bytes in the TTY.
    pasted = pty_checked(home, folder, "env", "set", "PRIVATE_KEY")
    pasted.sees(words.env_prompt("PRIVATE_KEY"))
    pasted.type(f"{PEM}\n")
    assert termios_result(pasted) == {"code": 0, "same": True, "echo": True, "unread": False}
    for part in ("BEGIN PRIVATE", "MIIabc", "MIIdef", "END PRIVATE"):
        assert part not in pasted.raw
    shown = home.api(
        "POST", "/api/env/show", params={"project": str(folder)}, json={"path": ".env", "name": "PRIVATE_KEY"}
    )
    assert shown == {"value": f"{PEM}\n"}

    # Multi-line paste without a trailing newline is also captured whole.
    no_nl = pty_checked(home, folder, "env", "set", "SECOND_PEM")
    no_nl.sees(words.env_prompt("SECOND_PEM"))
    no_nl.type(PEM)
    assert termios_result(no_nl) == {"code": 0, "same": True, "echo": True, "unread": False}
    assert "MIIdef" not in no_nl.raw
    shown_second = home.api(
        "POST", "/api/env/show", params={"project": str(folder)}, json={"path": ".env", "name": "SECOND_PEM"}
    )
    assert shown_second == {"value": PEM}


def test_env_set_restores_terminal_on_ctrl_c_and_error(home: Home) -> None:
    folder = project(home, "interrupted")

    # Control-C mid-typing: nothing echoed, file untouched, terminal restored.
    partial = "sk_live_partialBeforeCtrlC99"
    cancelled = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
    cancelled.sees(words.env_prompt("STRIPE_KEY"))
    cancelled.type(partial)
    cancelled.look(0.1)
    cancelled.type("\x03")
    assert termios_result(cancelled) == {"code": 130, "same": True, "echo": True, "unread": False}
    assert partial not in cancelled.raw and "partialBefore" not in cancelled.raw
    assert not (folder / ".env").exists()

    # Rapid double Ctrl-C restores terminal cleanly without hanging.
    double = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
    double.sees(words.env_prompt("STRIPE_KEY"))
    double.type(partial)
    double.look(0.05)
    double.type("\x03\x03")
    assert termios_result(double) == {"code": 130, "same": True, "echo": True, "unread": False}
    assert partial not in double.raw
    assert not (folder / ".env").exists()

    # Return immediately followed by Ctrl-C never hangs or leaves echo disabled.
    raced = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
    raced.sees(words.env_prompt("STRIPE_KEY"))
    raced.type(f"{partial}\n\x03")
    raced_result = termios_result(raced)
    assert raced_result["same"] is True and raced_result["echo"] is True and raced_result["unread"] is False
    assert raced_result["code"] in (0, 130)
    assert partial not in raced.raw
    (folder / ".env").unlink(missing_ok=True)

    # Ctrl-D (EOF): clean error, file untouched, terminal restored.
    eof = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
    eof.sees(words.env_prompt("STRIPE_KEY"))
    eof.type("\x04")
    assert termios_result(eof) == {"code": 1, "same": True, "echo": True, "unread": False}
    assert words.ENV_NOTHING_ENTERED in eof.text
    assert not (folder / ".env").exists()

    # Server error after typing (read-only `.env`): nothing echoed, terminal restored.
    env_file = folder / ".env"
    env_file.write_text("STRIPE_KEY=old\n")
    env_file.chmod(0o444)
    try:
        denied = pty_checked(home, folder, "env", "set", "STRIPE_KEY")
        denied.sees(words.env_prompt("STRIPE_KEY"))
        denied.type(f"{SECRET}\n")
        denied.sees("[y/N]")
        denied.press("y")
        assert termios_result(denied) == {"code": 1, "same": True, "echo": True, "unread": False}
        assert SECRET not in denied.raw and SECRET[:14] not in denied.raw
        assert env_file.read_text() == "STRIPE_KEY=old\n"
    finally:
        env_file.chmod(0o600)


def test_env_set_ctrl_c_cancels_slow_pipe(home: Home) -> None:
    folder = project(home, "slow_pipe")
    read_fd, write_fd = os.pipe()
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "hypergravity_server.hyg", "env", "set", "STRIPE_KEY"],
            env=home.env, cwd=folder, stdin=read_fd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, **interruptible(),
        )
        os.close(read_fd)
        read_fd = -1
        os.write(write_fd, b"sk_live_partialPipe")
        time.sleep(1.0)
        assert proc.poll() is None, proc.stderr.read() if proc.stderr else ""
        press_ctrl_c(proc)
        out, err = proc.communicate(timeout=5)
        assert proc.returncode == 130, out + err
        assert "partialPipe" not in out + err
        assert not (folder / ".env").exists()
    finally:
        if read_fd >= 0:
            os.close(read_fd)
        os.close(write_fd)
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(5)


@pytest.mark.skipif(IS_WINDOWS, reason="A console of Windows has no programs in the background")
def test_env_set_in_background_does_not_stop_or_touch_terminal(home: Home) -> None:
    folder = project(home, "background")
    there = Terminal([sys.executable, "-c", _BG_CHECKER, "env", "set", "STRIPE_KEY"], home.env, folder)
    there.sees("BG_RESULT:")
    assert there.ends() == 0
    line = next(line for line in there.text.splitlines() if line.startswith("BG_RESULT:"))
    result = json.loads(line.removeprefix("BG_RESULT:"))
    assert result["code"] == 1 and result["same"] is True and result["echo"] is True
    assert words.ENV_NEEDS_TERMINAL in result["stderr"]
    assert not (folder / ".env").exists()


def test_env_set_accepts_piped_value_and_rm_removes_it(home: Home) -> None:
    folder = project(home, "piped")
    saved = home.hyg(folder, "env", "set", "STRIPE_KEY", given=f"{SECRET}\n")
    assert saved.returncode == 0, saved.stderr
    assert saved.stdout == words.env_saved("STRIPE_KEY", ".env", 0) + "\n"
    assert SECRET not in saved.stdout + saved.stderr
    env_file = folder / ".env"
    assert env_file.read_text() == f"STRIPE_KEY={SECRET}\n"
    assert has_rights(env_file, 0o600)

    # Multi-line private keys come through a pipe intact.
    pem_saved = home.hyg(folder, "env", "set", "PRIVATE_KEY", given=f"{PEM}\n")
    assert pem_saved.returncode == 0, pem_saved.stderr
    shown = home.api(
        "POST", "/api/env/show", params={"project": str(folder)}, json={"path": ".env", "name": "PRIVATE_KEY"}
    )
    assert shown == {"value": f"{PEM}\n"}

    # Without a terminal or pipe, setting a value is refused.
    no_input = home.hyg(folder, "env", "set", "OTHER")
    assert no_input.returncode == 1 and words.ENV_NEEDS_TERMINAL in no_input.stderr

    # Blank piped input changes nothing.
    blank = home.hyg(folder, "env", "set", "STRIPE_KEY", given="   \n")
    assert blank.returncode == 1 and words.ENV_NOTHING_ENTERED in blank.stderr
    assert f"STRIPE_KEY={SECRET}" in env_file.read_text()

    # Removing takes the name out and leaves the rest intact.
    assert home.hyg(folder, "env", "rm", "STRIPE_KEY").returncode == 3
    removed = home.hyg(folder, "env", "rm", "--yes", "STRIPE_KEY")
    assert removed.returncode == 0, removed.stderr
    assert removed.stdout == words.env_removed("STRIPE_KEY", ".env", 0) + "\n"
    assert "STRIPE_KEY" not in env_file.read_text() and "PRIVATE_KEY" in env_file.read_text()
    assert "STRIPE_KEY" not in home.hyg(folder, "env").stdout

    missing = home.hyg(folder, "env", "rm", "--yes", "STRIPE_KEY")
    assert missing.returncode == 1 and words.env_not_found("STRIPE_KEY") in missing.stderr


def test_env_values_leave_no_trace_anywhere(home: Home) -> None:
    folder = project(home, "marked")
    mark_tty = "sk_live_9ZqTTYmarked0123456789xyz"
    mark_pipe = "sk_live_8YpPIPEmarked9876543210abc"
    mark_cli = "sk_live_7XoCLImarked5566778899qrs"

    there = pty_checked(home, folder, "env", "set", "FIRST_KEY")
    there.sees(words.env_prompt("FIRST_KEY"))
    there.type(f"{mark_tty}\n")
    assert termios_result(there) == {"code": 0, "same": True, "echo": True, "unread": False}
    piped = home.hyg(folder, "env", "set", "SECOND_KEY", given=f"{mark_pipe}\n")
    assert piped.returncode == 0
    listed = home.hyg(folder, "env")
    refused = home.hyg(folder, "env", "set", "THIRD_KEY", mark_cli)
    assert refused.returncode == 2
    removed = home.hyg(folder, "env", "rm", "--yes", "FIRST_KEY")
    assert removed.returncode == 0

    all_output = "".join([
        there.raw, piped.stdout, piped.stderr, listed.stdout, listed.stderr,
        refused.stdout, refused.stderr, removed.stdout, removed.stderr,
    ])
    for value in (mark_tty, mark_pipe, mark_cli):
        assert value not in all_output and value[:16] not in all_output and value[-16:] not in all_output
    assert places_with(home.root, mark_pipe) == ["marked/.env"]
    assert places_with(home.root, mark_tty, mark_cli) == []


def test_env_works_in_copies_and_refuses_unknown_folders(home: Home) -> None:
    folder = project(home, "copied")
    (folder / ".env").write_text("KEY=one\n")
    session = home.api("POST", "/api/sessions", json={"workspace_path": str(folder), "title": "Copy", "own_copy": True})
    copy = Path(session["workspace_path"])
    assert (copy / ".env").read_text() == "KEY=one\n"

    # Changing in the project spreads to copies with the same old value.
    refused = home.hyg(folder, "env", "set", "KEY", given=f"{SECRET}\n")
    assert refused.returncode == 3 and SECRET not in refused.stdout + refused.stderr
    assert (folder / ".env").read_text() == (copy / ".env").read_text() == "KEY=one\n"
    updated = home.hyg(folder, "env", "set", "KEY", "--yes", given=f"{SECRET}\n")
    assert updated.returncode == 0 and words.env_saved("KEY", ".env", 1) in updated.stdout
    assert (folder / ".env").read_text() == (copy / ".env").read_text() == f"KEY={SECRET}\n"

    # Changing inside a copy stays in that copy.
    local = home.hyg(copy, "env", "set", "ONLY_IN_COPY", given=f"{OTHER}\n")
    assert local.returncode == 0 and words.env_saved("ONLY_IN_COPY", ".env", 0) in local.stdout
    assert "ONLY_IN_COPY" in (copy / ".env").read_text() and "ONLY_IN_COPY" not in (folder / ".env").read_text()

    # An unregistered folder is rejected by the helper.
    stranger = home.folder("unknown")
    denied = home.hyg(stranger, "env")
    assert denied.returncode == 1 and "isn’t one of your projects" in denied.stderr


def test_env_set_and_rm_respect_subfolder(home: Home) -> None:
    folder = project(home, "monorepo")
    api_dir = folder / "apps" / "api"
    web_dir = folder / "apps" / "web"
    web_src = web_dir / "src"
    api_dir.mkdir(parents=True)
    web_src.mkdir(parents=True)
    (api_dir / ".env").write_text("PORT=4000\nAPI=1\n")
    (web_dir / ".env").write_text("PORT=3000\nWEB=1\n")

    # Setting and removing from a subfolder edits that subfolder's `.env`, not a sibling's.
    set_web = home.hyg(web_dir, "env", "set", "PORT", "--yes", given="3001\n")
    assert set_web.returncode == 0 and words.env_saved("PORT", "apps/web/.env", 0) in set_web.stdout
    assert (web_dir / ".env").read_text() == "PORT=3001\nWEB=1\n"
    assert (api_dir / ".env").read_text() == "PORT=4000\nAPI=1\n"

    # Works from a nested child directory inside the subfolder too.
    set_nested = home.hyg(web_src, "env", "set", "PORT", "--yes", given="3002\n")
    assert set_nested.returncode == 0 and words.env_saved("PORT", "apps/web/.env", 0) in set_nested.stdout
    assert (web_dir / ".env").read_text() == "PORT=3002\nWEB=1\n"
    assert (api_dir / ".env").read_text() == "PORT=4000\nAPI=1\n"

    rm_web = home.hyg(home.root, "env", "-C", str(web_dir), "rm", "--yes", "PORT")
    assert rm_web.returncode == 0 and words.env_removed("PORT", "apps/web/.env", 0) in rm_web.stdout
    assert (web_dir / ".env").read_text() == "WEB=1\n"
    assert (api_dir / ".env").read_text() == "PORT=4000\nAPI=1\n"

    # A new key set at the project root targets `.env`, not an unrelated subdirectory's `.env`.
    root_set = home.hyg(folder, "env", "set", "ROOT_KEY", given=f"{SECRET}\n")
    assert root_set.returncode == 0 and words.env_saved("ROOT_KEY", ".env", 0) in root_set.stdout
    assert (folder / ".env").read_text() == f"ROOT_KEY={SECRET}\n"
    assert "ROOT_KEY" not in (api_dir / ".env").read_text()

    # When both root `.env` and `apps/web/.env` have the same name, running from `apps/web` edits `apps/web/.env`.
    (folder / ".env").write_text("SHARED=root\n")
    (web_dir / ".env").write_text("SHARED=web\nWEB=1\n")
    rm_shared = home.hyg(web_dir, "env", "rm", "--yes", "SHARED")
    assert rm_shared.returncode == 0 and words.env_removed("SHARED", "apps/web/.env", 0) in rm_shared.stdout
    assert (folder / ".env").read_text() == "SHARED=root\n"
    assert (web_dir / ".env").read_text() == "WEB=1\n"


def test_load_with_context(home: Home) -> None:
    done = home.hyg(home.root, "load", "coder-small-8b", "--context", "64K")
    assert done.returncode == 0, done.stderr
    loaded = json.loads(home.state.read_text())["loaded"]
    assert {"id": "coder-small-8b", "context_length": 65536} in loaded


def test_edit_opens_file_in_app(home: Home, tmp_path: Path) -> None:
    folder = home.folder("editing")
    fake_open, log = make_fake_open(tmp_path)
    env = {**home.env, "HYPERGRAVITY_OPEN": str(fake_open)}

    def run_edit(cwd: Path, *args: str, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "edit", *args],
            env=env | (extra or {}), cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
        )

    done = run_edit(folder, "days.py")
    assert done.returncode == 0, done.stderr
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, str((folder / "days.py").resolve())]

    with_app = run_edit(folder, "days.py", extra={"HYPERGRAVITY_APP": "/Applications/Hypergravity.app"})
    assert with_app.returncode == 0, with_app.stderr
    assert json.loads(log.read_text().splitlines()[-1]) == [
        "-a", "/Applications/Hypergravity.app", str((folder / "days.py").resolve()),
    ]

    # Works for a standalone file outside any project and with -C.
    alone = tmp_path / "note.txt"
    alone.write_text("hello\n")
    assert run_edit(home.root, str(alone)).returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, str(alone.resolve())]
    assert run_edit(home.root, "-C", str(folder), "days.py").returncode == 0
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, str((folder / "days.py").resolve())]

    # Works without a running helper, so opening a file does not wait for one.
    cold_env = {
        **env,
        "HYPERGRAVITY_CONFIG": str(tmp_path / "missing-config.json"),
        "HYPERGRAVITY_DB": str(tmp_path / "missing.db"),
    }
    cold = subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", "edit", "days.py"],
        env=cold_env, cwd=folder, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15,
    )
    assert cold.returncode == 0, cold.stderr
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, str((folder / "days.py").resolve())]

    # Missing file, empty path, folder, or bad -C folder fails without calling open.
    count_before = len(log.read_text().splitlines())
    missing = run_edit(folder, "no_such_file.py")
    assert missing.returncode == 1 and words.edit_not_found("no_such_file.py") in missing.stderr
    empty_arg = run_edit(folder, "")
    assert empty_arg.returncode == 1 and words.EDIT_EMPTY_PATH in empty_arg.stderr
    subdir = folder / "sub"
    subdir.mkdir()
    is_dir = run_edit(folder, "sub")
    assert is_dir.returncode == 1 and words.edit_is_folder("sub") in is_dir.stderr
    nope = tmp_path / "nope"
    bad_folder = run_edit(folder, "-C", str(nope), "days.py")
    assert bad_folder.returncode == 1 and words.edit_folder_not_found(str(nope.resolve())) in bad_folder.stderr
    loop_a, loop_b = tmp_path / "loop_a", tmp_path / "loop_b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    loop_folder = run_edit(folder, "-C", str(loop_a), "days.py")
    assert loop_folder.returncode == 1 and words.edit_folder_not_found(str(loop_a)) in loop_folder.stderr
    assert "Traceback" not in loop_folder.stderr
    ctrl_folder = run_edit(folder, "-C", str(tmp_path / "bad\x1b[31m"), "days.py")
    assert ctrl_folder.returncode == 1 and "\x1b" not in ctrl_folder.stderr
    assert len(log.read_text().splitlines()) == count_before

    # Without an override and with a nonexistent app, `/usr/bin/open` reports Hypergravity missing without a window.
    uninstalled = subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", "edit", "days.py"],
        env={**home.env, "HYPERGRAVITY_APP": "/nowhere.app"}, cwd=folder,
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
    )
    assert uninstalled.returncode == 1 and "isn’t installed on this computer" in uninstalled.stderr


def test_env_and_edit_argument_parsing(home: Home) -> None:
    assert read(["env"])[0] == "env" and read(["env"])[1].what == []
    assert read(["env", "set", "STRIPE_KEY"])[1].what == ["set", "STRIPE_KEY"]
    assert read(["env", "rm", "STRIPE_KEY"])[1].what == ["rm", "STRIPE_KEY"]
    assert read(["env", "-C", "/tmp/a=b", "set", "KEY"])[1].folder == "/tmp/a=b"
    assert read(["env", "--folder=/tmp/a=b", "set", "KEY"])[1].folder == "/tmp/a=b"
    assert read(["edit", "a.py", "b.py"])[1].files == ["a.py", "b.py"]
    assert read(["edit", "a.py"])[2] is files.edit and not inspect.iscoroutinefunction(files.edit)
    for bad in (
        ["env", "set"], ["env", "rm"], ["env", "rm", "A", "B"], ["env", "unknown"],
        ["env", "--", "-x"], ["env", "--", "-x", REFUSED], ["env", f"-{REFUSED}"],
        ["env", "-C"], ["env", "-C", f"-{REFUSED}"], ["edit"],
    ):
        with pytest.raises(HygProblem) as problem:
            read(bad)
        assert REFUSED not in str(problem.value)
    for with_value in (
        ["env", "set", "K", "V"], ["env", "set", "K=V"], ["env", "K=V"],
        ["env", "set", "K", "-V"], ["env", "-f", "set", "K", "-V"],
    ):
        with pytest.raises(HygProblem, match="history"):
            read(with_value)

    helped = home.hyg(home.root, "help", "all")
    assert helped.returncode == 0
    for command in ("hyg edit", "hyg env", "hyg env set", "hyg env rm"):
        assert command in helped.stdout
