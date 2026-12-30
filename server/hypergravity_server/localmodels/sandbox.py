"""What an engine may touch while it runs a model.

A model file comes from somewhere on the internet, and the programs that read it are large. So they
get no network, no other programs, and of a person's files only the model itself.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"


def is_available() -> bool:
    """Whether macOS sandbox-exec should wrap child engine processes."""
    return sys.platform == "darwin" and os.path.exists(SANDBOX_EXEC)

# Where people and apps keep their files.
_PRIVATE = ("/Users", "/Volumes", "/private/var/folders", "/private/tmp", "/private/var/root")
# Doors to programs outside of the sandbox.
_SERVICES = (
    "com.apple.coreservices.launchservicesd",
    "com.apple.coreservices.appleevents",
    "com.apple.coreservices.quarantine-resolver",
    "com.apple.pasteboard.1",
    "com.apple.securityd",
    "com.apple.SecurityServer",
)


def _quoted(path: str) -> str:
    if re.search(r"[\x00-\x1f]", path):
        raise ValueError("a path with control characters")
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


# The user's folders for temporary files and for caches. Python has no names for these numbers.
_TEMPORARY, _CACHES = 65537, 65538


def built_by_macos(program: Path, own_name: str = "") -> list[Path]:
    """Where macOS keeps what it has built for the graphics chip, so that it is not built every time.
    With `own_name` a program has folders of that name to itself, one among the caches and one among
    the temporary files, where macOS also builds programs for the Neural Engine."""
    if sys.platform != "darwin" or not hasattr(os, "confstr"):
        return []
    temporary, caches = (
        Path(os.path.realpath(os.confstr(which) or "/private/var/empty")) for which in (_TEMPORARY, _CACHES)
    )
    if own_name:
        return [temporary / own_name, caches / own_name]
    return [caches / name for name in (program.name, "com.apple.metal", "com.apple.metalfe")]


def profile(
    program: Path, *, folders: Iterable[Path], files: Iterable[Path], own: Path,
    built: Iterable[Path] = (),
) -> str:
    """`own` is the private folder of the engine, the only place it may write to beside those that
    macOS needs for what it builds, `built`."""
    real = {os.path.realpath(p) for p in folders} | {os.path.realpath(own)}
    caches = " ".join(f"(subpath {_quoted(str(folder))})" for folder in built)
    read = " ".join(f"(subpath {_quoted(p)})" for p in sorted(real))
    single = " ".join(
        f"(literal {_quoted(p)})"
        for f in files for p in sorted({os.path.realpath(f), str(f)})
    )
    private = " ".join(f"(subpath {_quoted(p)})" for p in _PRIVATE)
    services = " ".join(f"(global-name {_quoted(s)})" for s in _SERVICES)
    home = _quoted(os.path.realpath(own))
    return f"""(version 1)
(allow default)
(deny network*)
(allow network-bind network-inbound (local unix-socket (subpath {home})))
(deny process-fork)
(deny process-exec*)
(allow process-exec* (literal {_quoted(os.path.realpath(program))}) (literal {_quoted(str(program))}))
(deny signal (target others))
(deny job-creation)
(deny appleevent-send)
(deny mach-lookup {services})
(deny file-write*)
(allow file-write* (subpath {home}) {caches} (literal "/dev/null") (literal "/dev/dtracehelper"))
(deny file-read-data {private})
(allow file-read-data {read} {caches} {single})
"""
