"""Check only the installation that supplies the selected executable."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .. import platform
from . import process
from ..starting import find_program, real_program
from .programs import marks_of

PACKAGES = {
    "codex": "@openai/codex",
    "claude": "@anthropic-ai/claude-code",
    "opencode": "opencode-ai",
    "copilot": "@github/copilot",
    "pi": "@earendil-works/pi-coding-agent",
}
BREW = {
    "claude": ("claude-code",), "codex": ("codex",), "opencode": ("opencode",),
    "copilot": ("copilot-cli", "github-copilot-cli"), "kiro": ("kiro-cli",),
    "pi": ("pi-coding-agent",), "antigravity": ("antigravity-cli",),
}
WINGET = {
    "claude": "Anthropic.ClaudeCode", "codex": "OpenAI.Codex", "opencode": "SST.opencode", "copilot": "GitHub.Copilot",
}
NATIVE = {
    "claude": "claude update", "codex": "codex update", "kiro": "kiro-cli update",
    "opencode": "opencode upgrade", "copilot": "copilot update", "fx": "fx upgrade",
    "antigravity": "agy update", "grok": "grok update",
}
SUPPORTED = PACKAGES.keys() | BREW.keys() | NATIVE.keys()
REGISTRY = "https://registry.npmjs.org/"
# Without these npm and node do not even start on Windows.
_WINDOWS_NEEDS = (
    "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP", "PNPM_HOME", "VOLTA_HOME", "BUN_INSTALL",
)  # fmt: skip


@dataclass(frozen=True)
class Offer:
    current: str
    latest: str
    command: str
    marks: tuple[tuple[str, str | None, int, int], ...]
    expires: float
    manager: str = "npm"
    manual: bool = False
    folders: tuple[Path, ...] = ()

    @property
    def copy_only(self) -> bool:
        return self.manual or not all(writable(p) for p in self.folders)


def version(text: str) -> tuple[int, ...]:
    if re.fullmatch(r"[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}", text):
        return tuple(map(int, text.split(".")))
    return ()


def writable(folder: Path) -> bool:
    try:
        return os.access(folder, os.W_OK) and platform.is_owned_by_current_user(folder.stat())
    except OSError:
        return False


def _plain(program: Path) -> Path:
    """Without the end that only Windows has."""
    return program.with_suffix("") if os.name == "nt" and program.suffix.lower() == ".exe" else program


class _Check:
    def __init__(self, name: str, program: str, current: str, path: str, folder: str) -> None:
        self.name, self.path, self.current, self.folder = name, path, current, folder
        self.link = Path(program)
        self.real = real_program(program, path)
        self.marks = marks_of(name, path)
        own = "winget" if os.name == "nt" else "brew"
        self.tools = {tool: marks_of(tool, path) for tool in (own, "npm", "pnpm", "bun", "volta")}
        self.env = {"PATH": path, "HOME": str(Path.home()), "npm_config_registry": REGISTRY,
                    "npm_config_update_notifier": "false", "npm_config_logs_max": "0",
                    "HOMEBREW_NO_AUTO_UPDATE": "1", "CI": "1", "GIT_TERMINAL_PROMPT": "0"}
        if os.name == "nt":
            self.env |= {key: value for key in _WINDOWS_NEEDS if (value := os.environ.get(key))}

    async def read(self, tool: str, *args: str) -> str:
        program = tool if os.path.isabs(tool) else find_program(tool, self.path)
        if not program:
            return ""
        code, text, _ = await process.run([program, *args], self.env, 8, cwd=self.folder)
        return "" if code else text

    def offer(self, manager: str, latest: str, command: str, *, manual: bool = False, root: Path | None = None) -> Offer:
        if not version(latest):
            raise ValueError
        marks = self.marks + self.tools.get(manager, self.marks)
        folders = self.link.parent, self.real.parent, root or self.real.parent
        return Offer(self.current, latest, command, marks, time.monotonic() + 600, manager,
                     manual or not all(map(writable, folders)), folders)

    async def brew(self, id: str) -> Offer | None:
        for token in BREW.get(id, ()):
            if token not in self.real.parent.parts:
                continue
            for kind, key in (("formula", "formulae"), ("cask", "casks")):
                flag = "--" + kind
                listed = await self.read("brew", "list", flag, "--verbose", token)
                if not any(p.startswith("/") and Path(p).resolve() == self.real for p in listed.splitlines()):
                    continue
                data = json.loads(await self.read("brew", "info", flag, "--json=v2", token))
                item, = data[key]
                if item.get("name" if kind == "formula" else "token") != token or not item.get("installed"):
                    continue
                if kind == "formula":
                    latest = item["versions"]["stable"]
                    manual = not item.get("bottle")
                else:
                    latest = item["version"].split(",")[0]
                    manual = not item.get("artifacts") or any(
                        set(artifact) != {"binary"} for artifact in item["artifacts"]
                    )
                root = next(folder for folder in self.real.parents if folder.name == token)
                return self.offer("brew", latest, f"brew upgrade {flag} {token}", manual=manual, root=root)
        return None

    async def winget(self, id: str) -> Offer | None:
        package = WINGET.get(id)
        root = next((folder for folder in self.real.parents if package and folder.name.startswith(package + "_")), None)
        if package is None or root is None or root.parent.name.lower() != "packages":
            return None
        listed = await self.read("winget", "show", "--id", package, "--exact", "--source", "winget", "--versions", "--disable-interactivity")
        # The words above the list are in the language of the person. The newest release comes first.
        latest = next((line.strip() for line in listed.splitlines() if version(line.strip())), "")
        return self.offer("winget", latest, f"winget upgrade --id {package} --exact --source winget", root=root)

    def _is_of_bun(self, package: str) -> bool:
        """On Windows bun puts a small program there, and beside it a file that says where to go."""
        try:
            said = self.link.with_suffix(".bunx").read_bytes()[:4096]
        except OSError:
            return False
        return f"{package}/" in said.decode("utf-16-le", "replace").replace("\\", "/")

    async def package(self, package: str) -> Offer | None:
        for manager, args in (
            ("volta", ("which", self.name)), ("pnpm", ("bin", "-g")),
            ("bun", ("pm", "bin", "-g")), ("npm", ("root", "-g")),
        ):
            root = await self.read(manager, *args)
            if not os.path.isabs(root) or "\n" in root:
                continue
            place = Path(root)
            if manager == "volta":
                own = Path.home() / ".volta" if os.name != "nt" else Path(os.environ.get("LOCALAPPDATA", ""), "Volta")
                if (self.link.parent != own / "bin"
                        or f"/node_modules/{package}/" not in real_program(root, self.path).as_posix()):
                    continue
            elif manager == "npm":
                if not self.real.is_relative_to(place.resolve() / package):
                    continue
            elif place.resolve() != self.link.parent.resolve():
                continue
            elif manager == "pnpm":
                data = json.loads(await self.read(manager, "list", "-g", "--json"))
                if not any(package in row.get("dependencies", {}) for row in data):
                    continue
            elif f"/node_modules/{package}/" not in self.real.as_posix() and not (os.name == "nt" and self._is_of_bun(package)):
                continue
            if manager == "npm":
                latest = await self.read(manager, "view", package, "version")
            else:
                latest = await self.latest(package)
            flags = "--ignore-scripts " if package == PACKAGES["pi"] and manager != "volta" else ""
            install = {"npm": "npm install -g", "volta": "volta install",
                       "pnpm": "pnpm add -g", "bun": "bun add -g"}[manager]
            registry = f" --registry={REGISTRY}" if manager == "npm" else ""
            return self.offer(manager, latest, f"{install} {flags}{package}@{latest}{registry}",
                              root=place if manager != "volta" else place.parent)
        return None

    async def fetch(self, url: str) -> str:
        curl = "/usr/bin/curl" if os.name != "nt" else os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
        return await self.read(curl, "-qfsS", "--max-filesize", "1048576", url)

    async def latest(self, package: str) -> str:
        data = json.loads(await self.fetch(REGISTRY + package.replace("/", "%2f") + "/latest"))
        if data["name"] != package:
            raise ValueError
        return data["version"]

    async def native(self, id: str) -> Offer | None:
        home = Path.home()
        local = home / ".local/bin" / self.name
        is_windows = os.name == "nt"
        link, real = _plain(self.link), _plain(self.real)
        # Where an installer makes a link on the Mac, that of Claude Code puts a copy on Windows.
        if (id == "claude" and link == local
                and (is_windows or real == home / ".local/share/claude/versions" / self.current)):
            latest = await self.latest(PACKAGES[id])
        elif (id == "codex" and (link == local or is_windows)
              and real.is_relative_to(home / ".codex/packages/standalone/releases")):
            latest = await self.latest(PACKAGES[id])
        elif id == "opencode" and real == home / ".opencode/bin/opencode":
            latest = await self.latest("@opencode/cli" if version(self.current)[0] >= 2 else PACKAGES[id])
        elif id == "kiro" and real == local:
            info = await self.read(str(self.link), "update", "--check")
            found = re.search(r"(?:available|latest|update to)[: ]+v?(\d+\.\d+\.\d+)\b", info, re.I)
            if not found:
                return None
            latest = found[1]
        elif id == "antigravity" and (
                real == local or is_windows and real == Path(os.environ.get("LOCALAPPDATA", ""), "agy", "bin", "agy")):
            arch = "arm64" if platform.machine_arch() == "arm64" else "amd64"
            base = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/"
            system = {"darwin": "darwin", "win32": "windows"}.get(sys.platform, "linux")
            data = json.loads(await self.fetch(f"{base}{system}_{arch}.json"))
            match = re.search(r"/antigravity-cli/(\d+\.\d+\.\d+)-", data["url"])
            if not match:
                raise ValueError
            latest = match[1]
        elif (id == "grok" and link == home / ".grok/bin/grok"
              and (is_windows or real.parent == home / ".grok/downloads" and real.name.startswith("grok-"))):
            latest = await self.fetch("https://x.ai/cli/stable")
        elif id == "fx" and real == local:
            latest = (await self.fetch("https://releases.fx.sh/latest.txt")).removeprefix("v")
        elif id == "copilot" and real == local:
            latest = await self.latest(PACKAGES[id])
        else:
            return None
        # Shared bin directories can also hold someone else's wrapper.
        if id in {"fx", "copilot", "antigravity"}:
            help_text = await self.read(str(self.link), "--help")
            if not re.search(r"\b" + NATIVE[id].split()[1] + r"\b", help_text):
                return None
        return self.offer(self.name, latest, NATIVE[id])


async def check(id: str, name: str, program: str, current: str, path: str) -> Offer | None:
    if id not in SUPPORTED or not version(current):
        return None
    with tempfile.TemporaryDirectory() as folder:
        probe = _Check(name, program, current, path, folder)
        if (selected := find_program(name, path)) and real_program(selected, path) != probe.real:
            return None
        try:
            if found := await (probe.winget(id) if os.name == "nt" else probe.brew(id)):
                return found
            if id == "opencode" and version(current)[0] >= 2:
                if found := await probe.package("@opencode/cli"):
                    return found
            if package := PACKAGES.get(id):
                if found := await probe.package(package):
                    return found
            return await probe.native(id)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError from exc
