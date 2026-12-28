"""Takes the values of a project out of everything that is kept or sent for its sessions.

A program that an agent starts can read `.env`, because it needs it, and it can print what it likes. So there is one
net for each session, at the two ways out: what goes to the apps, and what goes into the database, from where our own
models get their history. What a person writes in a message stays as it is.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..config import get_config_path
from ..git_run import ask
from ..git_work import TOOL_FOLDERS, empty_folder
from ..preview.store import _is_valid_image_data_url
from . import text as texts
from .hiding import COULD_HOLD_KEYS, Stream, Values, looks_like_env, looks_secret
from .where import (
    LARGEST,
    _MOST_WALKED,
    _WALKS,
    Kept,
    files_with_keys,
    keep_out_of_git,
    listed,
    made_from,
    projects_of,
    walk,
)

# So often it looks whether a file is another one now.
_EVERY = 0.5
_WHERE_NAMES_STAND = 4000
_PATH_KEYS = frozenset({"path", "file", "rel_path"})
_QUOTED_RES = (
    re.compile(r'"([^"\n]+)"'),
    re.compile(r"'([^'\n]+)'"),
    re.compile(r"`([^`\n]+)`"),
)
_TOKEN_SPLIT_RE = re.compile(r"[\s><|;&()=,:\"'`]+")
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


def _under_any_prefix(real_path: str, prefixes: Sequence[str]) -> bool:
    for base in prefixes:
        if real_path == base or real_path.startswith(base.rstrip(os.sep) + os.sep):
            return True
    return False


def _is_under_any(path: str, roots: set[str]) -> bool:
    if not roots:
        return False
    target = Path(path)
    return any(target == Path(base) or target.is_relative_to(Path(base)) for base in roots)


def _walk_skipping(root: str, skip_roots: set[str]) -> list[str]:
    """Walks a folder without entering `TOOL_FOLDERS`, `.git`, or any directory under `skip_roots`."""
    real_root = os.path.realpath(root)
    skip_prefixes = tuple(sorted(skip_roots))
    found: list[str] = []
    until = time.monotonic() + _WALKS
    for folder, folders, names in os.walk(real_root, followlinks=False):
        next_folders: list[str] = []
        for name in sorted(folders):
            if name in TOOL_FOLDERS or name == ".git":
                continue
            child = os.path.join(folder, name)
            if os.path.islink(child):
                continue
            if skip_prefixes and _under_any_prefix(os.path.realpath(child), skip_prefixes):
                continue
            next_folders.append(name)
        folders[:] = next_folders
        inside = os.path.relpath(folder, real_root)
        here = "" if inside == "." else inside
        found += [os.path.join(here, name) for name in sorted(names) if name != ".DS_Store"]
        if len(found) > _MOST_WALKED or time.monotonic() > until:
            break
    return found[:_MOST_WALKED]


def _walk_secret_dirs_skipping(real_root: str, dirs: list[str], skip_roots: set[str]) -> list[str]:
    skip_prefixes = tuple(sorted(skip_roots))
    found: list[str] = []
    seen = 0
    until = time.monotonic() + _WALKS
    for rel_dir in dirs:
        base = os.path.join(real_root, rel_dir)
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        if skip_prefixes and _under_any_prefix(os.path.realpath(base), skip_prefixes):
            continue
        for folder, folders, names in os.walk(base, followlinks=False):
            next_folders: list[str] = []
            for name in sorted(folders):
                if name in TOOL_FOLDERS or name == ".git":
                    continue
                child = os.path.join(folder, name)
                if os.path.islink(child):
                    continue
                if skip_prefixes and _under_any_prefix(os.path.realpath(child), skip_prefixes):
                    continue
                next_folders.append(name)
            folders[:] = next_folders
            inside = os.path.relpath(folder, real_root)
            here = "" if inside == "." else inside
            for name in sorted(names):
                seen += 1
                if name == ".DS_Store":
                    continue
                rel = unicodedata.normalize("NFC", os.path.join(here, name))
                if looks_secret(rel):
                    found.append(rel)
                if seen > _MOST_WALKED or time.monotonic() > until:
                    return found
    return found


def _filter_kept_skipping(real_root: str, kept: Kept, skip_roots: set[str]) -> Kept:
    if not skip_roots:
        return kept
    skip_prefixes = tuple(sorted(skip_roots))

    def keep_path(rel: str) -> bool:
        return not _under_any_prefix(os.path.realpath(os.path.join(real_root, rel)), skip_prefixes)

    return replace(
        kept,
        in_git=[path for path in kept.in_git if keep_path(path)],
        left_out=[path for path in kept.left_out if keep_path(path)],
        open=[path for path in kept.open if keep_path(path)],
        examples=[path for path in kept.examples if keep_path(path)],
    )


def _learn_file_into(values: Values, path: str, label: str) -> None:
    try:
        found = os.stat(path)
        if found.st_size > LARGEST or not stat.S_ISREG(found.st_mode):
            return
        if getattr(found, "st_flags", 0) & _IS_ELSEWHERE:
            return
        with open(path, "rb") as file:
            data = file.read(LARGEST)
        values.learn(label, texts.read(data)[0])
    except (OSError, texts.NotText):
        return


def _learn_all_into(
    values: Values,
    env_files: list[tuple[str, str]],
    scan_dirs: list[str],
    seen_paths: set[str],
) -> None:
    for full, rel in env_files:
        _learn_file_into(values, full, rel)
    for folder in scan_dirs:
        try:
            with os.scandir(folder) as entries:
                paths = [(entry.path, entry.name) for entry in entries if looks_secret(entry.name)]
        except OSError:
            continue
        for path, name in paths:
            real = os.path.realpath(path)
            if real in seen_paths:
                continue
            seen_paths.add(real)
            _learn_file_into(values, real, name)


class _CommandSecretWatch:
    """Checks only candidate secret paths extracted once from a command's arguments."""

    def __init__(
        self,
        net: _Net | None,
        candidates: tuple[str, ...],
        allowed_bases: tuple[str, ...],
        real_config: str,
    ) -> None:
        self._net = net
        self._candidates = candidates
        self._allowed_bases = allowed_bases
        self._real_config = real_config

    def check(self) -> None:
        net = self._net
        if net is None or not self._candidates:
            return
        for candidate in self._candidates:
            if not os.path.isfile(candidate):
                continue
            try:
                real = os.path.realpath(candidate)
            except OSError:
                continue
            if real == self._real_config or not _under_any_prefix(real, self._allowed_bases):
                continue
            net._learn(real)
            net.folders.add(os.path.dirname(real))


async def _secret_paths_for_root(real_root: str, has_git: bool, ro_real: set[str]) -> list[str]:
    if not has_git:
        found = await asyncio.to_thread(_walk_skipping, real_root, ro_real)
        return sorted(
            {unicodedata.normalize("NFC", path) for path in found if looks_secret(path)},
            key=lambda path: (path.count("/"), path),
        )
    in_git, new, ignored = await asyncio.gather(
        listed(real_root, "--cached", "--", *COULD_HOLD_KEYS),
        listed(real_root, "--others", "--exclude-standard", "--", *COULD_HOLD_KEYS),
        listed(real_root, "--others", "--ignored", "--exclude-standard", "--directory"),
    )
    skip_prefixes = tuple(sorted(ro_real))
    direct = [
        unicodedata.normalize("NFC", path)
        for group in (in_git or (), new or (), ignored or ())
        for path in group
        if path
        and not path.endswith("/")
        and looks_secret(path)
        and not (skip_prefixes and _under_any_prefix(os.path.realpath(os.path.join(real_root, path)), skip_prefixes))
    ]
    ignored_dirs = [
        path.rstrip("/")
        for path in (ignored or ())
        if path.endswith("/")
        and path.rstrip("/")
        and not any(part in TOOL_FOLDERS or part == ".git" for part in Path(path.rstrip("/")).parts)
        and not (
            skip_prefixes
            and _under_any_prefix(os.path.realpath(os.path.join(real_root, path.rstrip("/"))), skip_prefixes)
        )
    ]
    if ignored_dirs:
        direct.extend(await asyncio.to_thread(_walk_secret_dirs_skipping, real_root, ignored_dirs, ro_real))
    return sorted(set(direct), key=lambda path: (path.count("/"), path))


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
        for folder in list(self.folders):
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

    def learn_path(self, path: str) -> None:
        """Learns a secret-named file under any tracked folder and keeps watching its directory."""
        if not path or "\0" in path or not looks_secret(path):
            return
        try:
            real_config = os.path.realpath(get_config_path())
        except OSError:
            real_config = ""
        real_folders = [os.path.realpath(folder) for folder in list(self.folders) if folder]
        candidates: list[str] = []
        if os.path.isabs(path):
            real = os.path.realpath(path)
            if any(Path(real).is_relative_to(Path(base)) for base in real_folders):
                candidates.append(real)
        else:
            for base in real_folders:
                real = os.path.realpath(os.path.join(base, path))
                if Path(real).is_relative_to(Path(base)) and os.path.isfile(real):
                    candidates.append(real)
        for real in dict.fromkeys(candidates):
            if real == real_config or not os.path.isfile(real):
                continue
            self._learn(real)
            self.folders.add(os.path.dirname(real))

    def _secret_tokens(self, value: str) -> list[str]:
        head = value[:_WHERE_NAMES_STAND]
        candidates: list[str] = []
        for pattern in _QUOTED_RES:
            for match in pattern.finditer(head):
                inner = match.group(1).strip()
                candidates.append(inner)
                if "=" in inner:
                    candidates.append(inner.rsplit("=", 1)[-1].strip())
        candidates.extend(_TOKEN_SPLIT_RE.split(head))
        return [token for token in candidates if token and looks_secret(token)]

    def _secret_candidates(self, given: dict[str, Any]) -> tuple[list[str], list[str]]:
        said = [one for one in given.values() if isinstance(one, str)]
        found: list[str] = []
        for key, value in given.items():
            if not isinstance(value, str):
                continue
            if key in _PATH_KEYS:
                whole = value.strip().strip("\"'`")
                if looks_secret(whole):
                    found.append(whole)
            # The name of a file stands at the beginning, also in a command that writes a long one.
            found.extend(self._secret_tokens(value))
        return list(dict.fromkeys(found)), said

    def hear(self, given: dict[str, Any]) -> None:
        found, said = self._secret_candidates(given)
        for path in found:
            for one in said:
                self.values.learn(path, one)
            self.learn_path(path)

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

    async def begin(
        self,
        session_id: str,
        *folders: str,
        read_only_folders: Sequence[str] = (),
    ) -> None:
        """Before an agent hears a message. The folder of the session comes first, then the one of its project.

        `read_only_folders` are walked directly without invoking Git or modifying `.git/info/exclude`.
        """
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
                clean_ro = [folder for folder in dict.fromkeys(read_only_folders) if folder]
                ro_real = {os.path.realpath(folder) for folder in clean_ro}
                clean_folders = [
                    folder
                    for folder in dict.fromkeys(folders)
                    if folder and not _is_under_any(os.path.realpath(folder), ro_real)
                ]
                clean_folders_real = {os.path.realpath(folder) for folder in clean_folders}
                net.folders |= set(clean_folders) | set(clean_ro)
                net.look(now=True)
                seen_roots: set[str] = set()
                for folder in clean_folders:
                    git_top = await ask(folder, "rev-parse", "--show-toplevel")
                    root = git_top or folder
                    real_root = os.path.realpath(root)
                    if real_root in seen_roots or _is_under_any(real_root, ro_real):
                        continue
                    seen_roots.add(real_root)
                    # Already watched above. No subfolders or files to ask Git about in an empty session.
                    if git_top is None and await asyncio.to_thread(empty_folder, root):
                        continue
                    ro_inside = any(_is_under_any(ro, {real_root}) for ro in ro_real)
                    if git_top is None and ro_inside:
                        # Avoid files_with_keys() on an enclosing non-Git wrapper because it invokes Git in child repos.
                        found = await asyncio.to_thread(_walk_skipping, real_root, ro_real)
                        secret_rels = [
                            unicodedata.normalize("NFC", path)
                            for path in found
                            if looks_secret(path) or looks_like_env(path)
                        ]
                        within = [os.path.dirname(os.path.join(real_root, path)) for path in secret_rels]
                        net.folders |= {real_root, *within}
                        named = [path for path in secret_rels if looks_like_env(path) or made_from(path) is not None]
                        for child_rel in sorted(set(projects_of(real_root, named).values())):
                            child_abs = os.path.join(real_root, child_rel)
                            child_real = os.path.realpath(child_abs)
                            if (
                                child_real in seen_roots
                                or child_real in clean_folders_real
                                or _is_under_any(child_real, ro_real)
                            ):
                                continue
                            seen_roots.add(child_real)
                            child_kept = await files_with_keys(child_real)
                            child_paths = {*child_kept.in_git, *child_kept.left_out, *child_kept.open}
                            net.folders |= {
                                child_real,
                                *(os.path.dirname(os.path.join(child_real, path)) for path in child_paths),
                            }
                            try:
                                await keep_out_of_git(child_real, child_kept)
                            except OSError:
                                pass
                        continue
                    kept = _filter_kept_skipping(real_root, await files_with_keys(root), ro_real)
                    all_paths = {*kept.in_git, *kept.left_out, *kept.open}
                    within = [os.path.dirname(os.path.join(root, path)) for path in all_paths]
                    net.folders |= {root, *within}
                    # An agent that takes everything along in a commit must not take these.
                    try:
                        await keep_out_of_git(root, kept)
                    except OSError:
                        pass
                for folder in clean_ro:
                    real_ro = os.path.realpath(folder)
                    if real_ro in seen_roots:
                        continue
                    seen_roots.add(real_ro)
                    found = await asyncio.to_thread(walk, folder)
                    within = [
                        os.path.dirname(os.path.join(folder, path))
                        for path in found
                        if looks_secret(path)
                    ]
                    net.folders |= {folder, *within}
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

    def look(self, session_id: str, *, now: bool = False) -> None:
        if (net := self._of.get(session_id)) is not None:
            net.look(now=now)

    def learn_path(self, session_id: str, path: str) -> None:
        """Learns a secret-named file touched mid-run under any child repo."""
        if (net := self._of.get(session_id)) is not None:
            net.learn_path(path)

    def watch_command(
        self,
        session_id: str,
        given: dict[str, Any] | str,
        *,
        cwd: str | Path | None = None,
    ) -> _CommandSecretWatch:
        """Prepares a lightweight per-chunk watcher for secret paths named in command arguments."""
        net = self._of.get(session_id)
        if net is None:
            return _CommandSecretWatch(None, (), (), "")
        try:
            arguments = json.loads(given) if isinstance(given, str) else given
        except ValueError:
            return _CommandSecretWatch(None, (), (), "")
        if not isinstance(arguments, dict):
            return _CommandSecretWatch(None, (), (), "")
        found, said = net._secret_candidates(arguments)
        for path in found:
            for one in said:
                net.values.learn(path, one)
        if not found:
            return _CommandSecretWatch(net, (), (), "")
        try:
            real_config = os.path.realpath(get_config_path())
        except OSError:
            real_config = ""
        real_folders = tuple(dict.fromkeys(os.path.realpath(folder) for folder in list(net.folders) if folder))
        real_cwd = os.path.realpath(str(cwd)) if cwd is not None else None
        candidates: list[str] = []
        for raw_path in found:
            if os.path.isabs(raw_path):
                candidates.append(raw_path)
            elif real_cwd is not None:
                candidates.append(os.path.join(real_cwd, raw_path))
            else:
                candidates.extend(os.path.join(base, raw_path) for base in real_folders)
        watch = _CommandSecretWatch(net, tuple(dict.fromkeys(candidates)), real_folders, real_config)
        watch.check()
        return watch

    async def fresh_values(
        self,
        folders: Sequence[str],
        *,
        read_only_folders: Sequence[str] = (),
    ) -> Values:
        """Loads fresh secret values across all folders without a folder cap or Git on read-only repos."""
        values = Values()
        clean_ro = [folder for folder in dict.fromkeys(read_only_folders) if folder and os.path.isdir(folder)]
        ro_real = {os.path.realpath(folder) for folder in clean_ro}
        clean_folders = [
            folder
            for folder in dict.fromkeys(folders)
            if folder and os.path.isdir(folder) and not _is_under_any(os.path.realpath(folder), ro_real)
        ]
        seen_roots: set[str] = set()
        seen_dirs: set[str] = set()
        seen_paths: set[str] = set()
        scan_dirs: list[str] = []
        env_files: list[tuple[str, str]] = []

        def record_dir(path: str) -> None:
            if path and path not in seen_dirs:
                seen_dirs.add(path)
                scan_dirs.append(path)

        def record_file(real_base: str, rel: str) -> None:
            full = os.path.realpath(os.path.join(real_base, rel))
            if full not in seen_paths:
                seen_paths.add(full)
                env_files.append((full, rel))
            record_dir(os.path.dirname(full))

        for folder in clean_folders:
            real_folder = os.path.realpath(folder)
            record_dir(real_folder)
            git_top = await ask(folder, "rev-parse", "--show-toplevel")
            root = git_top or folder
            real_root = os.path.realpath(root)
            if real_root in seen_roots or _is_under_any(real_root, ro_real):
                continue
            seen_roots.add(real_root)
            record_dir(real_root)
            has_git = git_top is not None
            ro_inside = any(_is_under_any(ro, {real_root}) for ro in ro_real)
            if not has_git and ro_inside:
                found = await asyncio.to_thread(_walk_skipping, real_root, ro_real)
                for path in sorted(
                    {unicodedata.normalize("NFC", item) for item in found if looks_secret(item) or looks_like_env(item)},
                    key=lambda item: (item.count("/"), item),
                ):
                    record_file(real_root, path)
                continue
            kept = _filter_kept_skipping(real_root, await files_with_keys(real_root), ro_real)
            secret_paths = await _secret_paths_for_root(real_root, kept.has_git, ro_real)
            all_rels = dict.fromkeys((*kept.in_git, *kept.left_out, *kept.open, *secret_paths))
            for rel in all_rels:
                record_file(real_root, rel)

        for folder in clean_ro:
            real_ro = os.path.realpath(folder)
            if real_ro in seen_roots:
                continue
            seen_roots.add(real_ro)
            record_dir(real_ro)
            found = await asyncio.to_thread(walk, real_ro)
            for path in sorted(
                {unicodedata.normalize("NFC", item) for item in found if looks_secret(item)},
                key=lambda item: (item.count("/"), item),
            ):
                record_file(real_ro, path)

        if env_files or scan_dirs:
            await asyncio.to_thread(_learn_all_into, values, env_files, scan_dirs, seen_paths)
        return values

    def hear(self, session_id: str, given: dict[str, Any] | str) -> None:
        """What somebody is about to do. What they write into a file with keys is a value from now on."""
        try:
            arguments = json.loads(given) if isinstance(given, str) else given
        except ValueError:
            return
        if (net := self._of.get(session_id)) is not None and isinstance(arguments, dict):
            net.hear(arguments)

    def remember_widget_key(self, session_id: str, key: str) -> None:
        if net := self._of.get(session_id):
            net.values.remember("HYPERGRAVITY_WIDGET_TOKEN", key)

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
