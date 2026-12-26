"""Takes the values of a project out of everything that is kept or sent for its sessions.

A program that an agent starts can read `.env`, because it needs it, and it can print what it likes. So there is one
net for each session, at the two ways out: what goes to the apps, and what goes into the database, from where our own
models get their history. What a person writes in a message stays as it is.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from typing import Any

from ..git_run import ask
from ..preview.store import _is_valid_image_data_url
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
_MAX_FALLBACK = 64
_FALLBACK_TTL = 60.0


def _text_field(kind: str) -> str:
    return "text" if kind in ("tool_draft", "check_output") else "delta"


_DEFAULT_SOURCE = "default"
_GLOBAL_LOCK = threading.Lock()
_GLOBAL_SOURCES: dict[str, Values] = {}
_GLOBAL_VALUES: Values | None = None
_GLOBAL_SEQ = 0


class _CombinedValues(Values):
    """Presents multiple named `Values` registries as one scrubber without overwriting any source."""

    def __init__(self, sources: tuple[tuple[str, Values], ...], initial_version: int) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._sources = sources
        self._version = initial_version
        self._source_marks: tuple[tuple[str, tuple[int, int]], ...] | None = None
        with self._lock:
            self._refresh_locked()

    def _refresh_locked(self) -> None:
        marks: list[tuple[str, tuple[int, int]]] = []
        snapshots: list[dict[str, str]] = []
        for name, src in self._sources:
            mark, entries = _snapshot_values(src)
            marks.append((name, mark))
            snapshots.append(entries)
        mark_tuple = tuple(marks)
        if mark_tuple == self._source_marks:
            return
        merged: dict[str, str] = {}
        for entries in snapshots:
            for piece, label in entries.items():
                merged.setdefault(piece, label)
        self._names = merged
        self._longest_first = sorted(merged, key=len, reverse=True)
        if self._source_marks is not None:
            self._version += 1
        self._source_marks = mark_tuple

    @property
    def version(self) -> int:
        with self._lock:
            self._refresh_locked()
            return self._version

    def has_entries(self) -> bool:
        with self._lock:
            self._refresh_locked()
            return bool(self._names)

    def snapshot_with_version(self) -> tuple[int, dict[str, str]]:
        with self._lock:
            self._refresh_locked()
            return self._version, dict(self._names)

    def out_of(self, text: str, *, only_whole: bool = False) -> str:
        with self._lock:
            self._refresh_locked()
            return super().out_of(text, only_whole=only_whole)

    def begins_at(self, text: str) -> tuple[int, str]:
        with self._lock:
            self._refresh_locked()
            return super().begins_at(text)


def _rebuild_global_values() -> None:
    global _GLOBAL_VALUES, _GLOBAL_SEQ
    _GLOBAL_SEQ += 1
    if not _GLOBAL_SOURCES:
        _GLOBAL_VALUES = None
    elif len(_GLOBAL_SOURCES) == 1:
        _GLOBAL_VALUES = next(iter(_GLOBAL_SOURCES.values()))
    else:
        _GLOBAL_VALUES = _CombinedValues(tuple(_GLOBAL_SOURCES.items()), _GLOBAL_SEQ)


def set_global_source(name: str, values: Values | None) -> None:
    """Registers or clears one named helper-wide secret source shared by all session nets."""
    if not isinstance(name, str) or not name:
        raise ValueError("Global secret source name cannot be empty.")
    with _GLOBAL_LOCK:
        if values is None:
            _GLOBAL_SOURCES.pop(name, None)
        else:
            _GLOBAL_SOURCES[name] = values
        _rebuild_global_values()


def set_global_values(values: Values | None) -> None:
    """Sets the default helper-wide scrubber shared by all session nets."""
    set_global_source(_DEFAULT_SOURCE, values)


def get_global_values() -> Values | None:
    with _GLOBAL_LOCK:
        return _GLOBAL_VALUES


def combine_values(*sources: Values | None) -> Values | None:
    """Merges one or more `Values` registries so longest matches win across all of them."""
    present = [src for src in sources if src is not None]
    if not present:
        return None
    if len(present) == 1:
        return present[0]
    merged = Values()
    for src in present:
        _, entries = _snapshot_values(src)
        for piece, label in entries.items():
            merged._names.setdefault(piece, label)
    merged._longest_first = sorted(merged._names, key=len, reverse=True)
    return merged


def _has_entries(values: Values) -> bool:
    if hasattr(values, "has_entries"):
        return bool(values.has_entries())
    return bool(values._names)


def _values_mark(values: Values) -> tuple[int, int]:
    version = getattr(values, "version", None)
    return id(values), version if version is not None else len(values._names)


def _snapshot_values(values: Values) -> tuple[tuple[int, int], dict[str, str]]:
    if hasattr(values, "snapshot_with_version"):
        version, entries = values.snapshot_with_version()
        return (id(values), version), entries
    return (id(values), len(values._names)), dict(values._names)


def scrub_image_data_url(values: Values, url: str) -> str:
    """Scrub non-image URLs fully and redact exact known secrets inside valid-header payloads."""
    if not url:
        return url
    if not _is_valid_image_data_url(url):
        return values.out_of(url)
    header, sep, payload = url.partition(",")
    if not sep:
        return values.out_of(url)
    compact = payload.replace("\r", "").replace("\n", "")
    # Match whole known secrets only so partial fragments do not alter real image bytes.
    cleaned = values.out_of(compact, only_whole=True)
    return url if cleaned == compact else f"{header},{cleaned}"


def _scrub_pin_node(values: Values, node: Any) -> Any:
    if isinstance(node, str):
        return values.out_of(node)
    if isinstance(node, list):
        cleaned = [_scrub_pin_node(values, item) for item in node]
        return node if all(a is b for a, b in zip(cleaned, node, strict=True)) else cleaned
    if isinstance(node, dict):
        updated: dict[Any, Any] | None = None
        for k, v in node.items():
            if k == "image_data_url" and isinstance(v, str):
                new_v = scrub_image_data_url(values, v)
            else:
                new_v = _scrub_pin_node(values, v)
            if new_v is not v:
                if updated is None:
                    updated = dict(node)
                updated[k] = new_v
        return node if updated is None else updated
    return node


def _scrub_pins_value(values: Values, raw: Any) -> Any:
    if isinstance(raw, str):
        if not raw:
            return raw
        try:
            parsed = json.loads(raw)
        except ValueError:
            return values.out_of(raw)
        cleaned = _scrub_pin_node(values, parsed)
        return raw if cleaned is parsed else json.dumps(cleaned, ensure_ascii=False)
    if isinstance(raw, (list, dict)):
        return _scrub_pin_node(values, raw)
    return raw


_ATTACHMENT_SCHEMA_KEYS = frozenset({"kind", "title", "source", "text"})


def _scrub_attachments_node(values: Values, node: Any) -> Any:
    if isinstance(node, str):
        return values.out_of(node)
    if isinstance(node, list):
        cleaned = [_scrub_attachments_node(values, item) for item in node]
        return node if all(a is b for a, b in zip(cleaned, node, strict=True)) else cleaned
    if isinstance(node, dict):
        changed = False
        rebuilt: dict[Any, Any] = {}
        for k, v in node.items():
            new_k = (
                values.out_of(k)
                if isinstance(k, str) and k not in _ATTACHMENT_SCHEMA_KEYS
                else k
            )
            new_v = _scrub_attachments_node(values, v)
            if new_k is not k or new_v is not v:
                changed = True
            rebuilt[new_k] = new_v
        return rebuilt if changed else node
    return node


def _scrub_attachments_value(values: Values, raw: Any) -> Any:
    if isinstance(raw, str):
        if not raw:
            return raw
        try:
            parsed = json.loads(raw)
        except ValueError:
            return values.out_of(raw)
        cleaned = _scrub_attachments_node(values, parsed)
        return raw if cleaned is parsed else json.dumps(cleaned, ensure_ascii=False)
    if isinstance(raw, (list, dict)):
        return _scrub_attachments_node(values, raw)
    return raw


def _scrub_pins_container(values: Values, container: dict[str, Any]) -> dict[str, Any]:
    updated: dict[str, Any] | None = None
    for key in ("pins", "pins_json"):
        if key in container:
            old_val = container[key]
            new_val = _scrub_pins_value(values, old_val)
            if new_val is not old_val:
                if updated is None:
                    updated = dict(container)
                updated[key] = new_val
    for key in ("attachments", "attachments_json"):
        if key in container:
            old_val = container[key]
            new_val = _scrub_attachments_value(values, old_val)
            if new_val is not old_val:
                if updated is None:
                    updated = dict(container)
                updated[key] = new_val
    return container if updated is None else updated


def _scrub_event_pins(values: Values, event: dict[str, Any]) -> dict[str, Any]:
    updated = _scrub_pins_container(values, event)
    for nested_key in ("message", "steer"):
        nested = event.get(nested_key)
        if isinstance(nested, dict):
            cleaned_nested = _scrub_pins_container(values, nested)
            if cleaned_nested is not nested:
                if updated is event:
                    updated = dict(event)
                updated[nested_key] = cleaned_nested
    return updated


def _out_of(values: Values, thing: Any, key: str = "") -> Any:
    if key in ("pins", "pins_json"):
        return _scrub_pins_value(values, thing)
    if key in ("attachments", "attachments_json"):
        return _scrub_attachments_value(values, thing)
    if isinstance(thing, str):
        if key == "type" or key.endswith("id") or (clean := values.out_of(thing)) == thing:
            return thing
        if key.endswith("_json"):  # So that it stays one.
            try:
                return json.dumps(_out_of(values, json.loads(thing)), ensure_ascii=False)
            except ValueError:
                pass
        return clean
    if isinstance(thing, dict):
        return {name: _out_of(values, one, name) for name, one in thing.items()}
    return [_out_of(values, one, key) for one in thing] if isinstance(thing, list) else thing


class _Net:
    def __init__(self) -> None:
        self.values = Values()
        self.folders: set[str] = set()
        self._read: dict[str, tuple[int, int, int]] = {}
        self._looked = 0.0
        self._shared_mark: tuple[int, int] | None = None
        self._streams: dict[tuple[str, ...], tuple[Stream, str, dict[str, Any]]] = {}

    def sync(self, shared: Values | None) -> None:
        """Merges helper-wide secrets into this session so longer matches always win across both sets."""
        if shared is None or _values_mark(shared) == self._shared_mark:
            return
        mark, entries = _snapshot_values(shared)
        self._shared_mark = mark
        if not entries:
            return
        before = len(self.values._names)
        for piece, name in entries.items():
            self.values._names.setdefault(piece, name)
        if len(self.values._names) > before:
            self.values._longest_first = sorted(self.values._names, key=len, reverse=True)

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
        return _out_of(self.values, thing, key)

    def events(self, event: dict[str, Any]) -> Iterator[dict[str, Any]]:
        kind = str(event["type"])
        if kind == "tool_draft" and looks_secret(str(event.get("path") or "")):
            return  # The step tells it when it is written, and then the values are known.
        field = _text_field(kind)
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
    def __init__(self, shared: Values | None = None) -> None:
        self._of: dict[str, _Net] = {}
        # Keeps streams for sessions that have not called `begin` yet without changing `knows`.
        self._fallback: OrderedDict[str, tuple[float, _Net]] = OrderedDict()
        self._begin_locks: dict[str, list[Any]] = {}
        self._shared = shared

    def _shared_values(self) -> Values | None:
        return self._shared if self._shared is not None else get_global_values()

    def _prune_fallback(self, now: float) -> None:
        cutoff = now - _FALLBACK_TTL
        while self._fallback:
            oldest_id, (seen_at, _) = next(iter(self._fallback.items()))
            if seen_at >= cutoff and len(self._fallback) <= _MAX_FALLBACK:
                break
            self._fallback.pop(oldest_id)

    async def begin(self, session_id: str, *folders: str) -> None:
        """Before an agent hears a message. The folder of the session comes first, then the one of its project."""
        entry = self._begin_locks.get(session_id)
        if entry is None:
            entry = [asyncio.Lock(), 0, False]
            self._begin_locks[session_id] = entry
        entry[1] += 1
        try:
            async with entry[0]:
                # Keep the net out of `self._of` until scanning completes so `knows()` never lies mid-flight.
                existing = self._of.get(session_id)
                net = _Net() if existing is None else existing
                net.sync(self._shared_values())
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
                if entry[2]:
                    return
                if existing is None:
                    if (prior := self._fallback.pop(session_id, None)) is not None:
                        for stream_key, (stream, field, last) in prior[1]._streams.items():
                            # Adopted streams must read from the session's live map to see `.env` and later global secrets.
                            stream._values = net.values
                            net._streams[stream_key] = (stream, field, last)
                    self._of[session_id] = net
        finally:
            entry[1] -= 1
            if entry[1] == 0 and self._begin_locks.get(session_id) is entry:
                del self._begin_locks[session_id]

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
        if not thing:
            return thing
        net, shared = self._of.get(session_id), self._shared_values()
        if net is None:
            if shared is None or not _has_entries(shared):
                return thing
            return _out_of(shared, thing, key)
        net.look()
        net.sync(shared)
        return net.out_of(thing, key)

    def out_of_image_data_url(self, session_id: str, url: str) -> str:
        """Scrub a pin crop data URL against session and shared secret values."""
        if not url:
            return url
        net, shared = self._of.get(session_id), self._shared_values()
        if net is None:
            if shared is None or not _has_entries(shared):
                return url
            return scrub_image_data_url(shared, url)
        net.look()
        net.sync(shared)
        return scrub_image_data_url(net.values, url)

    def events(self, session_id: str, event: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """What the apps hear instead. The end of a text may wait for the next piece, when a value could begin there."""
        net, message = self._of.get(session_id), event.get("message")
        asked = message.get("asked") if isinstance(message, dict) else None
        is_handover = isinstance(asked, dict) and asked.get("do") == "hand_over"
        is_from_a_person = (
            isinstance(message, dict) and message.get("role") == "user" and not is_handover
        )
        shared = self._shared_values()
        if is_from_a_person or "steer" in str(event["type"]):
            # User and steer prose stays untouched, but pin and attachment metadata are always scrubbed.
            if net is not None:
                net.look()
                net.sync(shared)
                yield _scrub_event_pins(net.values, event)
            elif shared is not None and _has_entries(shared):
                yield _scrub_event_pins(shared, event)
            else:
                yield event
            return
        if net is None:
            if shared is None or not _has_entries(shared):
                yield event
                return
            now = time.monotonic()
            self._prune_fallback(now)
            entry = self._fallback.get(session_id)
            if entry is None:
                if not isinstance(event.get(_text_field(str(event["type"]))), str):
                    yield _out_of(shared, event)
                    return
                fallback = _Net()
            else:
                fallback = entry[1]
            fallback.sync(shared)
            yield from fallback.events(event)
            if fallback._streams:
                self._fallback[session_id] = (now, fallback)
                self._fallback.move_to_end(session_id)
                self._prune_fallback(now)
            else:
                self._fallback.pop(session_id, None)
            return
        net.look()
        net.sync(shared)
        yield from net.events(event)

    def forget(self, session_id: str) -> None:
        if (entry := self._begin_locks.pop(session_id, None)) is not None:
            entry[2] = True
        self._of.pop(session_id, None)
        self._fallback.pop(session_id, None)
