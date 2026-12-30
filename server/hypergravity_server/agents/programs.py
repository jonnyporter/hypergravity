"""Finds the agents' programs and gives them the surroundings they expect.

An app started from the Dock has a short PATH and nothing of what the person set up in their
shell. The agents need more: node for some, and the tools of the project for all of them.

Who has only an app of a maker may have the program as well, inside that app.

On Windows the PATH of a new terminal is in the registry, and what npm installs is a batch file with the real program
behind it.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import platform
from ..config import get_config_path
from ..starting import BATCH, each_once, find_program, own_group, path_in_registry, real_program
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
_USUAL_ON_LINUX = ("~/.local/share/pnpm", "/home/linuxbrew/.linuxbrew/bin", "/snap/bin")
# Where the installers of Windows put programs, after the folder that a variable names.
_USUAL_ON_WINDOWS = (
    ("USERPROFILE", (r".local\bin", r".bun\bin", r".cargo\bin", r".claude\local", r".opencode\bin", r".grok\bin", r"scoop\shims")),
    ("APPDATA", ("npm",)),
    ("LOCALAPPDATA", (
        r"Programs\OpenAI\Codex\bin", r"agy\bin", "pnpm", r"Volta\bin", r"Yarn\bin", r"Programs\Git\cmd",
        r"Microsoft\WinGet\Links", r"Microsoft\WindowsApps",
    )),
    ("ProgramFiles", ("nodejs", r"Git\cmd", "GitHub CLI", r"WinGet\Links")),
    ("ProgramData", (r"chocolatey\bin",)),
    ("SystemRoot", ("System32", r"System32\OpenSSH", r"System32\WindowsPowerShell\v1.0")),
)  # fmt: skip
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
# On Windows the apps of the makers lie where nobody else may start anything. They put their programs into the folder
# of the person, for others too: ChatGPT in a folder for each release, Claude as on the Mac.
_CLAUDE_PACKAGE, _CHATGPT_PACKAGE = "Claude_pzs8sxrjxfjjc", "OpenAI.Codex_2p2nqsd0c76g0"
_MARK = "__HYPERGRAVITY_PATH__"

_login_path: str | None = None
_login_path_lock = asyncio.Lock()


async def _ask_shell_for_path() -> str:
    """The PATH the person has in Terminal. Empty if their shell does not say it in time."""
    if platform.IS_WINDOWS:
        return await asyncio.to_thread(path_in_registry)
    shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/bash")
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
            **own_group(),
        )
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 6)
    except BaseException as exc:
        platform.signal_process_group(proc.pid, force=True)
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
    # These two name folders themselves: where pnpm puts programs, and the node that nvm has chosen.
    chosen = [folder for name in ("PNPM_HOME", "NVM_SYMLINK") if (folder := os.environ.get(name))]
    return chosen + [
        os.path.join(root, folder) for name, folders in _USUAL_ON_WINDOWS if (root := os.environ.get(name)) for folder in folders
    ]


async def search_path() -> str:
    """All folders to look in: what the shell says first, then the usual ones."""
    global _login_path
    async with _login_path_lock:
        if _login_path is None:
            _login_path = await _ask_shell_for_path()
    sep = os.pathsep
    if os.name == "nt":
        folders = [
            *_login_path.split(sep),
            *os.environ.get("PATH", "").split(sep),
            *_windows_usual_folders(),
        ]
    else:
        folders = [
            *_login_path.split(sep),
            *os.environ.get("PATH", "").split(sep),
            *(str(Path(f).expanduser()) for f in _USUAL_FOLDERS),
            *(str(Path(f).expanduser()) for f in _USUAL_ON_LINUX if sys.platform == "linux"),
            *_node_folders(),
            *_SYSTEM_FOLDERS,
        ]
    return sep.join(each_once(folders))


def has_agents_override() -> bool:
    """Whether agent discovery is pinned to `HYPERGRAVITY_AGENTS_IN`."""
    return _ONLY_IN in os.environ


def forget_search_path() -> None:
    """Ask the shell again next time, for a program that was installed meanwhile."""
    global _login_path
    _login_path = None


@dataclass(frozen=True)
class Place:
    """Where a program of an agent is."""

    program: str
    # The app of the maker that it is part of, such as "ChatGPT".
    app: str | None = None


def _windows_homes(package: str) -> list[str]:
    """The folder in which every app keeps what belongs to this person, if they have this one. Windows holds on to the
    second folder for as long as it is installed."""
    homes = os.environ.get(_ONLY_IN, os.environ.get("LOCALAPPDATA", "")).split(os.pathsep)
    return [home for home in homes if home and os.path.isdir(os.path.join(home, "Microsoft", "WindowsApps", package))]


def _chatgpt_on_windows() -> list[Place]:
    found = [
        (program.stat().st_mtime_ns, str(program))
        for home in _windows_homes(_CHATGPT_PACKAGE)
        for program in Path(home, "OpenAI", "Codex", "bin").glob("*/codex.exe")
    ]
    return [Place(max(found)[1], "ChatGPT")] if found else []


def _in_apps(table: dict[str, tuple[tuple[str, str], ...]], name: str) -> list[Place]:
    if sys.platform == "win32":
        return _chatgpt_on_windows() if name == "codex" and table is _IN_APPS else []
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


def _claude_on_windows() -> list[Place]:
    """The data of the app has had more than one place there, and the last one counts."""
    roots = []
    for home in _windows_homes(_CLAUDE_PACKAGE):
        roots.append(Path(home, "Claude-Data", _CLAUDE_PACKAGE.lower()))
        roots.append(Path(home, "Packages", _CLAUDE_PACKAGE, "LocalCache", "Roaming", "Claude"))
    if _ONLY_IN not in os.environ and (roaming := os.environ.get("APPDATA")):
        if roots or os.path.isdir(os.path.join(os.environ.get("LOCALAPPDATA", ""), "AnthropicClaude")):
            roots.append(Path(roaming, "Claude"))
    return next((found for root in roots if (found := _claude_in(root, "claude.exe"))), [])


def _claude_desktop() -> list[Place]:
    """Claude keeps its Mac runtime in Application Support, separate from the VM and downloads."""
    if sys.platform == "win32":
        return _claude_on_windows()
    if sys.platform != "darwin":
        return []
    only = os.environ.get(_ONLY_IN)
    if only == "":
        return []
    folders = only.split(os.pathsep) if only is not None else _APP_FOLDERS
    if not any((Path(folder).expanduser() / f"Claude{_APP_SUFFIX}").is_dir() for folder in folders):
        return []
    root = (Path(only) if only else Path.home()) / "Library/Application Support/Claude"
    return _claude_in(root, f"claude{_APP_SUFFIX}/Contents/MacOS/claude")


def _claude_in(root: Path, binary: str) -> list[Place]:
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
    kept = [*versions.glob(f"*/*/{binary}"), *(versions.glob(f"*/{binary}") if os.name == "nt" else ())]
    for program in kept:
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
            links.setdefault(real_program(program, path), program)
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
        if place.program.lower().endswith(BATCH):
            # npm leaves its batch file alone when it only replaces what is behind it.
            files.append(real_program(place.program, path))
        for file in files:
            try:
                about = file.stat()
            except OSError:
                continue
            # An installer can keep the old date of a file. When it came onto this disk stays true.
            marks.append((str(file), place.app, about.st_ino, _came(about)))
    return tuple(marks)


def _came(about: os.stat_result) -> int:
    """On Windows this is when the file was made, which stays when somebody writes over it."""
    return about.st_ctime_ns + about.st_mtime_ns if os.name == "nt" else about.st_ctime_ns


def opener() -> str | None:
    """The program that opens a page in the browser of this Mac."""
    only = os.environ.get(_ONLY_IN)
    if only is None and sys.platform != "darwin":
        return None  # See `desktop.open_page`.
    return find_program("open", only if only is not None else "/usr/bin")


def typed(place: Place, *arguments: str) -> str:
    """What the person types in Terminal to start it. The name is enough if their shell knows it."""
    name = Path(place.program).stem if os.name == "nt" else Path(place.program).name
    known = find_program(name, _login_path or "")
    is_known = known == place.program or bool(os.name == "nt" and known and os.path.normcase(known) == os.path.normcase(place.program))
    return line_for_terminal([name if is_known else place.program, *arguments])


def line_for_terminal(argv: Sequence[str], env_vars: Mapping[str, str] | None = None) -> str:
    """A line to type or to paste. Terminal on Windows starts PowerShell, which has other marks for the same."""
    if sys.platform != "win32":
        return shlex.join(argv) if not env_vars else f"{env_prefix(env_vars)} {shlex.join(argv)}"
    words = [_for_powershell(word) for word in argv]
    if words[0].startswith("'"):
        words.insert(0, "&")
    return " ".join([*([env_prefix(env_vars)] if env_vars else []), *words])


def _for_powershell(word: str) -> str:
    return word if re.fullmatch(r"[\w:\\/.+=-]+", word) else "'" + word.replace("'", "''") + "'"


def path_marks(program: str) -> tuple[tuple[str, int, int], ...]:
    """File identity marks for one explicit executable path."""
    try:
        about = os.stat(program)
    except OSError:
        return ()
    return ((program, about.st_ino, _came(about)),)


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
    if sys.platform == "win32":
        return " ".join(f"$env:{key}='{value.replace(chr(39), chr(39) * 2)}';" for key, value in env_vars.items())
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
