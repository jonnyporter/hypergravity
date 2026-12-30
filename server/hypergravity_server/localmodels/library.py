"""Keeps what is known about the models on this Mac: what was found, their names, and settings.

Everything is in one file, `models.json`, beside the configuration. It can be deleted at any time:
the next look finds the models again. Only names that old sessions use would be lost.
"""

from __future__ import annotations

import json
import re
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import _write_private_file
from . import drives, families, helpers, perigee_hip, words
from .find import (
    CHAT,
    DRIVE_MISSING,
    DRIVE_SILENT,
    GONE,
    NO_ACCESS,
    THERE,
    Found,
    Notes,
    Place,
    drive_of,
    find_models,
    hub_repo,
    known_places,
    read_json,
    state_of,
)

from .process import Helper

_FILE = "models.json"
# Raise it when `Found` changes, so that everything is read again.
_FORM = 10
# So many drives may hang at once before a look gives up.
_MOST_SILENT = 5
DEFAULTS: dict[str, Any] = {
    "default_context_length": 0,
    "idle_minutes": 15,
    "folder": "",
    "keep_read_gb": 8,
    "run_with": "own",
    "use_helper_models": False,
}
_TIDY_RE = re.compile(
    r"(?:^|[-_. ])(?:mlx|gguf|safetensors|\d+(?:\.\d+)?-?bits?|int[48]|oq\d\w*|"
    r"(?:ud-)?i?q\d_\w+|bf16|f16|fp16|nvfp4|mxfp4|awq|gptq|dwq|imat|i1)(?=$|[-_. ])",
    re.IGNORECASE,
)


@dataclass
class Entry:
    """A model in the list."""

    id: str
    found: Found
    title: str = ""
    # Other names it answers to: how LM Studio and old sessions call it.
    names: list[str] = field(default_factory=list)
    # Why it can't be used, where that is so. Besides those of `Found` there are "unknown",
    # "needs_macos", "no_engine", "drive_missing", "drive_silent" and "no_access".
    why: str = ""
    # The oldest macOS that its engine runs on.
    macos: str = ""

    @property
    def line(self) -> str:
        """Why it can't be used, in words."""
        return {
            "": "",
            "incomplete": words.INCOMPLETE,
            "no_words": words.NO_TEMPLATE,
            "foreign": words.FOREIGN,
            "unknown": words.UNSUPPORTED,
            "needs_macos": words.needs_newer_macos(self.macos),
            "no_engine": words.ENGINE_MISSING,
            "no_access": words.NO_ACCESS,
            "drive_missing": words.drive_missing(drive_of(self.found.path)),
            "drive_silent": words.drive_silent(drives.name_of(self.found.path)),
        }.get(self.why, words.UNSUPPORTED)


@dataclass(frozen=True)
class Engines:
    """What this copy of the helper can run. An empty text means it is there."""

    llama: str = ""
    mlx: str = ""
    mlx_families: frozenset[str] = frozenset()
    mlx_macos: str = "15.0"
    perigee_hip: str = "no_engine"


def tidy(name: str) -> str:
    """"muse-glimmer-1.5-30B-MLX-4bit" is "Muse Glimmer 1.5 30B" for people."""
    name = families.shown(name.rsplit("/", 1)[-1]).removesuffix(".gguf")
    while (shorter := _TIDY_RE.sub("", name)) != name and shorter.strip("-_. "):
        name = shorter
    parts = [p for p in re.split(r"[-_ ]+", name) if p]
    return " ".join(p[0].upper() + p[1:] if p.islower() and p.isalpha() else p for p in parts)


def lm_studio_names(home: Path) -> dict[str, tuple[str, list[str], str]]:
    """How LM Studio calls its models: file or folder -> (name, other names, name for people).

    From the list it keeps on the disk. Asking its command line tool would start the app.
    """
    index = read_json(home / ".lmstudio/.internal/model-index-cache.json").get("models")
    known: dict[str, tuple[str, list[str], str]] = {}

    def keep(path: str, value: tuple[str, list[str], str]) -> None:
        # Some of its entries only point to the files of another one. Both names count.
        if path in known:
            name, also, title = known[path]
            value = (name, [*also, value[0], *value[1]], title)
        known[path] = value

    listed = [m for m in index if isinstance(m, dict)] if isinstance(index, list) else []
    listed.sort(key=lambda m: m.get("sourceDirectoryType") == "hub")
    for model in listed:
        if not isinstance(model.get("defaultIdentifier"), str):
            continue
        also = model.get("autoIdentifiers")
        value = (
            model["defaultIdentifier"],
            [n for n in also if isinstance(n, str)] if isinstance(also, list) else [],
            families.shown(str(model.get("displayName") or "")),
        )
        folder = model.get("concreteModelDirAbsolutePath")
        if str(model.get("format", "")).lower() == "gguf":
            for file in model.get("selfFiles") or []:
                if isinstance(file, dict) and isinstance(file.get("absPath"), str):
                    keep(file["absPath"], value)
        elif isinstance(folder, str):
            keep(folder.rstrip("/"), value)
    return known


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


class Library:
    def __init__(
        self,
        folder: Path,
        *,
        home: Path | None = None,
        env: dict[str, str] | None = None,
        engines: Engines | None = None,
        use_spotlight: bool = True,
    ) -> None:
        self.folder = folder
        self.home = home or Path.home()
        self.env = env
        self.engines = engines or Engines()
        self.use_spotlight = use_spotlight
        self.looked_at: float | None = None
        self.is_stale = False
        self.own_folder = folder / "models"
        self._lock = threading.RLock()
        self._entries: list[Entry] = []
        self._helpers: list[Found] = []
        self._places: list[Place] = []
        self._read()

    # --- The file ---

    def _read(self) -> None:
        data = read_json(self.folder / _FILE)
        same = data.get("form") == _FORM
        settings = data.get("settings")
        chosen = settings if isinstance(settings, dict) else {}
        self._settings = {**DEFAULTS, **{k: v for k, v in chosen.items() if k in DEFAULTS}}
        length = self._settings["default_context_length"]
        if type(length) is not int or not (length == 0 or 1024 <= length <= 1048576):
            self._settings["default_context_length"] = 0
        added = data.get("places")
        self._added = [p for p in added if isinstance(p, str)] if isinstance(added, list) else []
        self._notes = Notes()
        stored = data.get("models")
        missing_efforts = False
        for item in stored if isinstance(stored, list) else []:
            try:
                raw_found = item["found"]
                if isinstance(raw_found, dict) and "efforts" not in raw_found:
                    missing_efforts = True
                found = Found.from_dict(raw_found)
                entry = Entry(item["id"], found, item.get("title", ""), list(item["names"]))
            except (KeyError, TypeError):
                continue
            entry.why = DRIVE_MISSING if drive_of(found.path) else self._why(found)
            entry.macos = self.engines.mlx_macos
            self._entries.append(entry)
        self.is_stale = bool(self._entries) and (not same or missing_efforts)
        if not same:
            return
        notes = data.get("notes")
        for path, note in notes.items() if isinstance(notes, dict) else []:
            try:
                mark, raw = note
                if raw is not None and (not isinstance(raw, dict) or "efforts" not in raw):
                    self.is_stale = True
                    continue
                self._notes.known[path] = (mark, Found.from_dict(raw) if raw else None)
            except (ValueError, TypeError):
                continue
        self._helpers = [f for _, f in self._notes.known.values() if f and helpers.is_one(f)]

    def _save(self) -> None:
        data = {
            "form": _FORM,
            "settings": self._settings,
            "places": self._added,
            "models": [
                {"id": e.id, "title": e.title, "names": e.names, "found": e.found.as_dict()}
                for e in self._entries
            ],
            "notes": {
                path: [mark, found.as_dict() if found else None]
                for path, (mark, found) in self._notes.known.items()
            },
        }
        self.folder.mkdir(parents=True, exist_ok=True)
        _write_private_file(self.folder / _FILE, json.dumps(data) + "\n")

    # --- Settings and places ---

    @property
    def settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def change_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._settings.update({k: v for k, v in changes.items() if k in DEFAULTS})
            self._save()
            return dict(self._settings)

    def add_place(self, folder: Path) -> None:
        with self._lock:
            if str(folder) not in self._added:
                self._added.append(str(folder))
                self._save()

    def forget_place(self, folder: str) -> bool:
        with self._lock:
            if folder not in self._added:
                return False
            self._added.remove(folder)
            self._entries = [
                e for e in self._entries
                if e.found.owners or not Path(e.found.path).is_relative_to(folder)
            ]
            self._save()
            return True

    def places(self) -> list[Place]:
        with self._lock:
            return list(self._places)

    def _all_places(self) -> list[Place]:
        places = known_places(self.home, self.env)
        if (state := state_of(self.own_folder)) != GONE:
            places.append(Place(words.OWN_PLACE, self.own_folder, "own", state))
        with self._lock:
            added = [*self._added, str(self._settings["folder"] or "")]
        for folder in added:
            path = Path(folder)
            if folder and all(path != p.folder for p in places):
                state = state_of(path)
                if state != GONE:
                    places.append(Place(path.name, path, "added", state))
        return places

    def folder_for_new(self) -> Path:
        """Where new models go: where the person keeps theirs already, so that both apps see them."""
        with self._lock:
            chosen, places = str(self._settings["folder"] or ""), list(self._places)
        if chosen:
            return Path(chosen)
        for place in places or self._all_places():
            if place.name == "LM Studio" and place.state in (THERE, DRIVE_MISSING, DRIVE_SILENT):
                return place.folder
        return self.own_folder

    # --- Models ---

    def entries(self) -> list[Entry]:
        with self._lock:
            return list(self._entries)

    def look(self) -> list[Entry]:
        """Looks for models. Takes a second or two the first time, and a third of one later. A drive
        that hangs is left out as soon as that is known."""
        for _ in range(_MOST_SILENT):
            with suppress(drives.DriveSilent):
                return list(drives.watch(self._look))
        return self.entries()

    def _look(self) -> list[Entry]:
        # Nobody else has to wait for a drive: the lock is free while one is asked.
        with self._lock:
            before = list(self._entries)
            notes = Notes(dict(self._notes.known))
        places = self._all_places()
        found = find_models(places, notes=notes, use_spotlight=self.use_spotlight)
        named = lm_studio_names(self.home)
        # A look that was left behind ends here, and changes nothing.
        drives.at("/")
        with self._lock:
            entries = self._named([m for m in found if m.job == CHAT], before, named)
            entries += _still_known(before, entries, places)
            seen = {m.path for m in found} | {e.found.path for e in entries}
            self._notes = notes
            # What is gone for good is forgotten, what is on a missing drive is not.
            self._notes.known = {
                p: n for p, n in notes.known.items() if p in seen or drive_of(p) or drives.silent(p)
            }
            for entry in entries:
                entry.why, entry.macos = entry.why or self._why(entry.found), self.engines.mlx_macos
            entries.sort(key=lambda e: (e.title.lower(), e.id))
            self._entries, self._places = entries, places
            self._helpers = [m for m in found if helpers.is_one(m)]
            self.looked_at = time.monotonic()
            self.is_stale = False
            self._save()
            return list(entries)

    def helper_for(self, found: Found, repo: str = "") -> Helper | None:
        """What guesses ahead for this model and can be used now."""
        with self._lock:
            known = list(self._helpers)
        return helpers.for_model(found, [h for h in known if drives.is_there(h.path)], repo)

    def _why(self, found: Found) -> str:
        if found.why:
            return found.why
        if found.form == "gguf":
            if not self.engines.perigee_hip and perigee_hip.supports_model(found):
                return ""
            if self.engines.llama:
                return self.engines.llama
            return "" if found.family in families.LLAMA_FAMILIES else "unknown"
        if self.engines.mlx:
            return self.engines.mlx
        return "" if found.family in self.engines.mlx_families else "unknown"

    def _named(
        self,
        found: list[Found],
        before: list[Entry],
        named: dict[str, tuple[str, list[str], str]],
    ) -> list[Entry]:
        by_path = {e.found.path: e for e in before}
        now = {m.path for m in found}
        # A folder that was moved keeps the name its model had.
        moved = {
            (Path(e.found.path).name, e.found.size): e
            for e in before if e.found.path not in now and not drive_of(e.found.path)
        }
        entries: list[Entry] = []
        taken: set[str] = set()
        for model in found:
            old = by_path.get(model.path) or moved.get((Path(model.path).name, model.size))
            name, also, title = named.get(model.path, ("", [], ""))
            entry = Entry(id=old.id if old else "", found=model, title=title or tidy(model.name))
            if old and old.id in taken:
                entry.id = ""
            entry.names = [n for n in dict.fromkeys([name, *also, *(old.names if old else [])]) if n]
            entries.append(entry)
            if entry.id:
                taken.add(entry.id)
        for entry in entries:
            if entry.id:
                continue
            model = entry.found
            short = Path(model.path).name.removesuffix(".gguf").lower()
            if ":" in model.name or hub_repo(Path(model.path)):
                short = model.name.lower()
            wishes = [entry.names[0]] if entry.names else []
            wishes += [short, f"{model.publisher.lower()}/{short}" if model.publisher else short]
            wishes += [f"{short}-{i}" for i in range(2, 100)]
            entry.id = next(w for w in wishes if w and w not in taken)
            taken.add(entry.id)
        return entries

    def get(self, name: str) -> Entry | None:
        """The model with this name, also when it is one from LM Studio or an old session."""
        name = name.strip()
        if not name:
            return None
        with self._lock:
            entries = list(self._entries)
        for entry in entries:
            if entry.id == name:
                return entry
        for entry in entries:
            if name in entry.names:
                return entry
        # LM Studio adds ":2" to a second copy in memory.
        base = re.sub(r":\d+$", "", name)
        if base != name:
            return self.get(base)
        plain = _plain(name.rsplit("/", 1)[-1])
        alike = [
            e for e in entries
            if plain and plain in {_plain(n.rsplit("/", 1)[-1]) for n in (e.id, *e.names)}
        ]
        return alike[0] if len(alike) == 1 else None


def _still_known(before: list[Entry], now: list[Entry], places: list[Place]) -> list[Entry]:
    """Models that were there before and can't be reached now, for a reason that may pass."""
    here = {e.found.path for e in now}
    ids = {e.id for e in now}
    kept: list[Entry] = []
    for entry in before:
        path = Path(entry.found.path)
        if entry.found.path in here or entry.id in ids:
            continue
        if drive_of(path):
            entry.why = DRIVE_MISSING
        elif drives.silent(path):
            entry.why = DRIVE_SILENT
        elif any(p.state == NO_ACCESS and path.is_relative_to(p.folder) for p in places):
            entry.why = NO_ACCESS
        else:
            continue
        kept.append(entry)
    return kept
