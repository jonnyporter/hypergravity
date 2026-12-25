"""Follows a tool call while the model writes it, so that a file can be seen as it grows."""

from __future__ import annotations

import json
import re
import time
from typing import Any

# What a person wants to see of each tool. All of it is text.
_SHOWN = {
    "write_file": ("content",),
    "edit_file": ("old_text", "new_text"),
    "run_command": ("command",),
}
# Several words at once are easier to follow than each one alone, and cheaper to send.
TELL_EVERY = 0.15
_TEXT_BEGINS_RE = re.compile(r'"(\w+)"\s*:\s*"')
# As much of a JSON text as is complete: an escape may be cut in the middle.
_WHOLE_RE = re.compile(r'[^"\\]*(?:\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})[^"\\]*)*')
_HALF_A_PAIR_RE = re.compile(r"\\u[dD][89abAB][0-9a-fA-F]{2}$")


class DraftFollower:
    """Reads the arguments of a tool call as they grow, and says what is new in them."""

    def __init__(self) -> None:
        self._call = -1
        self._begin("")

    def _begin(self, tool: str) -> None:
        self._call += 1
        self._tool, self._path, self._field = tool, "", ""
        self._read = 0
        self._waiting: list[tuple[str, str]] = []
        self._told_at = 0.0

    def feed(self, tool: str, arguments: str) -> list[dict[str, Any]]:
        """`arguments` is all of it so far. Gives events for the clients, but not too many."""
        events: list[dict[str, Any]] = []
        if len(arguments) < self._read or (self._read and tool != self._tool):
            events = self.rest()
            self._begin(tool)
        self._tool = tool
        self._read_on(arguments)
        if self._waiting and time.monotonic() - self._told_at >= TELL_EVERY:
            events += self.rest()
        return events

    def rest(self) -> list[dict[str, Any]]:
        """What was not told yet."""
        waiting, self._waiting = self._waiting, []
        self._told_at = time.monotonic()
        return [
            {
                "type": "tool_draft", "call": self._call, "tool_name": self._tool,
                "path": self._path, "field": name, "text": text,
            }
            for name, text in waiting
        ]

    def _read_on(self, arguments: str) -> None:
        while True:
            if not self._field:
                begins = _TEXT_BEGINS_RE.search(arguments, self._read)
                if begins is None:
                    return
                self._field, self._read = begins.group(1), begins.end()
            whole = _WHOLE_RE.match(arguments, self._read)
            assert whole
            raw, end = whole.group(), whole.end()
            closed = arguments[end : end + 1] == '"'
            if not closed and (half := _HALF_A_PAIR_RE.search(raw)):
                raw, end = raw[: half.start()], self._read + half.start()
            self._read = end
            if raw:
                self._take(json.loads(f'"{raw}"', strict=False))
            if not closed:
                return
            self._field, self._read = "", end + 1

    def _take(self, text: str) -> None:
        # A half of a letter alone could not be sent to anybody.
        text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        if self._field == "path":
            self._path += text
        elif self._field in _SHOWN.get(self._tool, ()):
            if self._waiting and self._waiting[-1][0] == self._field:
                text = self._waiting.pop()[1] + text
            self._waiting.append((self._field, text))
