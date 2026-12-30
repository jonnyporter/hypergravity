"""Commands that would work in other apps, look at the screen or press keys. The app tools are there for that, and they ask.

An agent that means harm finds another way. This is for the ones that take the way they know best.
"""

from __future__ import annotations

import base64
import re
import sys

from ..starting import of_powershell

# Programs that do nothing else, or that run the scripts which steer apps.
_OTHER_HANDS = {
    "darwin": r"osascript|hypergravity-hands|screencapture|cliclick|automator|shortcuts\s+run",
    "win32": r"(?:hypergravity-hands|nircmdc?|autohotkey\w*|autoit3?\w*|snippingtool|mshta|[cw]script|pad\.console\.host)(?:\.exe)?",
}.get(sys.platform, r"hypergravity-hands|xdotool|ydotool|wtype|dotool|scrot|maim|grim|flameshot|gnome-screenshot|spectacle")
_BEFORE = r"""[;&|(\s/\\'"]""" if sys.platform == "win32" else r"""[;&|(\s/'"]"""
_STEERS = [re.compile(rf"""(?:^|{_BEFORE})(?:{_OTHER_HANDS})(?=$|[;&|)\s'"])""", re.IGNORECASE)]
if sys.platform == "win32":
    _STEERS += [re.compile(one, re.IGNORECASE | re.MULTILINE) for one in (
        # PowerShell needs no program for it: keys, the pointer, windows in front, and pictures of the screen.
        r"\bSendKeys\]?(?:::|\.|\()|\bAppActivate\]?\(|\.CopyFromScreen\(|\bForms\.Cursor\]::Position\s*=|\bms-(?:screenclip|powerautomate):",
        r"\b(?:SendInput|SetCursorPos|mouse_event|keybd_event|SetForegroundWindow)\(",
        r"\A(?=[\s\S]*\buser32\b)[\s\S]*\b(?:Send|Post)Message[AW]?\(",
        # What an app shows, as a program for blind people reads and presses it.
        r"\bUIAutomation(?:Client|Core)|\[(?:System\.)?Windows\.Automation\.|\bAutomationElement\]?(?:::|\.)|\bCUIAutomation",
        # An app by its commands, as AppleScript has them. `Shell.Application` is only about files.
        r"""(?:\s-com\w*|\b(?:GetActiveObject|GetTypeFromProgID|CreateObject|GetObject|Dispatch(?:Ex)?|EnsureDispatch)\()[\s'":]*(?!Shell\.)\w+\.Application\b""",
        r"\b(?:import|from)\s+(?:pyautogui|pywinauto|uiautomation|pydirectinput|pynput)\b",
        # A script starts by its name alone there.
        (r"""(?:^|[;&|({]|\b(?:start|start-process|saps|ii|invoke-item|explorer(?:\.exe)?|cmd(?:\.exe)?\s+//?[ck])\s)\s*(?:(?:-\w+|""|'')\s+)*"""
        r"""(?:"[^"\n]*|'[^'\n]*|[^\s"';&|(){}]*)\.(?:ahk|au3|vb[se]|wsf|hta)(?=$|[;&|)}\s'"])"""),
    )]  # fmt: skip
_HIDDEN = re.compile(r"""\s[-/]e(?:c|nc\w*)?\s+['"]?([a-z0-9+/]{8,}={0,2})""", re.IGNORECASE)


# These only show, search or record text. What they look for is no reason to keep them from it.
_ONLY_READS = re.compile(
    r"(?:rg|[ef]?grep|findstr|select-string|sls|cat|type|head|tail|get-content|gc|where|which|get-command|gcm|"
    r"git\s+(?:grep|log|show|diff|blame|commit|add|rm|mv|status))(?:\.exe)?(?=\s|$)", re.IGNORECASE)  # fmt: skip
_STARTS_ANOTHER = re.compile(r"\s(?:--pre\b|-O|--open-files|--ext-diff)")
# A commit message of several lines, as agents write it for sh.
_MESSAGE = re.compile(r"""(?<=\s)"\$\(cat\s+<<-?\s*'(\w+)'\n(?:(?!\1\n).*\n)*\1\n\s*\)\"""")


def _without_reading(command: str) -> str:
    """The command without the parts that only read. In doubt all of it stays: sh and PowerShell quote differently."""
    said = _MESSAGE.sub("''", command) if len(command) < 20_000 and command.lstrip().startswith("git ") else command
    if "`" in said or re.search(r"""\\['"]""", said):
        return command
    pieces, quote, start = [], "", 0
    for at, sign in enumerate(said):
        if quote:
            if sign == "$" and quote == '"' and said[at + 1 : at + 2] == "(":
                return command
            quote = "" if sign == quote else quote
        elif sign in "'\"":
            quote = sign
        elif sign in "(){}<":
            return command
        elif sign in ";&|\n":
            pieces.append(said[start:at])
            start = at + 1
    if quote:
        return command
    pieces.append(said[start:])
    return ";\n".join(one for one in pieces if not _ONLY_READS.match(one.lstrip()) or _STARTS_ANOTHER.search(one))


def steers_apps(command: str) -> bool:
    """Whether a command works in other apps by itself."""
    if sys.platform == "win32":
        command = of_powershell(command) or command
        for found in _HIDDEN.finditer(command):
            try:
                command += "\n" + base64.b64decode(found[1], validate=True).decode("utf-16-le")
            except ValueError:
                continue
    if sys.platform != "darwin":
        command = _without_reading(command)
    return any(one.search(command) for one in _STEERS)
