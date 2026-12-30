"""Runs AppleScript in apps that a session may use.

It runs outside of the hands and has none of their permissions. It can't write files, reach the net or start programs, and
it talks only to apps that it names. macOS has a permission of its own for this, one for each app, and shows its question
only on the Mac. Somebody on the phone never sees it, so a script never brings it up: the other tools do the same work.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import signal
import sys
from collections.abc import Iterator
from typing import Literal

from ..git_run import talk
from ..tools import _key_rules

_LIMIT = 60.0
_NOT_RUNNING = -600  # procNotFound
_LONGEST_ANSWER = 8_000
# Ways out of the apps that were allowed, or around the questions.
_NEVER = {
    "do shell script": "Commands have a tool of their own.",
    "run script": "Write the whole script itself.",
    "load script": "Write the whole script itself.",
    "store script": "Scripts can't be stored.",
    "use framework": "Only commands of apps can be used.",
    "use script": "Only commands of apps can be used.",
    "administrator privileges": "Nothing runs with special rights.",
    "keystroke": "Use app_keys, which asks where it has to.",
    "key code": "Use app_keys, which asks where it has to.",
    "system events": "Use the other tools for windows, which ask where they have to.",
    "event class": "Write commands by their names.",
}
# A script that only reads asks for things with these words. Any other word in their place may be a command of the app.
_THINGS = (
    r"(?:the )?(?:every|all|first|last|front|current|some|names?|titles?|subjects?|senders?|ids?|values?|contents?|text|body|dates?|"
    r"address(?:es)?|paths?|sizes?|kinds?|versions?|count|number|properties|class|index|bounds|unread count|formatted value|"
    r"documents?|windows?|sheets?|tables?|rows?|columns?|cells?|messages?|mailbox(?:es)?|accounts?|notes?|folders?|files?|items?|"
    r"events?|calendars?|reminders?|lists?|tracks?|playlists?|people|person)"
)
_ASKS = rf"(?:(?:get|count|return|set \w+ to(?: get| count)?) )?{_THINGS}\b[\w\s\",&={{}}<>.:-]*"
_READS = re.compile(rf"(?i)\s*(?:tell application \"\"(?: to {_ASKS})?|end(?: tell)?|{_ASKS})?\s*")
_ACTS = re.compile(
    r"(?i)\b(?:make|new|delete|send|save|close|quit|open|activate|do|run|move|duplicate|print|play|pause|add|remove|launch|reopen|"
    r"export|import|reply|forward|redirect|empty|clipboard|keystroke|click|write|store|load|perform|display|say|mount|erase|"
    r"eject|sync|refresh|install|url|javascript|shell|script|choose|read(?! status)|list (?:folder|disks)|path to|info for|"
    r"system (?:info|attribute))\b"
)
# Something goes to somebody else, or is gone afterwards.
_LOSES = re.compile(
    r"(?i)\b(?:delete|send|reply|forward|redirect|remove|empty|erase|move|print|publish|post|share|upload|pay|buy|order|submit|"
    r"javascript|perform|open location|mailto)\b"
)
_PROFILE = """(version 1)
(allow default)
(deny file-write*)
(allow file-write* (literal "/dev/null"))
(deny network*)
(deny process-exec*)
(allow process-exec (literal "/usr/bin/osascript"))
"""


def pieces(script: str) -> Iterator[tuple[str, str]]:
    """The script in pieces of `code` and `text`, in turns, without what stands behind `--` and `#`."""
    script = script.replace("\r\n", "\n").replace("\r", "\n")
    place, code = 0, ""
    for match in re.finditer(r'(?s)"((?:[^"\\]|\\.)*)"|--[^\n]*|#[^\n]*', script):
        # A comment between two words changes nothing about them.
        code += script[place : match.start()] + (" " if match[1] is None else "")
        if match[1] is not None:
            yield "code", code
            yield "text", re.sub(r"(?s)\\(.)", r"\1", match[1])
            code = ""
        place = match.end()
    yield "code", code + script[place:]


def trouble_with(script: str) -> str | None:
    """Why a script is not even asked about, if it is not."""
    parts = list(pieces(script))
    # A quote may stand in all three without beginning a text, and then code would look like one.
    if any(sign in text for kind, text in parts if kind == "code" for sign in ("(*", "|", '"')):
        return "Write it without (* comments *) and without names in | |, and close every quote. A comment behind -- is fine."
    code = " ".join(" ".join(text if kind == "code" else '""' for kind, text in parts).casefold().split())
    # A chevron is a command by its number, and nobody can read that.
    if "«" in code or "<<" in code or "¬" in code and re.search(r"¬\s*[a-z]", code):
        return "Write commands by their names and each one in its own line."
    for words, why in _NEVER.items():
        if re.search(rf"\b{words}\b", code) or any(words == text.casefold() for kind, text in parts if kind == "text"):
            return f"'{words}' is not possible here. {why}"
    return None


def apps_of(script: str) -> list[str]:
    """The names or ids of all apps it talks to. Raises `ValueError` when one of them can't be told from the script."""
    found: list[str] = []
    before = ""
    for kind, text in pieces(script):
        if kind == "code":
            # The word has to stand right before the name, or nobody knows which app is meant.
            if re.search(r"\b(?:application|app)\b(?!\s*(?:id\s*)?$)", re.sub(r"(?i)\bcurrent application\b", "", text), re.I):
                raise ValueError('Name every app like this: tell application "Numbers"')
            before = text
        elif re.search(r"\b(?:application|app)\s*(?:id\s*)?$", before, re.I):
            if text not in found:
                found.append(text)
            before = ""
    return found


def is_reading(script: str) -> bool:
    """Whether every line only asks for something. What isn't known for sure counts as more."""
    names: set[str] = set()
    for line in "".join(text if kind == "code" else '""' for kind, text in pieces(script)).split("\n"):
        if (given_back := re.fullmatch(r"\s*return (\w+)\s*", line)) and given_back[1] in names:
            continue
        if not _READS.fullmatch(line) or _ACTS.search(line):
            return False
        names.update(re.findall(r"^\s*set (\w+) to", line))
    return bool(script.strip())


def may_lose(script: str) -> bool:
    """Whether it may send, delete or publish something. The texts in it count too, because an app may run them."""
    return any(_LOSES.search(text) for _, text in pieces(script))


class _Target(ctypes.Structure):
    _pack_ = 2
    _fields_ = [("type", ctypes.c_uint32), ("data", ctypes.c_void_p)]  # noqa: RUF012


def may_steer(app: str) -> Literal["yes", "no", "not_running"]:
    """Whether macOS lets a script talk to the app with this id. Looks only, and never makes macOS ask."""
    if sys.platform != "darwin":
        return "no"
    services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    services.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(_Target)]
    services.AECreateDesc.restype = ctypes.c_int16
    services.AEDisposeDesc.argtypes = [ctypes.POINTER(_Target)]
    look = services.AEDeterminePermissionToAutomateTarget
    look.argtypes = [ctypes.POINTER(_Target), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_ubyte]
    look.restype = ctypes.c_int32
    target, name, all_events = _Target(), app.encode(), int.from_bytes(b"****", "big")
    if services.AECreateDesc(int.from_bytes(b"bund", "big"), name, len(name), ctypes.byref(target)) != 0:
        return "no"
    try:
        answer = look(ctypes.byref(target), all_events, all_events, 0)
    finally:
        services.AEDisposeDesc(ctypes.byref(target))
    return "yes" if answer == 0 else "not_running" if answer == _NOT_RUNNING else "no"


async def run(script: str, *, limit: float = _LIMIT) -> tuple[bool, str]:
    """Whether it worked, and what it gave back or why not."""
    if sys.platform != "darwin":
        return False, "Scripts can't work in apps on this computer. Use app_look, app_press, app_write and app_choose."
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/sandbox-exec", "-p", _PROFILE + _key_rules(), "/usr/bin/osascript", "-",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd="/", env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/")}, start_new_session=True,
    )  # fmt: skip
    try:
        async with asyncio.timeout(limit):
            said, trouble = await talk(process, script.encode())
    except BaseException as exc:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()
        if isinstance(exc, TimeoutError):
            return False, f"It was not done after {limit:.0f} seconds and was ended."
        raise
    text = (said if process.returncode == 0 else trouble).decode("utf-8", "replace").strip()
    # The numbers are places in a script that nobody sees: `12:20: execution error: …`
    text = re.sub(r"^\d+:\d+: (?:execution|syntax) error: ", "", text)
    if len(text) > _LONGEST_ANSWER:
        text = f"{text[:_LONGEST_ANSWER]}\n… and {len(text) - _LONGEST_ANSWER} more characters. Ask for less at once."
    return process.returncode == 0, text
