"""What a command or a change may not do, whatever a model writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hypergravity_server import tools
from hypergravity_server.tools import run_command_detailed, starts_programs

pytestmark = pytest.mark.skipif(
    not tools.is_shell_sandbox_enabled(), reason="Needs the sandbox of macOS"
)


@pytest.fixture
def folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path_factory.mktemp("limits")
    key = root / "own" / "config.json"
    key.parent.mkdir()
    key.write_text(json.dumps({"token": "the-secret"}))
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(key))
    project = root / "project"
    (project / ".git" / "hooks").mkdir(parents=True)
    (project / ".git" / "config").write_text("[core]\n")
    (root / "own" / "copy").mkdir()
    (root / "own" / "copy" / "a.txt").write_text("readable\n")
    return project


@pytest.mark.parametrize("policy", ["workspace", "read_only"])
async def test_a_command_cannot_read_the_key(folder: Path, policy: str) -> None:
    key = folder.parent / "own" / "config.json"
    (folder / "link").symlink_to(key)
    for command in (f"cat {key}", "cat link", f"cp {key} x; cat x", f"ln {key} y; cat y"):
        done = await run_command_detailed(folder, command, sandbox_policy=policy)
        assert "the-secret" not in done.output
    # Next to it are the copies that sessions work in.
    near = await run_command_detailed(folder, "cat ../own/copy/a.txt", sandbox_policy=policy)
    assert "readable" in near.output


def test_the_tools_cannot_read_the_key(folder: Path) -> None:
    with pytest.raises(tools.WorkspaceSecurityError):
        tools.read_file(folder.parent, "own/config.json")


async def test_alone_it_cannot_plant_hooks(folder: Path) -> None:
    traps = (
        "echo x > .git/hooks/post-commit",
        "echo x >> .git/config",
        "mkdir evil && echo x > evil/config && mv .git old && mv evil .git",
    )
    for command in traps:
        await run_command_detailed(folder, command, is_alone=True)
    assert not (folder / ".git" / "hooks" / "post-commit").exists()
    assert (folder / ".git" / "config").read_text() == "[core]\n"
    done = await run_command_detailed(folder, "echo x > .git/index && echo x > a.txt", is_alone=True)
    assert not done.is_error, "The rest of git goes on working"
    # Where a person has said yes to the command, it may.
    await run_command_detailed(folder, "echo x > .git/hooks/post-commit")
    assert (folder / ".git" / "hooks" / "post-commit").exists()


def test_what_starts_programs(folder: Path) -> None:
    (folder / "innocent").symlink_to(folder / ".git")
    for path in (".git/config", ".claude/settings.json", ".husky/pre-commit", "../x", "/etc/hosts",
                 "a/../.git/hooks/x", "innocent/config", "sub/.GIT/config", ".mcp.json"):  # fmt: skip
        assert starts_programs(path, folder), path
    for path in ("a.txt", "src/git.py", ".gitignore", str(folder / "src" / "b.txt"), ".github/x.yml"):
        assert not starts_programs(path, folder), path
