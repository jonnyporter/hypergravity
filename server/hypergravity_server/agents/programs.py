"""Finds the agents' programs and gives them the surroundings they expect.

An app started from the Dock has a short PATH and nothing of what the person set up in their
shell. The agents need more: node for some, and the tools of the project for all of them.
"""

from __future__ import annotations

import asyncio
import os
import re
import signal
from pathlib import Path

_USUAL_FOLDERS = (
    "~/.local/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.bun/bin",
    "~/.volta/bin",
    "~/.npm-global/bin",
    "~/.cargo/bin",
    "~/.claude/local",
)
_SYSTEM_FOLDERS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
_KNOWN_SHELLS = {"zsh", "bash", "fish", "sh"}
_MARK = "__HYPERGRAVITY_PATH__"

_login_path: str | None = None
_login_path_lock = asyncio.Lock()


async def _ask_shell_for_path() -> str:
    """The PATH the person has in Terminal. Empty if their shell does not say it in time."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    if Path(shell).name not in _KNOWN_SHELLS or not Path(shell).exists():
        return ""
    try:
        proc = await asyncio.create_subprocess_exec(
            shell,
            "-ilc",
            # A program says it, because fish writes and joins its folders in its own way.
            f"printf {_MARK}; /usr/bin/printenv PATH; printf {_MARK}",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 6)
    except BaseException as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        await proc.wait()
        if not isinstance(exc, TimeoutError):
            raise
        return ""
    parts = out.decode("utf-8", "replace").split(_MARK)
    return parts[1].strip() if len(parts) >= 3 else ""


def _node_folders() -> list[str]:
    """Where nvm keeps programs, the newest node first."""

    def number(path: Path) -> tuple[int, ...]:
        return tuple(int(n) for n in re.findall(r"\d+", path.name))

    root = Path("~/.nvm/versions/node").expanduser()
    try:
        versions = sorted((p for p in root.iterdir() if p.is_dir()), key=number, reverse=True)
    except OSError:
        return []
    return [str(p / "bin") for p in versions]


async def search_path() -> str:
    """All folders to look in: what the shell says first, then the usual ones."""
    global _login_path
    async with _login_path_lock:
        if _login_path is None:
            _login_path = await _ask_shell_for_path()
    folders = [
        *_login_path.split(":"),
        *os.environ.get("PATH", "").split(":"),
        *(str(Path(f).expanduser()) for f in _USUAL_FOLDERS),
        *_node_folders(),
        *_SYSTEM_FOLDERS,
    ]
    seen: dict[str, None] = {}
    for folder in folders:
        if folder.startswith("/"):
            seen.setdefault(folder)
    return ":".join(seen)


def forget_search_path() -> None:
    """Ask the shell again next time, for a program that was installed meanwhile."""
    global _login_path
    _login_path = None


def find_program(name: str, path: str) -> str | None:
    for folder in path.split(":"):
        candidate = Path(folder) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def surroundings(path: str) -> dict[str, str]:
    """The environment for an agent: ours, without what belongs to us or to another agent."""
    inside_agent = "CLAUDECODE" in os.environ
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.startswith(("HYPERGRAVITY_", "PYTHON", "CLAUDE_CODE_", "CLAUDE_AGENT_")):
            continue
        if key in ("CLAUDECODE", "VIRTUAL_ENV", "CLAUDE_EFFORT", "CLAUDE_PID"):
            continue
        # Set by the agent that started this helper, and meant for itself only.
        if inside_agent and key.startswith(("ANTHROPIC_", "CLAUDE", "CODEX_", "MCP_")):
            continue
        env[key] = value
    env["PATH"] = path
    # Without a language some programs write other characters than UTF-8.
    env.setdefault("LANG", "en_US.UTF-8")
    return env
