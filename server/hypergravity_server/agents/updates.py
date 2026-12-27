"""Only offer an npm release when npm owns the copy we actually use."""

from __future__ import annotations

import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import process
from .programs import find_program, marks_of

PACKAGES = {
    "codex": "@openai/codex",
    "opencode": "opencode-ai",
    "copilot": "@github/copilot",
    "pi": "@earendil-works/pi-coding-agent",
}
REGISTRY = "https://registry.npmjs.org/"


@dataclass(frozen=True)
class Offer:
    current: str
    latest: str
    command: str
    marks: tuple[tuple[str, str | None, int, int], ...]
    expires: float


def version(text: str) -> tuple[int, ...]:
    if re.fullmatch(r"[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}", text):
        return tuple(map(int, text.split(".")))
    return ()


async def check(id: str, name: str, program: str, current: str, path: str) -> Offer | None:
    package = PACKAGES.get(id)
    npm = find_program("npm", path)
    if not package or not npm or not version(current):
        return None
    marks = marks_of(name, path) + marks_of("npm", path)
    env = {"PATH": path, "HOME": str(Path.home()), "npm_config_registry": REGISTRY,
           "npm_config_update_notifier": "false", "npm_config_logs_max": "0"}
    with tempfile.TemporaryDirectory() as folder:
        code, root, _ = await process.run([npm, "root", "-g"], env, 8, cwd=folder)
        if code or not Path(root).is_absolute() or not Path(program).resolve().is_relative_to(Path(root).resolve() / package):
            return None
        code, latest, _ = await process.run([npm, "view", package, "version"], env, 8, cwd=folder)
    if code or not version(latest):
        raise ValueError
    flags = "--ignore-scripts " if id == "pi" else ""
    command = f"npm install -g {flags}{package}@{latest} --registry={REGISTRY}"
    return Offer(current, latest, command, marks, time.monotonic() + 600)
