"""The npm stand-in only writes to the terminal."""

import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_sure import see, yes

from hypergravity_server.agents import programs, updates
from tests.support.programs import shell_program, there

ON_WINDOWS = sys.platform == "win32"
# PowerShell takes a name in quotes for words, not for a program.
RUNS = "& " if ON_WINDOWS else ""


def test_only_update_the_checked_copy_when_idle(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = "/api/agents/pi/update"
    state = client.app.state
    folder = tmp_path / "programs"
    folder.mkdir(exist_ok=True)
    npm = shell_program(folder / "npm", "printf '%s' \"$*\"")
    monkeypatch.setattr(programs, "_login_path", str(folder))
    marks = programs.marks_of("npm", str(folder))
    offer = updates.Offer("1.0.1", "1.0.9", f"{RUNS}'{npm}' install -g test@1.0.9", marks, time.monotonic() + 60)
    state.agent.agents.offers["pi"] = offer
    assert client.post(path, json={}).status_code == 409
    view = see(client, "POST", path, {})
    assert view["facts"] == ["1.0.1 → 1.0.9", offer.command]
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path), "agent_id": "pi", "model_id": "default"})
    assert made.status_code == 200, made.text
    with monkeypatch.context() as patch:
        patch.setattr(state.agent, "is_running", lambda sid: sid == made.json()["id"])
        response = client.post(path, json={}, headers=yes(view))
        assert response.status_code == 409
        assert not state.terminals.list_terminals("install-pi")
    headers = yes(see(client, "POST", path, {}))
    response = client.post(path, json={}, headers=headers)
    assert response.status_code == 200, response.text
    assert "pi" not in state.agent.agents.offers
    for _ in range(1000 if ON_WINDOWS else 100):
        if not state.agent.agents.updating["pi"]():
            break
        time.sleep(0.02)
    assert not state.agent.agents.updating["pi"]()
    log = client.get(f"/api/terminals/{response.json()['id']}/log?as_text=true")
    if ON_WINDOWS:  # Its terminal draws the whole screen, also what isn't on it.
        assert "install -g test@1.0.9" in log.json()["text"]
    else:
        assert log.json()["text"] == "install -g test@1.0.9"


async def test_only_an_exact_npm_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    npm = there(tmp_path / "npm")
    npm.touch(mode=0o755)
    program = tmp_path / updates.PACKAGES["pi"] / "bin/pi"
    latest = "1.10.0"

    async def run(argv: list[str], env: dict[str, str], limit: int, *, cwd: str) -> tuple[int, str, str]:
        assert "TOKEN" not in env and cwd != str(tmp_path)
        assert argv[0] == str(npm)
        return 0, str(tmp_path) if argv[1] == "root" else latest, ""

    monkeypatch.setattr(updates.process, "run", run)
    offer = await updates.check("pi", "pi", str(program), "1.9.1", str(tmp_path))
    assert offer and offer.command == "npm install -g --ignore-scripts @earendil-works/pi-coding-agent@1.10.0 --registry=https://registry.npmjs.org/"
    assert updates.version(offer.latest) > updates.version(offer.current)
    assert await updates.check("pi", "pi", str(tmp_path / "pi"), "1.9.1", str(tmp_path)) is None
    latest = "1.10.2 extra"
    with pytest.raises(ValueError):
        await updates.check("pi", "pi", str(program), "1.9.1", str(tmp_path))


@pytest.mark.parametrize("manager", ["pnpm", "bun", "volta", "formula", "cask", "claude", "codex", "opencode", "kiro",
                                     "grok", "fx", "copilot", "antigravity"])
async def test_only_the_manager_that_owns_the_program(
    manager: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    if ON_WINDOWS and manager in ("formula", "cask"):
        pytest.skip("Windows has no Homebrew")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    agent = manager if manager in updates.NATIVE else "codex"
    name = {"kiro": "kiro-cli", "antigravity": "agy"}.get(agent, agent)
    package = updates.PACKAGES.get(agent, "")
    folder = tmp_path / ".local/bin"
    real = tmp_path / "node_modules" / package / "bin" / name
    tool = manager
    if manager == "volta":
        folder = tmp_path / ("Volta/bin" if ON_WINDOWS else ".volta/bin")
    if manager in ("formula", "cask"):
        tool = "brew"
        real = tmp_path / ("Cellar" if manager == "formula" else "Caskroom") / agent / "1.0.0" / name
    if manager == "claude":
        real = tmp_path / ".local/share/claude/versions/1.0.0"
    if manager == "codex":
        real = tmp_path / ".codex/packages/standalone/releases/1.0.0/bin/codex"
    if manager == "opencode":
        folder = tmp_path / ".opencode/bin"
        real = folder / name
    if manager == "grok":
        folder = tmp_path / ".grok/bin"
        real = tmp_path / ".grok/downloads/grok-darwin-arm64"
    if manager in {"kiro", "fx", "copilot", "antigravity"}:
        real = folder / name
    folder.mkdir(parents=True, exist_ok=True)
    link = there(folder / name)
    if ON_WINDOWS and manager in ("claude", "grok"):
        real = link  # Their installers make a copy there.
    real = there(real)
    real.parent.mkdir(parents=True, exist_ok=True)
    real.touch(mode=0o755)
    if manager == "volta":
        link.touch(mode=0o755)
    elif real != link and ON_WINDOWS:
        link = link.with_suffix(".cmd")
        link.write_text(f'@ECHO off\n"%~dp0\\{os.path.relpath(real, folder)}"   %*\n', encoding="utf-8")
    elif real != link:
        link.symlink_to(real)
    if manager not in updates.NATIVE:
        there(folder / tool).touch(mode=0o755)

    async def run(argv: list[str], env: dict[str, str], limit: int, *, cwd: str) -> tuple[int, str, str]:
        if argv[1] == "--help":
            return 0, updates.NATIVE[agent], ""
        if argv[-1] in {"https://x.ai/cli/stable", "https://releases.fx.sh/latest.txt"}:
            return 0, "1.2.3", ""
        if f"/manifests/{ {'darwin': 'darwin', 'win32': 'windows'}.get(sys.platform, 'linux') }_" in argv[-1]:
            return 0, json.dumps({"url": "https://example.org/antigravity-cli/1.2.3-111/cli.tar.gz"}), ""
        if argv[0] == "/usr/bin/curl" or argv[0].endswith(r"\System32\curl.exe"):
            assert argv[-1].startswith(updates.REGISTRY)
            return 0, json.dumps({"name": package, "version": "1.2.3"}), ""
        if argv[1:3] == ["update", "--check"]:
            return 0, "Update available: 1.2.3", ""
        if argv[1] == "which":
            return 0, str(real), ""
        if argv[1] in ("bin", "pm"):
            return 0, str(folder), ""
        if manager == "pnpm":
            return 0, json.dumps([{"dependencies": {package: {}}}]), ""
        if argv[2] != "--" + manager:
            return 1, "", ""
        if argv[1] == "list":
            return 0, str(real), ""
        return 0, json.dumps({
            "formulae": [{"name": agent, "installed": [{}], "versions": {"stable": "1.2.3"}, "bottle": True}],
            "casks": [{"token": agent, "installed": "1.0.0", "version": "1.2.3", "artifacts": [{"binary": [name]}]}],
        }), ""

    monkeypatch.setattr(updates.process, "run", run)
    offer = await updates.check(agent, name, str(link), "1.0.0", str(folder))
    assert offer and offer.latest == "1.2.3" and not offer.manual
    assert offer.command.startswith((name if manager in updates.NATIVE else tool) + " ")
    monkeypatch.setattr(updates, "writable", lambda p: False)
    copy = await updates.check(agent, name, str(link), "1.0.0", str(folder))
    assert copy and copy.manual and copy.command == offer.command
    assert await updates.check(agent, name, str(tmp_path / "other" / name), "1.0.0", str(folder)) is None


def test_a_manual_update_can_only_be_copied(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = client.app.state.agent.agents
    path = "/api/agents/claude/update"
    offer = updates.Offer("1.0.0", "1.0.1", "claude update", (), time.monotonic() + 30, "claude", manual=True)

    async def release(id: str) -> updates.Offer:
        catalog.offers[id] = offer
        return offer

    monkeypatch.setattr(catalog, "release", release)
    assert client.get(path).json() == {"latest": "1.0.1", "manager": "claude", "copy": "claude update"}
    assert client.post("/api/sure", json={"method": "POST", "path": path, "body": {}}).status_code == 409
    assert client.post(path, json={}).status_code == 409
    assert not client.app.state.terminals.list_terminals("install-claude")


@pytest.mark.skipif(not ON_WINDOWS, reason="winget and how bun starts its programs are of Windows")
async def test_the_managers_of_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    folder = tmp_path / "bin"
    folder.mkdir()
    there(folder / "winget").touch()
    there(folder / "bun").touch()
    real = tmp_path / "WinGet/Packages/OpenAI.Codex_Microsoft.Winget.Source_8wekyb3d8bbwe/codex.exe"
    real.parent.mkdir(parents=True)
    real.touch()

    async def run(argv: list[str], env: dict[str, str], limit: int, *, cwd: str) -> tuple[int, str, str]:
        assert env["SYSTEMROOT"] and "TOKEN" not in env
        if argv[0].endswith("winget.exe"):
            assert argv[1:4] == ["show", "--id", "OpenAI.Codex"]
            return 0, "Gefunden Codex [OpenAI.Codex]\nVersion\n-------\n1.10.0\n1.9.0\n", ""
        if argv[0].endswith("curl.exe"):
            return 0, json.dumps({"name": "@openai/codex", "version": "1.10.0"}), ""
        return 0, str(folder), ""

    monkeypatch.setattr(updates.process, "run", run)
    offer = await updates.check("codex", "codex", str(real), "1.9.0", str(folder))
    assert offer and offer.latest == "1.10.0"
    assert offer.command == "winget upgrade --id OpenAI.Codex --exact --source winget"

    program = there(folder / "codex")
    program.touch()
    assert await updates.check("codex", "codex", str(program), "1.9.0", str(folder)) is None
    program.with_suffix(".bunx").write_bytes("..\\node_modules\\@openai\\codex\\bin\\codex.js\"node".encode("utf-16-le"))
    offer = await updates.check("codex", "codex", str(program), "1.9.0", str(folder))
    assert offer and offer.command == "bun add -g @openai/codex@1.10.0"
