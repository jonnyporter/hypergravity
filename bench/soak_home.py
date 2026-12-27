"""Isolated Mac for the long run and the restart cases. Both listeners stay on loopback."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from websockets.sync.client import connect

SERVER = Path(__file__).resolve().parents[1] / "server"
SUPPORT = SERVER / "tests" / "support"
sys.path.insert(0, str(SUPPORT))
from fake_lmstudio import FakeLMStudio


def until(test: Callable[[], Any], timeout: float = 15) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := test():
            return result
        time.sleep(.025)
    raise TimeoutError(test.__qualname__)


def listener() -> socket.socket:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    assert sock.getsockname()[1] > 10240
    return sock


CHECK = "/usr/bin/grep -q repaired note.txt"


def fixtures() -> None:
    from hypergravity_server import main
    from hypergravity_server.night_power import PowerProbe

    # Test the night scheduler without polling the operator's keyboard or power state.
    main.PowerProbe = lambda: PowerProbe(
        battery_reader=lambda: "Now drawing from 'AC Power'\n -InternalBattery-0\t100%; charged",
        thermal_reader=lambda: "nominal", memory_pressure_reader=lambda: "normal",
        memory_reader=lambda: dict(memory_total_gb=32, memory_used_gb=12, memory_available_gb=20,
                                   swap_used_gb=0, is_memory_short=False),
        idle_reader=lambda: 1800, presence_reader=lambda: False,
    )

    if os.environ.get("SOAK_FIXED_CHECK") == "1":
        root = Path.cwd()
        if root != Path.home() or not root.name.startswith("year-") or not (root / "programs/claude").is_file():
            raise RuntimeError("Expected a temporary soak home")
        from hypergravity_server import work_checks
        from hypergravity_server.engine import Engine

        class FixtureEngine(Engine):
            async def ask(self, what: str, **given: Any) -> dict[str, Any]:
                if what == "run_check":
                    note = Path(given["path"]) / (given.get("folder") or ".") / "note.txt"
                    if given.get("command") != CHECK or not note.resolve(strict=True).is_relative_to(root):
                        raise ValueError("Only the fixture check can run")
                return await super().ask(what, **given)

        main.Engine = FixtureEngine
        work_checks.command_profile = lambda policy: None

    if case := os.environ.get("SOAK_CASE"):
        from soak_faults import instruments
        instruments(case)


def serve() -> None:
    from hypergravity_server import cli, config

    # Older helpers would launch another application just to ask for a network address.
    config._discover_tailscale_ip = lambda: None
    config._discover_lan_ip = lambda: "127.0.0.1"
    if os.environ.get("SOAK_CASE") != "upgrade":
        fixtures()
    local, phone = (socket.socket(fileno=int(fd)) for fd in sys.argv[1:3])
    cli.open_listening_sockets = lambda host, port: (local, phone)
    port = local.getsockname()[1]
    raise SystemExit(cli.main(["--app-owned", "--no-lms-autostart", "--port", str(port)]))


class Home:
    def __init__(self, root: Path, model: FakeLMStudio) -> None:
        assert model.port > 10240
        self.model = model
        self.root = root
        self.db = root / "helper.db"
        self.log = root / "helper.log"
        self.config = root / "config.json"
        self.bin = root / "programs"
        self.bin.mkdir()
        tmp = root / "tmp"
        tmp.mkdir()
        (root / "shell").symlink_to("/bin/sh")
        git = shutil.which("git")
        if not git or not Path(os.environ.get("HYPERGRAVITY_ENGINE", "")).is_file():
            raise RuntimeError("Set HYPERGRAVITY_ENGINE and put Git on PATH.")
        self.env = dict(
            HOME=str(root), TMPDIR=str(tmp), SHELL=str(root / "shell"), LANG="en_US.UTF-8", TERM="xterm-256color",
            PATH=f"{Path(sys.executable).parent}:{Path(git).parent}:/usr/bin:/bin:/usr/sbin:/sbin",
            PYTHONPATH=str(SERVER), PYTHONDONTWRITEBYTECODE="1", GIT_ALLOW_PROTOCOL="file",
            GIT_AUTHOR_NAME="Sam", GIT_COMMITTER_NAME="Sam",
            GIT_AUTHOR_EMAIL="sam@example.test", GIT_COMMITTER_EMAIL="sam@example.test",
            HYPERGRAVITY_ENGINE=os.environ["HYPERGRAVITY_ENGINE"], HYPERGRAVITY_KEYCHAIN="memory",
            HYPERGRAVITY_AGENTS_IN=str(self.bin), HYPERGRAVITY_ENGINES=str(root / "empty"),
            HYPERGRAVITY_CONFIG=str(self.config), HYPERGRAVITY_DB=str(self.db),
            HYPERGRAVITY_KEEP_KEY=secrets.token_hex(32), HYPERGRAVITY_HOST="127.0.0.1",
            HYPERGRAVITY_DISABLE_WORMHOLE="1", HYPERGRAVITY_DISABLE_MDNS="1",
            HYPERGRAVITY_LMS_BIN=str(SUPPORT / "fake_lms.py"), FAKE_LMS_STATE=str(model.state_path),
            HYPERGRAVITY_LM_STUDIO_URL=model.url,
        )
        if os.environ.get("SOAK_FIXED_CHECK") == "1":
            self.env["SOAK_FIXED_CHECK"] = "1"
        if suffix := os.environ.get("DIRHELPER_USER_DIR_SUFFIX"):
            self.env["DIRHELPER_USER_DIR_SUFFIX"] = suffix
        for program in ("codex", "claude", "open"):
            self.install(program)
        self.times: dict[str, list[float]] = defaultdict(list)

    def install(self, name: str) -> None:
        pending = self.bin / "new"
        pending.write_text(f"#!{sys.executable}\n" + (SUPPORT / "fake_agents.py").read_text())
        pending.chmod(0o700)
        pending.replace(self.bin / name)

    def git(self, folder: Path, *args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=folder, env=self.env, text=True, timeout=12).strip()

    def project(self, index: int) -> Path:
        folder = self.root / f"project-{index}"
        folder.mkdir()
        self.git(folder, "init", "-qb", "main")
        (folder / "table.csv").write_text("name,price\napple,10\npear,12\n")
        (folder / "note.txt").write_text("first\n")
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-qm", "Start")
        return folder

    @contextmanager
    def running(self) -> Iterator[None]:
        with listener() as local, listener() as phone, self.log.open("ab") as log:
            self.url = f"http://127.0.0.1:{local.getsockname()[1]}"
            self.phone = f"http://127.0.0.1:{phone.getsockname()[1]}"
            fds = local.fileno(), phone.fileno()
            self.helper = subprocess.Popen(
                [sys.executable, "-u", __file__, *map(str, fds)], cwd=self.root, env=self.env,
                pass_fds=fds, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
            )
        with httpx.Client(base_url=self.url, trust_env=False, timeout=15) as self.client:
            def alive() -> bool:
                if self.helper.poll() is not None:
                    raise RuntimeError("Helper exited before health")
                try:
                    return self.client.get("/health", timeout=.4).is_success
                except httpx.HTTPError:
                    return False

            try:
                until(alive, 25)
                token = json.loads(self.config.read_text())["token"]
                self.headers = {"Authorization": f"Bearer {token}"}
                self.client.headers.update(self.headers)
                yield
            finally:
                assert self.helper.stdin
                self.helper.stdin.close()
                try:
                    self.helper.wait(12)
                except subprocess.TimeoutExpired:
                    self.helper.kill()
                    self.helper.wait()
                    raise

    def call(self, method: str, path: str, **options: Any) -> Any:
        start = time.monotonic()
        reply = self.client.request(method, "/api/" + path, **options)
        route = "/".join(":id" if len(part) in (32, 36) else part for part in path.split("/"))
        self.times[f"{method} {route}"].append((time.monotonic() - start) * 1000)
        if not reply.is_success:
            raise AssertionError((method, path, reply.status_code, reply.text[:200]))
        return reply.json() if "application/json" in reply.headers.get("content-type", "") else reply.content

    def new(self, folder: Path, title: str, **options: Any) -> dict[str, Any]:
        body = dict(workspace_path=str(folder), title=title, **options)
        return self.call("POST", "sessions", json=body)

    def detail(self, sid: str) -> dict[str, Any]:
        return self.call("GET", "sessions/" + sid)

    def socket(self, sid: str) -> Any:
        return connect(self.url.replace("http:", "ws:") + "/ws/sessions/" + sid,
                       additional_headers=self.headers, proxy=None, open_timeout=5, close_timeout=2)

    def say(self, sid: str, text: str, **options: Any) -> None:
        start = time.monotonic()
        with self.socket(sid) as live:
            live.send(json.dumps(dict(type="send_message", content=text, **options)))
            end = time.monotonic() + 25
            while True:
                event = json.loads(live.recv(timeout=max(.01, end - time.monotonic())))
                if event["type"] == "error":
                    raise AssertionError(event["message"][:160])
                if event["type"] == "status" and event.get("state") == "idle" and event.get("last_run"):
                    self.times["WS send_message"].append((time.monotonic() - start) * 1000)
                    assert event["last_run"]["outcome"] == "completed", event["last_run"]["outcome"]
                    return


if __name__ == "__main__":
    serve()
