"""Finding the agents and signing in to them, on a Mac whose programs are all stand-ins."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from support.programs import script_program, take_away, there
from test_agents import EVERYONE, Desk, desk, put_stand_in  # noqa: F401

from hypergravity_server import platform, words
from hypergravity_server.agents import AgentInfo, catalog, checks, programs, setup
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.programs import Place
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.main import create_app

PROGRAMS = {"claude": "claude", "codex": "codex", "antigravity": "agy"}
CLAUDE_SUPPORT = Path("Library/Application Support/Claude")
CLAUDE_MAC = "claude.fixture/Contents/MacOS/claude"
IN_APP = {
    "Claude": str(CLAUDE_SUPPORT / "claude-code-fixed/a" / CLAUDE_MAC),
    "ChatGPT": "ChatGPT.fixture/Contents/Resources/codex-cli/bin/codex",
    "Gemini": "Gemini.fixture/Contents/Helpers/agy",
}
CLAUDE_APP = "Claude.fixture"
if sys.platform == "win32":
    CLAUDE_SUPPORT = Path("Claude-Data", programs._CLAUDE_PACKAGE.lower())
    CLAUDE_MAC = "claude.exe"
    IN_APP = {
        "Claude": str(CLAUDE_SUPPORT / "claude-code-fixed/a" / CLAUDE_MAC),
        "ChatGPT": str(Path("OpenAI/Codex/bin/9e1da79431da526b/codex.exe")),
    }
    CLAUDE_APP = f"Microsoft/WindowsApps/{programs._CLAUDE_PACKAGE}"
on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="Only an app on a Mac has its programs like this")
Gemini = pytest.param("antigravity", "Gemini", marks=on_a_mac)
Agent = dict[str, Any]


@pytest.fixture(autouse=True)
def stand_in_bundles(monkeypatch: pytest.MonkeyPatch) -> None:
    # The test sandbox denies execution inside .app bundles, even for our scripts.
    monkeypatch.setattr(programs, "_APP_SUFFIX", ".fixture")


class Mac:
    """A Mac with its programs, the person who has it, and the helper, asked as the apps do."""

    def __init__(self, helper: TestClient, folder: Path) -> None:
        self.helper, self.folder = helper, folder
        self.places: dict[str, Path] = {}
        self.said = ""
        put_stand_in(folder / "open")

    def install(self, id: str, app: str | None = None, *, signed_out: bool = False, version: str = "") -> None:
        if app == "Claude":
            (self.folder / CLAUDE_APP).mkdir(parents=True, exist_ok=True)
        if app == "ChatGPT" and sys.platform == "win32":
            (self.folder / "Microsoft/WindowsApps" / programs._CHATGPT_PACKAGE).mkdir(parents=True, exist_ok=True)
        program = self.folder / (IN_APP[app] if app else PROGRAMS[id])
        self.places[id] = program.parent
        if signed_out:
            self.put(id, f"signed-out-{PROGRAMS[id]}")
        if version:
            self.put(id, f"version-{PROGRAMS[id]}", version)
        put_stand_in(program)

    def types(self, program: str, *words: str) -> str:
        """What the person types in Terminal to start the one in this folder."""
        return programs.line_for_terminal([str(there(self.folder / program)), *words])

    def put(self, id: str, name: str, text: str = "") -> None:
        """Changes how the program is, see fake_agents.py."""
        self.places[id].mkdir(parents=True, exist_ok=True)
        (self.places[id] / name).write_text(text)

    def on_page(self, id: str, does: str) -> None:
        self.put(id, "person", does)

    def signs_in_elsewhere(self, id: str) -> None:
        (self.places[id] / f"signed-out-{PROGRAMS[id]}").unlink()

    def notes(self, id: str | None = None) -> str:
        """What the program was asked, or the browser."""
        file = (self.places[id] if id else self.folder) / "notes.jsonl"
        return file.read_text() if file.exists() else ""

    def ask(self, method: str, path: str, **more: Any) -> httpx.Response:
        answer = self.helper.request(method, f"/api/agents{path}", headers={"Authorization": "Bearer key"}, **more)
        self.said += answer.text
        return answer

    def agent(self, id: str, **how: bool) -> Agent:
        return next(a for a in self.ask("GET", "", params=how).json()["agents"] if a["id"] == id)

    def until(self, id: str, true: Callable[[Agent], Any], **how: bool) -> Agent:
        for _ in range(500):
            if true(agent := self.agent(id, **how)):
                return agent
            time.sleep(0.02)
        raise AssertionError(f"It stayed {agent}")

    def becomes(self, id: str, state: str, **how: bool) -> Agent:
        # What is left of its plan is read right after that.
        return self.until(id, lambda agent: agent["state"] == state and not agent["reads_usage"], **how)

    def look_again(self) -> None:
        for _ in range(3):
            self.ask("GET", "", params={"again": True})

    def sign_in(self, id: str, on: str = "mac") -> httpx.Response:
        return self.ask("POST", f"/{id}/sign-in", json={"on": on})


def running(folder: Path, patience: float = 10) -> str:
    if sys.platform == "win32":
        said = [json.loads(line) for notes in folder.rglob("notes.jsonl") for line in notes.read_text().splitlines()]
        seen, until = {one["pid"]: one["seen_at"] for one in said}, time.monotonic() + patience

        def is_left(pid: int) -> bool:
            # Within seconds Windows gives the number to another program, which then began after ours had said something.
            born = platform.process_start_time(pid)
            is_other = born and int(born, 16) / 10_000_000 - 11_644_473_600 > seen[pid]
            return not is_other and platform.is_process_alive(pid)

        left = set(seen)
        while (left := set(filter(is_left, left))) and time.monotonic() < until:
            time.sleep(0.05)  # Windows takes a moment to clear a program away that has ended.
        return " ".join(map(str, left))
    return subprocess.run(["/usr/bin/pgrep", "-fl", str(folder)], capture_output=True, text=True).stdout


@pytest.fixture
def mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Iterator[Mac]:
    async def path() -> str:
        return str(tmp_path / "programs")

    monkeypatch.setattr(catalog, "search_path", path)
    monkeypatch.setattr(catalog, "_FRESH_IN_VIEW", {"signed_out": 0.1, "problem": 0.1})
    monkeypatch.setattr(catalog, "_PAUSE_TIMES", 0)
    config = ServerConfig(token="key", default_workspace=str(tmp_path))
    app = create_app(config=config, db=Database(tmp_path / "test.db"), enable_mdns=False, enable_wormhole=False)
    with TestClient(app, client=("127.0.0.1", 50000)) as helper:
        mac = Mac(helper, tmp_path / "programs")
        yield mac
    # Whatever happened: nobody hears who is signed in, and nothing is left behind.
    assert "sam@example.com" not in mac.said + caplog.text and "Sam" not in mac.said
    assert not running(tmp_path / "programs")


# What the plan asks for


def test_who_only_has_the_app_of_the_maker_is_ready_without_a_click(mac: Mac) -> None:
    mac.install("codex", app="ChatGPT")
    codex = mac.becomes("codex", "ready")
    assert (codex["found_in"], codex["plan"], codex["version"]) == ("ChatGPT", "Plus", "9.9.9")
    assert codex["detail"] is None and codex["sign_in_on"] == [] and codex["models"]
    assert '"page"' not in mac.notes()


@pytest.mark.parametrize("app", [None, "ChatGPT"])
def test_one_click_and_the_page_of_the_maker_opens(mac: Mac, app: str | None) -> None:
    mac.install("codex", app, signed_out=True)
    codex = mac.becomes("codex", "signed_out")
    assert codex["sign_in_on"] == ["mac", "phone"] and codex["sign_in"] is None
    in_terminal = words.not_signed_in("Codex", mac.types("codex", "login"))
    assert codex["detail"] == (words.not_signed_in_app("Codex", app) if app else in_terminal)

    page = "https://auth.openai.com/oauth/authorize"
    now = {"state": "waiting", "on": "mac", "link": page, "code": None, "line": words.page_is_open("OpenAI")}
    assert mac.sign_in("codex").json()["sign_in"] == now
    assert mac.agent("codex")["sign_in"] == now and page in mac.notes()
    mac.on_page("codex", "signs in")
    assert mac.becomes("codex", "ready")["sign_in"] is None


def test_antigravity_opens_its_page_by_itself(mac: Mac) -> None:
    mac.install("antigravity", signed_out=True)
    agent = mac.becomes("antigravity", "signed_out")
    assert agent["detail"] == words.not_signed_in_mac_only("Antigravity", mac.types("agy", "login"))
    assert agent["sign_in_on"] == ["mac"]
    now = mac.sign_in("antigravity").json()["sign_in"]
    assert (now["state"], now["link"], now["code"]) == ("waiting", None, None)
    mac.on_page("antigravity", "signs in")
    mac.becomes("antigravity", "ready")
    # On the phone that would need a code that is a sign in itself.
    mac.put("antigravity", "signed-out-agy")
    mac.look_again()
    mac.becomes("antigravity", "signed_out")
    refused = mac.sign_in("antigravity", "phone")
    assert (refused.status_code, refused.json()["detail"]) == (409, words.only_on_the_mac("Antigravity"))


def test_from_the_phone_with_a_code(mac: Mac) -> None:
    mac.install("codex", signed_out=True)
    mac.becomes("codex", "signed_out")
    now = mac.sign_in("codex", "phone").json()["sign_in"]
    assert (now["state"], now["code"], now["link"]) == ("waiting", "ABCD-1234", "https://auth.openai.com/codex/device")
    assert mac.sign_in("codex", "phone").json()["sign_in"] == now
    assert mac.notes("codex").count("account/login/start") == 1, "the code stays, somebody is typing it"
    mac.on_page("codex", "signs in")
    mac.becomes("codex", "ready")
    assert '"page"' not in mac.notes(), "nothing opens on the Mac"


def test_whoever_closes_the_page_can_start_again(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    mac.install("codex", signed_out=True)
    mac.becomes("codex", "signed_out")
    monkeypatch.setattr(setup, "LONGEST_SECONDS", 0.6)
    assert mac.sign_in("codex").json()["sign_in"]["state"] == "waiting"
    ended = mac.until("codex", lambda a: a["sign_in"]["state"] == "failed")
    assert ended["state"] == "signed_out" and "Sign-in timed out" in ended["sign_in"]["line"]
    assert not running(mac.folder), "it does not wait any longer"
    # Nor does it say so forever.
    mac.until("codex", lambda a: a["sign_in"] is None)
    monkeypatch.setattr(setup, "LONGEST_SECONDS", 60)
    for _ in range(2):  # Also while the first page is still open.
        assert mac.sign_in("codex").json()["sign_in"]["state"] == "waiting"
    assert mac.notes().count('"page"') == 3
    mac.on_page("codex", "signs in")
    mac.becomes("codex", "ready")


@pytest.mark.parametrize(
    ("id", "version", "update"),
    [
        ("claude", "2.1.110", ("claude", "update")),
        ("codex", "0.155.2", ("codex", "update")),
        ("codex", "0.99.0", setup.INSTALL["codex"].command),  # It would take "update" for a task.
        ("antigravity", "1.5.0", ("agy", "update")),
    ],
)
def test_one_that_is_too_old(mac: Mac, id: str, version: str, update: str | tuple[str, ...]) -> None:
    mac.install(id, version=version)
    agent = mac.becomes(id, "too_old")
    update = update if isinstance(update, str) else mac.types(*update)
    assert agent["command"] == update
    assert agent["detail"] == words.too_old(agent["name"], version, update)
    assert mac.sign_in(id).json()["detail"] == agent["detail"]
    # The person updates it, and that is all.
    mac.put(id, f"version-{PROGRAMS[id]}", "9.9.9")
    mac.install(id)
    mac.becomes(id, "ready")


def test_an_app_that_is_too_old(mac: Mac) -> None:
    mac.install("codex", app="ChatGPT", version="0.155.0-alpha.16.4")
    codex = mac.becomes("codex", "too_old")
    assert (codex["found_in"], codex["version"]) == ("ChatGPT", "0.155.0-alpha.16.4")
    assert codex["detail"] == words.too_old_app("ChatGPT") and codex["command"] is None
    assert codex["install"]["page"] == "https://chatgpt.com/download"


def test_one_that_is_installed_while_the_helper_runs(mac: Mac) -> None:
    for id in EVERYONE:
        agent = mac.becomes(id, "missing")
        assert agent["detail"] == words.not_on_this_mac(agent["name"])
        fetches = "irm" if sys.platform == "win32" else "curl"
        assert agent["install"]["page"].startswith("https://") and fetches in agent["install"]["command"]
    gemini = "Gemini" if sys.platform == "darwin" else None
    mac.install("claude")
    mac.install("codex", app="ChatGPT")
    mac.install("antigravity", app=gemini)
    assert mac.agent("codex")["state"] == "checking"
    for id, app in zip(EVERYONE, (None, "ChatGPT", gemini), strict=True):
        agent = mac.becomes(id, "ready")
        assert (agent["found_in"], agent["install"]) == (app, None)
    take_away(there(mac.folder / "claude"))
    mac.becomes("claude", "missing")


# Finding


@pytest.fixture
def signed_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    async def verified(program: str, env: dict[str, str]) -> bool:
        return Path(program).is_relative_to(Path(os.environ["HYPERGRAVITY_AGENTS_IN"]) / CLAUDE_SUPPORT)

    monkeypatch.setattr(checks, "_signed_by_anthropic", verified)


@pytest.mark.parametrize(
    ("id", "app", "field", "value"),
    [
        ("claude", "Claude", "prompt", "hello"),
        ("codex", "ChatGPT", "method", "turn/start"),
        pytest.param("antigravity", "Gemini", "method", "session/prompt", marks=on_a_mac),
    ],
)
async def test_prefers_the_desktop_app_for_models_and_work(
    desk: Desk, signed_claude: None, id: str, app: str, field: str, value: str
) -> None:
    folder = desk.notes_file.parent
    (folder / CLAUDE_APP).mkdir(parents=True)
    if sys.platform == "win32":
        (folder / "Microsoft/WindowsApps" / programs._CHATGPT_PACKAGE).mkdir()
    desktop = folder / IN_APP[app]
    put_stand_in(desktop)
    desktop.with_name(f"version-{PROGRAMS[id]}").write_text("8.0.0")
    if id == "claude":
        models = [
            {"value": "default", "resolvedModel": "claude-opus-5-5"},
            {"value": "opus", "displayName": "Opus 5.6", "resolvedModel": "claude-opus-5-6"},
            {"value": "claude-opus-5-5", "displayName": "Opus 5.5"},
        ]
        response = {"request_id": "models", "subtype": "success", "response": {"models": models}}
        desktop.with_name("claude-init").write_text(json.dumps({"type": "control_response", "response": response}))
    infos = await desk.runner.agents.settled()
    agent = next(a for a in infos if a.id == id)
    assert (agent.found_in, agent.state, agent.version) == (app, "ready", "8.0.0")
    if id == "claude":
        assert (agent.models[0].stands_for, agent.models[1].name) == ("Opus 5.5", "Opus 5.6")
    session = await desk.session(id, model_id="opus" if id == "claude" else "default")
    assert await desk.says(session, "hello") == "completed"
    notes = [json.loads(line) for line in desktop.with_name("notes.jsonl").read_text().splitlines()]
    assert value in [n.get(field) for n in notes] and value not in desk.notes(field)
    if id == "claude":
        args = next(n["args"] for n in notes if "args" in n)
        assert args[args.index("--model") + 1] == "opus"


@pytest.mark.parametrize(("id", "app"), [("claude", "Claude"), ("codex", "ChatGPT"), Gemini])
def test_signed_in_fallback_until_desktop_signs_in(mac: Mac, signed_claude: None, id: str, app: str) -> None:
    mac.install(id)
    mac.install(id, app, signed_out=True)
    assert mac.becomes(id, "ready")["found_in"] is None
    mac.signs_in_elsewhere(id)
    assert mac.until(id, lambda a: a["found_in"] == app, in_view=True)["state"] == "ready"


def test_desktop_claude_replacement_and_removal(mac: Mac, signed_claude: None) -> None:
    mac.install("claude", version="2.1.352")
    assert mac.becomes("claude", "ready")["found_in"] is None
    mac.install("claude", "Claude", version="2.1.354")
    assert mac.until("claude", lambda a: a["found_in"] == "Claude")["version"] == "2.1.354"
    mac.install("claude", "Claude", version="2.1.358")
    mac.until("claude", lambda a: a["version"] == "2.1.358")
    (mac.folder / CLAUDE_APP).rmdir()
    assert mac.until("claude", lambda a: a["version"] == "2.1.352")["found_in"] is None


def test_claude_uses_the_active_mac_copy(mac: Mac, signed_claude: None) -> None:
    mac.install("claude", "Claude", version="2.1.354")
    root = mac.folder / CLAUDE_SUPPORT
    fixed = root / "claude-code-fixed"
    (fixed / "a.checked").touch()
    put_stand_in(fixed / "b" / CLAUDE_MAC)
    put_stand_in(root / "claude-code-vm/9.0.0/claude")
    put_stand_in(root / "claude-code/2.1.358/download" / CLAUDE_MAC)
    (root / "claude-code/predownload-version").write_text("2.1.358")
    assert mac.becomes("claude", "ready")["version"] == "2.1.354"
    (fixed / "b.checked").touch()
    mac.until("claude", lambda a: a["version"] == "9.9.9")
    for slot in ("a", "b"):
        take_away(there(fixed / slot / CLAUDE_MAC))
    mac.becomes("claude", "missing")
    put_stand_in(root / "claude-code/2.1.354/live" / CLAUDE_MAC)
    assert mac.becomes("claude", "ready")["found_in"] == "Claude"


def test_unverified_claude_is_never_started(mac: Mac) -> None:
    mac.install("claude", "Claude")
    assert mac.becomes("claude", "problem")["detail"] == words.CLAUDE_UNVERIFIED
    assert not mac.notes("claude")
    mac.install("claude")
    assert mac.becomes("claude", "ready")["found_in"] is None


def test_old_desktop_claude_falls_back(mac: Mac, signed_claude: None) -> None:
    mac.install("claude", "Claude", version="2.1.0")
    assert mac.becomes("claude", "too_old")["install"]["page"] == setup.APP_PAGES["Claude"]
    mac.install("claude")
    assert mac.becomes("claude", "ready")["found_in"] is None


def test_prefers_desktop_sign_in_when_neither_is_ready(mac: Mac) -> None:
    mac.install("codex", signed_out=True)
    mac.install("codex", "ChatGPT", signed_out=True)
    assert mac.becomes("codex", "signed_out")["found_in"] == "ChatGPT"
    mac.on_page("codex", "signs in")
    mac.sign_in("codex")
    assert mac.becomes("codex", "ready")["found_in"] == "ChatGPT"
    assert (mac.folder / "signed-out-codex").exists()


@on_a_mac
def test_codex_update_behind_an_unchanged_launcher(mac: Mac) -> None:
    mac.install("codex", "ChatGPT")
    assert mac.becomes("codex", "ready")["version"] == "9.9.9"
    mac.put("codex", "version-codex", "10.0.0")
    put_stand_in(mac.places["codex"].parent / "CodexCLI.fixture/Contents/MacOS/codex")
    mac.until("codex", lambda a: a["version"] == "10.0.0")


def test_takes_the_one_in_the_app_when_the_other_is_no_good(mac: Mac) -> None:
    mac.install("codex", version="0.155.0")
    mac.install("codex", app="ChatGPT")
    assert mac.becomes("codex", "ready")["found_in"] == "ChatGPT"

    broken = there(mac.folder / "codex")
    said = r"at file.js:1\n\033[31mError: Missing optional dependency.\033[0m\nNode.js v24.13.0\n"
    if sys.platform == "win32":
        script_program(mac.folder / "codex", f"import sys\nsys.stderr.write('{said}')\nsys.exit(1)\n")
    else:
        broken.write_text(f"#!/bin/sh\nprintf '{said}' >&2; exit 1\n")
    mac.look_again()
    assert mac.becomes("codex", "ready")["found_in"] == "ChatGPT"
    take_away(there(mac.places["codex"] / "codex"))
    codex = mac.becomes("codex", "problem")
    assert codex["detail"] == "Codex couldn’t start: Missing optional dependency."
    broken.write_text("#!/nowhere/node\n")
    says = "It isn’t a program that Windows can start" if sys.platform == "win32" else "No such file"
    assert mac.until("codex", lambda a: says in (a["detail"] or ""), in_view=True)["state"] == "problem"


@on_a_mac
@pytest.mark.parametrize("app", ["ChatGPT", "Codex"])
def test_never_starts_what_the_maker_has_taken_back(mac: Mac, app: str) -> None:
    old = mac.folder / f"{app}.fixture/Contents/Resources/codex"
    put_stand_in(old)
    os.symlink(old, mac.folder / "codex")  # The old app has also put itself on the search path.
    codex = mac.becomes("codex", "too_old")
    assert codex["detail"] == words.too_old_app(app) and codex["found_in"] == app
    assert codex["install"]["page"] == "https://chatgpt.com/download"
    assert not (old.parent / "notes.jsonl").exists()


def test_a_link_to_the_one_in_the_app_is_that_one(mac: Mac) -> None:
    mac.install("codex", app="ChatGPT", signed_out=True)
    os.symlink(mac.folder / IN_APP["ChatGPT"], mac.folder / "codex")
    codex = mac.becomes("codex", "signed_out")
    assert (codex["found_in"], codex["command"]) == ("ChatGPT", mac.types("codex", "login"))


@pytest.mark.parametrize(("plan", "shown"), [("prolite", "Pro 100"), ("team", "Business"), ("that of Sam", None)])
def test_the_plan_has_the_name_that_people_know(mac: Mac, plan: str, shown: str | None) -> None:
    mac.install("codex")
    mac.put("codex", "plan", plan)
    assert mac.becomes("codex", "ready")["plan"] == shown


def test_the_limits_go_with_the_account(mac: Mac) -> None:
    mac.install("codex")
    assert mac.becomes("codex", "ready")["usage"]
    mac.put("codex", "signed-out-codex")
    mac.look_again()
    assert mac.becomes("codex", "signed_out")["usage"] == []


async def test_works_with_the_one_in_the_app(desk: Desk) -> None:  # noqa: F811
    folder = desk.notes_file.parent
    take_away(there(folder / "codex"))
    if sys.platform == "win32":
        (folder / "Microsoft/WindowsApps" / programs._CHATGPT_PACKAGE).mkdir(parents=True)
    put_stand_in(folder / IN_APP["ChatGPT"])
    session = await desk.session("codex")
    assert await desk.says(session, "hello") == "completed"
    assert "turn/start" in (folder / IN_APP["ChatGPT"]).with_name("notes.jsonl").read_text()


def test_what_the_person_types(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    put_stand_in(tmp_path / "my tools" / "codex")
    place = Place(str(there(tmp_path / "my tools" / "codex")))
    monkeypatch.setattr(programs, "_login_path", "/usr/bin")
    starts = "& " if sys.platform == "win32" else ""  # PowerShell takes a name in quotes for a text.
    assert programs.typed(place, "login") == f"{starts}'{place.program}' login"
    monkeypatch.setattr(programs, "_login_path", f"/usr/bin{os.pathsep}{tmp_path / 'my tools'}")
    assert programs.typed(place, "login") == "codex login"


# Signing in


def test_claude_code_signs_in_with_its_own_program(mac: Mac) -> None:
    mac.install("claude", signed_out=True)
    claude = mac.becomes("claude", "signed_out")
    assert claude["sign_in_on"] == ["mac"] and claude["command"] == mac.types("claude", "auth", "login")
    assert claude["detail"] == words.not_signed_in_mac_only("Claude Code", claude["command"])
    assert mac.sign_in("claude").json()["sign_in"]["state"] == "waiting"
    now = mac.until("claude", lambda agent: agent["sign_in"]["link"])["sign_in"]
    # The whole address, although it is longer than a window is wide, for somebody whose browser didn't open.
    assert now["link"].startswith("https://claude.ai/oauth/authorize?") and now["link"].endswith("s" * 300)
    assert (now["line"], now["code"]) == (words.page_is_open("Anthropic"), None)
    # As if it had been typed in Terminal, and the program opens its page itself.
    assert '"login_in_a_terminal": true' in mac.notes("claude") and now["link"] in mac.notes()
    mac.on_page("claude", "signs in")
    ready = mac.becomes("claude", "ready")
    assert (ready["plan"], ready["sign_in"]) == ("Max", None)
    refused = mac.sign_in("claude", "phone")
    assert (refused.status_code, refused.json()["detail"]) == (409, words.already_signed_in("Claude Code"))


def test_claude_code_notices_a_sign_in_from_elsewhere(mac: Mac) -> None:
    mac.install("claude", signed_out=True)
    mac.becomes("claude", "signed_out")
    refused = mac.sign_in("claude", "phone")
    assert (refused.status_code, refused.json()["detail"]) == (409, words.only_on_the_mac("Claude Code"))
    assert "login_in_a_terminal" not in mac.notes("claude")
    mac.signs_in_elsewhere("claude")
    assert mac.becomes("claude", "ready", in_view=True)["plan"] == "Max"


def test_claude_code_shows_only_a_page_of_its_maker(mac: Mac) -> None:
    mac.install("claude", signed_out=True)
    mac.put("claude", "page", "https://claude.ai.example.net/oauth")
    mac.becomes("claude", "signed_out")
    mac.sign_in("claude")
    time.sleep(0.3)
    assert mac.agent("claude")["sign_in"]["link"] is None
    mac.ask("DELETE", "/claude/sign-in")
    assert not running(mac.folder)


def test_nothing_is_started_when_nobody_looks(mac: Mac) -> None:
    mac.install("codex", signed_out=True)
    mac.becomes("codex", "signed_out")
    before = mac.notes("codex").count("started")
    time.sleep(0.2)
    mac.signs_in_elsewhere("codex")
    for _ in range(3):
        assert mac.agent("codex")["state"] == "signed_out"
    assert mac.notes("codex").count("started") == before
    mac.becomes("codex", "ready", in_view=True)


def test_signed_in_elsewhere_while_the_page_is_open(mac: Mac) -> None:
    mac.install("codex", signed_out=True)
    mac.becomes("codex", "signed_out")
    assert mac.sign_in("codex").json()["sign_in"]["state"] == "waiting"
    mac.signs_in_elsewhere("codex")
    assert mac.becomes("codex", "ready", in_view=True)["sign_in"] is None
    refused = mac.sign_in("codex")
    assert (refused.status_code, refused.json()["detail"]) == (409, words.already_signed_in("Codex"))


@pytest.mark.parametrize("id", ["claude", "codex", "antigravity"])
def test_the_person_says_no(mac: Mac, id: str) -> None:
    mac.install(id, signed_out=True)
    mac.becomes(id, "signed_out")
    mac.sign_in(id)
    mac.on_page(id, "says no")
    failed = mac.until(id, lambda a: a["sign_in"]["state"] == "failed")
    maker = setup.WAYS[id].maker
    assert failed["state"] == "signed_out"
    assert failed["sign_in"]["line"] == words.not_let_in_because(maker, "access_denied")
    assert mac.ask("DELETE", f"/{id}/sign-in").json()["sign_in"] is None


@pytest.mark.parametrize("id", ["claude", "codex", "antigravity"])
def test_the_program_breaks_while_somebody_signs_in(mac: Mac, id: str) -> None:
    mac.install(id, signed_out=True)
    mac.becomes(id, "signed_out")
    mac.sign_in(id)
    mac.on_page(id, "breaks")
    failed = mac.until(id, lambda a: a["sign_in"]["state"] == "failed")
    # Its last line names an account. The fixture looks whether that got out.
    assert failed["sign_in"]["line"] == words.not_let_in(setup.WAYS[id].maker)


def test_an_account_without_codes(mac: Mac) -> None:
    mac.install("codex", signed_out=True)
    mac.put("codex", "gone", "chatgptDeviceCode")
    mac.becomes("codex", "signed_out")
    now = mac.sign_in("codex", "phone").json()["sign_in"]
    assert (now["state"], now["line"]) == ("failed", words.NO_CODES_ALLOWED)


@pytest.mark.parametrize(
    "page", ["https://openai.com.example.net/", "http://auth.openai.com/", "file:///etc", "nonsense"]
)
def test_opens_only_pages_of_the_maker(mac: Mac, page: str) -> None:
    mac.install("codex", signed_out=True)
    mac.put("codex", "page", page)
    mac.becomes("codex", "signed_out")
    now = mac.sign_in("codex").json()["sign_in"]
    assert (now["state"], now["link"], now["line"]) == ("failed", None, words.not_a_page_of("OpenAI"))
    assert '"page"' not in mac.notes()


def test_stops_waiting(mac: Mac) -> None:
    mac.install("codex", signed_out=True)
    mac.becomes("codex", "signed_out")
    mac.sign_in("codex")
    stopped = mac.ask("DELETE", "/codex/sign-in").json()
    assert (stopped["state"], stopped["sign_in"]) == ("signed_out", None)
    assert "account/login/cancel" in mac.notes("codex") and not running(mac.folder)


def test_the_helper_ends_while_somebody_signs_in(mac: Mac) -> None:
    for id in ("claude", "codex", "antigravity"):
        mac.install(id, signed_out=True)
        mac.becomes(id, "signed_out")
        mac.sign_in(id)
    assert running(mac.folder, patience=0)  # The fixture looks at what is left afterwards.


def test_needs_the_key(mac: Mac) -> None:
    for method, path in (("GET", ""), ("POST", "/codex/sign-in"), ("DELETE", "/codex/sign-in")):
        assert mac.helper.request(method, f"/api/agents{path}", json={"on": "mac"}).status_code == 401
    assert mac.sign_in("somebody").status_code == 422
    assert mac.sign_in("codex", "moon").status_code == 422


def test_unknown_and_added_agent_sign_in(mac: Mac) -> None:
    for method in ("POST", "DELETE"):
        answer = mac.ask(method, "/somebody/sign-in", json={"on": "mac"} if method == "POST" else None)
        assert (answer.status_code, answer.json()) == (422, {"detail": "Invalid agent ID."})

    added_id = "custom:mine"
    mac.folder.mkdir(parents=True, exist_ok=True)
    script = script_program(
        mac.folder / "my-agent",
        f"#!{sys.executable}\n"
        + """import json, sys
if "--version" in sys.argv:
    sys.exit(print("1.0.0"))
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        reply = {"result": {"protocolVersion": 1, "agentCapabilities": {}}}
    elif msg.get("method") == "session/new":
        reply = {"error": {"code": -32000, "message": "Authentication required"}}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], **reply}), flush=True)
""",
    )
    info = AgentInfo(
        id=added_id,
        name="My Agent",
        state="signed_out",
        kind="acp",
        detail=words.sign_in_with_program("My Agent"),
    )
    mac.helper.app.state.agent.agents._known[added_id] = catalog._Known(  # type: ignore[union-attr]
        info, program_path=str(script), acp_args=("acp",)
    )
    refused = mac.sign_in(added_id)
    assert (refused.status_code, refused.json()["detail"]) == (409, info.detail)
    stopped = mac.ask("DELETE", f"/{added_id}/sign-in")
    assert stopped.status_code == 200 and stopped.json()["id"] == added_id


def test_optional_builtin_is_discovered_for_sign_in(mac: Mac) -> None:
    missing = mac.sign_in("opencode")
    assert (missing.status_code, missing.json()) == (422, {"detail": "Invalid agent ID."})
    missing_stop = mac.ask("DELETE", "/opencode/sign-in")
    assert (missing_stop.status_code, missing_stop.json()) == (422, {"detail": "Invalid agent ID."})

    put_stand_in(mac.folder / "opencode")
    (mac.folder / "signed-out-opencode").write_text("")
    refused = mac.sign_in("opencode")
    assert refused.status_code == 409
    assert "OpenCode isn’t signed in." in refused.json()["detail"]

    put_stand_in(mac.folder / "kiro-cli")
    (mac.folder / "signed-out-kiro-cli").write_text("")
    stopped = mac.ask("DELETE", "/kiro/sign-in")
    assert stopped.status_code == 200 and stopped.json()["id"] == "kiro"


def answered(mac: Mac, tab: dict[str, Any], answer: str) -> int | None:
    """Types it once the program has asked, and gives the number it ends with."""
    said = ""
    code = None
    with mac.helper.websocket_connect(f"/ws/terminal/{tab['id']}", headers={"Authorization": "Bearer key"}) as line:
        while code is None:
            frame = line.receive_json()
            if frame["type"] == "output":
                said += base64.b64decode(frame["data"]).decode()
                if "1 or 2: " in said and answer:
                    line.send_json({"type": "input", "data": base64.b64encode(f"{answer}\r".encode()).decode()})
                    answer = ""
            elif frame["type"] == "exit":
                code = frame["code"]
    mac.said += said
    return code


def test_one_that_asks_questions_is_answered_in_the_app(mac: Mac) -> None:
    put_stand_in(mac.folder / "opencode")
    mac.places["opencode"] = mac.folder
    (mac.folder / "signed-out-opencode").write_text("")
    mac.look_again()
    agent = mac.becomes("opencode", "signed_out")
    assert agent["sign_in_asks"] and not agent["sign_in_on"]
    # The others have a page of their maker, or nobody has to sign in.
    assert mac.ask("POST", "/codex/sign-in/terminal").status_code == 409
    assert mac.ask("POST", "/unknown/sign-in/terminal").status_code == 409

    tab = mac.ask("POST", "/opencode/sign-in/terminal").json()
    assert tab["title"] == "OpenCode" and tab["status"] == "running"
    # A second click shows the one that is open.
    assert mac.ask("POST", "/opencode/sign-in/terminal").json()["id"] == tab["id"]
    assert answered(mac, tab, "2") == 1
    mac.look_again()
    mac.becomes("opencode", "signed_out")

    second = mac.ask("POST", "/opencode/sign-in/terminal").json()
    assert second["id"] != tab["id"]
    assert answered(mac, second, "1") == 0
    mac.look_again()
    ready = mac.becomes("opencode", "ready")
    assert not ready["sign_in_asks"]
    assert mac.notes("opencode").count('"login_in_a_terminal": true') == 2
    assert mac.ask("POST", "/opencode/sign-in/terminal").status_code == 409


def test_nothing_said_while_signing_in_is_kept(mac: Mac) -> None:
    put_stand_in(mac.folder / "opencode")
    mac.places["opencode"] = mac.folder
    (mac.folder / "signed-out-opencode").write_text("")
    mac.look_again()
    mac.becomes("opencode", "signed_out")
    logs = mac.helper.app.state.terminals.logs_dir
    tab = mac.ask("POST", "/opencode/sign-in/terminal").json()
    assert list(logs.rglob(f"{tab['id']}*"))
    answered(mac, tab, "1")
    for _ in range(300):
        if not list(logs.rglob(f"{tab['id']}*")):
            break
        time.sleep(0.02)
    assert not list(logs.rglob(f"{tab['id']}*"))
    assert mac.helper.get("/api/terminals", headers={"Authorization": "Bearer key"}, params={"session": tab["session_id"]}).json()["terminals"] == []


@pytest.mark.parametrize("id", EVERYONE)
async def test_a_message_for_one_that_is_not_signed_in(desk: Desk, id: str) -> None:  # noqa: F811
    session = await desk.session(id)
    assert await desk.says(session, "hello") == "completed"
    signed_out = desk.notes_file.with_name(f"signed-out-{PROGRAMS[id]}")
    signed_out.touch()
    desk.runner.agents.recheck(id)
    await desk.runner.agents.settled()
    assert await desk.says(session, "again") == "error"
    name = checks.AGENT_NAMES[id]
    assert (desk.event("error") or {})["message"] == words.sign_in_first(name)
    signed_out.unlink()
    assert await desk.says(session, "again") == "completed", "it is asked again before it says no"


async def test_a_turn_that_fails_makes_it_look(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("codex")
    assert await desk.says(session, "hello") == "completed"
    desk.notes_file.with_name("signed-out-codex").touch()
    assert await desk.says(session, "fail") == "error"
    states = {info.id: info.state for info in await desk.runner.agents.settled()}
    assert states["codex"] == "signed_out" and states["claude"] == "ready"


# What the makers change


@pytest.mark.parametrize(
    ("id", "gone", "part"),
    [
        ("claude", "plan", "--permission-mode"),
        ("claude", "auth", "auth status"),
        ("codex", "account/read", "account/read"),
        ("antigravity", "acp-1", "ACP version 1"),
    ],
)
def test_says_what_it_cannot_work_without(mac: Mac, id: str, gone: str, part: str) -> None:
    mac.install(id)
    mac.put(id, "gone", gone)
    agent = mac.becomes(id, "problem")
    assert agent["detail"] == words.no_longer_has(agent["name"], "9.9.9", part)
    # The same with one that is older than those Hypergravity was tried with: an update helps.
    before = {"claude": "2.1.300", "codex": "0.160.0", "antigravity": "1.6.0"}[id]
    mac.put(id, f"version-{PROGRAMS[id]}", before)
    mac.look_again()
    agent = mac.becomes(id, "too_old")
    assert agent["detail"] == words.too_old(agent["name"], before, mac.types(PROGRAMS[id], "update"))


@pytest.mark.parametrize(
    ("id", "gone", "note"),
    [
        ("claude", "--effort", words.no_longer_has("Claude Code", "9.9.9", "--effort")),
        ("codex", "model/list", words.TELLS_NO_MODELS),
        ("codex", "account/rateLimits/read", words.TELLS_NO_LIMITS),
        ("antigravity", "models", words.TELLS_NO_MODELS),
    ],
)
def test_goes_on_without_what_it_can_do_without(mac: Mac, id: str, gone: str, note: str) -> None:
    mac.install(id)
    mac.put(id, "gone", gone)
    agent = mac.becomes(id, "ready")
    settings = [words.ACP_SETTINGS] if id == "antigravity" else []
    assert agent["notes"] == [note, *settings, words.EXTERNAL_TAINT_BOUNDARY]
    if note == words.TELLS_NO_MODELS:  # There is always something to choose.
        assert [model["id"] for model in agent["models"]] == [agent["default_model"]] == ["default"]


@pytest.mark.parametrize("answer", ["[]", "{}", '{"requiresOpenaiAuth": true, "account": "somebody"}'])
def test_never_stays_at_looking(mac: Mac, answer: str) -> None:
    """Whatever an unknown Codex answers."""
    script = f"""#!{sys.executable}
import json, sys
if "--version" in sys.argv:
    sys.exit(print("codex-cli 10.0.0"))
for line in sys.stdin:
    if number := json.loads(line).get("id"):
        print(json.dumps({{"id": number, "result": json.loads({answer!r})}}), flush=True)
"""
    script_program(mac.folder / "codex", script)
    codex = mac.becomes("codex", "problem")
    assert "Hypergravity" in codex["detail"] and "update" in codex["detail"]


async def test_knows_every_word_claude_code_is_started_with(desk: Desk) -> None:  # noqa: F811
    used: set[str] = set()
    for mode in ("agent", "auto", "ask", "plan", "bypass"):
        for policy in ("workspace", "read_only"):
            session = await desk.session("claude", agent_mode="auto" if mode == "bypass" else mode,
                                         bypass=mode == "bypass", sandbox_policy=policy, model_id="opus")
            arguments = ClaudeCode("claude", {}, AgentTurn(desk.runner, session, "ref"), "ref")._arguments(session)
            used |= {word for word in arguments if word.startswith("--")}
            assert arguments[arguments.index("--permission-mode") + 1] in checks.CLAUDE_MODES
    assert used - {"--permission-prompt-tool"} == set(checks.CLAUDE_OPTIONS) - {"--resume"}


def test_claude_tells_its_limits_without_a_turn(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    limits = {
        "five_hour": {"utilization": 17, "resets_at": "2030-01-01T00:00:00+00:00"},
        "seven_day": {"utilization": 93.4, "resets_at": "2030-01-02T00:00:00+00:00"},
        "seven_day_opus": None,
        "model_scoped": [
            {"display_name": "Fable", "utilization": 100, "resets_at": None},
            {"display_name": None, "utilization": 3},
        ],
    }
    mac.install("claude")
    mac.put("claude", "claude-usage", json.dumps(limits))
    claude = mac.becomes("claude", "ready")
    assert [(u["name"], u["used"], u["resets_at"]) for u in claude["usage"]] == [
        ("5 hours", 0.17, 1893456000),
        ("Week", 0.934, 1893542400),
        ("seven day fable", 1, None),
    ]
    assert time.time() - claude["usage_at"] < 10
    # It says that it needs nothing about the conversations, because going through them takes long.
    asked = [json.loads(line) for line in mac.notes("claude").splitlines() if '"usage"' in line]
    assert [a["request"] for a in asked] == [{"subtype": "get_usage", "skip_behaviors": True}]
    # When one model has nothing left, the others can still work.
    workers = mac.helper.get("/api/workers", headers={"Authorization": "Bearer key"}).json()["agents"]
    assert next(w for w in workers if w["id"] == "claude")["outlook"]["used_up_until"] is None

    # The plan is used elsewhere, too. That is noticed when somebody looks, and not more often than makes sense.
    limits["five_hour"] = {"utilization": 21, "resets_at": "2030-01-01T00:00:00+00:00"}
    mac.put("claude", "claude-usage", json.dumps(limits))
    for _ in range(5):
        assert mac.agent("claude", in_view=True)["usage"][0]["used"] == 0.17
    monkeypatch.setattr(catalog, "_LIMITS_FRESH_SECONDS", 0)
    assert not mac.agent("claude")["reads_usage"]
    assert mac.agent("claude", in_view=True)["reads_usage"]
    mac.until("claude", lambda a: a["usage"][0]["used"] == 0.21, in_view=True)

    # One that doesn't say it keeps what is known, with the time from which it is.
    mac.put("claude", "claude-usage", "null")
    before = mac.until("claude", lambda a: not a["reads_usage"])
    mac.agent("claude", in_view=True)
    after = mac.until("claude", lambda a: not a["reads_usage"])
    assert (after["usage"], after["usage_at"]) == (before["usage"], before["usage_at"])


def test_codex_is_asked_for_its_limits_alone(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    mac.install("codex")
    assert mac.becomes("codex", "ready")["usage"][0]["used"] == 0.84
    monkeypatch.setattr(catalog, "_LIMITS_FRESH_SECONDS", 0)
    mac.put("codex", "codex-used", "85")
    # Everything else about it is looked at again much later.
    mac.put("codex", "version-codex", "9.9.10")
    codex = mac.until("codex", lambda a: a["usage"][0]["used"] == 0.85, in_view=True)
    assert codex["version"] == "9.9.9"


def test_antigravity_tells_its_limits(mac: Mac) -> None:
    mac.install("antigravity")
    usage = mac.until("antigravity", lambda a: a["usage"])["usage"]
    assert [(u["name"], round(u["used"], 2)) for u in usage] == [("5 hours", 0), ("Week", 0.6)]
    assert usage[0]["resets_at"] is None and usage[1]["resets_at"] == 1893456000
    # One that does not know the question would take it for a task.
    mac.put("antigravity", "version-agy", "1.5.21")
    before = mac.notes("antigravity").count("usage")
    mac.look_again()
    mac.until("antigravity", lambda a: a["version"] == "1.5.21")
    assert mac.notes("antigravity").count("usage") == before


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("Port 1455 is already in use.\nmore", "Port 1455 is already in use"),
        ("\x1b[31mCannot find\tnode\x07\x1b[0m", "Cannot find node"),
        ("No account for sam@example.com", None),
        (f"{'So it says. ' * 7}Look at sam@example.com", None),  # Also when the end is cut off.
        ("Bad key sk-0123456789012345678901234567890123", None),
        ("  \n", None),
        (
            "Missing optional dependency @openai/codex-darwin-arm64. Reinstall Codex: npm install -g "
            "@openai/codex@latest",
            "Missing optional dependency @openai/codex-darwin-arm64. Reinstall Codex: npm install -g",
        ),
    ],
)
def test_passes_on_no_names_and_no_keys(said: str, shown: str | None) -> None:
    assert setup.in_short(said) == shown


async def test_missing_cwd_reports_folder_not_program(tmp_path: Path) -> None:
    from hypergravity_server.agents.process import AgentProblem, AgentProcess

    gone = str(tmp_path / "deleted-folder")
    with pytest.raises(AgentProblem, match=r"doesn’t exist"):
        await AgentProcess.start([sys.executable, "-V"], cwd=gone, env={})


async def test_catalog_driver_rediscovers_missing_cached_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.agents.catalog import AgentCatalog, _Known
    from hypergravity_server.agents.checks import AgentInfo
    from hypergravity_server.agents.programs import Place

    fresh = tmp_path / "claude"
    fresh.write_text("#!/bin/sh\n")
    fresh.chmod(0o755)
    stale = str(tmp_path / "gone" / "claude")

    catalog = AgentCatalog()
    catalog._known["claude"] = _Known(
        info=AgentInfo(id="claude", name="Claude Code", state="ready", default_model="default"),
        place=Place(stale, "Claude"),
    )
    monkeypatch.setattr(
        "hypergravity_server.agents.catalog.find_places",
        lambda name, path: [Place(str(fresh), "Claude")],
    )
    driver = await catalog.driver("claude", object(), None)  # type: ignore[arg-type]
    assert catalog._known["claude"].place == Place(str(fresh), "Claude")
    assert driver._program == str(fresh)  # type: ignore[attr-defined]
