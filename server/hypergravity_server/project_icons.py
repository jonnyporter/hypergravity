"""Bounded, local project art. Never follow links or interpret markup."""

import base64
import os
import stat
from itertools import islice

LIMIT = 256 * 1024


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


def discover(root: str) -> str:
    remaining = 48
    files = 16

    def visit(parent: int | None, name: str, depth: int) -> str:
        nonlocal remaining, files
        if remaining <= 0 or files <= 0:
            return ""
        remaining -= 1
        folder = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            with os.scandir(folder) as entries:
                names = sorted(entry.name for entry in islice(entries, 256) if not entry.name.startswith("."))
            for child in names:
                stem, _, suffix = child.lower().rpartition(".")
                if suffix not in {"png", "jpg", "jpeg", "ico"} or files <= 0:
                    continue
                if not name.lower().endswith(".appiconset") and stem not in {"logo", "favicon", "apple-touch-icon"}:
                    continue
                files -= 1
                try:
                    info = os.stat(child, dir_fd=folder, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
                        continue
                    fd = os.open(child, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
                    with os.fdopen(fd, "rb") as stream:
                        info = os.fstat(fd)
                        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT:
                            if value := picture(stream.read(LIMIT + 1)):
                                return value
                except OSError:
                    continue
            for child in sorted(names, key=lambda n: not n.lower().endswith((".xcassets", ".appiconset"))):
                if child in {"node_modules", "vendor", "build", "dist", "Pods"}:
                    continue
                if depth >= 2 and not child.lower().endswith((".xcassets", ".appiconset")):
                    continue
                try:
                    if depth < 4 and stat.S_ISDIR(os.stat(child, dir_fd=folder, follow_symlinks=False).st_mode):
                        if value := visit(folder, child, depth + 1):
                            return value
                except OSError:
                    continue
            return ""
        finally:
            os.close(folder)

    try:
        return visit(None, root, 0)
    except OSError:
        return ""
