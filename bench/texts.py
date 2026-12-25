"""Public code for the tests: files of Python's standard library, the same on every Mac."""

from __future__ import annotations

import hashlib
import platform
import sysconfig
from functools import lru_cache
from pathlib import Path

_FOLDER = Path(sysconfig.get_paths()["stdlib"])
# Read one after the other for long texts. A test that needs another text starts further on.
_LONG = (
    "argparse.py", "difflib.py", "mailbox.py", "statistics.py", "configparser.py", "shutil.py",
    "calendar.py", "fractions.py", "tempfile.py", "http/client.py", "heapq.py", "csv.py",
)
# About 250 lines each: what is given back with a small change.
SMALL = ("graphlib.py", "zipapp.py", "shlex.py")


# Characters in one token of each of these files, counted with the tokenizers of the families.
_PER_TOKEN = {
    "muse_glimmer": (5.02, 4.06, 4.68, 3.58, 4.70, 4.21, 3.90, 4.08, 4.43, 4.58, 3.83, 4.42),
    "gemma4": (4.15, 3.64, 3.84, 3.11, 4.07, 3.57, 3.37, 3.68, 3.79, 3.93, 3.47, 3.97),
    "qwen3_5": (4.69, 3.85, 4.30, 3.20, 4.40, 3.93, 3.62, 3.81, 4.13, 4.27, 3.57, 4.18),
}


@lru_cache
def file(name: str) -> str:
    return (_FOLDER / name).read_text("utf-8")


def code(family: str, tokens: int, start: int = 0) -> str:
    """This many tokens of code, give or take a few lines. Only whole lines."""
    ratios = _PER_TOKEN.get(family.removesuffix("_moe"), (4.2,) * len(_LONG))
    parts: list[str] = []
    for step in range(len(_LONG)):
        at = (start + step) % len(_LONG)
        text = f"# File: {_LONG[at]}\n{file(_LONG[at])}"
        if len(text) / ratios[at] >= tokens:
            parts.append(text[: text.rindex("\n", 0, max(200, int(tokens * ratios[at])))])
            break
        parts.append(text)
        tokens -= int(len(text) / ratios[at])
    return "\n\n".join(parts)


def shown(name: str, last: int = 0) -> str:
    """The file, or its first lines, as the tool `read_file` of the app gives them back."""
    lines = file(name).splitlines()
    last = last or len(lines)
    return "\n".join([f"File: {name} (lines 1-{last} of {len(lines)})", *lines[:last]])


def identity() -> dict[str, str]:
    """Which text it was, for somebody who repeats the tests."""
    whole = "".join(file(name) for name in (*_LONG, *SMALL))
    return {"python": platform.python_version(), "sha256": hashlib.sha256(whole.encode()).hexdigest()[:16]}
