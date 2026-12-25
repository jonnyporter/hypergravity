"""Finds the models that are on this Mac already, wherever another app or the person put them.

Nothing is moved, copied or changed, and no disk is searched through. Apps for local models keep
them in known folders. Spotlight knows the rest. Of each file only the beginning is read.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .gguf import NotGguf, read_header

_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
_SMALL_FILE = 4 * 1024 * 1024


@dataclass(frozen=True)
class Place:
    """A folder with models, and the app that it belongs to."""

    owner: str
    folder: Path


@dataclass
class Found:
    path: Path
    form: str  # "gguf" or "mlx"
    owners: list[str]
    size: int
    family: str = ""
    name: str = ""
    context: int = 0
    bits: float = 0
    sees_pictures: bool = False
    uses_tools: bool = False
    # What it is, where it is no chat model: "embedding", "adapter", "pictures", "other".
    other: str = ""
    # Files that are missing. A download that was stopped looks like that.
    missing: int = 0
    helper_files: list[Path] = field(default_factory=list)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > _SMALL_FILE:
            return {}
        data = json.loads(path.read_text("utf-8", "replace"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def known_places(home: Path | None = None, env: dict[str, str] | None = None) -> list[Place]:
    """Where the usual apps keep their models. Only folders that are there."""
    home = home or Path.home()
    env = dict(os.environ) if env is None else env
    support = home / "Library/Application Support"
    chosen = _read_json(home / ".lmstudio/settings.json").get("downloadsFolder")
    hub = env.get("HF_HUB_CACHE") or (
        f"{env['HF_HOME']}/hub" if env.get("HF_HOME") else str(home / ".cache/huggingface/hub")
    )
    listed = [
        ("LM Studio", chosen if isinstance(chosen, str) else ""),
        ("LM Studio", home / ".lmstudio/models"),
        ("LM Studio", home / ".cache/lm-studio/models"),
        ("Hugging Face", hub),
        ("Ollama", env.get("OLLAMA_MODELS") or home / ".ollama/models"),
        ("llama.cpp", env.get("LLAMA_CACHE") or home / "Library/Caches/llama.cpp"),
        ("Jan", support / "Jan/data/llamacpp/models"),
        ("GPT4All", support / "nomic.ai/GPT4All"),
        ("Msty", support / "Msty/models"),
    ]
    places: list[Place] = []
    for owner, folder in listed:
        if not str(folder):
            continue
        path = Path(folder).expanduser()
        if path.is_dir() and all(path != p.folder for p in places):
            places.append(Place(owner, path))
    return places


def ask_spotlight(pattern: str, limit: float = 8) -> list[Path]:
    """Files by name, from the index that macOS keeps anyway."""
    try:
        out = subprocess.run(
            ["/usr/bin/mdfind", "-0", f'kMDItemFSName == "{pattern}"cd'],
            capture_output=True, timeout=limit, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [Path(os.fsdecode(p)) for p in out.split(b"\0") if p]


def _files_below(folder: Path, deep: int = 6) -> Iterator[Path]:
    """Files in a folder and in the folders below it, without following links to folders."""
    stack = [(folder, 0)]
    while stack:
        here, level = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if level < deep and entry.name not in (".git", "blobs", ".locks"):
                    stack.append((Path(entry.path), level + 1))
            else:
                yield Path(entry.path)


def _ollama_files(folder: Path) -> Iterator[tuple[str, Path, list[Path]]]:
    """Ollama keeps its files under their checksums. The names are in small lists beside them."""
    lists = folder / "manifests"
    for listing in _files_below(lists):
        weights: Path | None = None
        helpers: list[Path] = []
        for layer in _read_json(listing).get("layers") or []:
            kind, digest = str(layer.get("mediaType", "")), str(layer.get("digest", ""))
            blob = folder / "blobs" / digest.replace(":", "-")
            if kind.endswith("image.model"):
                weights = blob
            elif kind.endswith("image.projector"):
                helpers.append(blob)
        if weights is not None:
            yield f"{listing.parent.name}:{listing.name}", weights, helpers


def _template_uses_tools(template: str) -> bool:
    return "tools" in template


def describe_gguf(path: Path) -> Found | None:
    try:
        keys = read_header(path)
        size = path.stat().st_size
    except (NotGguf, OSError):
        return None
    family = str(keys.get("general.architecture", ""))
    found = Found(path=path, form="gguf", owners=[], size=size, family=family)
    found.name = str(keys.get("general.name") or path.stem)
    found.context = int(keys.get(f"{family}.context_length") or 0)
    template = keys.get("tokenizer.chat_template")
    found.uses_tools = isinstance(template, str) and _template_uses_tools(template)
    if family in ("clip", "mmproj") or keys.get("general.type") == "mmproj":
        found.other = "pictures"
    elif keys.get("general.type") == "adapter":
        found.other = "adapter"
    elif f"{family}.pooling_type" in keys or "bert" in family:
        found.other = "embedding"
    return found


def describe_folder(folder: Path) -> Found | None:
    """A model as a folder with a description and files with weights, the way MLX reads it."""
    config = _read_json(folder / "config.json")
    if not config:
        return None
    try:
        weights = [f for f in folder.iterdir() if f.name.endswith(".safetensors")]
        size = sum(f.stat().st_size for f in weights)
    except OSError:
        return None
    if not weights:
        return None
    inner = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}
    family = str(config.get("model_type") or inner.get("model_type") or "")
    found = Found(path=folder, form="mlx", owners=[], size=size, family=family, name=folder.name)
    found.context = int(
        inner.get("max_position_embeddings") or config.get("max_position_embeddings") or 0
    )
    quant = config.get("quantization")
    foreign = config.get("quantization_config") or {}
    if isinstance(quant, dict):
        found.bits = float(quant.get("bits") or 0)
    elif isinstance(foreign, dict) and foreign.get("quant_method"):
        # Made for graphics cards from NVIDIA.
        found.other = "other"
    found.sees_pictures = isinstance(config.get("vision_config"), dict)
    index = _read_json(folder / "model.safetensors.index.json").get("weight_map")
    if isinstance(index, dict):
        there = {f.name for f in weights}
        found.missing = len({str(n) for n in index.values()} - there)
    template = ""
    for name in ("chat_template.jinja", "chat_template.json", "tokenizer_config.json"):
        try:
            template += (folder / name).read_text("utf-8", "replace")[:_SMALL_FILE]
        except OSError:
            continue
    found.uses_tools = _template_uses_tools(template)
    if not template:
        found.other = found.other or "other"
    return found


def _first_shards(files: Iterable[Path]) -> dict[Path, list[Path]]:
    """Large models come in several files. Only the first one describes the model."""
    groups: dict[Path, list[Path]] = {}
    for file in files:
        match = _SHARD_RE.search(file.name)
        first = file if not match else file.with_name(
            f"{file.name[: match.start()]}-00001-of-{match.group(2)}.gguf"
        )
        groups.setdefault(first, []).append(file)
    return groups


def find_models(
    places: list[Place] | None = None, more: Iterable[Path] = (), use_spotlight: bool = True
) -> list[Found]:
    places = known_places() if places is None else places
    single: dict[Path, tuple[list[str], str, list[Path]]] = {}
    folders: dict[Path, list[str]] = {}

    def owner_of(path: Path) -> str:
        return next((p.owner for p in places if path.is_relative_to(p.folder)), "")

    def add_file(path: Path, owner: str, name: str = "", helpers: list[Path] | None = None) -> None:
        owners, _, _ = single.setdefault(path, ([], name, helpers or []))
        if owner and owner not in owners:
            owners.append(owner)

    def add(path: Path, owner: str) -> None:
        if path.name.lower().endswith(".gguf"):
            add_file(path, owner)
        elif path.name.endswith(".safetensors"):
            owners = folders.setdefault(path.parent, [])
            if owner and owner not in owners:
                owners.append(owner)

    for place in places:
        if place.owner == "Ollama":
            for name, weights, helpers in _ollama_files(place.folder):
                add_file(weights, place.owner, name, helpers)
            continue
        for file in _files_below(place.folder):
            add(file, place.owner)
    for folder in more:
        for file in _files_below(folder):
            add(file, "")
    if use_spotlight:
        for pattern in ("*.gguf", "*.safetensors"):
            for file in ask_spotlight(pattern):
                if "/.Trash" not in str(file) and "/Backups.backupdb/" not in str(file):
                    add(file, owner_of(file))

    models: dict[tuple[int, int], Found] = {}

    def keep(found: Found, owners: list[str]) -> None:
        # One file can be reached in two ways, through a link for example.
        probe = found.path if found.form == "gguf" else found.path / "config.json"
        try:
            stat = probe.stat()
        except OSError:
            return
        known = models.setdefault((stat.st_dev, stat.st_ino), found)
        known.owners += [o for o in owners if o not in known.owners]

    for first, files in _first_shards(single).items():
        if not first.exists() or not (found := describe_gguf(first)):
            continue
        owners, name, helpers = single.get(first, ([], "", []))
        found.name = name or found.name
        found.helper_files = helpers
        match = _SHARD_RE.search(first.name)
        if match:
            found.missing = max(0, int(match.group(2)) - len(files))
            found.size = sum(f.stat().st_size for f in files if f.exists())
        keep(found, owners)
    for folder, owners in folders.items():
        if found := describe_folder(folder):
            keep(found, owners)

    # The part of a model that sees pictures is a file of its own, next to the model.
    eyes = {m.path.parent: m for m in models.values() if m.other == "pictures"}
    listed = [m for m in models.values() if m.other != "pictures"]
    for model in listed:
        if model.form == "gguf" and (eye := eyes.get(model.path.parent)):
            model.helper_files.append(eye.path)
        model.sees_pictures = model.sees_pictures or bool(model.helper_files)
    return sorted(listed, key=lambda m: m.name.lower())
