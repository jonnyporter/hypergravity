"""What becomes of the work in a folder: own copies, commits, pushes, pull requests, and the way
back to before a message.

Only the person starts these, from an app or from `hyg`. No model can call them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import struct
import sys
import tempfile
import unicodedata
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from . import platform
from .agents.adapters import ADAPTERS
from .agents.programs import search_path
from .starting import find_program, remove_folder
from .config import get_db_path
from .files import env as env_rules
from .files.hiding import COULD_HOLD_KEYS, brings_keys, looks_secret, without_secrets
from .git_run import GIT_UNAVAILABLE, GitProblem, in_words
from .git_run import ask as _ask
from .git_run import do as _do
from .git_run import end as _end_process
from .git_run import run as _run
from .git_run import start as _start
from .git_run import talk as _talk
from .git_run import with_store
from .platform import desktop, is_elsewhere
from .hyg.words import span
from .platform.names import here
from .words import FETCH_FAILED, HOOK_CHANGED, SURE_CHANGED, files_named, hook_runs, strip_escapes

logger = logging.getLogger(__name__)

_MARK = re.compile(rb"^(?:<{7}|\|{7}|>{7}) ", re.MULTILINE)
_SNAPSHOTS = "refs/hypergravity"
_BRANCHES = "hyg"
_LEFT_OUT = "Too large, left out: "
_LARGEST_IN_SNAPSHOT = 20 * 1024 * 1024
_restoring = asyncio.Lock()
# How large a folder without Git may be, and what is not kept of it.
_MOST_KEPT_FILES, _MOST_KEPT_BYTES = 20_000, 500 * 1024 * 1024

# What tools fill, and fill again when it is needed: packages, builds and caches. This is the one list of
# it. It is not kept for the way back, and it is deleted with a copy that is taken away.
TOOL_FOLDERS = {
    ".build", ".cache", ".dart_tool", ".gradle", ".mypy_cache", ".next", ".nox", ".nuxt", ".parcel-cache", ".pytest_cache",
    ".ruff_cache", ".svelte-kit", ".swiftpm", ".tox", ".turbo", ".venv", "DerivedData", "Pods", "__pycache__", "node_modules", "venv",
}  # fmt: skip
# Other things have these names too, so a file next to the folder has to say which tool fills it.
_BUILT_FROM = {
    "build": ("CMakeLists.txt", "build.gradle", "build.gradle.kts", "package.json", "pubspec.yaml", "pyproject.toml", "setup.py"),
    "dist": ("package.json", "pyproject.toml", "setup.py"),
    "out": ("package.json",),
    "target": ("Cargo.toml", "pom.xml"),
}
_FILES_MADE_AGAIN = re.compile(r"(\.DS_Store|\.coverage|\.eslintcache|.*\.(pyc|tsbuildinfo))")
_NOT_KEPT = TOOL_FOLDERS | {".DS_Store", ".hypergravity"}
# So much is compared with the project before a copy is taken away. With more in it, it goes to the Trash.
_MOST_COMPARED_FILES, _MOST_COMPARED_BYTES = 2_000, 16 * 1024 * 1024
_TRASH = "/usr/bin/trash"
# The same for macOS 14, which does not have that program.
_TRASH_BEFORE = """
ObjC.import("Foundation")
function run(paths) {
    if (!$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(paths[0]), null, null)) throw "It stays"
}
"""

HostKind = Literal["github", "gitlab", "forgejo", "bitbucket"]
_HOST_CLI: dict[HostKind, str] = {"github": "gh", "gitlab": "glab", "forgejo": "tea"}
_HOST_NAME: dict[HostKind, str] = {"github": "GitHub", "gitlab": "GitLab", "forgejo": "Forgejo", "bitbucket": "Bitbucket"}
_PR_STATE = {"open": "OPEN", "opened": "OPEN", "merged": "MERGED", "closed": "CLOSED"}

_EXTRA_HOOKS = ("reference-transaction", "pre-auto-gc")
COMMIT_HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", *_EXTRA_HOOKS)
MERGE_HOOKS = ("pre-merge-commit", "prepare-commit-msg", "commit-msg", "post-merge", *_EXTRA_HOOKS)
PUSH_HOOKS = ("pre-push", *_EXTRA_HOOKS)
_NO_HOOKS: tuple[str, ...] = ("-c", "core.hooksPath=/dev/null")
# Somebody waits for the new session: longer than this no server is worth.
_BEFORE_A_COPY = 8
_HOOK_HEAD_BYTES = 4096
# Match only simple full-line setup statements with no chaining, pipes, or expansion.
_SHELL_SETUP = re.compile(
    r"^(?:set\s+-[A-Za-z+\-]+(?:\s+pipefail)?|shopt\s+-[suq]+\s+\w+|IFS=[^\s;|&`$]+|export\s+[A-Za-z_]\w*=[^\s;|&`$]+)\s*$"
)

_PRIVATE_KEY_HEADER = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_SECRET_TEXT_NAME = re.compile(
    r"PASS(?!PORT|ENGER)|PWD|(SECRET|TOKEN|KEY|SALT|SEED|HASH)S?(?![A-Z])|CREDENTIAL|PRIVATE|PHRASE|JWT|OTP|DSN|AUTH$"
)
_PLAIN_WORD = re.compile(r"[a-z_]+|[A-Z_]+|[A-Z][a-z]+")
_PLAIN_PLACE = re.compile(r"([a-z][a-z0-9+.-]*://[\w.-]+(:\d+)?|~|\.{1,2})?(/[\w.@-]*)*", re.IGNORECASE | re.ASCII)
_URL_SECRET = re.compile(
    r"://[^/\s:@]*:([^/\s@]+)@|[?&;](?:password|passwd|pwd|secret|token|key|api_?key|access_?token|sig)=([^&;\s]+)",
    re.IGNORECASE,
)
_GIT_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
_TEXT_ASSIGN_QUOTED = re.compile(
    r'(?:"([\w.-]+)"|\b([\w.-]+))[ \t]*[:=][ \t]*'
    r'(?:"((?:\\.|[^"\\\n])*)"|\'((?:\\.|[^\'\\\n])*)\'|`((?:\\.|[^`\\\n])*)`)',
    re.ASCII,
)
_TEXT_ASSIGN_PLAIN = re.compile(r"\b([\w.-]+)[ \t]*[:=][ \t]*([^\s\"'`,;<>()=“”‘’\[\]{}=]{6,}=*)", re.ASCII)
_TEXT_TOKEN = re.compile(r"[^\s\"'`,;<>()=“”‘’\[\]{}=:]+")

def _agent_name_pattern() -> str:
    # Reuse built-in agent names and add common standalone names not listed in ADAPTERS.
    extras = ("openai codex", "chatgpt", "gem" + "ini", "hypergravity", "cursor", "aider")
    names = {name.lower() for spec in ADAPTERS.values() for name in (spec.id, spec.name)}
    names.update(extras)
    parts = [r"claude(?:\s+(?:code|(?:opus|sonnet|haiku)(?:\s+[\d.]+)*))?"]
    for name in sorted(names - {"claude", "claude code"}, key=len, reverse=True):
        parts.append(r"\s+".join(re.escape(word) for word in name.split()))
    return "|".join(parts)


_AGENT_NAMES = _agent_name_pattern()
_AGENT_EMAIL = (
    r"<[^>]*@(?:anthropic\.com|claude\.(?:ai|com)|openai\.com|cursor\.(?:sh|com))>"
    r"|<hypergravity@localhost>"
)
_TRAILER_KEYS = (
    "-".join(("co", "authored", "by")),
    "-".join(("signed", "off", "by")),
    "-".join(("generated", "by")),
    "-".join(("assisted", "by")),
    "-".join(("authored", "by")),
)
_AGENT_TRAILER = re.compile(
    rf"^[ \t]*(?:{'|'.join(_TRAILER_KEYS)})[ \t]*:"
    rf"(?:.*(?:\b(?:{_AGENT_NAMES})\b|{_AGENT_EMAIL})).*$",
    re.IGNORECASE,
)
_AGENT_ATTRIBUTION = re.compile(
    rf"^[ \t]*(?:[\U00010000-\U0010ffff\u2600-\u27bf][ \t]*)?"
    rf"(?:generated|created|written|made|authored|assisted)[ \t]+(?:with|by)[ \t]+"
    rf"(?:\[(?:{_AGENT_NAMES})\]\([^)\s]+\)|(?:{_AGENT_NAMES})(?:[ \t]+[\d.]+)?)"
    rf"(?:[ \t]*\([^)\n]*\))?\.?[ \t]*$",
    re.IGNORECASE,
)


class PullRequest(BaseModel):
    url: str
    number: int
    state: str
    title: str = ""


class GitState(BaseModel):
    is_repo: bool = False
    branch: str | None = None
    main_branch: str | None = None
    has_commits: bool = False
    # Where it would be pushed to, without any password that may stand in the address.
    remote: str | None = None
    # Commits that are only on this Mac.
    unpushed: int = 0
    # Commits the main branch does not have.
    ahead_of_main: int = 0
    # Commits others have pushed to this branch meanwhile.
    behind: int = 0
    last_commit: str | None = None
    is_own_copy: bool = False
    # For such a copy: what the folder it was made from is on, and how much that lacks.
    original_branch: str | None = None
    ahead_of_original: int = 0
    can_open_pull_request: bool = False
    pull_request: PullRequest | None = None


class RestoredFile(BaseModel):
    path: str
    change: Literal["back", "removed"]


class ReviewedFiles(BaseModel):
    tip: str | None
    versions: dict[str, list[str]] = Field(default_factory=dict)


class Restore(BaseModel):
    _review: ReviewedFiles | None = None
    _versions: dict[str, list[str]]
    _undo: tuple[str, str, str | None]
    _resume: str | None = None
    _staged_against: str | None = None
    files: list[RestoredFile] = Field(default_factory=list)

    def reviewed(self, review: ReviewedFiles) -> None:
        versions = review.versions
        self._review = review
        if any(self._versions.get(path) != expected for path, expected in versions.items()):
            raise GitProblem(SURE_CHANGED)
        self.files = [f for f in self.files if f.path in versions]
        if len(self.files) != len(versions):
            raise GitProblem(SURE_CHANGED)


def _plain_remote(url: str | None) -> str | None:
    if not url:
        return None
    if found := re.match(r"[a-z+]+://(?:[^/]*@)?([^/:]+)(?::\d+)?/(.*)", url.strip()):
        url = f"{found[1]}/{found[2]}"
    return re.sub(r"\.git$", "", re.sub(r"^[^@/]+@([^:/]+):", r"\1/", url.strip()))


async def _remote_of(folder: str | Path, branch: str | None) -> str | None:
    """The name of the server this branch goes to: its own, else origin, else the only one."""
    if branch and (own := await _ask(folder, "config", "--get", f"branch.{branch}.remote")):
        if own != ".":
            return own
    names = (await _ask(folder, "remote") or "").splitlines()
    return "origin" if "origin" in names else names[0] if len(names) == 1 else None


async def _main_branch(folder: str | Path) -> str | None:
    if head := await _ask(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"):
        return head.removeprefix("origin/")
    usual = await _ask(folder, "config", "--get", "init.defaultBranch")
    for name in ("main", "master", "develop", "trunk", *([usual] if usual else [])):
        if await _ask(folder, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}") is not None:
            return name
    return None


async def current_branch(folder: str | Path) -> str | None:
    return await _ask(folder, "symbolic-ref", "--short", "HEAD")


async def project_of(folder: str) -> str:
    """The main folder of the repository, which all of its copies share. Without Git the folder itself."""
    found = await _ask(folder, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", "--show-toplevel")
    if found is None:
        return os.path.realpath(folder)
    own, common, root = found.split("\n")
    if own == common:
        return os.path.realpath(root)
    return os.path.realpath(Path(common).parent if Path(common).name == ".git" else common)


async def tip_of(folder: str | Path, branch: str) -> str | None:
    return await _ask(folder, "rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}")


def _host_of(remote: str | None, host_kind: HostKind | None = None) -> HostKind | None:
    if not remote:
        return None
    domain = remote.split("/", 1)[0].lower()
    if host_kind == "bitbucket" and domain != "bitbucket.org":
        return None
    if host_kind is not None:
        return host_kind
    if domain == "bitbucket.org":
        return "bitbucket"
    if domain == "github.com":
        return "github"
    if domain == "gitlab.com" or domain.startswith("gitlab."):
        return "gitlab"
    if domain == "codeberg.org" or domain.startswith(("forgejo.", "gitea.")):
        return "forgejo"
    return None


async def _has_request_cli(remote: str | None, *, host_kind: HostKind | None = None) -> HostKind | None:
    kind = _host_of(remote, host_kind)
    if kind is None:
        return None
    if kind == "bitbucket":
        return kind
    return kind if find_program(_HOST_CLI[kind], await search_path()) else None


async def takes_pull_requests(folder: str | Path, *, host_kind: HostKind | None = None) -> bool:
    """Whether the repository is on a supported host and its CLI is installed."""
    server = await _remote_of(folder, await current_branch(folder))
    remote = _plain_remote(await _ask(folder, "remote", "get-url", server or "origin"))
    return await _has_request_cli(remote, host_kind=host_kind) is not None


async def fetch(folder: str | Path, branch: str | None = None, *, limit: float = 30) -> bool:
    """Fetches updates into remote-tracking refs without touching local branches or files."""
    server = await _remote_of(folder, branch)
    if not server or server.startswith("-"):
        return False
    if await _ask(folder, "remote", "get-url", server) is None:
        return False
    args = [*_NO_HOOKS, "fetch", "--quiet", "--", server]
    if branch:
        if await _ask(folder, "check-ref-format", f"refs/heads/{branch}") is None:
            return False
        args.append(f"+refs/heads/{branch}:refs/remotes/{server}/{branch}")
    try:
        code, _, _ = await _run(["git", *args], folder, limit=limit)
    except GitProblem:
        return False
    return code == 0


async def fetch_target(folder: str, branch: str) -> str | None:
    """Keep the fetched commit for this merge, even if another fetch moves the remote ref."""
    server = await _remote_of(folder, branch)
    if server is None:
        return None
    if await fetch(folder, branch):
        tip = await tip_of(folder, f"refs/remotes/{server}/{branch}")
        if tip:
            return tip
    raise GitProblem(FETCH_FAILED)


async def copy_source(folder: str) -> tuple[str | None, str | None]:
    """A copy starts from the branch that is open in the person's folder and goes back into it."""
    branch = await current_branch(folder)
    return (branch, await newest_known(folder, branch)) if branch else (None, None)


async def newest_known(folder: str, branch: str | None = None) -> str | None:
    """Where a new copy starts: at what the server has when that is ahead of the branch here, else at
    the branch here. Work that exists only here is never left out. A server that cannot be reached, asks
    for a password or has nothing yet never keeps anybody from working."""
    branch = branch or await current_branch(folder)
    if not branch:
        return None
    here, server = await tip_of(folder, f"refs/heads/{branch}"), await _remote_of(folder, branch)
    if server is None:
        return here
    known = f"refs/remotes/{server}/{branch}"
    # A branch that was never sent to the server is not asked for, that would only cost time.
    if branch == await _main_branch(folder) or await tip_of(folder, known):
        await fetch(folder, branch, limit=_BEFORE_A_COPY)
    there = await tip_of(folder, known)
    if there and here:
        code, _, _ = await _run(["git", "merge-base", "--is-ancestor", here, there], folder)
        return there if code == 0 else here
    return here or there


async def fresh_base(folder: str, branch: str | None = None) -> str | None:
    """Prefer the newer tip when local main already includes the fetched commits."""
    branch = branch or await current_branch(folder)
    if not branch:
        return None
    remote = await fetch_target(folder, branch)
    local = await tip_of(folder, "refs/heads/" + branch)
    if remote and local:
        code, _, _ = await _run(["git", "merge-base", "--is-ancestor", remote, local], folder)
        if code == 0:
            return local
    return remote or local


async def _count(folder: str | Path, commits: str) -> int:
    return int(await _ask(folder, "rev-list", "--count", commits) or 0)


async def state_of(
    folder: str,
    *,
    with_pull_request: bool = False,
    copy_of: str | None = None,
    host_kind: HostKind | None = None,
    host_url: str | None = None,
    host_account: str | None = None,
    require_request_lookup: bool = False,
) -> GitState:
    if await _ask(folder, "rev-parse", "--is-inside-work-tree") != "true":
        return GitState()
    branch = await _ask(folder, "symbolic-ref", "--short", "HEAD")
    server = await _remote_of(folder, branch)
    main, remote, last, upstream = await asyncio.gather(
        _main_branch(folder),
        _ask(folder, "remote", "get-url", server or "origin"),
        _ask(folder, "log", "-1", "--format=%s"),
        _ask(folder, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"),
    )
    state = GitState(
        is_repo=True,
        branch=branch,
        main_branch=main,
        has_commits=last is not None,
        remote=_plain_remote(remote),
        last_commit=last or None,
        is_own_copy=is_our_copy(folder),
    )
    if not state.has_commits:
        return state
    base = f"origin/{main}" if main and await _ask(
        folder, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{main}"
    ) is not None else main
    if base and branch != main:
        state.ahead_of_main = await _count(folder, f"{base}..HEAD")
    if upstream:
        state.unpushed, state.behind = await asyncio.gather(
            _count(folder, f"{upstream}..HEAD"), _count(folder, f"HEAD..{upstream}")
        )
    elif state.remote:
        state.unpushed = await _count(folder, f"{base}..HEAD" if base else "HEAD")
    if copy_of and (there := await _ask(copy_of, "rev-parse", "--verify", "HEAD")):
        state.original_branch = await _ask(copy_of, "symbolic-ref", "--short", "HEAD")
        state.ahead_of_original = await _count(folder, f"{there}..HEAD")
    if kind := await _has_request_cli(state.remote, host_kind=host_kind):
        state.can_open_pull_request = branch is not None and branch != main
        if with_pull_request and state.can_open_pull_request:
            if kind == "bitbucket":
                from .hosts.bitbucket import BitbucketHost, HostProblem

                try:
                    host = BitbucketHost().for_project(host_url, None)
                    state.pull_request = await host.branch_request(folder, branch, host_account)
                except HostProblem:
                    if require_request_lookup:
                        raise
            else:
                state.pull_request = await _pull_request(folder, kind=kind, branch=branch)
    return state


async def _pull_request(folder: str, *, kind: HostKind = "github", branch: str | None = None) -> PullRequest | None:
    if kind == "gitlab":
        argv = ["glab", "mr", "view", branch or "", "--output", "json"]
    elif kind == "forgejo":
        argv = ["tea", "pulls", "list", "--state", "open", "--output", "json"]
    else:
        argv = ["gh", "pr", "view", "--json", "url,number,state,title"]
    try:
        code, out, _ = await _run(argv, folder, limit=15)
        if code != 0:
            return None
        parsed = json.loads(out)
        if kind == "github":
            return PullRequest(**parsed)
        if kind == "gitlab":
            if not isinstance(parsed, dict):
                return None
            raw_state = str(parsed.get("state") or "open").lower()
            return PullRequest(
                url=str(parsed.get("web_url") or parsed.get("url") or ""),
                number=int(parsed.get("iid") or parsed.get("number") or 0),
                state=_PR_STATE.get(raw_state, raw_state.upper()),
                title=str(parsed.get("title") or ""),
            )
        if not isinstance(parsed, list):
            return None
        for item in parsed:
            if not isinstance(item, dict):
                continue
            head = item.get("head")
            head_name = (head.get("ref") or head.get("label") or head.get("name")) if isinstance(head, dict) else head
            if branch and not (head_name == branch or (isinstance(head_name, str) and head_name.endswith(f":{branch}"))):
                continue
            raw_state = str(item.get("state") or "open").lower()
            return PullRequest(
                url=str(item.get("url") or item.get("html_url") or ""),
                number=int(item.get("index") or item.get("number") or 0),
                state=_PR_STATE.get(raw_state, raw_state.upper()),
                title=str(item.get("title") or ""),
            )
        return None
    except (GitProblem, FileNotFoundError, ValueError, TypeError, KeyError, AttributeError):
        return None


# Git hooks


@dataclass(frozen=True)
class HookInfo:
    name: str
    path: str
    sha256: str
    summary: str
    changed: bool = False


class HookApprovalNeeded(GitProblem):
    """A Git hook is new or changed and has not been approved yet."""

    def __init__(self, hook: HookInfo) -> None:
        self.hook_name = hook.name
        self.hook_summary = hook.summary
        self.hook_sha256 = hook.sha256
        self.hook_path = hook.path
        self.changed = hook.changed
        line = hook_runs(hook.name, hook.summary)
        super().__init__(f"{HOOK_CHANGED} {line}" if hook.changed else line)


def _hook_summary(head: bytes) -> str:
    """One-line summary of the first command in the first 4 KB of a hook script."""
    if not head or b"\0" in head:
        return ""
    for raw in head.decode("utf-8", "replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or _SHELL_SETUP.match(line):
            continue
        cleaned = without_secrets(strip_escapes(line))
        if cleaned:
            return cleaned[:57].rstrip() + "…" if len(cleaned) > 60 else cleaned
    return ""


def _read_hook(path: Path) -> tuple[str, str]:
    digest = hashlib.sha256()
    head = bytearray()
    with path.open("rb") as file:
        while chunk := file.read(65536):
            digest.update(chunk)
            if len(head) < _HOOK_HEAD_BYTES:
                head.extend(chunk[: _HOOK_HEAD_BYTES - len(head)])
    return digest.hexdigest(), _hook_summary(bytes(head))


async def hooks_folder(folder: str | Path) -> Path | None:
    """Resolves `core.hooksPath`, falling back to `--git-path hooks`."""
    configured = await _ask(folder, "config", "--get", "core.hooksPath")
    if configured is not None:
        if not configured or configured == "/dev/null":
            return None
        candidate = Path(configured).expanduser()
        if not candidate.is_absolute():
            top = await _ask(folder, "rev-parse", "--show-toplevel")
            candidate = (Path(top) if top else Path(folder)) / candidate
        return candidate
    default = await _ask(folder, "rev-parse", "--path-format=absolute", "--git-path", "hooks")
    return Path(default) if default and default != "/dev/null" else None


async def check_hooks(
    folder: str | Path,
    names: Sequence[str],
    *,
    approved_hooks: Mapping[str, str] | None = None,
) -> list[HookInfo]:
    """Returns active executable hooks in `names`; raises `HookApprovalNeeded` for the first unapproved one."""
    place = await hooks_folder(folder)
    if place is None:
        return []
    found: list[HookInfo] = []
    approved = approved_hooks or {}
    for name in dict.fromkeys(names):
        hook_path = place / name
        if platform.IS_WINDOWS and not hook_path.is_file():
            hook_path = place / f"{name}.exe"  # Git runs this one there when there is no other.
        if not hook_path.is_file() or not os.access(hook_path, os.X_OK):
            continue
        try:
            digest, summary = await asyncio.to_thread(_read_hook, hook_path)
        except OSError as exc:
            raise GitProblem(f"Couldn’t read Git hook {name}.") from exc
        info = HookInfo(name=name, path=str(hook_path), sha256=digest, summary=summary, changed=name in approved and approved[name] != digest)
        if approved.get(name) != digest:
            raise HookApprovalNeeded(info)
        found.append(info)
    return found


async def hooks_args(
    folder: str | Path,
    names: Sequence[str],
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> tuple[str, ...]:
    """Returns `-c core.hooksPath=/dev/null` unless active hooks exist and are approved."""
    if skip_hooks:
        return _NO_HOOKS
    return () if await check_hooks(folder, names, approved_hooks=approved_hooks) else _NO_HOOKS


async def _read_blob(folder: str | Path, oid: str, *, as_file: str | None = None) -> bytes:
    """Reads raw blob bytes so non-UTF-8 hook files keep exact SHA-256 digests. `as_file` gives them as this file gets them."""
    how = ["blob", oid] if as_file is None else ["--filters", f"--path={as_file}", oid]
    process = await _start(["git", "cat-file", *how], folder)
    try:
        out, err = await asyncio.wait_for(process.communicate(), 30)
    except BaseException as exc:
        await _end_process(process)
        if isinstance(exc, TimeoutError):
            raise GitProblem(f"git timed out after {span(30)}.") from exc
        raise
    if process.returncode != 0:
        raise GitProblem(in_words(err.decode("utf-8", "replace")) or "Couldn’t read Git hook.")
    return out


async def _hooks_on_windows(
    folder: str | Path, commit: str, top: Path, place: Path, names: Sequence[str]
) -> tuple[str | None, dict[str, str]]:
    """What `commit` holds, and which of it would be a hook. Windows finds a file under more than its own spelling."""
    listed = await _ask(folder, "ls-tree", "-r", "-z", "--full-tree", commit)
    known = {spelled: name for name in names for spelled in (name, f"{name}.exe")}
    found: dict[str, str] = {}
    for entry in filter(None, (listed or "").split("\0")):
        path = entry.split("\t", 1)[1]
        parent, _, last = path.rpartition("/")
        name = known.get(last.lower())
        if name and os.path.normcase(os.path.realpath(top / parent)) == os.path.normcase(place):
            found[path] = name
    return listed, found


async def check_incoming_hooks(
    folder: str | Path,
    commit: str,
    names: Sequence[str],
    *,
    approved_hooks: Mapping[str, str] | None = None,
) -> None:
    """Checks hook blobs in `commit` when `core.hooksPath` lies inside the working tree."""
    place = await hooks_folder(folder)
    if place is None:
        return
    top = await _ask(folder, "rev-parse", "--show-toplevel")
    if not top:
        return
    real_top = Path(os.path.realpath(top))
    real_place = Path(os.path.realpath(place))
    if not real_place.is_relative_to(real_top):
        return
    raw_dirs: list[Path] = [real_place]
    configured = await _ask(folder, "config", "--get", "core.hooksPath")
    if configured:
        raw_path = Path(configured).expanduser()
        raw_path = real_top / raw_path if not raw_path.is_absolute() else raw_path
        raw_path = Path(os.path.realpath(raw_path.parent)) / raw_path.name
        if raw_path.is_relative_to(real_top) and raw_path != real_place:
            raw_dirs.append(raw_path)
    rel_dirs = [path.relative_to(real_top).as_posix() for path in raw_dirs]
    ancestors: set[str] = set()
    for rel_dir in rel_dirs:
        if rel_dir != ".":
            parts = rel_dir.split("/")
            for index in range(1, len(parts) + 1):
                ancestors.add("/".join(parts[:index]))
    if ancestors:
        dir_listed = await _ask(
            folder, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", commit, "--", *sorted(ancestors)
        )
        for entry in filter(None, (dir_listed or "").split("\0")):
            meta, path = entry.split("\t", 1)
            mode, _, oid = meta.split(" ", 2)
            if mode == "120000" and path in ancestors:
                disk_path = real_top / path
                if not disk_path.is_symlink() or await _read_blob(folder, oid) != os.fsencode(os.readlink(disk_path)):
                    # words: draft
                    raise GitProblem("This merge changes the Git hooks folder link. Nothing was merged. Review it before merging.")
    rel_dir = rel_dirs[0]
    hook_paths = {name if rel_dir == "." else f"{rel_dir}/{name}": name for name in dict.fromkeys(names)}
    if platform.IS_WINDOWS:
        listed, hook_paths = await _hooks_on_windows(folder, commit, real_top, real_place, names)
    else:
        listed = await _ask(folder, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", commit, "--", *hook_paths)
    # Windows has no mark for programs, so there Git runs every file with the name of a hook.
    runs = ("100755", "120000", "100644") if platform.IS_WINDOWS else ("100755", "120000")
    approved = approved_hooks or {}
    for entry in filter(None, (listed or "").split("\0")):
        meta, path = entry.split("\t", 1)
        name = hook_paths.get(path)
        if name is None:
            continue
        mode, kind, oid = meta.split(" ", 2)
        if kind != "blob" or mode not in runs:
            continue
        raw = await _read_blob(folder, oid, as_file=path if platform.IS_WINDOWS and mode != "120000" else None)
        digest = hashlib.sha256(raw).hexdigest()
        if mode == "120000":
            target = without_secrets(strip_escapes(raw.decode("utf-8", "replace")))
            summary = f"symlink to {target}"[:57].rstrip() + "…" if len(f"symlink to {target}") > 60 else f"symlink to {target}"
            raise HookApprovalNeeded(
                HookInfo(name=name, path=str(place / name), sha256=digest, summary=summary, changed=name in approved)
            )
        if approved.get(name) != digest:
            summary = _hook_summary(raw[:_HOOK_HEAD_BYTES])
            raise HookApprovalNeeded(
                HookInfo(name=name, path=str(place / name), sha256=digest, summary=summary, changed=name in approved)
            )


# Committing and sending


class NothingToCommit(GitProblem):
    def __init__(self) -> None:
        super().__init__("Nothing to commit.")


class BothSides(GitProblem):
    """A merge is under way, and nobody has decided yet what stays. Nothing was done."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(
            f"Both versions from the merge are still in {files_named(files)}, so nothing was committed. "
            "Choose which version to keep, or ask the agent."
        )
        self.files = files


class LooksSecret(GitProblem):
    def __init__(self, path: str) -> None:
        super().__init__(
            f"{path} may contain secrets. Nothing was committed. "
            "Add it to .gitignore or commit it in Terminal."
        )
        self.path = path


def without_agent_names(message: str) -> str:
    """Removes agent co-author trailers and generated-with lines without touching commit prose."""
    kept: list[str] = []
    for line in message.splitlines():
        if _AGENT_TRAILER.match(line) or _AGENT_ATTRIBUTION.match(line):
            continue
        if not line.strip() and (not kept or not kept[-1].strip()):
            continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join(kept).strip()


def _is_secret_text_value(name: str, value: str, *, allow_sha: bool = False) -> bool:
    if len(value) < 6 or env_rules.is_harmless(name, value):
        return False
    if _PLAIN_WORD.fullmatch(value) and len(value) <= 15:
        return False
    if env_rules.begins_like_a_secret(value) or _URL_SECRET.search(value):
        return True
    parts = re.split(r"[^A-Za-z0-9+=]+", value)
    if any(
        len(part) >= 20
        and not (allow_sha and _GIT_SHA.fullmatch(part))
        and re.search(r"\d", part)
        and re.search(r"[A-Za-z]", part)
        for part in parts
    ):
        return True
    return bool(name and _SECRET_TEXT_NAME.search(env_rules.in_capitals(name)) and not _PLAIN_PLACE.fullmatch(value))


def _has_secret_in_text(text: str) -> bool:
    if _PRIVATE_KEY_HEADER.search(text):
        return True
    for found in _URL_SECRET.finditer(text):
        if _is_secret_text_value("PASSWORD", found[1] or found[2]):
            return True
    for found in _TEXT_ASSIGN_QUOTED.finditer(text):
        name = found[1] or found[2]
        value = next(found[i] for i in (3, 4, 5) if found[i] is not None)
        if _is_secret_text_value(name, value):
            return True
    for found in _TEXT_ASSIGN_PLAIN.finditer(text):
        if _is_secret_text_value(found[1], found[2], allow_sha=True):
            return True
    return any(_is_secret_text_value("", found[0], allow_sha=True) for found in _TEXT_TOKEN.finditer(text))


def refuse_secrets_in_text(text: str, *, where: str = "body") -> None:
    """Stops before sending pull request text that contains secret-shaped values."""
    if not text:
        return
    if _has_secret_in_text(text):
        # words: draft
        raise GitProblem(
            f"The pull request {where} may contain secrets. Nothing was sent. Remove them, then try again."
        )


async def commit(
    folder: str,
    message: str,
    *,
    only: list[str] | None = None,
    excluded_parts: Mapping[str, Sequence[str]] | None = None,
    strip_agent_names: bool = False,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> str:
    """Commits everything that has changed in the folder, and gives back its full 40-char commit SHA.
    With `only`, just these files, as seen from the root. With `excluded_parts`, leaves those canonical
    hunk IDs out by committing through a temporary index. Everything else stays as it is."""
    if strip_agent_names:
        message = without_agent_names(message)
    message = message.strip()
    if not message:
        raise GitProblem("Enter a commit message.")
    if await _ask(folder, "symbolic-ref", "--quiet", "HEAD") is None:
        raise GitProblem("This folder isn’t on a branch. Nothing was committed. Create a branch first.")
    await check_repositories(folder, only)
    if undecided := [path for path, _ in await unmerged(folder)]:
        # Git takes a file that is added for decided, also when both sides still stand in it.
        if left := await with_marks(await _do(folder, "rev-parse", "--show-toplevel"), undecided):
            raise BothSides(left)
    excluded = {
        path: set(ids) for path, ids in (excluded_parts or {}).items() if ids
    }
    if excluded:
        return await _commit_with_parts(
            folder, message, only=only, excluded=excluded,
            approved_hooks=approved_hooks, skip_hooks=skip_hooks,
        )
    if only is not None:
        return await _commit_only(folder, message, only, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    new = await _do(folder, "ls-files", "--others", "--exclude-standard", "-z", "--", ".")
    # Added by hand before, but in no commit yet. Of some of them Git has only the name so far.
    for where in (["--cached"], []):
        new += await _ask(folder, "diff", *where, "--name-only", "--diff-filter=A", "--relative", "-z", "--", ".") or ""
    refuse_secrets(new.split("\0"))
    known = await _ask(
        folder, "diff", "--name-only", "--diff-filter=M", "--no-renames", "--relative", "-z", "HEAD", "--",
        *COULD_HOLD_KEYS,
    ) or ""  # fmt: skip
    await _refuse_new_keys(folder, known.split("\0"))
    if await _ask(folder, "status", "--porcelain", "--", ".") == "":
        raise NothingToCommit
    expected = (*COMMIT_HOOKS, "pre-merge-commit") if await _ask(folder, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None else COMMIT_HOOKS
    hook_args = await hooks_args(folder, expected, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    await _do(folder, "add", "--all", "--", ".")
    if await _ask(folder, "diff", "--cached", "--quiet", "--", ".") is not None:
        raise NothingToCommit
    # In a part of a repository, what waits for a commit elsewhere in it stays out of this one.
    target = ["--", "."] if await _ask(folder, "rev-parse", "--show-prefix") else []
    # Hooks may run tests and formatters.
    await _do(folder, *hook_args, "commit", "--file=-", *target, given=message, limit=600)
    return await _do(folder, "rev-parse", "HEAD")


def refuse_secrets(new: list[str]) -> None:
    if secret := [path for path in new if looks_secret(path)]:
        raise LooksSecret(secret[0])


async def unmerged(folder: str) -> list[tuple[str, str]]:
    """The files in which Git could not decide, as seen from the root, and which side did what."""
    told = await _do(folder, "status", "--porcelain=v2", "-z", "--untracked-files=no", "--no-renames")
    entries = [entry.split(" ", 10) for entry in told.split("\0") if entry.startswith("u ")]
    return [(entry[10], entry[1]) for entry in entries]


async def with_marks(root: str, paths: list[str]) -> list[str]:
    """The files in which both sides still stand next to each other."""

    def look() -> list[str]:
        found = []
        for path in paths:
            try:
                file = Path(root) / path
                if not file.is_symlink() and _MARK.search(file.read_bytes()):
                    found.append(path)
            except OSError:
                continue
        return found

    return await asyncio.to_thread(look) if paths else []


async def _refuse_new_keys(folder: str, known: list[str]) -> None:
    """Some projects have such files in Git, with values that everybody may see. Then only a new secret is refused."""
    for path in known:
        if not looks_secret(path):
            continue
        _, before, _ = await _run(["git", "cat-file", "blob", f"HEAD:./{path}"], folder)
        try:
            after = await asyncio.to_thread((Path(folder) / path).read_bytes)
        except OSError:
            continue
        if brings_keys(path, before.encode(), after):
            raise LooksSecret(path)


async def refuse_keys_in(folder: str, base: str | None, tip: str) -> None:
    """For commits that somebody else has made. A key that a later one has taken out again is still in the history."""
    root = await _do(folder, "rev-parse", "--show-toplevel")
    rev_range = f"{base}..{tip}" if base else tip
    told = await _do(
        root, "log", "--format=%x01%H", "--name-only", "--no-renames", "--diff-filter=AM", "-z", rev_range,
        "--", *COULD_HOLD_KEYS,
    )  # fmt: skip
    for change in told.split("\x01")[1:]:
        commit, *paths = change.split("\0")
        for path in filter(looks_secret, (path.strip("\n") for path in paths)):
            is_known, before, _ = (
                (1, "", "") if base is None else await _run(["git", "cat-file", "blob", f"{base}:{path}"], root)
            )
            _, after, _ = await _run(["git", "cat-file", "blob", f"{commit.strip()}:{path}"], root)
            if is_known != 0 or brings_keys(path, before.encode(), after.encode()):
                raise LooksSecret(path)


async def check_repositories(folder: str, only: list[str] | None = None) -> None:
    """Git adds just the number of a commit for another repository, even if files there are open, and nobody
    who gets that number has the repository, unless Git knows it as a submodule."""
    told = await _do(
        folder, "status", "--porcelain=v2", "-z", "--no-renames", "--untracked-files=all", "--ignore-submodules=none"
    )
    for entry in told.split("\0"):
        if entry.startswith("? ") and entry.endswith("/"):
            # words: draft
            path, how = entry[2:-1], "Move it out of this project, or add it to .gitignore."
        elif entry.startswith("1 ") and re.fullmatch(r"S.(M.|.U)", entry.split(" ", 3)[2]):
            path, how = entry.split(" ", 8)[-1], "Commit changes there first."
        else:
            continue
        if only is None or any(file == path or file.startswith(path + "/") for file in only):
            raise GitProblem(f"{path} is a separate Git repository. Nothing was committed. {how}")


async def _commit_only(
    folder: str,
    message: str,
    paths: list[str],
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> str:
    root = await _do(folder, "rev-parse", "--show-toplevel")
    changed: list[str] = []
    new: list[str] = []
    for at in range(0, len(paths), 500):
        told = await _do(
            root, "--literal-pathspecs", "status", "--porcelain=v2", "-z", "--untracked-files=all", "--no-renames",
            "--", *paths[at : at + 500],
        )  # fmt: skip
        for entry in filter(None, told.split("\0")):
            # A kind, then what Git knows about the file, and the path at the end.
            path = entry[2:] if entry[0] == "?" else entry.split(" ", 10 if entry[0] == "u" else 8)[-1]
            changed.append(path)
            if entry[0] == "?" or "A" in entry[2:4]:
                new.append(path)
    if not changed:
        raise NothingToCommit
    refuse_secrets(new)
    await _refuse_new_keys(root, [path for path in changed if path not in new])
    expected = (*COMMIT_HOOKS, "pre-merge-commit") if await _ask(root, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None else COMMIT_HOOKS
    hook_args = await hooks_args(root, expected, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    listed = "\0".join(f":(literal){path}" for path in changed)
    from_list = ("--pathspec-from-file=-", "--pathspec-file-nul")
    await _do(root, "add", "--all", *from_list, given=listed)
    await _do(root, *hook_args, "commit", "--only", f"--message={message}", *from_list, given=listed, limit=600)
    return await _do(root, "rev-parse", "HEAD")


# Canonical parts and partial commits


_UNTRACKED_PART_LIMIT = 512 * 1024


@dataclass(frozen=True)
class _ParsedHunk:
    removed: tuple[str, ...]
    added: tuple[str, ...]
    raw_bytes: bytes


@dataclass
class _ParsedDiffFile:
    path: str
    old_path: str | None
    status: str
    header_lines: list[str]
    hunks: list[_ParsedHunk]


async def _run_bytes(
    folder: str | Path,
    args: Sequence[str],
    *,
    given: bytes | None = None,
    env: dict[str, str] | None = None,
    limit: float = 60,
    allow_fail: bool = False,
) -> tuple[int, bytes, bytes]:
    process = await _start(["git", *args], folder, takes_input=given is not None, env=env)
    try:
        out, err = await asyncio.wait_for(_talk(process, given), limit)
    except BaseException as exc:
        await _end_process(process)
        if isinstance(exc, TimeoutError):
            raise GitProblem(f"git timed out after {span(limit)}.") from exc
        raise
    code = process.returncode or 0
    if code != 0 and not allow_fail:
        raise GitProblem(in_words(err.decode("utf-8", "replace") or out.decode("utf-8", "replace")))
    return code, out, err


def _decode_diff_text(raw: bytes) -> str:
    # Matches Engine's DiffParser.text so part IDs stay identical on non-UTF-8 lines.
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _normalized_part_line(text: str) -> str:
    return text[:-1] if text.endswith("\r") else text


def _part_key(path: str, removed: Sequence[str], added: Sequence[str]) -> bytes:
    buf = bytearray()

    def add(tag: int, text: str) -> None:
        raw = text.encode("utf-8")
        buf.append(tag)
        buf.extend(struct.pack(">Q", len(raw)))
        buf.extend(raw)

    add(0x50, path)
    for line in removed:
        add(0x2D, line)
    for line in added:
        add(0x2B, line)
    return bytes(buf)


def _part_id(key: bytes, occurrence: int) -> str:
    return hashlib.sha256(key + b"#" + struct.pack(">Q", occurrence)).hexdigest()


def _unquote_git_path(value: str) -> str:
    if not (len(value) >= 2 and value[0] == '"' and value[-1] == '"'):
        return value
    inner = value[1:-1]
    out = bytearray()
    simple = {
        "\\": 0x5C, '"': 0x22, "a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13,
    }
    idx = 0
    while idx < len(inner):
        ch = inner[idx]
        if ch != "\\" or idx + 1 >= len(inner):
            out.extend(ch.encode("utf-8"))
            idx += 1
            continue
        nxt = inner[idx + 1]
        if nxt in simple:
            out.append(simple[nxt])
            idx += 2
        elif idx + 3 < len(inner) and all(c in "01234567" for c in inner[idx + 1 : idx + 4]):
            out.append(int(inner[idx + 1 : idx + 4], 8))
            idx += 4
        else:
            out.extend(nxt.encode("utf-8"))
            idx += 2
    return out.decode("utf-8", "replace")


def _path_field(line: str) -> str:
    rest = line[4:]
    if rest.startswith('"'):
        idx = 1
        while idx < len(rest):
            if rest[idx] == "\\":
                idx += 2
                continue
            if rest[idx] == '"':
                return rest[: idx + 1]
            idx += 1
        return rest
    return rest.split("\t", 1)[0].strip()


def _strip_side_prefix(path: str) -> str:
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


def _parse_diff_git_paths(line: str) -> tuple[str | None, str | None]:
    rest = line[len("diff --git ") :]
    tokens: list[str] = []
    idx = 0
    while idx < len(rest) and len(tokens) < 2:
        while idx < len(rest) and rest[idx] == " ":
            idx += 1
        if idx >= len(rest):
            break
        if rest[idx] == '"':
            start = idx
            idx += 1
            while idx < len(rest):
                if rest[idx] == "\\":
                    idx += 2
                    continue
                if rest[idx] == '"':
                    idx += 1
                    break
                idx += 1
            tokens.append(_strip_side_prefix(_unquote_git_path(rest[start:idx])))
        else:
            end = rest.find(" ", idx)
            if end < 0:
                end = len(rest)
            tokens.append(_strip_side_prefix(rest[idx:end]))
            idx = end
    if len(tokens) == 2:
        return tokens[0], tokens[1]
    return None, None


def _git_path_field(side: str, path: str) -> str:
    raw = path.encode("utf-8")
    if not any(byte < 0x20 or byte == 0x7F or byte in (0x22, 0x5C) for byte in raw):
        return f"{side}/{path}"
    escaped = {
        0x5C: b"\\\\", 0x22: b'\\"', 7: b"\\a", 8: b"\\b",
        9: b"\\t", 10: b"\\n", 11: b"\\v", 12: b"\\f", 13: b"\\r",
    }
    out = bytearray(f'"{side}/'.encode("ascii"))
    for byte in raw:
        if byte in escaped:
            out.extend(escaped[byte])
        elif byte < 0x20 or byte == 0x7F:
            out.extend(f"\\{byte:03o}".encode("ascii"))
        else:
            out.append(byte)
    out.append(ord('"'))
    return out.decode("utf-8")


def _split_diff_lines(data: bytes) -> list[bytes]:
    if not data:
        return []
    lines = data.split(b"\n")
    if data.endswith(b"\n"):
        lines.pop()
    return lines


def _parse_unified_diff_bytes(data: bytes) -> list[_ParsedDiffFile]:
    if not data:
        return []
    byte_lines = _split_diff_lines(data)
    text_lines = [raw.decode("utf-8", "replace") for raw in byte_lines]
    files: list[_ParsedDiffFile] = []
    idx = 0
    total = len(text_lines)
    while idx < total:
        line = text_lines[idx]
        if not line.startswith("diff --git "):
            idx += 1
            continue
        header_lines = [line]
        old_path, new_path = _parse_diff_git_paths(line)
        status = "M"
        idx += 1
        while idx < total and not text_lines[idx].startswith(("diff --git ", "@@ ")):
            current = text_lines[idx]
            header_lines.append(current)
            if current.startswith("new file mode"):
                status = "A"
            elif current.startswith("deleted file mode"):
                status = "D"
            elif current.startswith("rename from "):
                status = "R"
                old_path = _unquote_git_path(current[len("rename from ") :])
            elif current.startswith("rename to "):
                status = "R"
                new_path = _unquote_git_path(current[len("rename to ") :])
            elif current.startswith("--- "):
                raw = _path_field(current)
                if raw != "/dev/null":
                    old_path = _strip_side_prefix(_unquote_git_path(raw))
            elif current.startswith("+++ "):
                raw = _path_field(current)
                if raw != "/dev/null":
                    new_path = _strip_side_prefix(_unquote_git_path(raw))
            idx += 1
        resolved_path = new_path or old_path or "unknown"
        hunks: list[_ParsedHunk] = []
        while idx < total and not text_lines[idx].startswith("diff --git "):
            if not byte_lines[idx].startswith(b"@@ "):
                idx += 1
                continue
            first = idx
            idx += 1
            removed: list[str] = []
            added: list[str] = []
            while idx < total and not text_lines[idx].startswith(("diff --git ", "@@ ")):
                raw_line = byte_lines[idx]
                if raw_line.startswith(b"-"):
                    removed.append(_normalized_part_line(_decode_diff_text(raw_line[1:])))
                elif raw_line.startswith(b"+"):
                    added.append(_normalized_part_line(_decode_diff_text(raw_line[1:])))
                idx += 1
            raw_hunk = b"\n".join(byte_lines[first:idx]) + b"\n"
            hunks.append(_ParsedHunk(tuple(removed), tuple(added), raw_hunk))
        files.append(
            _ParsedDiffFile(
                path=resolved_path,
                old_path=old_path if old_path != resolved_path else None,
                status=status,
                header_lines=header_lines,
                hunks=hunks,
            )
        )
    return files


def _untracked_diff_file(root: str, rel_path: str) -> _ParsedDiffFile | None:
    root_real = os.path.realpath(root)
    full = os.path.join(root_real, rel_path)
    parent_real = os.path.realpath(os.path.dirname(full))
    if parent_real != root_real and not parent_real.startswith(root_real.rstrip(os.sep) + os.sep):
        return None
    try:
        st = os.lstat(full)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _UNTRACKED_PART_LIMIT:
            return None
        fd = os.open(full, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | platform.O_BINARY)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size > _UNTRACKED_PART_LIMIT:
            return None
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            data = fh.read(_UNTRACKED_PART_LIMIT + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > _UNTRACKED_PART_LIMIT or not data or b"\0" in data[:8192]:
        return None
    raw_lines = _split_diff_lines(data)
    old_field = _git_path_field("a", rel_path)
    new_field = _git_path_field("b", rel_path)
    mode = "100755" if st.st_mode & 0o111 else "100644"
    patch = bytearray(
        f"diff --git {old_field} {new_field}\nnew file mode {mode}\n--- /dev/null\n+++ {new_field}\t\n@@ -0,0 +1,{len(raw_lines)} @@\n".encode()
    )
    for raw_line in raw_lines:
        patch.append(ord("+"))
        patch.extend(raw_line)
        patch.append(ord("\n"))
    if not data.endswith(b"\n"):
        patch.extend(b"\\ No newline at end of file\n")
    parsed = _parse_unified_diff_bytes(bytes(patch))
    return parsed[0] if parsed else None


def _assign_part_entries(
    files: list[_ParsedDiffFile],
) -> dict[str, list[tuple[_ParsedDiffFile, _ParsedHunk, bytes, int, str]]]:
    grouped: dict[str, list[_ParsedDiffFile]] = {}
    for entry in files:
        grouped.setdefault(entry.path, []).append(entry)
    result: dict[str, list[tuple[_ParsedDiffFile, _ParsedHunk, bytes, int, str]]] = {}
    for path in sorted(grouped):
        occurrences: dict[bytes, int] = {}
        items: list[tuple[_ParsedDiffFile, _ParsedHunk, bytes, int, str]] = []
        for entry in grouped[path]:
            for hunk in entry.hunks:
                key = _part_key(path, hunk.removed, hunk.added)
                count = occurrences.get(key, 0)
                occurrences[key] = count + 1
                items.append((entry, hunk, key, count, _part_id(key, count)))
        result[path] = items
    return result


def _assign_part_ids(files: list[_ParsedDiffFile]) -> dict[str, list[tuple[_ParsedDiffFile, _ParsedHunk, str]]]:
    return {
        path: [(entry, hunk, pid) for entry, hunk, _, _, pid in items]
        for path, items in _assign_part_entries(files).items()
    }


def _build_hunk_patch(diff_file: _ParsedDiffFile, hunks: Sequence[_ParsedHunk]) -> bytes:
    def header(prefix: str) -> str | None:
        return next((line for line in diff_file.header_lines if line.startswith(prefix)), None)

    if diff_file.status == "R" and diff_file.old_path:
        old = _git_path_field("a", diff_file.old_path)
        new = _git_path_field("b", diff_file.path)
        lines = [f"diff --git {old} {new}"]
        if old_mode := header("old mode "):
            lines.append(old_mode)
        if new_mode := header("new mode "):
            lines.append(new_mode)
        if rename_from := header("rename from "):
            lines.append(rename_from)
        if rename_to := header("rename to "):
            lines.append(rename_to)
        lines.append(f"--- {old}\t")
        lines.append(f"+++ {new}\t")
        return ("\n".join(lines) + "\n").encode("utf-8") + b"".join(hunk.raw_bytes for hunk in hunks)

    after_line = header("+++ ")
    before_line = header("--- ")
    after = _path_field(after_line) if after_line else None
    before = _path_field(before_line) if before_line else None
    if after == "/dev/null":
        after = None
    if before == "/dev/null":
        before = None

    def renamed(field: str, side: str) -> str:
        if field.startswith('"'):
            return f'"{side}/' + field[3:]
        return f"{side}/" + field[2:]

    source = after or before or _git_path_field("b", diff_file.path)
    old = renamed(source, "a")
    new = renamed(source, "b")
    patch_lines = [f"diff --git {old} {new}"]
    creates = header("new file mode ")
    deletes = header("deleted file mode ")
    if mode := (creates or deletes):
        patch_lines.append(mode)
    else:
        if old_mode := header("old mode "):
            patch_lines.append(old_mode)
        if new_mode := header("new mode "):
            patch_lines.append(new_mode)
    patch_lines.append("--- /dev/null" if creates is not None else f"--- {old}\t")
    patch_lines.append("+++ /dev/null" if deletes is not None else f"+++ {new}\t")
    return ("\n".join(patch_lines) + "\n").encode("utf-8") + b"".join(hunk.raw_bytes for hunk in hunks)


async def _canonical_diff_bytes(root: str, base_ref: str) -> bytes:
    _, out, _ = await _run_bytes(
        root,
        [
            "-c", "core.quotePath=false", "diff", base_ref,
            "--no-ext-diff", "--no-textconv", "--no-color", "--full-index",
            "-U3", "--inter-hunk-context=0", "-M",
            "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short", "--no-relative",
        ],
    )
    return out


async def canonical_part_keys(root: str, rel_path: str) -> list[tuple[bytes, int, str]]:
    """Return `(part_key, occurrence, part_id)` entries for `rel_path` without depending on the engine."""
    has_head = await tip_of(root, "HEAD") is not None
    base_ref = "HEAD" if has_head else await _do(root, "hash-object", "-t", "tree", "--stdin", given="")
    files = _parse_unified_diff_bytes(await _canonical_diff_bytes(root, base_ref))
    seen = {entry.path for entry in files}
    if rel_path not in seen:
        if untracked := await asyncio.to_thread(_untracked_diff_file, root, rel_path):
            files.append(untracked)
    return [(key, occ, pid) for _, _, key, occ, pid in _assign_part_entries(files).get(rel_path, ())]


async def canonical_part_ids(root: str, rel_path: str) -> set[str]:
    """Return canonical part IDs for `rel_path` without depending on the engine."""
    return {pid for _, _, pid in await canonical_part_keys(root, rel_path)}


async def _tree_entries(root: str, ref: str) -> dict[str, tuple[str, str]]:
    _, out, _ = await _run_bytes(root, ["ls-tree", "-r", "-z", ref])
    entries: dict[str, tuple[str, str]] = {}
    for item in out.split(b"\0"):
        if not item or b"\t" not in item:
            continue
        meta, raw_path = item.split(b"\t", 1)
        fields = meta.decode("ascii", "replace").split()
        if len(fields) >= 3:
            entries[os.fsdecode(raw_path)] = (fields[0], fields[2])
    return entries


async def _index_entries(root: str) -> tuple[dict[str, tuple[str, str]], set[str]]:
    _, out, _ = await _run_bytes(root, ["ls-files", "-s", "-z"])
    entries: dict[str, tuple[str, str]] = {}
    conflicted: set[str] = set()
    for item in out.split(b"\0"):
        if not item or b"\t" not in item:
            continue
        meta, raw_path = item.split(b"\t", 1)
        fields = meta.decode("ascii", "replace").split()
        if len(fields) < 3:
            continue
        path = os.fsdecode(raw_path)
        if fields[2] != "0":
            conflicted.add(path)
        else:
            entries[path] = (fields[0], fields[1])
    return entries, conflicted


async def _sync_real_index(
    root: str,
    old_head_entries: dict[str, tuple[str, str]],
    new_head_entries: dict[str, tuple[str, str]],
    real_entries: dict[str, tuple[str, str]],
    conflicted: set[str],
    whole_paths: set[str],
) -> None:
    """Update committed paths in the real index, preserving unrelated and partial staged edits."""
    updates: list[bytes] = []
    for path in sorted(old_head_entries.keys() | new_head_entries.keys()):
        old_entry = old_head_entries.get(path)
        new_entry = new_head_entries.get(path)
        if old_entry == new_entry or path in conflicted:
            continue
        if path not in whole_paths and real_entries.get(path) != old_entry:
            continue
        raw_path = os.fsencode(path)
        if new_entry is not None:
            mode, oid = new_entry
            updates.append(f"{mode} {oid}\t".encode("ascii") + raw_path + b"\0")
        else:
            assert old_entry is not None
            updates.append(f"0 {'0' * len(old_entry[1])}\t".encode("ascii") + raw_path + b"\0")
    if updates:
        await _run_bytes(root, ["update-index", "-z", "--index-info"], given=b"".join(updates))


async def _collect_changed_paths(
    folder: str, root: str, only: list[str] | None
) -> tuple[list[str], set[str], set[str]]:
    changed: list[str] = []
    seen: set[str] = set()
    new_paths: set[str] = set()
    untracked: set[str] = set()
    if only is None:
        raw_chunks = [await _do(folder, "status", "--porcelain=v2", "-z", "--untracked-files=all", "--no-renames", "--", ".")]
    else:
        raw_chunks = [
            await _do(
                root, "--literal-pathspecs", "status", "--porcelain=v2", "-z", "--untracked-files=all",
                "--no-renames", "--", *only[at : at + 500],
            )
            for at in range(0, len(only), 500)
        ]
    for told in raw_chunks:
        for entry in filter(None, told.split("\0")):
            path = entry[2:] if entry[0] == "?" else entry.split(" ", 10 if entry[0] == "u" else 8)[-1]
            if path not in seen:
                seen.add(path)
                changed.append(path)
            if entry[0] == "?":
                new_paths.add(path)
                untracked.add(path)
            elif "A" in entry[2:4]:
                new_paths.add(path)
    return changed, new_paths, untracked


async def _refuse_new_keys_in_index(
    root: str, has_head: bool, path: str, env: dict[str, str]
) -> None:
    if not looks_secret(path):
        return
    before = b""
    if has_head:
        code, out, _ = await _run_bytes(root, ["cat-file", "blob", f"HEAD:./{path}"], allow_fail=True)
        if code == 0:
            before = out
    code, after, _ = await _run_bytes(root, ["cat-file", "blob", f":./{path}"], env=env, allow_fail=True)
    if code == 0 and brings_keys(path, before, after):
        raise LooksSecret(path)


async def _commit_with_parts(
    folder: str,
    message: str,
    *,
    only: list[str] | None,
    excluded: dict[str, set[str]],
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> str:
    root = await _do(folder, "rev-parse", "--show-toplevel")
    if await _ask(root, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None:
        # words: draft
        raise GitProblem("A merge is in progress. Nothing was committed. Include all changes or finish the merge before committing.")
    changed, new_paths, untracked = await _collect_changed_paths(folder, root, only)
    if not changed:
        raise NothingToCommit
    has_head = await tip_of(root, "HEAD") is not None
    base_ref = "HEAD" if has_head else await _do(root, "hash-object", "-t", "tree", "--stdin", given="")
    partial_paths = [path for path in changed if path in excluded]
    partial_set = set(partial_paths)
    only_set = set(only) if only is not None else None
    assigned: dict[str, list[tuple[_ParsedDiffFile, _ParsedHunk, str]]] = {}
    rename_sources: set[str] = set()
    if partial_paths:
        diff_files = _parse_unified_diff_bytes(await _canonical_diff_bytes(root, base_ref))
        present = {entry.path for entry in diff_files}
        for path in partial_paths:
            if path in untracked and path not in present:
                if synth := await asyncio.to_thread(_untracked_diff_file, root, path):
                    diff_files.append(synth)
        assigned = _assign_part_ids(diff_files)
        # Inspect diff_files directly so hunkless renames also keep old_path out of whole_paths.
        for entry in diff_files:
            if entry.path in partial_set and entry.status == "R" and entry.old_path:
                rename_sources.add(entry.old_path)
    whole_paths = [path for path in changed if path not in excluded and path not in rename_sources]
    if whole_paths:
        refuse_secrets([path for path in whole_paths if path in new_paths])
        await _refuse_new_keys(root, [path for path in whole_paths if path not in new_paths])
    with tempfile.TemporaryDirectory(prefix="hg-commit-") as scratch:
        index_path = os.path.join(scratch, "index")
        env = {"GIT_INDEX_FILE": index_path}
        if has_head:
            await _do(root, "read-tree", "HEAD", env=env)
        else:
            await _do(root, "read-tree", "--empty", env=env)
        if whole_paths:
            listed = "\0".join(f":(literal){path}" for path in whole_paths)
            await _do(root, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul", given=listed, env=env)
        for path in partial_paths:
            kept = [(entry, hunk) for entry, hunk, pid in assigned.get(path, ()) if pid not in excluded[path]]
            if not kept:
                continue
            if path in new_paths:
                refuse_secrets([path])
            by_file: dict[int, tuple[_ParsedDiffFile, list[_ParsedHunk]]] = {}
            for entry, hunk in kept:
                bucket = by_file.setdefault(id(entry), (entry, []))
                bucket[1].append(hunk)
            for entry, hunks in by_file.values():
                patch = _build_hunk_patch(entry, hunks)
                await _run_bytes(root, ["apply", "--cached", "--whitespace=nowarn", "-"], given=patch, env=env)
                if entry.status == "R" and entry.old_path and only_set is not None and entry.old_path not in only_set and has_head:
                    await _run_bytes(root, ["--literal-pathspecs", "reset", "HEAD", "--", entry.old_path], env=env)
            if path not in new_paths:
                await _refuse_new_keys_in_index(root, has_head, path, env)
        recreated = [
            path for path in rename_sources
            if path in untracked and path not in excluded and (only_set is None or path in only_set)
        ]
        if recreated:
            refuse_secrets(recreated)
            listed = "\0".join(f":(literal){path}" for path in recreated)
            await _do(root, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul", given=listed, env=env)
        if has_head:
            code, _, _ = await _run_bytes(root, ["diff", "--cached", "--quiet"], env=env, allow_fail=True)
            if code == 0:
                raise NothingToCommit
        else:
            _, staged, _ = await _run_bytes(root, ["ls-files", "-z"], env=env)
            if not staged:
                raise NothingToCommit
        old_head_entries = await _tree_entries(root, "HEAD") if has_head else {}
        real_entries, conflicted = await _index_entries(root)
        hook_args = await hooks_args(root, COMMIT_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
        await _do(root, *hook_args, "commit", "--file=-", given=message, env=env, limit=600)
        new_head = await _do(root, "rev-parse", "HEAD")
        new_head_entries = await _tree_entries(root, new_head)
    await _sync_real_index(
        root, old_head_entries, new_head_entries, real_entries, conflicted, set(whole_paths) | set(recreated)
    )
    return new_head


async def _push_base(folder: str, branch: str, server: str) -> str | None:
    upstream = await _ask(
        folder, "rev-parse", "--symbolic-full-name", "--verify", "--quiet", f"refs/heads/{branch}@{{upstream}}"
    )
    if upstream and upstream.startswith(f"refs/remotes/{server}/"):
        return upstream
    if await tip_of(folder, f"refs/remotes/{server}/{branch}") is not None:
        return f"refs/remotes/{server}/{branch}"
    if (main := await _main_branch(folder)) and await tip_of(folder, f"refs/remotes/{server}/{main}") is not None:
        return f"refs/remotes/{server}/{main}"
    return None


async def push_destination(folder: str, server: str, *, github: bool = False) -> str | None:
    urls = await _ask(folder, "remote", "get-url", "--push", "--all", "--", server)
    if not urls or len(urls.splitlines()) != 1:
        return None
    # A relative path such as github.com/owner/repo is a local filesystem remote.
    if github and not re.fullmatch(r"(?:https://|ssh://git@)github\.com/[\w.-]+/[\w.-]+|git@github\.com:[\w.-]+/[\w.-]+", urls):
        return None
    return _plain_remote(urls)


async def push(
    folder: str,
    branch: str | None = None,
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
    expected_tip: str | None = None,
    expected_remote: str | None = None,
    github: bool = False,
) -> str:
    """Never by force. The branch the folder is on, or another one. Gives back where it went."""
    branch = branch or await current_branch(folder)
    if branch is None:
        raise GitProblem("This folder isn’t on a branch. Nothing was pushed.")
    server = await _remote_of(folder, branch) or "origin"
    remote = _plain_remote(await _ask(folder, "remote", "get-url", server))
    if remote is None:
        raise GitProblem("No remote is set for this project. Add one with `git remote add origin`.")
    ref = f"refs/heads/{branch}"
    current = await tip_of(folder, ref)
    if expected_tip is not None:
        url = await push_destination(folder, server, github=github)
        if not expected_tip or current != expected_tip or not url or expected_remote != url:
            raise GitProblem("The branch or its destination changed.")  # words: draft
    if current is not None:
        await refuse_keys_in(folder, await _push_base(folder, branch, server), expected_tip or ref)
    hook_args = await hooks_args(folder, PUSH_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    options = ("--no-follow-tags", "--recurse-submodules=no") if expected_tip else ("--set-upstream",)
    await _do(folder, *hook_args, "push", *options, "--", server, f"{expected_tip or ref}:{ref}", limit=300)
    return f"{remote}, {branch}"


async def new_branch(folder: str, name: str) -> str:
    name = branch_name(name)
    if not name:
        raise GitProblem("Enter a valid branch name.")
    await _do(folder, "switch", "--create", name)
    return name


async def open_pull_request(
    folder: str,
    title: str,
    body: str,
    *,
    draft: bool,
    host_kind: HostKind | None = None,
    host_url: str | None = None,
    host_account: str | None = None,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> PullRequest:
    state = await state_of(folder, with_pull_request=True, host_kind=host_kind,
                           host_url=host_url, host_account=host_account, require_request_lookup=True)
    if state.pull_request and state.pull_request.state == "OPEN":
        await push(folder, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
        return state.pull_request
    if state.branch is None:
        # words: draft
        raise GitProblem("This folder isn’t on a branch. No pull request was opened. Create a branch first.")
    if state.branch == state.main_branch:
        raise GitProblem(f"You’re on {state.branch}. Create a branch first.")
    kind = await _has_request_cli(state.remote, host_kind=host_kind)
    if not state.can_open_pull_request or kind is None:
        raise GitProblem(
            "Use Bitbucket Cloud or sign in with the GitHub, GitLab or Forgejo command-line tool."  # words: draft
        )
    if state.main_branch and state.ahead_of_main == 0:
        raise GitProblem("No new commits for a pull request yet.")
    title = title.strip()
    if not title:
        raise GitProblem("Enter a pull request title.")
    refuse_secrets_in_text(title, where="title")
    refuse_secrets_in_text(body, where="body")
    cloud = None
    if kind == "bitbucket":
        from .hosts.bitbucket import BitbucketHost

        cloud = BitbucketHost().for_project(host_url, None)
        cloud.check_request(title, body, host_account)
    server = await _remote_of(folder, state.branch) or "origin"
    base = await _push_base(folder, state.branch, server)
    await refuse_keys_in(folder, base, state.branch or "HEAD")
    await push(folder, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    if cloud:
        return await cloud.create_request(folder, state.branch, state.main_branch, title, body, draft, host_account)
    given: str | None = None
    if kind == "github":
        words = ["gh", "pr", "create", "--title", title, "--body-file", "-", "--head", state.branch or ""]
        if draft:
            words.append("--draft")
        given = body
    elif kind == "gitlab":
        words = [
            "glab", "mr", "create", f"--title={title}", f"--description={body}",
            "--source-branch", state.branch or "", "--yes",
        ]  # fmt: skip
        if draft:
            words.append("--draft")
    else:
        pr_title = f"WIP: {title}" if draft and not title.upper().startswith(("WIP:", "DRAFT:")) else title
        words = ["tea", "pulls", "create", f"--title={pr_title}", f"--description={body}", "--head", state.branch or ""]
    code, out, err = await _run(words, folder, given=given, limit=60)
    if code != 0:
        raise GitProblem(_said_by_host(kind, err or out))
    if made := await _pull_request(folder, kind=kind, branch=state.branch):
        return made
    url = next((w for w in out.split() if w.startswith(("https://", "http://"))), "")
    number = url.rstrip("/").rsplit("/", 1)[-1]
    return PullRequest(
        url=url, number=int(number) if number.isdigit() else 0, state="OPEN", title=title
    )


def _said_by_host(kind: HostKind, text: str) -> str:
    if kind == "github":
        return _said_by_gh(text)
    low = text.lower()
    if kind == "gitlab" and ("glab auth" in low or "401" in low or "not logged in" in low):
        # words: draft
        return "You’re not signed in to GitLab. Run `glab auth login` in Terminal, then try again."
    if kind == "forgejo" and ("tea login" in low or "401" in low or "no login" in low or "unauthorized" in low):
        # words: draft
        return "You’re not signed in to Forgejo. Run `tea login add` in Terminal, then try again."
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # words: draft
    return " ".join(lines[-4:])[:600] or f"{_HOST_NAME[kind]} didn’t open the pull request and gave no reason."


def _said_by_gh(text: str) -> str:
    """What the program of GitHub says is not what Git says, also when both mean the sign-in."""
    if "gh auth" in text or "HTTP 401" in text:
        # words: draft
        return "You’re not signed in to GitHub. Run `gh auth login` in Terminal, then try again."
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # words: draft
    return " ".join(lines[-4:])[:600] or "GitHub didn’t open the pull request and gave no reason."


# A copy of its own


def branch_name(words: str) -> str:
    """Words as the name of a branch. Slashes and dots stay where git allows them."""
    name = re.sub(r"[^\w./-]+", "-", words.strip().lower(), flags=re.ASCII)
    name = re.sub(r"-{2,}|\.{2,}|/{2,}", lambda m: m[0][0], name)
    return "/".join(p.strip("-.").removesuffix(".lock") for p in name.split("/") if p.strip("-."))[:60].strip("-./")


def copies_folder() -> Path:
    return get_db_path().parent / "worktrees"


def _same_file(here: Path, there: Path) -> bool:
    """Never follow a link into the copy we are about to remove."""
    if there.parent.resolve() != there.parent or here.parent.resolve() != here.parent:
        return False
    left, right = here.lstat(), there.lstat()
    if left.st_mode != right.st_mode or left.st_size != right.st_size:
        return False
    if stat.S_ISLNK(left.st_mode) or here.is_junction():
        return os.readlink(here) == os.readlink(there)
    if not stat.S_ISREG(left.st_mode):
        return False
    with here.open("rb") as a, there.open("rb") as b:
        while chunk := a.read(1024 * 1024):
            if chunk != b.read(len(chunk)):
                return False
        return not b.read(1)


def _holds_git(folder: Path) -> bool:
    return any(
        ".git" in dirnames or ".git" in filenames
        for _, dirnames, filenames in os.walk(folder, followlinks=False)
    )


def _is_made_again(folder: Path) -> bool:
    if _holds_git(folder):
        return False
    if folder.name in TOOL_FOLDERS or (folder / "CACHEDIR.TAG").is_file():
        return True
    if not any((folder.parent / file).is_file() for file in _BUILT_FROM.get(folder.name, ())):
        return False
    # No tool makes keys or settings, so somebody has put them there.
    return not any(looks_secret(name) or ".local" in name for _, _, names in os.walk(folder) for name in names)


def _only_here(root: Path, project: Path, ignored: list[str]) -> tuple[str | None, list[Path]]:
    """The first file that no tool makes again and that the project does not have in the same form, and
    the folders of tools. Large folders are not read, they count as such a file."""
    found: str | None = None
    made: list[Path] = []
    files, size = _MOST_COMPARED_FILES, _MOST_COMPARED_BYTES
    left = [root / path.rstrip("/") for path in sorted(ignored, reverse=True)]
    while left:
        place = left.pop()
        path = place.relative_to(root)
        if any(part in TOOL_FOLDERS for part in path.parts[:-1]):
            continue
        try:
            if place.is_dir() and not place.is_symlink() and not place.is_junction():
                if _is_made_again(place):
                    made.append(place)
                elif files > 0:
                    left += sorted(place.iterdir(), reverse=True)
                else:
                    found = found or path.as_posix()
            elif found is None and not _FILES_MADE_AGAIN.fullmatch(place.name):
                files, size = files - 1, size - place.lstat().st_size
                if files < 0 or size < 0 or not _same_file(place, project / path):
                    found = path.as_posix()
            else:
                files -= 1
        except OSError:
            found = found or path.as_posix()
    return found, made


def _is_ignored_repo_path(path: str, ignore: Collection[str]) -> bool:
    if not ignore:
        return False
    clean = path.rstrip("/")
    return any(clean == item or clean.startswith(item + "/") for item in ignore)


async def holds_repositories(folder: str, *, ignore: Collection[str] = ()) -> bool:
    """Even a clean repository inside of it can have branches and files that are nowhere else."""
    clean_ignore = {item.rstrip("/") for item in ignore if item}
    entries = await _do(folder, "ls-files", "--stage", "-z")
    for entry in entries.split("\0"):
        if entry.startswith("160000 "):
            rel = entry.split("\t", 1)[1]
            if rel.rstrip("/") in clean_ignore:
                continue
            place = Path(folder) / rel
            if place.is_symlink() or (place.is_dir() and any(place.iterdir())):
                return True
    return False


async def to_trash(path: str) -> bool:
    """A person can take it out again there. Tests have a folder of their own for it."""
    if folder := os.environ.get("HYPERGRAVITY_TRASH"):
        await asyncio.to_thread(shutil.move, path, folder)
        return True
    if sys.platform != "darwin":
        return await asyncio.to_thread(desktop.to_trash, path)
    command = [_TRASH, path]
    if not os.access(_TRASH, os.X_OK):
        command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", _TRASH_BEFORE, path]
    try:
        code, _, _ = await _run(command, Path(path).parent, limit=120)
    except GitProblem as exc:
        if isinstance(exc.__cause__, TimeoutError):
            raise GitProblem(
                here(f"Moving to Trash timed out after {span(120)}.")  # words: draft
            ) from exc
        raise
    return code == 0 and not os.path.lexists(path)


def _clean_branch(raw: str) -> str:
    return branch_name(raw)


async def make_copy(
    folder: str,
    session_id: str,
    base_commit: str | None = None,
    branch_name: str | None = None,
) -> str:
    """A second working folder of the same repository, on a branch of its own. The place inside
    it that matches `folder` comes back. It is the same place each time for a session."""
    code, out, err = await _run(["git", "rev-parse", "--show-toplevel"], folder)
    if code == GIT_UNAVAILABLE:
        raise GitProblem(in_words(err))
    root = out.strip()
    if code or not root:
        raise GitProblem("Creating a copy requires a Git project.")
    if base_commit is not None:
        wanted = base_commit.strip()
        commit_ref = None if not wanted or wanted.startswith("-") else await tip_of(root, wanted)
        if commit_ref is None:
            raise GitProblem("Base commit wasn’t found in this project.")  # words: draft
    else:
        commit_ref = await tip_of(root, "HEAD")
        if commit_ref is None:
            raise GitProblem("Creating a copy requires at least 1 commit.")
    inside = await _do(folder, "rev-parse", "--show-prefix")
    short = session_id.replace("-", "")[:6]
    place = copies_folder() / f"{Path(root).name}-{short}"
    await asyncio.to_thread(place.parent.mkdir, mode=0o700, parents=True, exist_ok=True)
    if branch_name is not None:
        branch = _clean_branch(branch_name)
        if not branch:
            raise GitProblem("Enter a valid branch name.")
        if await tip_of(root, f"refs/heads/{branch}") is not None:
            raise GitProblem(f"Branch {branch} already exists.")  # words: draft
    else:
        branch, number = f"{_BRANCHES}/{short}", 2
        while await tip_of(root, f"refs/heads/{branch}") is not None:
            branch, number = f"{_BRANCHES}/{short}-{number}", number + 1
    await _do(root, *_NO_HOOKS, "worktree", "add", "--quiet", "-b", branch, str(place), commit_ref, limit=300)
    return str((place / inside).resolve())


async def bring_back(
    folder: str,
    original: str,
    *,
    receipt: str | None = None,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> str:
    """Merges what was committed in a copy into the branch the original folder is on. Nothing
    stays half done: if both have changed the same lines, all is as before."""
    state = await state_of(folder, copy_of=original)
    if state.branch is None:
        # words: draft
        raise GitProblem("The copy isn’t on a branch. Nothing was merged. Create a branch there first.")
    if state.original_branch is None:
        # words: draft
        raise GitProblem(f"{Path(original).name} isn’t on a branch. Nothing was merged. Switch to a branch there first.")
    if await _do(folder, "status", "--porcelain"):
        raise GitProblem("Commit the changes first.")
    if state.ahead_of_original == 0:
        raise GitProblem(f"{state.original_branch} is already up to date.")
    if await _ask(original, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None:
        raise GitProblem(f"A merge is in progress in {Path(original).name}. Finish it first.")
    await refuse_keys_in(folder, state.original_branch, state.branch)
    hook_args = await hooks_args(original, MERGE_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    if not hook_args:
        await check_incoming_hooks(original, state.branch, MERGE_HOOKS, approved_hooks=approved_hooks)
    code, out, err = await _run(
        ["git", *hook_args, "merge", "--no-edit", "--no-overwrite-ignore", state.branch], original, limit=600,
        env={"GIT_REFLOG_ACTION": receipt} if receipt else None,
    )
    if code == 0:
        return state.original_branch
    clashes = (await _ask(original, "diff", "--name-only", "--diff-filter=U") or "").splitlines()
    if await _ask(original, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None:
        await _do(original, "merge", "--abort")
    if clashes:
        raise GitProblem(
            f"Clash in {files_named(clashes)}. Nothing was merged. "
            f"Ask the agent to merge {state.original_branch} into its branch, then try again."
        )
    if "would be overwritten" in err:
        raise GitProblem(
            f"Uncommitted changes in {Path(original).name} would be overwritten. "
            "Nothing was merged. Commit them first."
        )
    raise GitProblem(in_words(err or out))


def is_our_copy(folder: str) -> bool:
    return Path(folder).resolve().is_relative_to(copies_folder().resolve())


async def name_copy(folder: str, session_id: str, title: str) -> None:
    """Gives the branch the name of the work, as long as it still has the one it began with."""
    short = session_id.replace("-", "")[:6]
    old = await current_branch(folder)
    if not is_our_copy(folder) or old is None or not re.fullmatch(rf"{_BRANCHES}/{short}(-\d+)?", old):
        return
    if name := branch_name(" ".join(re.sub(r"[/.]", " ", title).split()[:6])):
        if await _ask(folder, "branch", "--move", old, f"{_BRANCHES}/{name}") is None:
            await _ask(folder, "branch", "--move", old, f"{_BRANCHES}/{name}-{short}")


async def why_keep_index(folder: str) -> str | None:
    """A clean status can hide local edits and an unfinished Git operation."""
    git_dir = await _do(folder, "rev-parse", "--absolute-git-dir")
    busy = {"index.lock", "rebase-merge", "rebase-apply", "sequencer", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"}
    if busy.intersection(os.listdir(git_dir)):
        return "a Git operation is in progress"  # words: draft
    # Lowercase means assume-unchanged. S means skip-worktree.
    files = await _do(folder, "ls-files", "-v", "-z")
    if any(entry.startswith("S") or entry[:1].islower() for entry in files.split("\0")):
        return "Git is set to skip some files"  # words: draft
    return None


async def _why_keep_files(folder: str, ignore: Collection[str]) -> str | None:
    if await _ask(folder, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none") != "":
        return "it has uncommitted changes"
    if reason := await why_keep_index(folder):
        return reason
    if await holds_repositories(folder, ignore=ignore):
        return "it contains another Git repository"  # words: draft
    return None


async def why_keep_copy(folder: str, *, ignore: Collection[str] = ()) -> str | None:
    """What would be lost with the copy, or `None` if nothing would."""
    if not Path(folder).is_dir():
        return None
    if reason := await _why_keep_files(await _do(folder, "rev-parse", "--show-toplevel"), ignore):
        return reason
    branch = await _ask(folder, "symbolic-ref", "--short", "HEAD")
    others = [f"--exclude={branch}"] if branch else []
    alone = await _ask(
        folder, "rev-list", "--count", "HEAD", "--not", *others, "--branches", "--remotes", "--tags"
    )
    return None if alone == "0" else "it has commits that aren’t anywhere else"


class Removed(BaseModel):
    """What became of a copy."""

    # A file that Git ignores was only there. So the rest of the copy is in the Trash.
    only_there: str | None = None
    # Whether the copy was moved to the Trash rather than deleted.
    in_trash: bool = False
    # Warning when worktreeLayout.remove was skipped or failed.
    layout_warning: str | None = None


async def _original_of(common: str, original: str | None = None) -> Path:
    """Finds the original working tree of a common git dir (including submodule `.git/modules`)."""
    if original is not None:
        return Path(original)
    common_path = Path(common)
    if common_path.name == ".git":
        return common_path.parent
    worktree = await _ask(common, f"--git-dir={common}", "config", "--get", "core.worktree")
    if worktree:
        candidate = Path(worktree)
        return (candidate if candidate.is_absolute() else common_path / candidate).resolve()
    return common_path.parent


async def _ignored_only_here(
    root: str,
    common: str,
    *,
    original: str | None = None,
    ignore: Collection[str] = (),
) -> tuple[str | None, list[Path]]:
    code, ignored, err = await _run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"], root
    )
    if code or err:
        raise GitProblem(in_words(err))
    clean_ignore = {item.rstrip("/") for item in ignore if item}
    paths = [path for path in filter(None, ignored.split("\0")) if not _is_ignored_repo_path(path, clean_ignore)]
    project_path = await _original_of(common, original)
    return await asyncio.to_thread(_only_here, Path(root), project_path, paths)


async def only_in_copy(
    folder: str,
    *,
    original: str | None = None,
    ignore: Collection[str] = (),
) -> str | None:
    """The first ignored file that exists only in this copy, without moving or removing anything."""
    if not is_our_copy(folder) or not Path(folder).is_dir():
        return None
    root = await _do(folder, "rev-parse", "--show-toplevel")
    common = await _do(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    only_there, _ = await _ignored_only_here(root, common, original=original, ignore=ignore)
    return only_there


async def remove_copy(
    folder: str,
    *,
    has_landed: bool = False,
    always_trash: bool = False,
    original: str | None = None,
    ignore: Collection[str] = (),
    project_root: str | None = None,
    approved_layout: Mapping[str, str] | None = None,
) -> Removed | None:
    """Only if nothing is lost with it, otherwise `None`. The branch stays when it has commits of its
    own, also when what is in them was merged in another way. With `always_trash`, moves the copy to
    the Trash (after removing tool caches) even when no ignored-only file is present."""
    if not is_our_copy(folder) or not Path(folder).is_dir():
        return None
    if not has_landed and await why_keep_copy(folder, ignore=ignore):
        return None
    root = await _do(folder, "rev-parse", "--show-toplevel")
    branch = await _ask(folder, "symbolic-ref", "--short", "HEAD")
    common = await _do(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    only_there, made = await _ignored_only_here(root, common, original=original, ignore=ignore)
    move_to_trash = always_trash or only_there is not None
    if await _why_keep_files(root, ignore):
        return None
    # copy_setup itself uses the copy helpers in this module.
    from .copy_setup import run_layout_remove
    from .project_config import read_t3_config

    project = project_root or str(Path(common).parent if Path(common).name == ".git" else common)
    layout_warning: str | None = None
    if move_to_trash:
        layout = (await asyncio.to_thread(read_t3_config, project)).worktree_layout
        if layout and layout.remove:
            layout_warning = here("Skipped the layout removal command to keep the copy in the Trash.")  # words: draft
            logger.warning("%s", layout_warning)
        for place in made:
            await asyncio.to_thread(remove_folder, place)
        if not await to_trash(root):
            return None
    else:
        result = await run_layout_remove(project, root, approved_layout=approved_layout)
        if result.error:
            logger.warning("The layout removal command failed.")
            return None
        layout_warning = result.warning
        # The command may have taken minutes. Git silently deletes ignored files.
        if os.path.lexists(root):
            if await _why_keep_files(root, ignore):
                return None
            late, _ = await _ignored_only_here(root, common, original=original, ignore=ignore)
            if late is not None:
                return None
    # Remove only this registration, even when the hook already removed its folder.
    gone = not os.path.lexists(root)
    if await _ask(common, f"--git-dir={common}", "worktree", "remove", root) is None and not gone:
        return None
    if branch and branch.startswith(f"{_BRANCHES}/"):
        await _ask(common, f"--git-dir={common}", "branch", "--delete", branch)
    return Removed(only_there=only_there, in_trash=move_to_trash, layout_warning=layout_warning)


# The way back


def _store_of(folder: str | Path) -> Path:
    """Where the states of a folder without Git are kept. The folder itself stays as it is."""
    return get_db_path().parent / "kept" / hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:24]


def _can_be_kept(folder: Path) -> bool:
    """Not more than so much is copied, and nobody looks through a whole home folder."""
    if Path.home().resolve().is_relative_to(folder):
        return False
    files = size = 0
    left = [str(folder)]
    while left:
        try:
            with os.scandir(left.pop()) as found:
                for entry in found:
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                        if entry.name not in _NOT_KEPT and not os.path.lexists(os.path.join(entry.path, ".git")):
                            left.append(entry.path)
                        continue
                    here = entry.stat(follow_symlinks=False).st_size
                    files, size = files + 1, size + (here if here <= _LARGEST_IN_SNAPSHOT else 0)
                    if files > _MOST_KEPT_FILES or size > _MOST_KEPT_BYTES:
                        return False
        except OSError:
            continue
    return True


@asynccontextmanager
async def _place_for_states(folder: str, *, make: bool = False) -> AsyncIterator[bool]:
    """In here git finds the states of a folder: in its repository, or in a store of ours where
    there is none. Says whether there is such a place."""
    if await _ask(folder, "rev-parse", "--git-dir", limit=5) is not None:
        yield True
        return
    store, root = _store_of(folder), Path(folder).resolve()
    if make and not await asyncio.to_thread(_can_be_kept, root):
        yield False
        return
    if make and not (store / "HEAD").exists():
        store.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        await _do(store.parent, "init", "-q", "--bare", store.name)
        await _do(store.parent, f"--git-dir={store}", "config", "core.looseCompression", "0")
        (store / "info").mkdir(exist_ok=True)
        (store / "info" / "exclude").write_text("".join(f"{name}\n" for name in sorted(_NOT_KEPT)), newline="\n")
    if not (store / "HEAD").exists():
        yield False
        return
    with with_store(store, root):
        yield True


async def take_snapshot(folder: str, session_id: str, name: str) -> str | None:
    """Notes how all files are now, without touching the files, the index or any branch. The
    commit that holds them comes back, or `None` where that is not possible."""
    async with _place_for_states(folder, make=True) as is_possible:
        return await _take_snapshot(folder, session_id, name) if is_possible else None


def empty_folder(folder: str) -> bool:
    try:
        with os.scandir(folder) as entries:
            return next(entries, None) is None
    except OSError:
        return False


async def _take_snapshot(folder: str, session_id: str, name: str) -> str:
    git_folder = await _do(folder, "rev-parse", "--path-format=absolute", "--git-dir")
    is_ours = os.path.realpath(git_folder) == os.path.realpath(_store_of(folder))
    # A live session often has an empty folder. Keep its undo point with an empty
    # index, without listing and staging files. A real repository may extend above it.
    empty = is_ours and await asyncio.to_thread(empty_folder, folder)
    left_out = [] if empty else await _left_out(folder)
    with tempfile.TemporaryDirectory(prefix="hypergravity-") as scratch:
        index = Path(scratch) / "index"
        # Starting from the real one, only what has changed is read again.
        real = Path(git_folder) / "index"
        if not empty and real.exists():
            await asyncio.to_thread(shutil.copy2, real, index)
        env = {
            "GIT_INDEX_FILE": str(index),
            "GIT_AUTHOR_NAME": "Hypergravity", "GIT_AUTHOR_EMAIL": "hypergravity@localhost",
            "GIT_COMMITTER_NAME": "Hypergravity", "GIT_COMMITTER_EMAIL": "hypergravity@localhost",
        }  # fmt: skip
        places = [".", *(f":(exclude,literal){path}" for path in left_out)]
        try:
            if not empty:
                await _do(
                    folder, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul",
                    given="\0".join(places), env=env, limit=20,
                )  # fmt: skip
        except GitProblem as exc:
            # Another session can add a file to info/exclude between `_left_out` and `git add`.
            if not left_out or "ignored by one of your .gitignore files" not in str(exc):
                raise
            refreshed = await _left_out(folder)
            if refreshed == left_out:
                raise
            left_out = refreshed
            places = [".", *(f":(exclude,literal){path}" for path in left_out)]
            await _do(
                folder, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul",
                given="\0".join(places), env=env, limit=20,
            )  # fmt: skip
        tree = await _do(folder, "write-tree", env=env)
        if is_ours:
            await asyncio.to_thread(shutil.move, index, real)
        note = "Hypergravity: the files before a message"
        if left_out:
            note += f"\n\n{_LEFT_OUT}{json.dumps(left_out)}"
        kept = await _do(folder, "commit-tree", tree, "-F", "-", given=note, env=env)
    await _do(folder, "update-ref", f"{_SNAPSHOTS}/{session_id}/{name}", kept)
    return kept


async def _left_out(folder: str) -> list[str]:
    """New files that are too large to be copied before each message, such as a model or a film, and those that are
    only in the cloud. Keys and passwords are never copied to another place. Of a file with keys that is in Git, the
    note has what was committed."""
    new, known = await asyncio.gather(
        _do(folder, "ls-files", "--others", "--exclude-standard", "-z", "--", "."),
        _do(folder, "ls-files", "--cached", "-z", "--", *COULD_HOLD_KEYS),
    )

    def look() -> list[str]:
        found = [path for path in known.split("\0") if looks_secret(path)]
        for path in filter(None, new.split("\0")):
            try:
                about = (Path(folder) / path).lstat()
            except OSError:
                continue
            is_too_large = about.st_size > _LARGEST_IN_SNAPSHOT or is_elsewhere(about)
            if is_too_large or looks_secret(path):
                found.append(path)
        return found

    return await asyncio.to_thread(look)


async def _not_ours_to_remove(folder: str, then: str, paths: list[str]) -> set[str]:
    """Files that a snapshot does not hold although they may have been there: the large ones, and
    those that were ignored then. The rules for that can have changed since."""
    kept: set[str] = set()
    note = await _ask(folder, "log", "-1", "--format=%b", then) or ""
    if _LEFT_OUT in note:
        kept.update(json.loads(note.split(_LEFT_OUT, 1)[1]))
    prefix = await _ask(folder, "rev-parse", "--show-prefix") or ""
    listed = await _do(folder, "ls-tree", "-r", "--full-tree", "--name-only", "-z", then)
    rules = [p for p in listed.split("\0") if p.rsplit("/", 1)[-1] == ".gitignore"]
    if not rules or not paths:
        return kept
    git_folder = await _do(folder, "rev-parse", "--path-format=absolute", "--git-dir")
    with tempfile.TemporaryDirectory(prefix="hypergravity-") as scratch:
        for rule in rules:
            code, text, _ = await _run(["git", "show", f"{then}:{rule}"], folder)
            if code == 0:
                place = Path(scratch) / rule
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text(text, encoding="utf-8", newline="\n")
        _, out, _ = await _run(
            ["git", f"--git-dir={git_folder}", f"--work-tree={scratch}",
             "check-ignore", "--no-index", "--stdin", "-z"],
            scratch, given="\0".join(prefix + path for path in paths),
        )  # fmt: skip
    kept.update(path.removeprefix(prefix) for path in out.split("\0") if path)
    return kept


async def forget_snapshots(folder: str, session_id: str) -> None:
    async def forget(place: str | Path) -> None:
        names = await _ask(place, "for-each-ref", "--format=%(refname)", f"{_SNAPSHOTS}/{session_id}/", limit=5)
        for name in (names or "").splitlines():
            await _ask(place, "update-ref", "-d", name)

    if Path(folder).is_dir():
        await forget(folder)
    if (store := _store_of(folder)).is_dir():
        with with_store(store, store):
            await forget(store)
            if not await _ask(store, "for-each-ref", "--count=1"):
                await asyncio.to_thread(remove_folder, store)


@asynccontextmanager
async def _going_back(folder: str) -> AsyncIterator[None]:
    async with _restoring, _place_for_states(folder) as is_possible:
        if not is_possible:
            raise GitProblem("That file state is no longer available.")
        yield


async def keep_ignored(folder: str, sid: str, name: str, path: Path, scrub: Callable[[str], str]) -> bool:
    """Extend this message's private checkpoint before removing a small ignored text file."""
    root = Path(folder).resolve()
    if not path.is_relative_to(root) or looks_secret(str(path.relative_to(root))):
        return False
    relative = path.relative_to(root).as_posix()
    if not re.fullmatch(r"[\w./ -]+", relative) or ".git" in path.parts:
        return False
    try:
        if path.resolve() != path:
            return False
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
            return False
        with os.fdopen(
            os.open(path, os.O_RDONLY | platform.O_NOFOLLOW | platform.O_NONBLOCK | platform.O_BINARY), "rb"
        ) as source:
            data = source.read(65537)
        text = data.decode()
        if len(data) != info.st_size or "\0" in text or _has_secret_in_text(text) or scrub(text) != text:
            return False
        ref = f"{_SNAPSHOTS}/{sid}/{name}"
        async with _going_back(folder):
            if not await _ask(folder, "check-ignore", "--", relative):
                return False
            old = await _do(folder, "rev-parse", "--verify", ref)
            prefix = await _do(folder, "rev-parse", "--show-prefix")
            full = prefix + relative
            if await _do(folder, "ls-tree", old, "--", relative):
                return False
            blob = await _do(folder, "hash-object", "-w", "--stdin", given=text)
            with tempfile.TemporaryDirectory() as scratch:
                env = {"GIT_INDEX_FILE": str(Path(scratch) / "index"),
                       "GIT_AUTHOR_NAME": "Hypergravity", "GIT_AUTHOR_EMAIL": "hypergravity@localhost",
                       "GIT_COMMITTER_NAME": "Hypergravity", "GIT_COMMITTER_EMAIL": "hypergravity@localhost"}
                await _do(folder, "read-tree", old, env=env)
                mode = "100755" if info.st_mode & 0o111 else "100644"
                await _do(folder, "update-index", "--add", "--cacheinfo", mode, blob, full, env=env)
                tree = await _do(folder, "write-tree", env=env)
                message = await _do(folder, "log", "-1", "--format=%B", old)
                new = await _do(folder, "commit-tree", tree, "-F", "-", given=message, env=env)
                await _do(folder, "update-ref", ref, new, old)
            now = path.lstat()
            # On Windows the first time is the one when the file was made.
            return all(
                getattr(now, mark) == getattr(info, mark) for mark in ("st_ino", "st_ctime_ns", "st_mtime_ns", "st_size")
            )
    except (ValueError, OSError, GitProblem, TimeoutError, RuntimeError):
        return False


async def _disk_changes(folder: str, tree: str, env: dict[str, str]) -> set[str]:
    """Compare the files on disk with a private index, including paths now ignored."""
    await _do(folder, *_NO_HOOKS, "read-tree", "--no-sparse-checkout", tree, env=env, limit=120)
    await _do(folder, *_NO_HOOKS, "update-index", "-q", "--ignore-submodules", "--refresh", env=env, limit=120)
    _, paths, _ = await _run_bytes(
        folder, ["diff-files", "--name-only", "--relative", "-z", "--ignore-submodules", "--", "."], env=env
    )
    return {os.fsdecode(p) for p in paths.split(b"\0") if p}


async def _changed_since(folder: str, before: str, now: str) -> set[str]:
    _, paths, _ = await _run_bytes(
        folder, ["diff", "--no-renames", "--name-only", "--relative", "-z", before, now, "--", "."]
    )
    return {os.fsdecode(path) for path in paths.split(b"\0") if path}


async def _interrupted_restore(folder: str, session_id: str, target: str) -> str | None:
    """Undo starts with two identical refs. Only a checkout that started has a separate target tree."""
    undo = f"{_SNAPSHOTS}/{session_id}/undo"
    pending = await _do(folder, "for-each-ref", "--format=%(objectname)", f"{undo}.pending")
    if pending != target:
        return None
    saved, base, written = (await _do(folder, "rev-parse", undo, f"{undo}.base", f"{undo}.written")).splitlines()
    return saved if saved == base and base != written else None


async def _look_back(folder: str, session_id: str, name: str) -> tuple[Restore, str, str]:
    ref = f"{_SNAPSHOTS}/{session_id}/{name}"
    then = await _ask(folder, "rev-parse", "--verify", "--quiet", ref)
    if then is None:
        raise GitProblem("That file state is no longer available.")
    now = await _take_snapshot(folder, session_id, "now")
    told = await _do(
        folder, "diff", "--no-renames", "--raw", "--no-abbrev", "--relative", "-z", now, then, "--", "."
    )
    parts = told.split("\0")
    changes = [(about.split(), path) for about, path in zip(parts[::2], parts[1::2], strict=False) if path]
    # A repository inside this one is only a number here. What is in it was never noted.
    changes = [(about, path) for about, path in changes if "160000" not in (about[0][1:], about[1])]
    # Files with keys are left alone. Older notes still have them, and a value from then would go over the one from now.
    changes = [(about, path) for about, path in changes if not looks_secret(path)]
    # Undo reverses only what restore wrote. A later edit belongs to its writer.
    resume = None
    trees = []
    if name in ("undo", "before-undo"):
        trees = (await _ask(folder, "rev-parse", f"{ref}.base", f"{ref}.written") or "").splitlines()
    if len(trees) == 2 and trees[0] == then:
        kept = await _changed_since(folder, trees[1], now)
        # A previous attempt may have put back a file now invisible to snapshots.
        missing = {path for about, path in changes if about[4] == "A"}
        if missing:
            with tempfile.TemporaryDirectory(prefix="hypergravity-") as scratch:
                env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
                kept.update(missing - await _disk_changes(folder, then, env))
    else:
        gone = [path for about, path in changes if about[4] == "D"]
        kept = await _not_ours_to_remove(folder, then, gone)
        kept.intersection_update(gone)
        resume = await _interrupted_restore(folder, session_id, then)
        if resume:
            # Finish only files still as they were before the interrupted checkout.
            kept.update(await _changed_since(folder, resume, now))
    files = [
        RestoredFile(path=path, change="removed" if about[4] == "D" else "back")
        for about, path in changes
        if path not in kept
    ]
    found = Restore(files=files)
    found._versions = {path: about for about, path in changes}
    found._resume = resume
    return found, then, now


async def look_back(folder: str, session_id: str, name: str) -> Restore:
    """What going back to a snapshot would change."""
    async with _going_back(folder):
        return (await _look_back(folder, session_id, name))[0]


async def _save_undo(
    folder: str, session_id: str, name: str, found: Restore, now: str, *, grouped: bool = False
) -> None:
    # Keep Undo stable across a lost reply, an interrupted checkout or a partial retry.
    save = "before-undo" if name == "undo" else "undo"
    ref = f"{_SNAPSHOTS}/{session_id}/{save}"
    if found._resume:
        found._undo = ref, now, None
        return
    previous = await _ask(folder, "rev-parse", "--verify", "--quiet", ref)
    if grouped and name != "undo":
        # Keep the last real Undo until a member passes its checks for checkout.
        await _do(folder, *_NO_HOOKS, "update-ref", f"{ref}.staged", now, "")
        found._staged_against = previous or "0" * len(now)
    elif grouped:
        expected = previous or "0" * len(now)
        marker = f"{_SNAPSHOTS}/{session_id}/undo.pending"
        await _do(
            folder, *_NO_HOOKS, "update-ref", "--stdin",
            given=f"update {ref} {now} {expected}\nupdate {ref}.base {now}\nupdate {ref}.written {now}\ndelete {marker}\n",
        )
    else:
        await _do(folder, "update-ref", ref, now, previous or "")
    found._undo = ref, now, None if grouped else previous


def _would_overwrite(back: list[str], others: bytes) -> bool:
    """Protect untracked files even across file to folder changes and case-only renames."""
    def key(path: str) -> Path:
        return Path(unicodedata.normalize("NFC", path.casefold()))

    writing = {key(path) for path in back}
    parents = {parent for path in writing for parent in path.parents}
    for raw in filter(None, others.split(b"\0")):
        path = key(os.fsdecode(raw))
        if path in writing or path in parents or any(parent in writing for parent in path.parents):
            return True
    return False


async def _apply_restore(folder: str, found: Restore, then: str) -> None:
    """Check out just the requested changes, preserving edits absent from the undo snapshot."""
    if not found.files:
        return
    ref, before, previous = found._undo
    with tempfile.TemporaryDirectory(prefix="hypergravity-") as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}

        async def git(*args: str, given: str | None = None) -> str:
            return await _do(folder, *_NO_HOOKS, *args, given=given, env=env, limit=120)

        # Build the target in a private index. Keep secrets, excluded files and other folders out.
        await git("read-tree", "--no-sparse-checkout", before)
        gone = [file.path for file in found.files if file.change == "removed"]
        back = [file.path for file in found.files if file.change == "back"]
        if gone:
            await git("update-index", "--force-remove", "-z", "--stdin", given="\0".join(gone))
        if back:
            await git(
                "restore", f"--source={then}", "--staged", "--pathspec-from-file=-", "--pathspec-file-nul",
                given="\0".join(f":(literal){path}" for path in back),
            )
        target = await git("write-tree")
        # Git can replace ignored files on checkout. Check even those missing from the real index.
        changed = await _disk_changes(folder, before, env)
        blocked = any(file.path in changed for file in found.files)
        if found._review and await tip_of(folder, "HEAD") != found._review.tip:
            blocked = True
        if back and not blocked:
            _, others, _ = await _run_bytes(folder, ["ls-files", "--others", "-z", "--", "."], env=env)
            blocked = bool(others) and await asyncio.to_thread(_would_overwrite, back, others)
        if blocked:
            # Nothing has been written. Keep the previous Undo available for another try.
            if previous:
                await _do(folder, "update-ref", ref, previous, before)
            raise GitProblem("A file changed or was left out of Undo. Move it aside and try again.")  # words: draft
        # Record what may need undoing even if the checkout stops halfway.
        if found._staged_against:
            record = (
                f"delete {ref}.staged {before}\nupdate {ref}.started {before}\nupdate {ref}.pending {then}\n"
                f"update {ref} {before} {found._staged_against}\nupdate {ref}.base {before}\nupdate {ref}.written {target}\n"
            )
        elif found._resume:
            record = f"verify {ref} {found._resume}\nverify {ref}.pending {then}\n"
        else:
            record = f"verify {ref} {before}\nupdate {ref}.base {before}\nupdate {ref}.written {target}\n"
        await _do(folder, *_NO_HOOKS, "update-ref", "--stdin", given=record)
        await git("read-tree", "-m", "-u", "--no-sparse-checkout", "--no-recurse-submodules", before, target)


async def go_back(
    folder: str, session_id: str, name: str, *, reviewed: ReviewedFiles | None = None,
) -> Restore:
    """Puts the files of the folder back as they were. Commits and branches stay as they are."""
    async with _going_back(folder):
        found, then, now = await _look_back(folder, session_id, name)
        if reviewed is not None:
            found.reviewed(reviewed)
        if not found.files:
            return found
        # First of all the way back from here, whatever happens next.
        await _save_undo(folder, session_id, name, found, now)
        await _apply_restore(folder, found, then)
    return found
