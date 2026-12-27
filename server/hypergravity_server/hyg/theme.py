"""Terminal accents from a VS Code palette. Store only RGB numbers."""

from __future__ import annotations

import json
from pathlib import Path

from ..config import get_config_path, write_private_file

_ROLES = {
    "accent": ("focusBorder", "button.background", "textLink.foreground", "activityBarBadge.background"),
    "good": ("gitDecoration.addedResourceForeground", "editorGutter.addedBackground", "diffEditor.insertedTextBackground"),
    "bad": ("gitDecoration.deletedResourceForeground", "editorGutter.deletedBackground", "diffEditor.removedTextBackground"),
}


def _path() -> Path:
    path = get_config_path()
    return path.with_name(path.name + ".colors")


def save(palette: dict[str, str]) -> None:
    numbers: dict[str, int] = {}
    for role, keys in _ROLES.items():
        for key in keys:
            if key not in palette:
                continue
            digits = palette[key][1:]
            if len(digits) in (3, 4):
                digits = "".join(c * 2 for c in digits)
            if len(digits) == 8 and digits.endswith("00"):
                continue
            numbers[role] = int(digits[:6], 16)
            break
    if not numbers:
        raise ValueError
    write_private_file(_path(), json.dumps(numbers))


def reset() -> None:
    _path().unlink(missing_ok=True)


def chosen() -> dict[str, str]:
    path = _path()
    try:
        if not path.is_file() or path.is_symlink():
            return {}
        with path.open("rb") as file:
            values = json.loads(file.read(512))
        if not isinstance(values, dict):
            return {}
        return {
            role: f"38;2;{rgb >> 16};{(rgb >> 8) & 255};{rgb & 255}"
            for role, rgb in values.items()
            if role in _ROLES and type(rgb) is int and 0 <= rgb <= 0xffffff
        }
    except (OSError, ValueError, RecursionError):
        return {}
