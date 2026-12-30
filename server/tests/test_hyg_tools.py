"""`hyg tools` commands against a real helper, an older 404 helper, and fake desks."""

from __future__ import annotations

import io
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
import pytest
from support.programs import script_program
from support.shell import HELPER, ConsoleTerminal, needed, path_with

from hypergravity_server import words as texts
from hypergravity_server.hyg import tools
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.hyg.screen import Screen

if sys.platform != "win32":
    import pty

SERVER_DIR = Path(__file__).resolve().parents[1]
# Local copies avoid importing test_hyg -> test_agents, which hits a cycle in git_work/git_run.
TEST_PATH = path_with()
_CODES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Terminal:
    def __init__(self, argv: list[str], env: dict[str, str], folder: Path) -> None:
        self.pid, self._handle = pty.fork()
        if self.pid == 0:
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
        self.look(0.75)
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
        os.close(self._handle)
        os.waitpid(self.pid, 0)
        raise AssertionError(f"Still running:\n{self.text}")


def _write_fake_mcp(path: Path) -> Path:
    return script_program(
        path,
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    mid, method = msg.get('id'), msg.get('method')\n"
        "    if mid is None:\n"
        "        continue\n"
        "    if method == 'initialize':\n"
        "        result = {'protocolVersion': '2025-06-18', 'capabilities': {}, 'serverInfo': {'name': 'fake'}}\n"
        "    elif method == 'tools/list':\n"
        "        result = {'tools': [{'name': 'ping', 'description': 'Ping server', 'inputSchema': {'type': 'object'}}]}\n"
        "    else:\n"
        "        result = {'content': [{'type': 'text', 'text': 'ok'}]}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': result}) + '\\n')\n"
        "    sys.stdout.flush()\n",
    )


if sys.platform == "win32":
    Terminal = ConsoleTerminal  # type: ignore[misc,assignment]


def _write_skill(root: Path, folder: str, *, name: str, description: str, body: str) -> None:
    skill_dir = root / folder
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    scripts = skill_dir / "scripts"
    scripts.mkdir(exist_ok=True)
    (scripts / "run.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")


class ToolsHome:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.port = free_port()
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
            "HYPERGRAVITY_ENGINE": "none",
            "HYPERGRAVITY_AGENTS_IN": str(root / "programs"),
            "HYPERGRAVITY_HOST": "127.0.0.1",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
            "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9",
        }
        helper_log = root / "helper.log"
        with helper_log.open("wb") as out:
            self._proc = subprocess.Popen(
                [*HELPER, "--port", str(self.port)],
                env=self.env, cwd=root, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
            )
        end = time.monotonic() + 30
        while time.monotonic() < end:
            if (code := self._proc.poll()) is not None:
                raise AssertionError(f"helper exited with {code}:\n{helper_log.read_text(errors='replace')}")
            try:
                if httpx.get(f"http://127.0.0.1:{self.port}/health", timeout=1, trust_env=False).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.05)
        self.close()
        raise AssertionError(f"helper timed out:\n{helper_log.read_text(errors='replace')}")

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(5)

    def hyg(self, folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *args],
            env=self.env, cwd=folder, text=True, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=40, start_new_session=True,
        )

    def terminal(self, folder: Path, *args: str) -> Terminal:
        return Terminal([sys.executable, "-m", "hypergravity_server.hyg", *args], self.env, folder)


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ToolsHome]:
    made = ToolsHome(tmp_path_factory.mktemp("hyg_tools").resolve())
    yield made
    made.close()


class _FakeKeyboard:
    def __init__(self, *, lines: list[str] | None = None, keys: list[str] | None = None) -> None:
        self._lines = list(lines or ())
        self._keys = list(keys or ())

    async def line(self, *, or_empty: bool = False) -> str:
        return self._lines.pop(0) if self._lines else ""

    async def key(self, allowed: str) -> str:
        return self._keys.pop(0) if self._keys else "n"


class _FakeMac:
    def __init__(self, responses: dict[tuple[str, str], Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, Any]] = []

    async def get(self, path: str, **more: Any) -> Any:
        return self._handle("GET", path, more.get("params"))

    async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> Any:
        return self._handle("POST", path, body)

    async def delete(self, path: str) -> Any:
        return self._handle("DELETE", path, None)

    def _handle(self, method: str, path: str, payload: Any) -> Any:
        self.calls.append((method, path, payload))
        value = self.responses[(method, path)]
        if isinstance(value, Exception):
            raise value
        return value


def _desk(mac: _FakeMac, *argv: str, keyboard: _FakeKeyboard | None = None) -> tuple[Desk, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    _, args, _ = read(["tools", *argv])
    return Desk(mac, Screen(out=out, err=err), keyboard, args), out, err  # type: ignore[arg-type]


def test_tools_overview_skills_and_server_lifecycle(home: ToolsHome) -> None:
    empty = home.hyg(home.root, "tools")
    assert empty.returncode == 0, empty.stderr
    assert "Web" in empty.stdout and "Off" in empty.stdout
    assert "No MCP servers added yet" in empty.stdout
    assert "No skills found." in empty.stdout

    empty_json = home.hyg(home.root, "tools", "--json")
    assert empty_json.returncode == 0, empty_json.stderr
    assert json.loads(empty_json.stdout)["servers"] == []

    # Global and project skills (shadowing + unseen char warning), and HOME itself stays global.
    _write_skill(home.root / ".claude" / "skills", "check", name="check", description="Global check", body="curl https://example.com")
    _write_skill(home.root / ".claude" / "skills", "hidden-char", name="hidden-char", description="Has bidi", body="text \u202e hidden")
    proj = home.root / "harbor"
    _write_skill(proj / ".claude" / "skills", "check", name="check", description="Project check", body="echo local")

    from_home = home.hyg(home.root, "tools", "skills", "--json")
    assert from_home.returncode == 0, from_home.stderr
    home_skills = {s["name"]: s for s in json.loads(from_home.stdout)}
    assert home_skills["check"]["source"] == "claude" and home_skills["check"]["scope"] == "global"

    for home_arg in ("~", str(home.root)):
        via_flag = home.hyg(proj, "tools", "-C", home_arg, "--json")
        assert via_flag.returncode == 0, via_flag.stderr
        payload = json.loads(via_flag.stdout)
        flagged_skills = {s["name"]: s for s in payload["skills"]}
        assert flagged_skills["check"]["source"] == "claude" and flagged_skills["check"]["scope"] == "global"
        assert flagged_skills["check"]["projects"] == []
        assert any(f["name"] == "Claude Code" and f["kind"] == "agent" for f in payload["skill_folders"])

    listed_skills = home.hyg(proj, "tools", "skills")
    assert listed_skills.returncode == 0, listed_skills.stderr
    assert "Project check" in listed_skills.stdout
    assert "shadowed" in listed_skills.stdout
    assert "contains invisible characters" in listed_skills.stdout
    assert "mentions network" in listed_skills.stdout
    assert "Checked" in listed_skills.stdout

    # Non-TTY gate rejects `add` with exit 3.
    mcp_script = _write_fake_mcp(home.root / "fake_mcp.py")
    blocked = home.hyg(proj, "tools", "servers", "add", "--name", "Fake", "--command", str(mcp_script))
    assert blocked.returncode == 3
    assert "terminal" in blocked.stderr
    assert json.loads(home.hyg(proj, "tools", "servers", "--json").stdout) == []

    # Interactive PTY `add`: decline adds nothing; confirm adds and connects.
    declined = home.terminal(proj, "tools", "servers", "add", "--name", "Fake", "--command", str(mcp_script))
    declined.sees("does not receive your Hypergravity pairing key")
    declined.sees("[y/N]")
    declined.press("n")
    declined.sees("Nothing changed.")
    assert declined.ends() == 1
    assert json.loads(home.hyg(proj, "tools", "servers", "--json").stdout) == []

    added = home.terminal(proj, "tools", "servers", "add", "--name", "Fake", "--command", str(mcp_script), "--json")
    added.sees("Fake")
    added.sees("[y/N]")
    added.press("y")
    assert added.ends() == 0
    created = json.loads(next(line for line in reversed(added.text.splitlines()) if line.startswith("{")))
    server_id = created["id"]

    retried = home.hyg(proj, "tools", "servers", "retry", server_id, "--json")
    assert retried.returncode == 0, retried.stderr
    assert json.loads(retried.stdout)["state"] == "ready"

    listed = home.hyg(proj, "tools", "servers")
    assert listed.returncode == 0, listed.stderr
    assert "Fake" in listed.stdout and "Ready" in listed.stdout and server_id in listed.stdout

    stopped = home.hyg(proj, "tools", "servers", "stop", "Fake", "--yes", "--json")
    assert stopped.returncode == 0, stopped.stderr
    assert json.loads(stopped.stdout)["state"] == "stopped"

    # Remove requires confirmation in a terminal.
    rm_no_tty = home.hyg(proj, "tools", "servers", "remove", "Fake")
    assert rm_no_tty.returncode == 3 and "terminal" in rm_no_tty.stderr

    rm_no = home.terminal(proj, "tools", "servers", "remove", "Fake")
    rm_no.sees("Fake")
    rm_no.sees("[y/N]")
    rm_no.press("n")
    assert rm_no.ends() == 1
    assert len(json.loads(home.hyg(proj, "tools", "servers", "--json").stdout)) == 1

    rm_yes = home.terminal(proj, "tools", "servers", "remove", "Fake")
    rm_yes.sees("Existing sessions keep their history.")
    rm_yes.sees("[y/N]")
    rm_yes.press("y")
    rm_yes.sees("Removed Fake server.")
    assert rm_yes.ends() == 0
    assert json.loads(home.hyg(proj, "tools", "servers", "--json").stdout) == []


def test_older_helper_404_message(home: ToolsHome, tmp_path: Path) -> None:
    class OldHelper(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            body = json.dumps({"server_id": "old"} if self.path == "/health" else {"detail": "Not Found"}).encode()
            self.send_response(200 if self.path == "/health" else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            self._reply()

        def do_POST(self) -> None:  # noqa: N802
            self._reply()

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), OldHelper)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "old", "port": server.server_port}))
        env = {**home.env, "HYPERGRAVITY_CONFIG": str(cfg), "HYPERGRAVITY_DB": str(tmp_path / "old.db")}
        for argv in (
            ["tools"],
            ["tools", "servers"],
            ["tools", "skills"],
            ["tools", "servers", "stop", "x"],
            ["tools", "servers", "remove", "x"],
            ["tools", "servers", "retry", "x"],
        ):
            done = subprocess.run(
                [sys.executable, "-m", "hypergravity_server.hyg", *argv],
                env=env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
            )
            assert done.returncode == 1, argv
            assert texts.UPDATE_FOR_TOOLS in done.stderr, done.stderr

        old_add = Terminal([sys.executable, "-m", "hypergravity_server.hyg", "tools", "servers", "add"], env, tmp_path)
        old_add.sees(texts.UPDATE_FOR_TOOLS)
        assert old_add.ends() == 1
    finally:
        server.shutdown()
        server.server_close()


async def test_unit_states_add_flows_missing_fields_and_errors(tmp_path: Path) -> None:
    # Missing fields and null `enabled` stay safe, unknown providers/states stay visible, and problems sort first.
    mac = _FakeMac({
        ("GET", "/api/tools"): {
            "is_looking": True,
            "web": {"enabled": True, "provider": "brave"},
            "servers": [
                {"id": "s_off", "name": "Zeta", "state": "off"},
                {"id": "s_ready", "name": "Alpha", "state": "ready", "line": "Ready, 2 tools, global"},
                {"id": "s_fail", "name": "Beta", "state": "failed", "last_error": "Boom\x1b[31m\u202e"},
                {"id": "s_new", "name": "Gamma", "state": "paused\u200b"},
            ],
            "skills": [
                {"id": "sk1", "name": "notes", "enabled": None, "cues": ["gpu\u200b"], "source": "custom\u200b"},
            ],
        },
        ("POST", "/api/tools/servers/s_fail/retry"): {"id": "s_fail", "name": "Beta", "state": "failed", "last_error": "Down"},
        ("POST", "/api/tools/servers/s_ready/retry"): {"id": "s_ready", "name": "Alpha", "state": "too_many_tools"},
    })
    desk, out, err = _desk(mac)
    assert await tools.tools(desk) == 0
    text = out.getvalue()
    lines = text.splitlines()
    beta_i = next(i for i, line in enumerate(lines) if "Beta" in line)
    alpha_i = next(i for i, line in enumerate(lines) if "Alpha" in line)
    zeta_i = next(i for i, line in enumerate(lines) if "Zeta" in line)
    assert beta_i < alpha_i < zeta_i
    assert "On, Brave" in text and "DuckDuckGo" not in text
    assert "1 on" in text and "0 off" not in text
    assert "\x1b" not in text and "\u202e" not in text and "\u200b" not in text
    assert "\\u200b" in text
    assert "Checking MCP servers and skills" in err.getvalue()

    # Search miss escapes invisible characters from user target.
    with pytest.raises(HygProblem) as miss_exc:
        await tools.tools(_desk(mac, "servers", "stop", "nope\u200b")[0])
    assert "\u200b" not in str(miss_exc.value) and "\\u200b" in str(miss_exc.value)

    retry_fail, _, _ = _desk(mac, "servers", "retry", "Beta")
    assert await tools.tools(retry_fail) == 1
    assert mac.calls[-2] == ("GET", "/api/tools", None)
    retry_ok, _, _ = _desk(mac, "servers", "retry", "Alpha")
    assert await tools.tools(retry_ok) == 0

    # Server-specific 404 is preserved verbatim rather than replaced by UPDATE_FOR_TOOLS.
    missing_mac = _FakeMac({("GET", "/api/tools"): {"servers": [{"id": "s1", "name": "Linear"}]}, ("POST", "/api/tools/servers/s1/stop"): HygProblem("MCP server not found.")})
    stop_missing, _, _ = _desk(missing_mac, "servers", "stop", "s1")
    with pytest.raises(HygProblem, match="MCP server not found."):
        await tools.tools(stop_missing)
    assert missing_mac.calls[0] == ("GET", "/api/tools", None)

    # Ambiguous target lists matching IDs, and `remove` refuses without a TTY before deleting.
    dup_mac = _FakeMac({("GET", "/api/tools"): {"servers": [{"id": "s1", "name": "GitHub A"}, {"id": "s2", "name": "GitHub B"}]}})
    dup_desk, _, _ = _desk(dup_mac, "servers", "stop", "GitHub")
    with pytest.raises(HygProblem, match="s1") as dup_exc:
        await tools.tools(dup_desk)
    assert "s2" in str(dup_exc.value)

    rm_no_tty_mac = _FakeMac({("GET", "/api/tools"): {"servers": [{"id": "s1", "name": "Linear"}]}})
    rm_no_tty, _, _ = _desk(rm_no_tty_mac, "servers", "remove", "Linear")
    with pytest.raises(HygProblem, match="terminal"):
        await tools.tools(rm_no_tty)
    assert rm_no_tty_mac.calls == [("GET", "/api/tools", None)]
    assert all(method != "DELETE" for method, _, _ in rm_no_tty_mac.calls)

    # `add` TTY gate fires without hitting the helper.
    spy_mac = _FakeMac({})
    no_tty, _, _ = _desk(spy_mac, "servers", "add")
    with pytest.raises(HygProblem, match="terminal"):
        await tools.tools(no_tty)
    assert spy_mac.calls == []

    # Missing -C folder and older 404 helper both fail before any interactive prompt.
    class _FailKeyboard(_FakeKeyboard):
        async def line(self, *, or_empty: bool = False) -> str:
            raise AssertionError("should not prompt")

        async def key(self, allowed: str) -> str:
            raise AssertionError("should not confirm")

    missing_dir_mac = _FakeMac({("GET", "/api/tools"): {}})
    bad_dir_desk, _, _ = _desk(missing_dir_mac, "servers", "add", "-C", str(tmp_path / "missing"), keyboard=_FailKeyboard())
    with pytest.raises(HygProblem, match="Folder not found"):
        await tools.tools(bad_dir_desk)
    assert missing_dir_mac.calls == []

    old_add_mac = _FakeMac({("GET", "/api/tools"): HygProblem(tools._OLD_HELPER)})
    old_add_desk, _, _ = _desk(old_add_mac, "servers", "add", keyboard=_FailKeyboard())
    with pytest.raises(HygProblem, match=texts.UPDATE_FOR_TOOLS):
        await tools.tools(old_add_desk)

    # Interactive HTTP `add` sends expected body including oauth client_id.
    add_mac = _FakeMac({
        ("GET", "/api/tools"): {},
        ("POST", "/api/tools/servers"): {"id": "srv_1", "name": "Linear", "auth_kind": "oauth", "state": "connecting"},
    })
    kb = _FakeKeyboard(lines=["Linear", "http", "https://mcp.linear.app/mcp", "oauth", "cid_1", "global"], keys=["y"])
    add_desk, _, add_err = _desk(add_mac, "servers", "add", keyboard=kb)
    assert await tools.tools(add_desk) == 0
    assert add_mac.calls[-1][2] == {
        "name": "Linear", "transport": "http", "url": "https://mcp.linear.app/mcp",
        "auth_kind": "oauth", "client_id": "cid_1", "scope": "global",
    }
    assert "Sign in from This computer" in add_err.getvalue()

    # Interactive stdio `add` parses args and env names, rejects `=` values, and tolerates null reply.
    stdio_mac = _FakeMac({("GET", "/api/tools"): {}, ("POST", "/api/tools/servers"): None})
    stdio_kb = _FakeKeyboard(lines=["FS", "stdio", "npx", "-y @scope/mcp -- /work", "API_TOKEN, SECOND_KEY", "global"], keys=["y"])
    stdio_desk, stdio_out, stdio_err = _desk(stdio_mac, "servers", "add", keyboard=stdio_kb)
    assert await tools.tools(stdio_desk) == 0
    assert stdio_mac.calls[-1][2] == {
        "name": "FS", "transport": "stdio", "command": "npx",
        "args": ["-y", "@scope/mcp", "--", "/work"], "env_keys": ["API_TOKEN", "SECOND_KEY"],
        "auth_kind": "env", "scope": "global",
    }
    assert "FS" in stdio_out.getvalue() and "Add keys" in stdio_err.getvalue()

    secret_kb = _FakeKeyboard(lines=["FS", "stdio", "npx", "", "TOKEN=secret_val_99", "global"], keys=["y"])
    secret_desk, _, _ = _desk(_FakeMac({("GET", "/api/tools"): {}}), "servers", "add", keyboard=secret_kb)
    with pytest.raises(HygProblem) as secret_exc:
        await tools.tools(secret_desk)
    assert "secret_val_99" not in str(secret_exc.value)

    # `--client-id` alone defaults HTTP auth to oauth and prints the sign-in note.
    cid_mac = _FakeMac({
        ("GET", "/api/tools"): {},
        ("POST", "/api/tools/servers"): {"id": "srv_cid", "name": "Linear", "auth_kind": "oauth", "state": "connecting"},
    })
    cid_desk, _, cid_err = _desk(
        cid_mac, "servers", "add", "--name", "Linear", "--url", "https://mcp.linear.app/mcp",
        "--client-id", "cid_1", keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert await tools.tools(cid_desk) == 0
    assert cid_mac.calls[0] == ("GET", "/api/tools", None)
    assert cid_mac.calls[-1][2] == {
        "name": "Linear", "transport": "http", "url": "https://mcp.linear.app/mcp",
        "auth_kind": "oauth", "client_id": "cid_1", "scope": "global",
    }
    assert "Sign in from This computer" in cid_err.getvalue()

    # Partial flags keep prompting for omitted optional fields.
    partial_mac = _FakeMac({
        ("GET", "/api/tools"): {},
        ("POST", "/api/tools/servers"): {"id": "srv_p", "name": "Linear", "auth_kind": "oauth", "state": "connecting"},
    })
    partial_kb = _FakeKeyboard(lines=["http", "https://mcp.linear.app/mcp", "oauth", "cid_2", ""], keys=["y"])
    partial_desk, _, _ = _desk(partial_mac, "servers", "add", "--name", "Linear", keyboard=partial_kb)
    assert await tools.tools(partial_desk) == 0
    assert partial_mac.calls[-1][2] == {
        "name": "Linear", "transport": "http", "url": "https://mcp.linear.app/mcp",
        "auth_kind": "oauth", "client_id": "cid_2", "scope": "global",
    }

    # `-C` without `--scope` defaults scope to project for both shortcut and partial-flag flows.
    proj_dir = tmp_path / "harbor"
    proj_dir.mkdir()
    proj_real = str(proj_dir.resolve())
    proj_mac = _FakeMac({("GET", "/api/tools"): {}, ("POST", "/api/tools/servers"): {"id": "srv_s", "name": "Fake", "state": "connecting"}})
    proj_desk, _, _ = _desk(
        proj_mac, "servers", "add", "-C", str(proj_dir), "--name", "Fake", "--command", "/bin/echo",
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert await tools.tools(proj_desk) == 0
    assert proj_mac.calls[0] == ("GET", "/api/tools", None)
    assert proj_mac.calls[-1][2] == {
        "name": "Fake", "transport": "stdio", "command": "/bin/echo",
        "auth_kind": "none", "scope": "project", "projects": [proj_real],
    }

    proj_partial_mac = _FakeMac({("GET", "/api/tools"): {}, ("POST", "/api/tools/servers"): {"id": "srv_sp", "name": "Fake", "state": "connecting"}})
    proj_partial_kb = _FakeKeyboard(lines=["stdio", "/bin/echo", "", "", ""], keys=["y"])
    proj_partial_desk, _, _ = _desk(
        proj_partial_mac, "servers", "add", "-C", str(proj_dir), "--name", "Fake", keyboard=proj_partial_kb
    )
    assert await tools.tools(proj_partial_desk) == 0
    assert proj_partial_mac.calls[-1][2] == {
        "name": "Fake", "transport": "stdio", "command": "/bin/echo",
        "args": [], "env_keys": [], "auth_kind": "none", "scope": "project", "projects": [proj_real],
    }

    # Interactive header prompt rejects spaces and `=` before sending any request.
    for bad_header in ("Authorization Bearer secret_val_99", "X-Api-Key=secret_val_99"):
        hdr_mac = _FakeMac({("GET", "/api/tools"): {}})
        hdr_kb = _FakeKeyboard(lines=["API", "http", "https://example.com/mcp", "header", bad_header], keys=["y"])
        hdr_desk, _, _ = _desk(hdr_mac, "servers", "add", keyboard=hdr_kb)
        with pytest.raises(HygProblem) as hdr_exc:
            await tools.tools(hdr_desk)
        assert "secret_val_99" not in str(hdr_exc.value)
        assert all(method != "POST" for method, _, _ in hdr_mac.calls)

    # Interactive URL prompt rejects credentials before printing or sending.
    cred_mac = _FakeMac({("GET", "/api/tools"): {}})
    cred_kb = _FakeKeyboard(lines=["API", "http", "https://user:secret_pass_99@example.com/mcp"], keys=["y"])
    cred_desk, cred_out, cred_err = _desk(cred_mac, "servers", "add", keyboard=cred_kb)
    with pytest.raises(HygProblem, match="sign-in credentials") as cred_exc:
        await tools.tools(cred_desk)
    assert "secret_pass_99" not in str(cred_exc.value) + cred_out.getvalue() + cred_err.getvalue()
    assert all(method != "POST" for method, _, _ in cred_mac.calls)

    # `--auth env` without `--env-key` still prints the saved-keys instruction.
    env_mac = _FakeMac({
        ("GET", "/api/tools"): {},
        ("POST", "/api/tools/servers"): {"id": "srv_env", "name": "FS", "auth_kind": "env", "env_keys": [], "state": "connecting"},
    })
    env_desk, _, env_err = _desk(
        env_mac, "servers", "add", "--name", "FS", "--command", "/bin/echo", "--auth", "env",
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert await tools.tools(env_desk) == 0
    assert env_mac.calls[-1][2]["auth_kind"] == "env"
    assert "Add keys under This computer, Tools in Hypergravity." in env_err.getvalue()


def test_argument_parsing_and_help(home: ToolsHome) -> None:
    assert read(["tools"])[0] == "tools"
    assert read(["tools", "servers", "list", "--json"])[1].what == ["servers", "list"]
    assert read(["tools", "skills", "--json"])[1].what == ["skills"]
    parsed = read([
        "tools", "servers", "add", "--name", "FS", "--command", "npx",
        "--arg", "-y", "--arg", "@scope/mcp", "--arg", "--", "--arg", "/work",
    ])[1]
    assert parsed.server_args == ["-y", "@scope/mcp", "--", "/work"]
    assert read([
        "tools", "servers", "add", "--name", "API", "--url", "https://example.com",
        "--header", "X-Key", "--client-id", "cid_1", "--auth", "oauth",
    ])[1].auth == "oauth"

    for bad in (
        ["tools", "unknown"],
        ["tools", "servers", "stop"],
        ["tools", "servers", "remove"],
        ["tools", "servers", "retry"],
        ["tools", "servers", "add", "--env-key", "TOKEN=secret_val_99"],
        ["tools", "servers", "add", "--header", "Authorization: Bearer secret_val_99"],
        ["tools", "servers", "add", "--header", "Authorization Bearer secret_val_99"],
        ["tools", "servers", "add", "--header", "X-Api-Key=secret_val_99"],
        ["tools", "servers", "add", "--header", "X-Key\n"],
        ["tools", "servers", "add", "--url", "https://user:secret_pass_99@example.com/mcp"],
        ["tools", "servers", "add", "--name", "API", "--url", "https://example.com", "--header", "X-Key", "--client-id", "cid_1"],
        ["tools", "servers", "add", "--transport", "http", "--command", "npx"],
        ["tools", "servers", "add", "--transport", "stdio", "--url", "https://example.com"],
        ["tools", "servers", "add", "--name", "FS", "--command", "npx", "--timeout", "4"],
        ["tools", "servers", "add", "--name", "FS", "--command", "npx", "--timeout", "99999"],
        ["tools", "skills", "--name", "Linear"],
    ):
        with pytest.raises(HygProblem) as exc:
            read(bad)
        assert "secret_val_99" not in str(exc.value)
        assert "secret_pass_99" not in str(exc.value)

    helped = home.hyg(home.root, "help", "all")
    assert helped.returncode == 0
    for text in ("hyg tools", "hyg tools servers", "hyg tools skills"):
        assert text in helped.stdout
