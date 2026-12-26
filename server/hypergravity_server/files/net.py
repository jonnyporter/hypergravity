"""Takes the values of a project out of everything that is kept or sent for its sessions.

A program that an agent starts can read `.env`, because it needs it, and it can print what it likes. So there is one
net for each session, at the two ways out: what goes to the apps, and what goes into the database, from where our own
models get their history. What a person writes in a message stays as it is.
"""

from __future__ import annotations

import json
import os
import stat
import time
from collections.abc import Iterator
from typing import Any

from ..git_run import ask
from . import text as texts
from .hiding import Stream, Values, looks_secret
from .where import LARGEST, files_with_keys, keep_out_of_git

# So often it looks whether a file is another one now.
_EVERY = 0.5
_MOST_FOLDERS = 40
_WHERE_NAMES_STAND = 4000
# A file that is only in the cloud. Reading it would load it.
_IS_ELSEWHERE = 0x40000000
# After these there is no more of the text that came before.
_ENDS_A_TEXT = {"tool_call_started", "status", "content_delta", "reasoning_delta", "tool_draft"}


class _Net:
    def __init__(self) -> None:
        self.values = Values()
        self.folders: set[str] = set()
        self._read: dict[str, tuple[int, int, int]] = {}
        self._looked = 0.0
        self._streams: dict[tuple[str, ...], tuple[Stream, str, dict[str, Any]]] = {}

    def look(self, *, now: bool = False) -> None:
        if not now and time.monotonic() - self._looked < _EVERY:
            return
        self._looked = time.monotonic()
        for folder in self.folders:
            try:
                paths = [entry.path for entry in os.scandir(folder) if looks_secret(entry.name)]
            except OSError:
                continue
            for path in paths:
                self._learn(path)

    def _learn(self, path: str) -> None:
        try:
            found = os.stat(path)
            mark = (found.st_mtime_ns, found.st_size, found.st_ino)
            if self._read.get(path) == mark or found.st_size > LARGEST or not stat.S_ISREG(found.st_mode):
                return
            if found.st_flags & _IS_ELSEWHERE:
                return
            with open(path, "rb") as file:
                data = file.read(LARGEST)
            self._read[path] = mark
            self.values.learn(path, texts.read(data)[0])
        except (OSError, texts.NotText):
            return  # Nothing that a program would print as a text.

    def hear(self, given: dict[str, Any]) -> None:
        said = [one for one in given.values() if isinstance(one, str)]
        # The name of a file stands at the beginning, also in a command that writes a long one.
        words = (word.strip("\"'`") for one in said for word in one[:_WHERE_NAMES_STAND].split())
        if path := next((word for word in words if looks_secret(word)), None):
            for one in said:
                self.values.learn(path, one)

    def out_of(self, thing: Any, key: str = "") -> Any:
        if isinstance(thing, str):
            if key == "type" or key.endswith("id") or (clean := self.values.out_of(thing)) == thing:
                return thing
            if key.endswith("_json"):  # So that it stays one.
                try:
                    return json.dumps(self.out_of(json.loads(thing)), ensure_ascii=False)
                except ValueError:
                    pass
            return clean
        if isinstance(thing, dict):
            return {name: self.out_of(one, name) for name, one in thing.items()}
        return [self.out_of(one, key) for one in thing] if isinstance(thing, list) else thing

    def events(self, event: dict[str, Any]) -> Iterator[dict[str, Any]]:
        kind = str(event["type"])
        if kind == "tool_draft" and looks_secret(str(event.get("path") or "")):
            return  # The step tells it when it is written, and then the values are known.
        field = "text" if kind in ("tool_draft", "check_output") else "delta"
        key = (kind, *(str(event.get(name)) for name in ("message_id", "tool_call_id", "call", "field", "check")))
        done = event["tool_call"]["id"] if kind == "tool_call_updated" else ""
        for other in [other for other in self._streams if other != key]:
            is_output = other[0] in ("tool_output_delta", "check_output")
            is_over = other[2] == done if is_output else kind in _ENDS_A_TEXT
            if is_over or kind == "turn_completed":
                stream, its_field, last = self._streams.pop(other)
                if rest := stream.rest():
                    yield {**last, its_field: rest}
        if not isinstance(event.get(field), str):
            yield self.out_of(event)
            return
        stream = self._streams[key][0] if key in self._streams else Stream(self.values)
        self._streams[key] = (stream, field, event)
        if said := stream.next(event[field]):
            yield {**event, field: said}


class Nets:
    def __init__(self) -> None:
        self._of: dict[str, _Net] = {}

    async def begin(self, session_id: str, *folders: str) -> None:
        """Before an agent hears a message. The folder of the session comes first, then the one of its project."""
        net = self._of.setdefault(session_id, _Net())
        net.folders |= set(folders)
        net.look(now=True)
        for folder in folders:
            root = await ask(folder, "rev-parse", "--show-toplevel") or folder
            kept = await files_with_keys(root)
            within = [os.path.dirname(os.path.join(root, path)) for path in kept.paths]
            net.folders |= {root, *within[:_MOST_FOLDERS]}
            # An agent that takes everything along in a commit must not take these.
            await keep_out_of_git(root, kept)
        net.look(now=True)

    def hear(self, session_id: str, given: dict[str, Any] | str) -> None:
        """What somebody is about to do. What they write into a file with keys is a value from now on."""
        try:
            arguments = json.loads(given) if isinstance(given, str) else given
        except ValueError:
            return
        if (net := self._of.get(session_id)) is not None and isinstance(arguments, dict):
            net.hear(arguments)

    def knows(self, session_id: str) -> bool:
        return session_id in self._of

    def out_of(self, session_id: str, thing: Any, key: str = "") -> Any:
        """The same text, list or dictionary without the values. What is in `…_json` stays readable."""
        net = self._of.get(session_id)
        if net is None or not thing:
            return thing
        net.look()
        return net.out_of(thing, key)

    def events(self, session_id: str, event: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """What the apps hear instead. The end of a text may wait for the next piece, when a value could begin there."""
        net, message = self._of.get(session_id), event.get("message")
        is_from_a_person = isinstance(message, dict) and message.get("role") == "user"
        if net is None or is_from_a_person or "steer" in str(event["type"]):
            yield event
            return
        net.look()
        yield from net.events(event)

    def forget(self, session_id: str) -> None:
        self._of.pop(session_id, None)
