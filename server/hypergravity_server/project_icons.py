"""Bounded, local project art. Never follow links or interpret markup."""

import base64
import hashlib
import json
import os
import stat
from dataclasses import dataclass
from itertools import islice

from .platform import at

LIMIT = 256 * 1024


@dataclass(frozen=True)
class Icon:
    picture: str = ""
    source: str = "automatic"
    original: str = ""

    def response(self, known: str | None) -> dict[str, str | bool]:
        if known is None:
            return {"image": self.picture}
        revision = hashlib.sha256(self.picture.encode("ascii")).hexdigest()
        reply: dict[str, str | bool] = {
            "revision": revision, "source": self.source,
            "can_restore": bool(self.original and self.original != self.picture),
        }
        if known != revision:
            reply["image"] = self.picture
        return reply


def picture(data: bytes) -> str:
    if not 24 <= len(data) <= LIMIT:
        return ""
    if data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        kind = "png"
        if any(not 1 <= int.from_bytes(data[i:i+4], "big") <= 2048 for i in (16, 20)):
            return ""
    elif data.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif data.startswith(b"\0\0\1\0") and 1 <= int.from_bytes(data[4:6], "little") <= 32:
        kind = "x-icon"
    else:
        return ""
    return f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")


def _read(folder: int, name: str, limit: int) -> tuple[int, bytes] | None:
    """Open only a single directory entry, checking the opened file again after stat."""
    try:
        info = at.stat(name, dir_fd=folder, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        fd = at.open(name, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW, dir_fd=folder)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit:
                return info.st_mtime_ns, stream.read(limit + 1)
    except OSError:
        pass
    return None


def _catalog(folder: int) -> set[str] | None:
    entry = _read(folder, "Contents.json", 65536)
    if not entry:
        return None
    try:
        images = json.loads(entry[1])["images"]
        # Only filter directory entries. Never open a path supplied by a manifest.
        return {row["filename"] for row in images if isinstance(row, dict)
                and isinstance(row.get("filename"), str) and not row.get("appearances")}
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def discover(root: str) -> str:
    remaining = 48
    files = 16
    best = (0, 0)
    found = ""
    names = {"appicon": 5, "appicon-default": 5, "apple-touch-icon": 4, "icon": 4, "logo": 3, "favicon": 2}
    special = (".xcassets", ".appiconset", "iconpictures")
    skip = {"node_modules", "vendor", "build", "dist", "pods", "deriveddata"}

    def visit(parent: int | None, name: str, depth: int) -> None:
        nonlocal remaining, files, best, found
        if remaining <= 0 or files <= 0:
            return
        remaining -= 1
        folder = at.open(name, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=parent)
        try:
            catalog = name.lower().endswith(".appiconset")
            active = _catalog(folder) if catalog else None
            children: list[str] = []
            candidates: list[tuple[int, str]] = []
            with at.scandir(folder) as entries:
                for entry in islice(entries, 256):
                    child = entry.name
                    lower = child.lower()
                    if child.startswith(".") or lower in skip:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth < 2 or (depth < 4 and lower.endswith(special)):
                                children.append(child)
                            continue
                    except OSError:
                        continue
                    stem, _, suffix = lower.rpartition(".")
                    if suffix not in {"png", "jpg", "jpeg", "ico"}:
                        continue
                    if catalog:
                        if active is not None and child not in active:
                            continue
                        rank = 6 if name.lower() == "appicon.appiconset" else 1
                    else:
                        rank = names.get(stem, 0)
                    if rank:
                        candidates.append((rank, child))
            for rank, child in sorted(candidates, key=lambda pair: (-pair[0], pair[1])):
                if files <= 0 or rank < best[0]:
                    break
                files -= 1
                entry = _read(folder, child, LIMIT)
                if entry and (rank, entry[0]) > best and (value := picture(entry[1])):
                    best, found = (rank, entry[0]), value
            for child in sorted(children, key=lambda n: (not n.lower().endswith(special), n)):
                try:
                    visit(folder, child, depth + 1)
                except OSError:
                    continue
        finally:
            os.close(folder)

    try:
        visit(None, root, 0)
    except OSError:
        pass
    return found
