"""Finds the agents' programs and gives them the surroundings they expect.

An app started from the Dock has a short PATH and nothing of what the person set up in their
shell. The agents need more: node for some, and the tools of the project for all of them.

Who has only an app of a maker may have the program as well, inside that app.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import signal
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..config import get_config_path
from .adapters import ADAPTERS

ACCOUNT_ENV_VARS = (
    "CLAUDE_CONFIG_DIR",
    "CODEX_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)
MAKER_ENV_PREFIXES = (
    "ANTHROPIC_",
    "OPENAI_",
    "CLAUDE",
    "CODEX_",
    "MCP_",
)
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")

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

# For the tests: the one folder in which agents, their apps and `open` are looked for. So nothing
# that is installed here can be started by accident.
_ONLY_IN = "HYPERGRAVITY_AGENTS_IN"

_APP_FOLDERS = ("/Applications", "~/Applications")
_APP_SUFFIX = ".app"
_IN_APPS = {
    "codex": (("ChatGPT", "Contents/Resources/codex-cli/bin/codex"),),
    "agy": (("Gemini", "Contents/Helpers/agy"),),
}
# Where it was until September 2026. What lies there is too old for us, and it is never started: the
# maker has taken back the signature of some of these, and macOS may then warn about malware
# (github.com/openai/codex, issues 48052, 48214 and 49450).
_FORMERLY_IN_APPS = {
    "codex": (("ChatGPT", "Contents/Resources/codex"), ("Codex", "Contents/Resources/codex")),
}
_MARK = "__HYPERGRAVITY_PATH__"

_login_path: str | None = None
_login_path_lock = asyncio.Lock()


async def _ask_shell_for_path() -> str:
    """The PATH the person has in Terminal. Empty if their shell does not say it in time."""
    if os.name == "nt":
        return ""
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


def _windows_usual_folders() -> list[str]:
    folders = [
        str(Path("~/.local/bin").expanduser()),
        str(Path("~/.bun/bin").expanduser()),
        str(Path("~/.cargo/bin").expanduser()),
    ]
    if appdata := os.environ.get("APPDATA"):
        folders.append(str(Path(appdata) / "npm"))
    if local_appdata := os.environ.get("LOCALAPPDATA"):
        folders.extend(
            [
                str(Path(local_appdata) / "Programs" / "Git" / "cmd"),
                str(Path(local_appdata) / "Microsoft" / "WinGet" / "Links"),
            ]
        )
    return folders


async def search_path() -> str:
    """All folders to look in: what the shell says first, then the usual ones."""
    global _login_path
    async with _login_path_lock:
        if _login_path is None:
            _login_path = await _ask_shell_for_path()
    sep = os.pathsep
    if os.name == "nt":
        folders = [
            *os.environ.get("PATH", "").split(sep),
            *_windows_usual_folders(),
        ]
    else:
        folders = [
            *_login_path.split(sep),
            *os.environ.get("PATH", "").split(sep),
            *(str(Path(f).expanduser()) for f in _USUAL_FOLDERS),
            *_node_folders(),
            *_SYSTEM_FOLDERS,
        ]
    seen: dict[str, None] = {}
    for folder in folders:
        if folder and os.path.isabs(folder):
            seen.setdefault(folder)
    return sep.join(seen)


def has_agents_override() -> bool:
    """Whether agent discovery is pinned to `HYPERGRAVITY_AGENTS_IN`."""
    return _ONLY_IN in os.environ


def forget_search_path() -> None:
    """Ask the shell again next time, for a program that was installed meanwhile."""
    global _login_path
    _login_path = None


def _windows_pathext() -> tuple[str, ...]:
    raw = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    exts = tuple(ext.strip().lower() for ext in raw.split(";") if ext.strip())
    return exts or (".com", ".exe", ".bat", ".cmd")


def find_program(name: str, path: str) -> str | None:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    exts = _windows_pathext() if os.name == "nt" else ()
    has_ext = os.name == "nt" and any(name.lower().endswith(ext) for ext in exts)
    for folder in path.split(os.pathsep):
        if not folder:
            continue
        names = (name,) if (os.name != "nt" or has_ext) else (name, *(f"{name}{ext}" for ext in exts))
        for candidate_name in names:
            candidate = Path(folder) / candidate_name
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return str(candidate)
            except PermissionError:
                continue
    return None


@dataclass(frozen=True)
class Place:
    """Where a program of an agent is."""

    program: str
    # The app of the maker that it is part of, such as "ChatGPT".
    app: str | None = None


def _in_apps(table: dict[str, tuple[tuple[str, str], ...]], name: str) -> list[Place]:
    if sys.platform != "darwin":
        return []
    only = os.environ.get(_ONLY_IN)
    folders = [f for f in only.split(os.pathsep) if f] if only is not None else list(_APP_FOLDERS)
    return [
        Place(str(program), app)
        for app, inside in table.get(name, ())
        for folder in folders
        if (program := Path(folder).expanduser() / f"{app}{_APP_SUFFIX}" / inside).is_file()
        and os.access(program, os.X_OK)
    ]


def _claude_desktop() -> list[Place]:
    """Claude keeps its Mac runtime in Application Support, separate from the VM and downloads."""
    if sys.platform != "darwin":
        return []
    only = os.environ.get(_ONLY_IN)
    if only == "":
        return []
    folders = only.split(os.pathsep) if only is not None else _APP_FOLDERS
    if not any((Path(folder).expanduser() / f"Claude{_APP_SUFFIX}").is_dir() for folder in folders):
        return []
    root = (Path(only) if only else Path.home()) / "Library/Application Support/Claude"
    binary = f"claude{_APP_SUFFIX}/Contents/MacOS/claude"
    fixed = root / "claude-code-fixed"
    slots: list[tuple[int, Path]] = []
    for program in fixed.glob(f"*/{binary}"):
        if not program.is_file() or not os.access(program, os.X_OK):
            continue
        # During a swap the previous slot can still exist. Prefer the most recently checked
        # slot, even if a newer release has already been downloaded into claude-code/.
        slot = program.relative_to(fixed).parts[0]
        try:
            checked = (fixed / f"{slot}.checked").stat().st_mtime_ns
        except OSError:
            checked = 0
        slots.append((checked, program))
    if slots:
        return [Place(str(max(slots)[1]), "Claude")]

    # Some installations run from the version directory. Skip a staged update.
    versions = root / "claude-code"
    marker = versions / "predownload-version"
    staged = ""
    try:
        if marker.is_file() and not marker.is_symlink() and marker.stat().st_size <= 64:
            staged = marker.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        pass
    native: list[tuple[tuple[int, ...], Path]] = []
    for program in versions.glob(f"*/*/{binary}"):
        version = program.relative_to(versions).parts[0]
        if version == staged or not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6}){2}", version):
            continue
        if program.is_file() and os.access(program, os.X_OK):
            native.append((tuple(map(int, version.split("."))), program))
    return [Place(str(max(native)[1]), "Claude")] if native else []


def find_places(name: str, path: str) -> list[Place]:
    """Desktop programs first, then distinct standalone installations in shell order."""
    apps = _claude_desktop() if name == "claude" else _in_apps(_IN_APPS, name)
    never = {Path(place.program).resolve() for place in _in_apps(_FORMERLY_IN_APPS, name)}
    links: dict[Path, str] = {}
    for folder in os.environ.get(_ONLY_IN, path).split(os.pathsep):
        if folder and (program := find_program(name, folder)):
            links.setdefault(Path(program).resolve(), program)
    places: dict[Path, Place] = {}
    for place in apps:
        real = Path(place.program).resolve()
        # Keep the short command when the shell has a link to this same installation.
        places.setdefault(real, Place(links.pop(real, place.program), place.app))
    places.update({real: Place(program) for real, program in links.items()})
    return [place for real, place in places.items() if real not in never]


def find_old_app(name: str) -> str | None:
    """An app of the maker that is too old to have a program for us."""
    return next((place.app for place in _in_apps(_FORMERLY_IN_APPS, name)), None)


def marks_of(name: str, path: str) -> tuple[tuple[str, str | None, int, int], ...]:
    """Something else as soon as a copy is added, replaced or removed. Only looks at the files."""
    places = [*find_places(name, path), *_in_apps(_FORMERLY_IN_APPS, name)]
    marks = []
    for place in places:
        launcher = Path(place.program)
        files = [launcher]
        if place.app == "ChatGPT" and launcher.resolve().parent.name == "bin":
            # ChatGPT can replace Codex without changing the launcher script.
            files.append(launcher.resolve().parents[1] / f"CodexCLI{_APP_SUFFIX}/Contents/MacOS/codex")
        for file in files:
            try:
                about = file.stat()
            except OSError:
                continue
            # An installer can keep the old date of a file. When it came onto this disk stays true.
            marks.append((str(file), place.app, about.st_ino, about.st_ctime_ns))
    return tuple(marks)


def opener() -> str | None:
    """The program that opens a page in the browser of this Mac."""
    only = os.environ.get(_ONLY_IN)
    return find_program("open", only if only is not None else "/usr/bin")


def typed(place: Place, *arguments: str) -> str:
    """What the person types in Terminal to start it. The name is enough if their shell knows it."""
    name = Path(place.program).name
    is_known = find_program(name, _login_path or "") == place.program
    return shlex.join([name if is_known else place.program, *arguments])


def path_marks(program: str) -> tuple[tuple[str, int, int], ...]:
    """File identity marks for one explicit executable path."""
    try:
        about = os.stat(program)
    except OSError:
        return ()
    return ((program, about.st_ino, about.st_ctime_ns),)


def _slug_part(raw: str, fallback: str, max_len: int = 32) -> str:
    slug = _SLUG_RE.sub("-", raw.lower()).strip("_-")
    trimmed = slug[:max_len].rstrip("_-")
    return trimmed or fallback


def _has_illegal_colon(path_str: str) -> bool:
    if os.name == "nt" and len(path_str) >= 2 and path_str[0].isalpha() and path_str[1] == ":":
        return ":" in path_str[2:]
    return ":" in path_str


def create_account_dir(kind: str, label: str, *, base_dir: Path | None = None) -> Path:
    """Create an isolated mode 0700 sign-in folder for an account."""
    spec = ADAPTERS.get(kind)
    if spec is None or spec.account_env is None:
        raise ValueError(f"Unsupported account kind: {kind}")
    root = base_dir if base_dir is not None else get_config_path().parent / "accounts"
    root_abs = Path(os.path.abspath(root))
    if _has_illegal_colon(str(root_abs)) or _has_illegal_colon(str(root_abs.resolve())):
        raise ValueError("Account directory can’t contain colons.")
    root_existed = root_abs.exists()
    root_abs.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Leave permissions alone on an existing caller-supplied directory.
    if base_dir is None or not root_existed:
        os.chmod(root_abs, 0o700)
    folder_name = f"{_slug_part(kind, 'agent', 16)}-{_slug_part(label, 'account', 24)}-{uuid.uuid4().hex[:8]}"
    account_dir = Path(os.path.abspath(root_abs / folder_name))
    if _has_illegal_colon(str(account_dir)) or _has_illegal_colon(str(account_dir.resolve())):
        raise ValueError("Account directory can’t contain colons.")
    resolved_root = root_abs.resolve()
    resolved_dir = account_dir.resolve()
    if resolved_dir.parent != resolved_root:
        raise ValueError("Invalid account directory path.")
    account_dir.mkdir(mode=0o700, parents=False, exist_ok=False)
    os.chmod(account_dir, 0o700)
    if spec.account_env == "xdg":
        for sub in ("config", "data", "state"):
            sub_dir = account_dir / sub
            sub_dir.mkdir(mode=0o700, exist_ok=True)
            os.chmod(sub_dir, 0o700)
    return account_dir


def account_env_for(kind: str, env_dir: str | Path) -> dict[str, str]:
    """Environment variables that isolate one account of a built-in agent."""
    spec = ADAPTERS.get(kind)
    mode = spec.account_env if spec is not None else None
    if mode is None:
        raise ValueError(f"Unsupported account kind: {kind}")
    folder = str(env_dir)
    if not folder or _has_illegal_colon(folder):
        raise ValueError("Account directory can’t contain colons.")
    if mode == "claude":
        return {"CLAUDE_CONFIG_DIR": folder}
    if mode == "codex":
        return {"CODEX_HOME": folder}
    if mode == "xdg":
        base = Path(folder)
        return {
            "XDG_CONFIG_HOME": str(base / "config"),
            "XDG_DATA_HOME": str(base / "data"),
            "XDG_STATE_HOME": str(base / "state"),
        }
    raise ValueError(f"Unsupported account env mode: {mode}")


def env_prefix(env_vars: Mapping[str, str]) -> str:
    """Shell-quoted environment variable prefix for a Terminal command."""
    return " ".join(f"{key}={shlex.quote(value)}" for key, value in env_vars.items())


def surroundings(path: str, *, isolated: bool = False) -> dict[str, str]:
    """The environment for an agent: ours, without what belongs to us or to another agent.

    Pass `isolated=True` for separate-account subprocesses so inherited account and maker
    variables are stripped even outside an agent shell.
    """
    inside_agent = "CLAUDECODE" in os.environ
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.startswith(("HYPERGRAVITY_", "PYTHON", "CLAUDE_CODE_", "CLAUDE_AGENT_")):
            continue
        if key in ("CLAUDECODE", "VIRTUAL_ENV", "CLAUDE_EFFORT", "CLAUDE_PID"):
            continue
        if isolated and (key in ACCOUNT_ENV_VARS or key.startswith(MAKER_ENV_PREFIXES)):
            continue
        # Set by the agent that started this helper, and meant for itself only.
        if inside_agent and key.startswith(MAKER_ENV_PREFIXES):
            continue
        env[key] = value
    env["PATH"] = path
    # Without a language some programs write other characters than UTF-8.
    env.setdefault("LANG", "en_US.UTF-8")
    return env
