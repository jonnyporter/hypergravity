"""Remote helper bundle verification, preflight checks, atomic install, and removal.

Bundles unpack into `~/.hypergravity/remote/<version>/` (rooted at `bin/python`) after SHA-256
verification on both sides. No network ports are opened on the remote computer.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import posixpath
import re
import secrets
import shlex
import tarfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .. import __version__
from ..agents.adapters import ADAPTERS
from .ssh import SshError, SshResult, run_ssh, validate_host

ESTIMATED_DOWNLOAD_MB = 18
ESTIMATED_DISK_MB = 45
MIN_MACOS_MAJOR = 14
MIN_PYTHON: tuple[int, int] = (3, 12)
SUPPORTED_PLATFORMS: frozenset[tuple[str, str]] = frozenset(
    {
        ("darwin", "arm64"),
        ("darwin", "x86_64"),
        ("linux", "x86_64"),
        ("linux", "arm64"),
    }
)

_SAFE_VERSION_RE = re.compile(r"^[0-9][0-9A-Za-z._+-]{0,63}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_OS_ALIASES = {"darwin": "darwin", "linux": "linux"}
_ARCH_ALIASES = {
    "arm64": "arm64",
    "aarch64": "arm64",
    "x86_64": "x86_64",
    "amd64": "x86_64",
}

SshRunner = Callable[..., Awaitable[SshResult]]


class BundleError(RuntimeError):
    """Remote helper bundle validation, install, or removal failed."""


class InstallCancelled(BundleError):
    """Helper installation was cancelled before moving into place."""


class RemoveError(BundleError):
    """Remote helper removal failed; callers should mark the place `needs_removal`."""

    needs_removal = True


@dataclass(frozen=True)
class BundleSpec:
    """A verified tarball rooted at `bin/python` for one supported OS and architecture."""

    version: str
    os: str
    arch: str
    archive_path: Path
    sha256: str
    download_mb: int = ESTIMATED_DOWNLOAD_MB
    disk_mb: int = ESTIMATED_DISK_MB


@dataclass(frozen=True)
class RemoteAgentStatus:
    id: str
    name: str
    installed: bool
    signed_in: bool | None = None
    path: str | None = None
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PreflightReport:
    os: str
    arch: str
    os_version: str | None = None
    python_version: str | None = None
    python_path: str | None = None
    git_version: str | None = None
    free_disk_gb: float | None = None
    agents: list[RemoteAgentStatus] = field(default_factory=list)
    has_engine: bool = False
    engine_path: str | None = None
    helper_version: str | None = None
    missing: list[str] = field(default_factory=list)
    supported: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "os": self.os,
            "os_version": self.os_version,
            "arch": self.arch,
            "python_version": self.python_version,
            "python_path": self.python_path,
            "git_version": self.git_version,
            "free_disk_gb": self.free_disk_gb,
            "agents": [agent.to_dict() for agent in self.agents],
            "has_engine": self.has_engine,
            "engine_path": self.engine_path,
            "helper_version": self.helper_version,
            "missing": list(self.missing),
            "supported": self.supported,
        }
        if not self.has_engine:
            data["git_facts"] = None
        return data


def validate_version(version: str) -> str:
    if not isinstance(version, str) or not _SAFE_VERSION_RE.fullmatch(version) or ".." in version:
        raise BundleError("Invalid Hypergravity version.")  # words: draft
    return version


def remote_helper_dir(version: str = __version__) -> str:
    return f"~/.hypergravity/remote/{validate_version(version)}"


def install_confirm_facts(host: str, version: str = __version__) -> dict[str, Any]:
    """Details to show before asking the person to install the remote helper."""
    validate_host(host)
    checked = validate_version(version)
    return {
        "host": host,
        "version": checked,
        "path": remote_helper_dir(checked),
        "download_mb": ESTIMATED_DOWNLOAD_MB,
        "disk_mb": ESTIMATED_DISK_MB,
        "opens_ports": False,
    }


def _validate_sha256_hex(expected: str) -> str:
    if not isinstance(expected, str) or not _SHA256_HEX_RE.fullmatch(expected):
        raise BundleError("Invalid SHA-256 checksum.")  # words: draft
    return expected.lower()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(target: bytes | Path, expected_sha256: str) -> str:
    """Verify SHA-256 in constant time before any remote extraction happens."""
    expected = _validate_sha256_hex(expected_sha256)
    actual = sha256_bytes(target) if isinstance(target, bytes) else sha256_file(target)
    if not hmac.compare_digest(actual.lower(), expected):
        raise BundleError(
            "Hypergravity installer checksum didn’t match. Nothing was installed."
        )  # words: draft
    return actual.lower()


def _resolve_safe_path(
    path: str,
    symlinks: dict[str, str],
    *,
    follow_last: bool,
    max_hops: int = 32,
) -> str:
    parts: list[str] = []
    remaining = path.split("/")
    hops = 0
    while remaining:
        piece = remaining.pop(0)
        if not piece or piece == ".":
            continue
        if piece == "..":
            if not parts:
                raise BundleError(f"Link escapes bundle folder: {path}.")
            parts.pop()
            continue
        parts.append(piece)
        current = "/".join(parts)
        if current in symlinks and (remaining or follow_last):
            hops += 1
            if hops > max_hops:
                raise BundleError(f"Too many link hops in bundle: {path}.")
            parts.pop()
            remaining = symlinks[current].split("/") + remaining
    return "/".join(parts)


def check_archive_members(archive_path: Path) -> None:
    """Reject archive entries that could write or link outside the staging folder."""
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
    except (tarfile.TarError, OSError) as exc:
        raise BundleError(f"Couldn’t read bundle archive: {exc}") from exc

    all_paths: list[str] = []
    symlinks: dict[str, str] = {}
    hardlinks: list[tuple[str, str]] = []
    for member in members:
        name = member.name
        if name.startswith("/") or "\x00" in name:
            raise BundleError(f"Unsafe path in bundle: {name}.")
        norm = posixpath.normpath(name)
        if ".." in name.split("/") or norm == ".." or norm.startswith("../"):
            raise BundleError(f"Unsafe path in bundle: {name}.")
        if member.isdev():
            raise BundleError(f"Device entry not allowed in bundle: {name}.")
        if norm != ".":
            all_paths.append(norm)
        if member.issym() or member.islnk():
            link_target = member.linkname
            if link_target.startswith("/") or "\x00" in link_target:
                raise BundleError(f"Unsafe link target in bundle: {name}.")
            if member.issym():
                if norm in symlinks and symlinks[norm] != link_target:
                    raise BundleError(f"Conflicting symlink entry in bundle: {name}.")
                symlinks[norm] = link_target
            else:
                hardlinks.append((norm, link_target))

    for path in all_paths:
        parts = path.split("/")
        for idx in range(1, len(parts)):
            prefix = "/".join(parts[:idx])
            if prefix in symlinks:
                raise BundleError(f"Path traverses symlink in bundle: {path}.")

    for path in symlinks:
        _resolve_safe_path(path, symlinks, follow_last=True)
    for path, target in hardlinks:
        if ".." in target.split("/"):
            raise BundleError(f"Link escapes bundle folder: {path}.")
        _resolve_safe_path(target, symlinks, follow_last=True)


def _parse_version_tuple(raw: str | None) -> tuple[int, ...] | None:
    if not raw:
        return None
    numbers = re.findall(r"\d+", raw)
    return tuple(int(part) for part in numbers[:3]) if numbers else None


def _normalize_os(raw: str) -> str:
    lowered = raw.strip().lower()
    if lowered.startswith(("windows", "mingw", "msys", "cygwin")) or lowered == "win32":
        return "windows"
    return _OS_ALIASES.get(lowered, lowered or "unknown")


def _normalize_arch(raw: str) -> str:
    lowered = raw.strip().lower()
    return _ARCH_ALIASES.get(lowered, lowered or "unknown")


# ------------------------------------------------------------ preflight


_CLAUDE_AUTH_PY = (
    "import json, subprocess, sys\n"
    "try:\n"
    '    p = subprocess.run([sys.argv[1], "auth", "status"], stdin=subprocess.DEVNULL, '
    "stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5)\n"
    "except (OSError, subprocess.TimeoutExpired):\n"
    "    sys.exit(0)\n"
    "ok = p.returncode == 0\n"
    "try:\n"
    "    d = json.loads(p.stdout)\n"
    '    if isinstance(d, dict) and isinstance(d.get("loggedIn"), bool):\n'
    '        ok = d["loggedIn"]\n'
    "except ValueError:\n"
    "    pass\n"
    'print("yes" if ok else "no")'
)


def build_preflight_command(expected_version: str = __version__) -> str:
    """Build a read-only POSIX shell probe for OS, deps, agents, and optional engine."""
    checked = validate_version(expected_version)
    lines = [
        'PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"',
        "export PATH",
        'OS=$(uname -s 2>/dev/null || echo unknown)',
        'ARCH=$(uname -m 2>/dev/null || echo unknown)',
        'printf "os=%s\\n" "$OS"',
        'printf "arch=%s\\n" "$ARCH"',
        'if [ "$OS" = "Darwin" ] && command -v sw_vers >/dev/null 2>&1; then '
        'printf "os_version=%s\\n" "$(sw_vers -productVersion 2>/dev/null || true)"; fi',
        'PY=$(command -v python3.13 || command -v python3.12 || command -v python3 || true)',
        'printf "python_path=%s\\n" "$PY"',
        'if [ -n "$PY" ]; then '
        'PY_VER=$("$PY" -c \'import sys; print("%d.%d.%d" % sys.version_info[:3])\' 2>/dev/null || true); '
        'printf "python_version=%s\\n" "$PY_VER"; fi',
        'if command -v git >/dev/null 2>&1; then '
        'printf "git_version=%s\\n" "$(git --version 2>/dev/null || true)"; fi',
        'FREE_KB=$(df -Pk "$HOME" 2>/dev/null | awk \'NR==2{print $4}\' || true)',
        'printf "free_kb=%s\\n" "$FREE_KB"',
        'HELPERS=""',
        'if [ -d "$HOME/.hypergravity/remote" ]; then '
        'for d in "$HOME/.hypergravity/remote"/*; do '
        '[ -d "$d" ] && [ -x "$d/bin/python" ] || continue; '
        'name=$(basename "$d"); '
        'HELPERS="${HELPERS}${HELPERS:+,}${name}"; '
        'done; fi',
        'printf "helper_versions=%s\\n" "$HELPERS"',
        f'ENG="$HOME/.hypergravity/remote/{checked}/bin/hypergravity-engine"',
        'if [ ! -x "$ENG" ]; then ENG=$(command -v hypergravity-engine 2>/dev/null || true); fi',
        'printf "engine_path=%s\\n" "$ENG"',
    ]
    quoted_auth = shlex.quote(_CLAUDE_AUTH_PY)
    for spec in ADAPTERS.values():
        prog = shlex.quote(spec.program)
        lines.append(f'AGENT_PATH=$(command -v {prog} 2>/dev/null || true)')
        lines.append(f'printf "agent_path.{spec.id}=%s\\n" "$AGENT_PATH"')
        if spec.id == "claude":
            lines.append(
                'if [ -n "$AGENT_PATH" ] && [ -n "$PY" ]; then '
                f'AUTH=$("$PY" -c {quoted_auth} "$AGENT_PATH" 2>/dev/null || true); '
                'if [ -n "$AUTH" ]; then printf "agent_auth.claude=%s\\n" "$AUTH"; fi; fi'
            )
    return "; ".join(lines)


def parse_preflight(output: str, *, expected_version: str = __version__) -> PreflightReport:
    values: dict[str, str] = {}
    for line in output.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()

    os_name = _normalize_os(values.get("os", ""))
    os_version = values.get("os_version") or None
    arch = _normalize_arch(values.get("arch", ""))
    python_path = values.get("python_path") or None
    python_version = values.get("python_version") or None

    raw_git = values.get("git_version") or ""
    git_match = re.search(r"\d+\.\d+(?:\.\d+)?", raw_git)
    git_version = git_match.group(0) if git_match else (raw_git or None)

    free_kb: int | None = None
    free_disk_gb: float | None = None
    raw_free = values.get("free_kb") or ""
    if raw_free.isdigit():
        free_kb = int(raw_free)
        free_disk_gb = round(free_kb / (1024 * 1024), 2)

    raw_helpers = [
        item.strip()
        for item in (values.get("helper_versions") or "").split(",")
        if item.strip() and not item.strip().startswith(".")
    ]
    helper_version: str | None = None
    if expected_version in raw_helpers:
        helper_version = expected_version
    elif raw_helpers:
        helper_version = max(raw_helpers, key=lambda ver: (_parse_version_tuple(ver) or (0,), ver))

    engine_path = values.get("engine_path") or None
    has_engine = bool(engine_path)

    missing_deps: list[str] = []
    supported = True
    if os_name not in ("darwin", "linux"):
        missing_deps.append("Unsupported OS")
        supported = False
    elif arch not in ("arm64", "x86_64"):
        missing_deps.append("Unsupported architecture")
        supported = False
    elif (os_name, arch) not in SUPPORTED_PLATFORMS:
        missing_deps.append("Unsupported platform")
        supported = False

    if os_name == "darwin":
        parsed_os = _parse_version_tuple(os_version)
        if parsed_os is not None and parsed_os[0] < MIN_MACOS_MAJOR:
            missing_deps.append(f"macOS {MIN_MACOS_MAJOR}+")
            supported = False

    parsed_py = _parse_version_tuple(python_version)
    if parsed_py is None or parsed_py[:2] < MIN_PYTHON:
        missing_deps.append("Python 3.12+")
        supported = False

    if git_version is None:
        missing_deps.append("git")
        supported = False

    if free_kb is not None and free_kb < ESTIMATED_DISK_MB * 1024:
        missing_deps.append(f"{ESTIMATED_DISK_MB} MB free disk space")
        supported = False

    agents: list[RemoteAgentStatus] = []
    missing_agents: list[str] = []
    for spec in ADAPTERS.values():
        path = values.get(f"agent_path.{spec.id}") or None
        installed = bool(path)
        if not installed and not spec.always_shown:
            continue
        raw_auth = values.get(f"agent_auth.{spec.id}")
        signed_in: bool | None = None
        if installed and raw_auth == "yes":
            signed_in = True
        elif installed and raw_auth == "no":
            signed_in = False
        detail: str | None = None
        if not installed:
            detail = f"{spec.name} isn’t installed."  # words: draft
            missing_agents.append(spec.name)
        elif signed_in is False:
            detail = f"{spec.name} isn’t signed in."  # words: draft
            missing_agents.append(f"{spec.name} sign-in")
        elif signed_in is None:
            detail = f"{spec.name} is installed. Sign-in hasn’t been checked yet."  # words: draft
        agents.append(
            RemoteAgentStatus(
                id=spec.id,
                name=spec.name,
                installed=installed,
                signed_in=signed_in,
                path=path,
                detail=detail,
            )
        )

    return PreflightReport(
        os=os_name,
        arch=arch,
        os_version=os_version,
        python_version=python_version,
        python_path=python_path,
        git_version=git_version,
        free_disk_gb=free_disk_gb,
        agents=agents,
        has_engine=has_engine,
        engine_path=engine_path,
        helper_version=helper_version,
        missing=[*missing_deps, *missing_agents],
        supported=supported,
    )


async def run_preflight(
    host: str,
    *,
    expected_version: str = __version__,
    timeout: float = 20.0,
    runner: SshRunner = run_ssh,
) -> PreflightReport:
    validate_host(host)
    command = build_preflight_command(expected_version)
    result = await runner(host, command, timeout=timeout)
    if result.returncode != 0:
        from .ssh import classify_ssh_error

        raise classify_ssh_error(host, result.returncode, result.stderr)
    return parse_preflight(
        result.stdout.decode("utf-8", "replace"),
        expected_version=expected_version,
    )


# ------------------------------------------------------------ install / remove


def _stage_name(version: str, nonce: str) -> str:
    return f".staging-{version}-{nonce}"


def build_install_command(
    version: str,
    expected_sha256: str,
    *,
    nonce: str,
) -> str:
    """POSIX script that verifies SHA-256 in a private staging dir before atomic move."""
    checked = validate_version(version)
    digest = _validate_sha256_hex(expected_sha256)
    if not re.fullmatch(r"[0-9a-f]{8,32}", nonce):
        raise BundleError("Invalid staging nonce.")
    stage = _stage_name(checked, nonce)
    backup = f".old-{checked}-{nonce}"
    return (
        "set -eu; "
        'BASE="$HOME/.hypergravity/remote"; '
        f'TARGET="$BASE/{checked}"; '
        f'STAGE="$BASE/{stage}"; '
        f'BACKUP="$BASE/{backup}"; '
        'ARCHIVE="$STAGE/bundle.tar.gz"; '
        "SWAPPED=0; "
        'cleanup() { '
        'if [ "$SWAPPED" = 1 ] && [ ! -e "$TARGET" ] && [ ! -L "$TARGET" ] && [ -e "$BACKUP" ]; '
        'then mv "$BACKUP" "$TARGET" 2>/dev/null || true; fi; '
        'rm -rf "$STAGE"; }; '
        "trap cleanup EXIT; "
        "trap 'cleanup; trap - EXIT; exit 129' HUP; "
        "trap 'cleanup; trap - EXIT; exit 130' INT; "
        "trap 'cleanup; trap - EXIT; exit 143' TERM; "
        'mkdir -p "$BASE"; '
        'chmod 700 "$BASE"; '
        'mkdir -m 700 "$STAGE"; '
        'cat > "$ARCHIVE"; '
        "if command -v sha256sum >/dev/null 2>&1; then "
        "ACTUAL=$(sha256sum \"$ARCHIVE\" | awk '{print $1}'); "
        "elif command -v shasum >/dev/null 2>&1; then "
        "ACTUAL=$(shasum -a 256 \"$ARCHIVE\" | awk '{print $1}'); "
        'else echo "missing sha256 tool" >&2; exit 12; fi; '
        f'if [ "$ACTUAL" != "{digest}" ]; then echo "checksum mismatch" >&2; exit 13; fi; '
        'tar -xzf "$ARCHIVE" -C "$STAGE"; '
        'rm -f "$ARCHIVE"; '
        'if [ ! -x "$STAGE/bin/python" ]; then echo "missing bin/python in bundle" >&2; exit 14; fi; '
        'if [ -e "$TARGET" ] || [ -L "$TARGET" ]; then SWAPPED=1; mv "$TARGET" "$BACKUP"; fi; '
        'if mv "$STAGE" "$TARGET"; then '
        "trap - EXIT HUP INT TERM; "
        'rm -rf "$BACKUP" 2>/dev/null || true; '
        'else if [ "$SWAPPED" = 1 ] && [ ! -e "$TARGET" ] && [ ! -L "$TARGET" ] && [ -e "$BACKUP" ]; '
        'then mv "$BACKUP" "$TARGET"; fi; exit 15; fi'
    )


async def install_remote_helper(
    host: str,
    bundle: BundleSpec,
    *,
    confirmed: bool = False,
    cancel_event: asyncio.Event | None = None,
    timeout: float = 120.0,
    runner: SshRunner = run_ssh,
) -> str:
    """Upload, verify SHA-256, and atomically install `~/.hypergravity/remote/<version>/`."""
    if not confirmed:
        raise BundleError(
            "Confirm before installing Hypergravity."
        )  # words: draft
    validate_host(host)
    checked_version = validate_version(bundle.version)
    norm_os = _normalize_os(bundle.os)
    norm_arch = _normalize_arch(bundle.arch)
    if (norm_os, norm_arch) not in SUPPORTED_PLATFORMS:
        raise BundleError(
            f"Unsupported platform for Hypergravity: {norm_os} {norm_arch}."
        )  # words: draft
    if cancel_event is not None and cancel_event.is_set():
        raise InstallCancelled("Hypergravity installation canceled.")  # words: draft

    if not bundle.archive_path.is_file():
        raise BundleError(f"Hypergravity installer not found: {bundle.archive_path}.")
    verified_digest = await asyncio.to_thread(verify_sha256, bundle.archive_path, bundle.sha256)
    await asyncio.to_thread(check_archive_members, bundle.archive_path)
    payload = await asyncio.to_thread(bundle.archive_path.read_bytes)

    nonce = secrets.token_hex(8)
    command = build_install_command(checked_version, verified_digest, nonce=nonce)
    upload_task = asyncio.create_task(
        runner(host, command, stdin_data=payload, timeout=timeout)
    )
    if cancel_event is None:
        result = await upload_task
    else:
        cancel_task = asyncio.create_task(cancel_event.wait())
        try:
            done, _ = await asyncio.wait(
                {upload_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done and not upload_task.done():
                upload_task.cancel()
                await asyncio.gather(upload_task, return_exceptions=True)
                cleanup_cmd = f'rm -rf "$HOME/.hypergravity/remote/{_stage_name(checked_version, nonce)}"'
                with suppress(Exception):
                    await runner(host, cleanup_cmd, timeout=10.0)
                raise InstallCancelled("Hypergravity installation canceled.")  # words: draft
            result = await upload_task
        finally:
            cancel_task.cancel()
            await asyncio.gather(cancel_task, return_exceptions=True)

    if result.returncode != 0:
        from .ssh import classify_ssh_error

        err = classify_ssh_error(host, result.returncode, result.stderr)
        raise BundleError(str(err)) from err
    return remote_helper_dir(checked_version)


def build_remove_command(version: str | None = None) -> str:
    """Stop remote stdio processes and remove `~/.hypergravity/remote` (or one version)."""
    if version is None:
        target_expr = '"$HOME/.hypergravity/remote"'
        pattern_expr = '"$HOME/.hypergravity/remote/.*/bin/[p]ython -m hypergravity_server --stdio"'
        case_pattern = '"$TARGET"/*/bin/python*" -m hypergravity_server --stdio"*'
    else:
        checked = validate_version(version)
        escaped = re.escape(checked)
        target_expr = f'"$HOME/.hypergravity/remote/{checked}"'
        pattern_expr = f'"$HOME/.hypergravity/remote/{escaped}/bin/[p]ython -m hypergravity_server --stdio"'
        case_pattern = '"$TARGET"/bin/python*" -m hypergravity_server --stdio"*'
    # `[p]ython` prevents `pkill`/`pgrep -f` from matching this shell command itself.
    # Anchoring `case_pattern` to `"$TARGET"` avoids self-matching in the `/proc` fallback.
    return (
        "set -eu; "
        f"TARGET={target_expr}; "
        f"PATTERN={pattern_expr}; "
        "stop_pids() { "
        'SIG="$1"; '
        "if command -v pkill >/dev/null 2>&1; then "
        'pkill "-$SIG" -f "$PATTERN" 2>/dev/null || true; '
        "elif [ -d /proc ]; then "
        "for p in /proc/[0-9]*; do "
        '[ -r "$p/cmdline" ] || continue; '
        'pid=$(basename "$p"); '
        '[ "$pid" != "$$" ] || continue; '
        "cmd=$(tr '\\000' ' ' < \"$p/cmdline\" 2>/dev/null || true); "
        f'case "$cmd" in {case_pattern}) kill "-$SIG" "$pid" 2>/dev/null || true ;; esac; '
        "done; fi; }; "
        "any_running() { "
        "if command -v pgrep >/dev/null 2>&1; then "
        'pgrep -f "$PATTERN" >/dev/null 2>&1 && return 0 || return 1; '
        "elif [ -d /proc ]; then "
        "for p in /proc/[0-9]*; do "
        '[ -r "$p/cmdline" ] || continue; '
        'pid=$(basename "$p"); '
        '[ "$pid" != "$$" ] || continue; '
        "cmd=$(tr '\\000' ' ' < \"$p/cmdline\" 2>/dev/null || true); "
        f'case "$cmd" in {case_pattern}) return 0 ;; esac; '
        "done; fi; return 1; }; "
        "stop_pids TERM; "
        "TRIES=0; "
        'while [ "$TRIES" -lt 20 ] && any_running; do '
        "(sleep 0.25 2>/dev/null || sleep 1); "
        "TRIES=$((TRIES + 1)); "
        "done; "
        "if any_running; then stop_pids KILL; (sleep 0.2 2>/dev/null || sleep 1); fi; "
        'rm -rf "$TARGET"'
    )


async def remove_remote_helper(
    host: str,
    *,
    version: str | None = None,
    confirmed: bool = False,
    timeout: float = 30.0,
    runner: SshRunner = run_ssh,
) -> None:
    """Stop any running remote stdio helper and remove `~/.hypergravity/remote/`."""
    if not confirmed:
        raise BundleError(
            "Confirm before removing Hypergravity."
        )  # words: draft
    validate_host(host)
    command = build_remove_command(version)
    try:
        result = await runner(host, command, timeout=timeout)
    except SshError as exc:
        raise RemoveError(str(exc)) from exc
    if result.returncode != 0:
        from .ssh import classify_ssh_error

        err = classify_ssh_error(host, result.returncode, result.stderr)
        raise RemoveError(str(err)) from err
