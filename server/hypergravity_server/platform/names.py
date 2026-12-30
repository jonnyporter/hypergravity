"""What people call the same things on Windows and Linux.

Every sentence is written once, for the Mac. `here` puts in the names of this system, before anything of the person is put
in, so that their own words never change. On the Mac it gives back what it got.
"""

from __future__ import annotations

import re
import sys
from functools import lru_cache

_WINDOWS = {
    "Mac": "computer", "Macs": "computers", "Finder": "File Explorer", "Trash": "Recycle Bin", "macOS": "Windows",
    "System Settings": "Windows Settings", "menu bar": "system tray", "Keychain": "secure storage",
}  # fmt: skip
_LINUX = {
    "Mac": "computer", "Macs": "computers", "Finder": "your file manager", "Trash": "Trash", "macOS": "the system",
    "System Settings": "the system settings", "menu bar": "system tray", "Keychain": "secure storage",
}  # fmt: skip
_NAMES: dict[str, str] = {"darwin": {}, "win32": _WINDOWS}.get(sys.platform, _LINUX)
# "a Mac or Linux computer" and "the Mac app" mean a real one.
_FOUND = re.compile(
    r"\b(?P<which>(?:[Tt]his|[Yy]our|[Tt]he)(?: whole)?|[Oo]ther) (?P<mac>Macs?)\b(?! (?:app|or|mini|Studio|Pro)\b)"
    r"|\b(?:[Tt]he )?(?P<finder>Finder)\b"
    r"|\b(?P<name>Trash|macOS|System Settings|menu bar|Keychain)\b"
    r"|\b(?P<key>cmd)\b(?=\+)"
)


def _named(found: re.Match[str]) -> str:
    if mac := found["mac"]:
        return f"{found['which']} {_NAMES[mac]}"
    if found["key"]:
        return "ctrl"
    name = _NAMES[found["finder"] or found["name"]]
    starts = found.start() == 0 or found.string[: found.start()].endswith((". ", "\n"))
    return name[0].upper() + name[1:] if starts else name


@lru_cache(maxsize=4096)
def here(text: str) -> str:
    return _FOUND.sub(_named, text) if _NAMES else text
