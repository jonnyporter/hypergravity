"""Finds the models that are on this Mac already, wherever another app or the person put them.

Nothing is moved, copied or changed, and no disk is searched through. Apps for local models keep
them in known folders. Spotlight knows the rest. Of each file only the beginning is read.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .families import (
    AHEAD_RE,
    BY_DISTANCE,
    HELPER,
    SEARCH,
    bits_of,
    other_job,
    params_of,
    quant_of,
    shown,
)
from ..own_folders import is_own_home, personal
from . import drives, thinking
from .gguf import NotGguf, read_header

logger = logging.getLogger(__name__)

_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
_SMALL_FILE = 8 * 1024 * 1024
_NOT_LOOKED_INTO = frozenset({".git", "blobs", ".locks", "node_modules", ".cache", ".Trash"})
_NO_PLACE_FOR_MODELS_RE = re.compile(
    r"/(?:\.Trash(?:es)?|Backups\.backupdb|\.MobileBackups|node_modules|site-packages|Trash)/|"
    r"\.app/Contents/|^/System/|^/Library/|^/private/var/|"
    r"/\$Recycle\.Bin/|^[A-Z]:/Windows/|/AppData/Local/Temp/"
)
# macOS asks the person before anybody may look into these. Windows and Linux do not.
_TCC_FOLDERS = ("Desktop", "Documents", "Downloads") if sys.platform == "darwin" else ()
# Files that other apps write while they download.
_PART_RE = re.compile(r"^(?:downloading_)?(.+\.gguf)\.(?:part|partial|incomplete|download|crdownload)$", re.IGNORECASE)
# Models that find texts are often made from chat models and keep their family and template.
_SEARCH_NAME_RE = re.compile(r"(?:^|[-_. ])(?:embed(?:ding)?s?|rerank(?:er)?)(?=$|[-_. ])", re.IGNORECASE)
_WORDS_RE = re.compile(r"[^\W_]+")
# What stands in the name of a part and says nothing about the model it is for.
_NO_NAME_RE = re.compile(r"mmproj|model|vision|gguf|ud|mtp|draft|d?flash\d*|dspark|eagle\d*")
# Kinds of compression the MLX libraries can read, besides their own.
_READABLE = frozenset(
    "mlx bitnet mxfp4 mxfp8 fp8 compressed-tensors modelopt awq gptq".split()
)
_THINKS_RE = re.compile(
    r"<think>|enable_thinking|reasoning_content|<\|channel>|<\|think\|>|thinking|reasoning"
)
# Where a chat model says how long a conversation it was made for.
_LENGTH_KEYS = (
    "max_position_embeddings", "model_max_length", "max_seq_len", "max_sequence_length",
    "seq_length", "n_positions", "n_ctx",
)

CHAT = "chat"
THERE, DRIVE_MISSING, NO_ACCESS, GONE = "there", "drive_missing", "no_access", "gone"
# The drive is connected, but does not answer.
DRIVE_SILENT = "drive_silent"


@dataclass
class Place:
    """A folder with models, and whose it is."""

    name: str
    folder: Path
    kind: str = "app"  # "app", "own" or "added"
    state: str = THERE
    # What was found in it that is no chat model.
    left_out: int = 0


@dataclass
class Found:
    """One model as its files describe it. Nothing here depends on this Mac."""

    path: str  # the file, or the folder for MLX
    form: str  # "gguf" or "mlx"
    # "chat", or the other job it has: "speech", "pictures", "search", "helper"
    job: str = CHAT
    # Why it can't be used, where that is so: "incomplete", "no_words" or "foreign"
    why: str = ""
    owners: list[str] = field(default_factory=list)
    publisher: str = ""
    name: str = ""
    # The model it was made from, where the file says so.
    made_from: str = ""
    family: str = ""
    params: str = ""
    quant: str = ""
    bits: float = 0
    size: int = 0
    context: int = 0
    sees_pictures: bool = False
    uses_tools: bool = False
    thinks: bool = False
    efforts: list[str] = field(default_factory=list)
    missing: int = 0
    # All files with weights, and the file with the part that sees.
    files: list[str] = field(default_factory=list)
    eyes: str = ""
    eyes_size: int = 0
    # What the memory for a conversation depends on, see fit.py.
    shape: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Found:
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        return cls(**known)


def read_json(path: Path) -> dict[str, Any]:
    try:
        drives.at(path)
        if path.stat().st_size > _SMALL_FILE:
            return {}
        data = json.loads(path.read_text("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(value: Any) -> int:
    """A sensible whole number, or 0. Files can claim anything."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return int(value) if 0 < value < 10**12 else 0


def _part(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# --- Places ---------------------------------------------------------------------------------


_NOT_READY = 21


def state_of(folder: Path) -> str:
    """Whether a folder can be read, and if not, why."""

    def read() -> None:
        with os.scandir(folder) as entries:
            next(entries, None)

    try:
        drives.ask(folder, read)
        return THERE
    except drives.DriveSilent:
        return DRIVE_SILENT
    except PermissionError as exc:
        # A card reader without a card, for example. Its letter is still there.
        return DRIVE_MISSING if getattr(exc, "winerror", None) == _NOT_READY else NO_ACCESS
    except (FileNotFoundError, NotADirectoryError):
        return DRIVE_MISSING if drive_of(folder) else GONE
    except OSError:
        return DRIVE_MISSING if drive_of(folder) else NO_ACCESS


def drive_of(path: Path | str) -> str:
    """The name of the drive a path belongs to, where that drive is not connected."""
    if sys.platform != "darwin":
        name = drives.outside(os.path.abspath(path))
        return "" if not name or drives.is_connected(name) else name
    parts = Path(path).parts
    if len(parts) < 3 or parts[1] != "Volumes":
        return ""
    return "" if drives.is_connected(parts[2]) else parts[2]


_WINDOWS_RUNTIME_MODELS = Path(r"C:\Developer\hypergravity-runtime\models")


def known_places(home: Path | None = None, env: dict[str, str] | None = None) -> list[Place]:
    """Where the usual apps keep their models. Folders that were never there are not listed."""
    using_real_home = home is None or home == Path.home()
    home = home or Path.home()
    env = dict(os.environ) if env is None else env
    chosen = read_json(home / ".lmstudio/settings.json").get("downloadsFolder")
    hub = env.get("HF_HUB_CACHE") or (
        f"{env['HF_HOME']}/hub" if env.get("HF_HOME") else home / ".cache/huggingface/hub"
    )
    listed: list[tuple[str, str | Path, str]] = []
    if models_dir := env.get("HYPERGRAVITY_MODELS_DIR", "").strip():
        for piece in models_dir.split(os.pathsep):
            if piece.strip():
                listed.append(("Hypergravity", piece.strip(), "own"))
    if sys.platform == "win32":
        if runtime_env := env.get("HYPERGRAVITY_RUNTIME", "").strip():
            # A runtime that was named takes the place of the usual one, as it does for the engine.
            listed.append(("Hypergravity Runtime", Path(runtime_env) / "models", "own"))
        elif using_real_home:
            listed.append(("Hypergravity Runtime", _WINDOWS_RUNTIME_MODELS, "own"))
        appdata = Path(env["APPDATA"]) if env.get("APPDATA") else home / "AppData/Roaming"
        local_appdata = Path(env["LOCALAPPDATA"]) if env.get("LOCALAPPDATA") else home / "AppData/Local"
        listed += [
            ("LM Studio", chosen if isinstance(chosen, str) else "", "app"),
            ("LM Studio", home / ".lmstudio/models", "app"),
            ("LM Studio", home / ".cache/lm-studio/models", "app"),
            ("Hugging Face", hub, "app"),
            ("Ollama", env.get("OLLAMA_MODELS") or home / ".ollama/models", "app"),
            ("llama.cpp", env.get("LLAMA_CACHE") or local_appdata / "llama.cpp", "app"),
            ("Jan", appdata / "Jan/data/llamacpp/models", "app"),
            ("GPT4All", local_appdata / "nomic.ai/GPT4All", "app"),
            ("Msty", appdata / "Msty/models", "app"),
        ]
    elif sys.platform != "darwin":
        data = Path(env.get("XDG_DATA_HOME") or home / ".local/share")
        config = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        cache = Path(env.get("XDG_CACHE_HOME") or home / ".cache")
        listed += [
            ("LM Studio", chosen if isinstance(chosen, str) else "", "app"),
            ("LM Studio", home / ".lmstudio/models", "app"),
            ("LM Studio", home / ".cache/lm-studio/models", "app"),
            ("Hugging Face", hub, "app"),
            ("Ollama", env.get("OLLAMA_MODELS") or home / ".ollama/models", "app"),
            ("llama.cpp", env.get("LLAMA_CACHE") or cache / "llama.cpp", "app"),
            ("Jan", data / "Jan/data/llamacpp/models", "app"),
            ("Jan", config / "Jan/data/llamacpp/models", "app"),
            ("GPT4All", data / "nomic.ai/GPT4All", "app"),
            ("Msty", config / "Msty/models", "app"),
        ]
        if is_own_home(home):
            # Where the service keeps them that its installer sets up.
            listed.append(("Ollama", "/usr/share/ollama/.ollama/models", "app"))
    else:
        support = home / "Library/Application Support"
        listed += [
            ("LM Studio", chosen if isinstance(chosen, str) else "", "app"),
            ("LM Studio", home / ".lmstudio/models", "app"),
            ("LM Studio", home / ".cache/lm-studio/models", "app"),
            ("Hugging Face", hub, "app"),
            ("Ollama", env.get("OLLAMA_MODELS") or home / ".ollama/models", "app"),
            ("llama.cpp", env.get("LLAMA_CACHE") or home / "Library/Caches/llama.cpp", "app"),
            ("Jan", support / "Jan/data/llamacpp/models", "app"),
            ("GPT4All", support / "nomic.ai/GPT4All", "app"),
            ("Msty", support / "Msty/models", "app"),
        ]
    places: list[Place] = []
    for name, folder, kind in listed:
        if not str(folder):
            continue
        path = Path(folder).expanduser()
        state = state_of(path)
        if state != GONE and all(path != p.folder for p in places):
            places.append(Place(name, path, kind=kind, state=state))
    return places


_MAX_SYMLINK_STEPS = 40


def collapse_leading_slashes(path: str) -> str:
    """POSIX normpath keeps two leading slashes; collapse them before prefix checks."""
    if sys.platform == "win32":
        # There they lead to another computer.
        return path
    return "/" + path.lstrip("/") if path.startswith("//") else path


def fold_path_part(part: str) -> str:
    """Normalizes a path segment for case- and NFC/NFD-insensitive comparison."""
    return unicodedata.normalize("NFC", part).casefold()


def strip_data_prefix(parts: tuple[str, ...]) -> tuple[str, ...]:
    """Strips a leading /System/Volumes/Data APFS firmlink prefix from folded segments."""
    if len(parts) >= 3 and parts[:3] == ("system", "volumes", "data"):
        return parts[3:]
    return parts


def _is_volumes_parts(parts: list[str]) -> bool:
    folded = strip_data_prefix(tuple(fold_path_part(p) for p in parts))
    if sys.platform != "darwin" and drives.outside("/" + "/".join(parts)):
        return True
    return bool(folded) and folded[0] == "volumes"


def _split_parts(path: str) -> list[str]:
    if sys.platform == "win32":
        top, parts = split_windows(path)
        return [top, *parts]
    return [part for part in path.split("/") if part]


def split_windows(path: str) -> tuple[str, list[str]]:
    """The drive or the folder of another computer that a whole path of Windows starts with, and what follows."""
    place = path.replace("/", "\\")
    if place.startswith("\\\\?\\"):
        place = "\\\\" + place[8:] if place[4:8].upper() == "UNC\\" else place[4:]
    top, rest = os.path.splitdrive(place)
    return top, [part for part in rest.split("\\") if part]


def _walk_windows(
    path: str, stop_at: Callable[[list[str]], bool] | None
) -> tuple[str, bool, bool]:
    """The same as `walk_links_no_volumes`, where a path starts with a drive."""
    top, parts = split_windows(os.path.join(os.getcwd(), path))
    resolved: list[str] = []
    pending = deque(parts)
    steps = 0

    def whole(*parts: str) -> str:
        return top + "\\" + "\\".join(parts)

    if drives.outside(top):
        return whole(*pending), True, False
    while pending:
        part = pending.popleft()
        if part == ".":
            continue
        if part == "..":
            if resolved:
                resolved.pop()
            continue
        if stop_at is not None and stop_at([top, *resolved, part]):
            return whole(*resolved, part, *pending), True, False
        if not (target := drives.link_target(whole(*resolved, part))):
            resolved.append(part)
            continue
        steps += 1
        if steps > _MAX_SYMLINK_STEPS:
            return whole(*resolved, part, *pending), True, True
        if os.path.isabs(target):
            resolved.clear()
            top, target_parts = split_windows(target)
        else:
            target_parts = split_windows(target)[1]
        pending.extendleft(reversed(target_parts))
        if drives.outside(top):
            return whole(*pending), True, False
    return whole(*resolved), False, False


def walk_links_no_volumes(
    path: str,
    *,
    stop_at: Callable[[list[str]], bool] | None = None,
) -> tuple[str, bool, bool]:
    """Expands symlinks left-to-right without collapsing `..` before readlink.

    Returns `(resolved_path, stopped_early, hit_limit)`.
    """
    if sys.platform == "win32":
        return _walk_windows(path, stop_at)
    raw = collapse_leading_slashes(path)
    if not raw.startswith("/"):
        raw = collapse_leading_slashes(os.path.join(os.getcwd(), raw))
    resolved: list[str] = []
    pending: deque[str] = deque(_split_parts(raw))
    steps = 0
    while pending:
        part = pending.popleft()
        if part == ".":
            continue
        if part == "..":
            if resolved:
                resolved.pop()
            continue
        candidate_parts = [*resolved, part]
        if stop_at is not None and stop_at(candidate_parts):
            return "/" + "/".join([*candidate_parts, *pending]), True, False
        if _is_volumes_parts(candidate_parts):
            return "/" + "/".join([*candidate_parts, *pending]), True, False
        candidate = "/" + "/".join(candidate_parts)
        try:
            target = os.readlink(candidate)
        except OSError:
            resolved.append(part)
            continue
        steps += 1
        if steps > _MAX_SYMLINK_STEPS:
            return "/" + "/".join([*candidate_parts, *pending]), True, True
        if target.startswith("/"):
            resolved.clear()
            target_parts = _split_parts(collapse_leading_slashes(target))
        else:
            target_parts = _split_parts(target)
        for item in reversed(target_parts):
            pending.appendleft(item)
    return "/" + "/".join(resolved), False, False


def resolve_links_no_volumes(path: str) -> str:
    """Expands symlinks with readlink only, stopping before /Volumes is touched."""
    return walk_links_no_volumes(path)[0]


def tcc_roots_for(home: Path) -> set[tuple[str, ...]]:
    """Folded path prefixes for Desktop, Documents, and Downloads under `home`."""
    base = collapse_leading_slashes(os.fspath(home))
    home_forms = {base, resolve_links_no_volumes(base)}
    roots: set[tuple[str, ...]] = set()
    for form in home_forms:
        parts = strip_data_prefix(tuple(fold_path_part(p) for p in _split_parts(form)))
        for name in _TCC_FOLDERS:
            roots.add(parts + (fold_path_part(name),))
    return roots


def is_guarded_path(path: Path | str, home: Path | None = None) -> bool:
    """Whether a path enters Desktop, Documents, Downloads, or /Volumes without probing them."""
    tcc_roots = tcc_roots_for(home if home is not None else Path.home())

    def matches_tcc(parts: list[str]) -> bool:
        folded = strip_data_prefix(tuple(fold_path_part(p) for p in parts))
        return any(folded[: len(root)] == root for root in tcc_roots)

    _, stopped, hit_limit = walk_links_no_volumes(os.fspath(path), stop_at=matches_tcc)
    return stopped or hit_limit


def ask_spotlight(pattern: str, limit: float = 8) -> list[Path]:
    """Files by name, from the index that macOS keeps anyway."""
    if sys.platform != "darwin":
        return [*_ask_index(pattern, limit), *_in_downloads(pattern)]
    try:
        out = subprocess.run(
            ["/usr/bin/mdfind", "-0", f'kMDItemFSName == "{pattern}"cd'],
            capture_output=True, timeout=limit, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [Path(os.fsdecode(p)) for p in out.split(b"\0") if p]


# Asks the index of Windows Search. It answers in its own words, so the paths come one on a line and in UTF-8.
_WINDOWS_SEARCH = """
# Without this a computer whose index is off would go through nothing for ever.
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$index = New-Object -ComObject ADODB.Connection
$index.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
$found = $index.Execute("SELECT System.ItemPathDisplay FROM SystemIndex WHERE System.FileExtension = '.EXTENSION'")
while (-not $found.EOF) { $found.Fields.Item(0).Value; $found.MoveNext() }
"""


def _ask_index(pattern: str, limit: float) -> list[Path]:
    """What Spotlight is on the Mac: Windows Search, or the index of `locate` where a Linux has it."""
    if sys.platform == "win32":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        command = [
            rf"{root}\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
            "-Command", _WINDOWS_SEARCH.replace("EXTENSION", pattern.removeprefix("*.")),
        ]  # fmt: skip
        end = b"\n"
    elif program := shutil.which("plocate") or shutil.which("locate"):
        command, end = [program, "-0", "-i", "--", pattern], b"\0"
    else:
        return []
    try:
        out = subprocess.run(
            command, capture_output=True, stdin=subprocess.DEVNULL, timeout=limit, check=False,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    paths = [Path(os.fsdecode(line.strip(b"\r\n"))) for line in out.split(end)]
    return [path for path in paths if path.is_absolute() and path.suffix.lower() == pattern[1:]]


def _in_downloads(pattern: str) -> list[Path]:
    """Where a browser puts a model. That index can be switched off, or old."""
    found = _files_below(personal("Downloads"), 2)
    return [file for file in found if file.suffix.lower() == pattern[1:]]


# A person may add a folder with everything in it. Models are not that deep in, and not that many.
_MOST_FOLDERS = 20_000


def _files_below(folder: Path, deep: int = 6) -> Iterator[Path]:
    """Files in a folder and in the folders below it, each folder once.

    Links to folders are followed: people keep models on another drive and link them.
    """
    stack = deque([(folder, 0)])
    been: set[tuple[int, int]] = set()
    while stack and len(been) < _MOST_FOLDERS:
        here, level = stack.popleft()
        try:
            drives.at(here)
            stat = os.stat(here)
            if (stat.st_dev, stat.st_ino) in been:
                continue
            been.add((stat.st_dev, stat.st_ino))
            entries = list(os.scandir(here))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    drives.at(entry.path)
                is_folder = entry.is_dir()
            except OSError:
                continue
            if is_folder:
                if level < deep and entry.name not in _NOT_LOOKED_INTO:
                    stack.append((Path(entry.path), level + 1))
            else:
                yield Path(entry.path)


def _hub_files(folder: Path) -> Iterator[Path]:
    """Hugging Face keeps every version of a model. Only the current one of each counts."""
    try:
        drives.at(folder)
        repos = [e for e in os.scandir(folder) if e.name.startswith("models--")]
    except OSError:
        return
    for repo in repos:
        versions = Path(repo.path) / "snapshots"
        try:
            drives.at(repo.path)
            current = versions / (Path(repo.path) / "refs/main").read_text("utf-8").strip()
        except (OSError, UnicodeDecodeError):
            current = versions
        if current == versions or not current.is_dir():
            try:
                current = max(versions.iterdir(), key=lambda v: v.stat().st_mtime)
            except (OSError, ValueError):
                continue
        yield from _files_below(current)


def _ollama_files(folder: Path) -> Iterator[tuple[str, Path, Path | None]]:
    """Ollama keeps its files under their checksums. The names are in small lists beside them."""
    for listing in _files_below(folder / "manifests"):
        weights: Path | None = None
        eyes: Path | None = None
        layers = read_json(listing).get("layers")
        for layer in layers if isinstance(layers, list) else []:
            kind, digest = str(_part(layer).get("mediaType", "")), str(_part(layer).get("digest", ""))
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                continue
            blob = folder / "blobs" / digest.replace(":", "-")
            if kind.endswith("image.model"):
                weights = blob
            elif kind.endswith("image.projector"):
                eyes = blob
        if weights is not None:
            yield f"{listing.parent.name}:{listing.name}", weights, eyes


# --- What a file says about itself ------------------------------------------------------------


@dataclass
class _Layer:
    """What one layer keeps of a conversation."""

    heads: Any = 0
    key: Any = 0
    value: Any = 0
    window: int = 0  # 0 keeps all of it
    fixed: int = 0  # bytes that don't grow with the conversation


def _shape_of(layers: list[_Layer], width: int) -> dict[str, Any]:
    """The figures that decide how much memory a conversation takes, added up."""
    per_token = fixed = 0
    windows: dict[str, int] = {}
    for layer in layers:
        # Two bytes for each number.
        each = _number(layer.heads) * (_number(layer.key) + _number(layer.value)) * 2
        if layer.fixed:
            fixed += layer.fixed
        elif layer.window:
            windows[str(layer.window)] = windows.get(str(layer.window), 0) + each
        else:
            per_token += each
    return {"per_token": per_token, "windows": windows, "fixed": fixed, "width": width}


# What a layer keeps that sums the text up instead of remembering it.
_STATE_BYTES = 4 * 1024 * 1024


def _helper_shape(keys: dict[str, Any], family: str) -> dict[str, Any]:
    """The same for a model that guesses ahead, and for which kind of model it does that."""
    # Some hold the last layers of the large model and still tell of all of them.
    is_a_part = not other_job(family)
    shape = _gguf_shape(keys, family, only_last=_number(keys.get(f"{family}.nextn_predict_layers")) if is_a_part else 0)
    shape.pop("guesses", None)
    # What it is given and gives back is as wide as in the large model.
    shape["for_width"] = _number(keys.get(f"{family}.embedding_length_out")) or shape["width"]
    if block := _number(keys.get(f"{family}.block_size")):
        shape["ahead"] = block - 1
    return shape


def _gguf_shape(keys: dict[str, Any], family: str, only_last: int = 0) -> dict[str, Any]:
    def of(name: str) -> Any:
        return keys.get(f"{family}.{name}")

    def at(value: Any, layer: int) -> Any:
        """Some models have one figure for all layers, others a list with one for each."""
        if isinstance(value, list):
            return value[layer] if layer < len(value) else 0
        return value

    count = min(_number(of("block_count")), 1024)
    width = _number(of("embedding_length"))
    heads, kv_heads = of("attention.head_count"), of("attention.head_count_kv")
    window, pattern = _number(of("attention.sliding_window")), of("attention.sliding_window_pattern")
    recurrent, every = of("attention.recurrent_layers"), _number(of("full_attention_interval"))
    if of("ssm.state_size") and not recurrent and not every:
        recurrent = [True] * count if not kv_heads else [not at(kv_heads, i) for i in range(count)]
    shared = _number(of("attention.shared_kv_layers"))
    layers: list[_Layer] = []
    for i in range(count):
        many = _number(at(heads, i))
        each = width // many if many else 0
        sliding = bool(window) and (
            bool(at(pattern, i)) if isinstance(pattern, list)
            else (i + 1) % _number(pattern) != 0 if _number(pattern) else True
        )
        short = "_swa" if sliding else ""
        state = bool(at(recurrent, i)) if isinstance(recurrent, list) else (
            bool(every) and (i + 1) % every != 0
        )
        layers.append(_Layer(
            heads=at(kv_heads, i) if kv_heads is not None else many,
            key=of(f"attention.key_length{short}") or of("attention.key_length") or each,
            value=of(f"attention.value_length{short}") or of("attention.value_length") or each,
            window=window if sliding else 0,
            fixed=_STATE_BYTES if state else 0,
        ))
    layers = layers[-only_last:]
    start, end, rounds = (_number(of(f"loop.{n}")) for n in ("start", "end", "count"))
    shape = _shape_of(_with_loops(layers, start, end, rounds, shared), width)
    if family in BY_DISTANCE:
        shape["pairs"] = True
    if ahead := _number(of("nextn_predict_layers")):
        # It brings along what guesses ahead.
        shape["guesses"] = ahead
    if of("rope.scaling.type") == "longrope":
        # It reads differently when the conversation can be longer.
        shape["by_length"] = True
    return shape


def _with_loops(
    layers: list[_Layer], start: int, end: int, rounds: int, shared: int
) -> list[_Layer]:
    """Some models go through a part of their layers several times and remember each round.

    Others let the last layers use what the ones before remember.
    """
    if 1 < rounds < 65 and 0 <= start < end <= len(layers):
        layers = layers + layers[start:end] * (rounds - 1)
    return layers[: len(layers) - shared] if 0 < shared < len(layers) else layers


def _reads_as_agent(template: str) -> tuple[bool, bool]:
    return "tools" in template, bool(_THINKS_RE.search(template))


def describe_gguf(path: Path) -> Found | None:
    try:
        return describe_keys(read_header(path), path, path.stat().st_size)
    except NotGguf:
        return None


def describe_keys(keys: dict[str, Any], path: Path, size: int) -> Found:
    """What the keys at the beginning of a GGUF file say about the model."""
    family = shown(str(keys.get("general.architecture", "")), 60)
    given = keys.get("general.name")
    stem = _SHARD_RE.sub("", path.name).removesuffix(".gguf")
    found = Found(path=str(path), form="gguf", family=family, size=size, files=[str(path)])
    found.name = (shown(given) if isinstance(given, str) else "") or stem
    found.quant = quant_of(stem, keys.get("general.file_type"))
    found.bits = bits_of(found.quant)
    from_name = keys.get("general.base_model.0.name")
    found.made_from = shown(from_name) if isinstance(from_name, str) else ""
    label = keys.get("general.size_label")
    label = shown(label, 20) if isinstance(label, str) else ""
    found.params = params_of(stem) or params_of(found.name) or label
    found.context = _number(keys.get(f"{family}.context_length"))
    found.shape = _gguf_shape(keys, family)
    if family == "clip":
        found.shape = {"for_width": _number(keys.get("clip.vision.projection_dim"))}
    template = keys.get("tokenizer.chat_template")
    template = template if isinstance(template, str) else ""
    found.uses_tools, found.thinks = _reads_as_agent(template)
    found.efforts = thinking.steps_of(template)
    if AHEAD_RE.match(stem) or (family != "clip" and other_job(family) == HELPER):
        found.job, found.shape = HELPER, _helper_shape(keys, family)
    elif keys.get("general.type") in ("adapter", "mmproj", "imatrix"):
        found.job = HELPER
    elif job := other_job(family):
        found.job = job
    elif _number(keys.get(f"{family}.pooling_type")) or _SEARCH_NAME_RE.search(f"{stem} {found.name}"):
        found.job = SEARCH
    elif not template:
        found.why = "no_words"
    return found


def _mlx_shape(config: dict[str, Any], inner: dict[str, Any]) -> dict[str, Any]:
    text = inner or config
    count = min(_number(text.get("num_hidden_layers")), 1024)
    heads, width = _number(text.get("num_attention_heads")), _number(text.get("hidden_size"))
    each = _number(text.get("head_dim")) or (width // heads if heads else 0)
    kv_heads = _number(text.get("num_key_value_heads")) or heads
    window = _number(text.get("sliding_window") or text.get("sliding_window_size"))
    if text.get("use_sliding_window") is False:
        window = 0
    kinds = text.get("layer_types")
    kinds = [str(k) for k in kinds[:count]] if isinstance(kinds, list) else []
    every = _number(text.get("full_attention_interval") or text.get("sliding_window_pattern"))
    if str(config.get("model_type", "")).startswith("inkling2"):
        every = every or 6
    layers: list[_Layer] = []
    for i in range(count):
        kind = kinds[i] if i < len(kinds) else ""
        rest = bool(every) and (i + 1) % every != 0
        state = any(w in kind for w in ("linear", "mamba", "recurrent", "ssm", "conv")) or (
            not kind and rest and bool(text.get("linear_num_key_heads"))
        )
        sliding = bool(window) and (
            "sliding" in kind or "local" in kind if kind else rest if every else True
        )
        layer = _Layer(kv_heads, each, each, window if sliding else 0, _STATE_BYTES if state else 0)
        if not sliding:
            layer.heads = _number(text.get("num_global_key_value_heads")) or kv_heads
            layer.key = layer.value = _number(text.get("global_head_dim")) or each
        layers.append(layer)
    loop = _part(text.get("loop_config"))
    start, end, rounds = (_number(loop.get(n)) for n in ("core_start", "core_end", "num_passes"))
    shared = _number(text.get("num_kv_shared_layers"))
    return _shape_of(_with_loops(layers, start, end, rounds, shared), width)


def _is_part(folder: Path) -> bool:
    """Whether it belongs to a larger model, one that makes music or pictures for example. Such a
    model says so in the folder above, often with the name of this one."""
    above = read_json(folder.parent / "config.json")
    return (folder.parent / "model_index.json").exists() or any(
        name in above for name in ("components", "model_type", "architectures", "_class_name", folder.name)
    )


def _template_text(given: Any) -> str:
    if isinstance(given, str):
        return given
    if isinstance(given, list):
        items = [one for one in given if isinstance(one, dict) and isinstance(one.get("template"), str)]
        if items:
            return next((one["template"] for one in items if one.get("name") == "default"), items[0]["template"])
    return ""


def _folder_template(folder: Path) -> str:
    """The chat template as the MLX worker reads it: jinja first, then json, then tokenizer config."""
    jinja = folder / "chat_template.jinja"
    try:
        drives.at(jinja)
        if jinja.stat().st_size <= _SMALL_FILE:
            if text := jinja.read_text("utf-8", "replace"):
                return text
    except drives.DriveSilent:
        raise
    except OSError:
        pass
    for name in ("chat_template.json", "tokenizer_config.json"):
        if text := _template_text(read_json(folder / name).get("chat_template")):
            return text
    return ""


def describe_folder(folder: Path) -> Found | None:
    """A model as a folder with a description and files with weights, the way MLX reads it."""
    config = read_json(folder / "config.json")
    if not config:
        return None
    try:
        weights = sorted(f for f in folder.iterdir() if f.name.endswith(".safetensors"))
        size = sum(f.stat().st_size for f in weights if f.exists())
    except OSError:
        return None
    inner = _part(config.get("text_config"))
    family = shown(str(config.get("model_type") or inner.get("model_type") or ""), 60)
    repo = hub_repo(folder)
    found = Found(
        path=str(folder), form="mlx", family=family, size=size, name=repo[1] if repo else folder.name,
        files=[str(f) for f in weights],
    )
    lengths = [_number(part.get(key)) for part in (inner, config) for key in _LENGTH_KEYS]
    found.context = next((n for n in lengths if n), 0)
    quant = _part(config.get("quantization"))
    foreign = _part(config.get("quantization_config"))
    found.bits = float(_number(quant.get("bits")) or _number(foreign.get("bits")))
    found.params = params_of(folder.name)
    if found.bits:
        found.quant = f"{found.bits:g}-bit"
    found.sees_pictures = isinstance(config.get("vision_config"), dict)
    found.shape = _mlx_shape(config, inner)

    index = _part(read_json(folder / "model.safetensors.index.json").get("weight_map"))
    there = {f.name for f in weights if f.exists()}
    found.missing = len({str(n) for n in index.values()} - there) if index else int(not there)

    template = _folder_template(folder)
    found.uses_tools, found.thinks = _reads_as_agent(template)
    found.efforts = thinking.steps_of(template)
    has_words = any((folder / n).exists() for n in ("tokenizer.json", "tokenizer.model", "tiktoken.model"))
    classes = " ".join(map(str, config.get("architectures") or [])) if isinstance(
        config.get("architectures"), list
    ) else ""
    if job := other_job(family):
        found.job = job
    elif _is_part(folder):
        found.job = HELPER
    elif re.search("Classification|Embedding", classes) or _SEARCH_NAME_RE.search(found.name):
        found.job = SEARCH
    elif config.get("block_size") and "Draft" in classes:
        found.job = HELPER
    elif not has_words and not found.missing:
        # The part of an image generator that reads words looks like this.
        found.job = HELPER
    elif not template and not found.missing:
        found.why = "no_words"
    elif not quant and foreign and str(foreign.get("quant_method", "mlx")) not in _READABLE:
        found.why = "foreign"
    if found.missing and found.job == CHAT:
        found.why = "incomplete"
    return found


# --- Putting it together ----------------------------------------------------------------------


def hub_repo(path: Path) -> tuple[str, str] | None:
    """Whose a model is and its name, when it lies in Hugging Face's own store, in a folder like
    `models--maker--name`. A few old models have no maker."""
    for part in path.parts:
        if part.startswith("models--"):
            maker, _, name = part.removeprefix("models--").rpartition("--")
            return maker, name
    return None


def _publisher_of(path: Path, places: list[Place]) -> str:
    """Whose model it is, from the folders that LM Studio and Hugging Face make."""
    if repo := hub_repo(path):
        return repo[0]
    for place in places:
        if place.name != "Ollama" and path.is_relative_to(place.folder):
            inside = path.relative_to(place.folder).parts
            return inside[0] if len(inside) >= 2 else ""
    return ""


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


def _mark(path: Path) -> list[int]:
    """Changes whenever the file does."""
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ino]


def file_size(path: Path) -> int:
    try:
        drives.at(path)
        return path.stat().st_size
    except OSError:
        return 0


@dataclass
class Notes:
    """What was read before: path, the mark of the file at that time, and the result."""

    known: dict[str, tuple[list[int], Found | None]] = field(default_factory=dict)
    read_now: int = 0

    def describe(self, path: Path, probe: Path, read: Callable[[Path], Found | None]) -> Found | None:
        try:
            drives.at(probe)
            mark = _mark(probe)
        except OSError:
            return None
        before = self.known.get(str(path))
        if before and before[0] == mark:
            found = before[1]
        else:
            try:
                found = read(path)
                drives.at(probe)
                _mark(probe)
            except OSError:
                # Its drive went away or hangs, which says nothing about the model.
                return None
            except Exception:
                # Anybody can write such a file. One of them never keeps the others from the list.
                logger.exception("A model could not be described: %s", path)
                found = None
            self.read_now += 1
            self.known[str(path)] = (mark, found)
        return Found.from_dict(found.as_dict()) if found else None


def find_models(
    places: list[Place],
    *,
    notes: Notes | None = None,
    use_spotlight: bool = True,
) -> list[Found]:
    """All models in these places and in Spotlight's index, each one once."""
    notes = notes or Notes()
    single: dict[Path, tuple[list[str], str, Path | None]] = {}
    folders: dict[Path, list[str]] = {}

    parts: list[tuple[Path, str]] = []

    def add(path: Path, owner: str) -> None:
        name = path.name.lower()
        if _PART_RE.match(name):
            parts.append((path, owner))
            return
        if name.endswith(".gguf"):
            owners = single.setdefault(path, ([], "", None))[0]
        elif name.endswith(".safetensors") or name == "model.safetensors.index.json":
            owners = folders.setdefault(path.parent, [])
        else:
            return
        if owner and owner not in owners:
            owners.append(owner)

    for place in places:
        if place.state != THERE:
            continue
        owner = place.name if place.kind == "app" else ""
        if place.name == "Ollama":
            for name, weights, eyes in _ollama_files(place.folder):
                single.setdefault(weights, ([owner], name, eyes))
        elif place.name == "Hugging Face":
            for file in _hub_files(place.folder):
                add(file, owner)
        else:
            for file in _files_below(place.folder):
                add(file, owner)
    if use_spotlight:
        read = [p.folder for p in places]
        home = Path.home()
        for pattern in ("*.gguf", "*.safetensors"):
            for file in ask_spotlight(pattern):
                # What lies in a known place was seen there, or left out there on purpose.
                if _NO_PLACE_FOR_MODELS_RE.search(file.as_posix()):
                    continue
                if any(file.is_relative_to(folder) for folder in read):
                    continue
                if is_guarded_path(file, home):
                    continue
                add(file, "")

    models: dict[tuple[int, int], Found] = {}

    def keep(found: Found, probe: Path, owners: list[str]) -> None:
        # One file can be reached in two ways, through a link for example.
        try:
            drives.at(probe)
            stat = probe.stat()
        except OSError:
            return
        known = models.setdefault((stat.st_dev, stat.st_ino), found)
        known.owners += [o for o in owners if o not in known.owners]

    for first, files in _first_shards(single).items():
        found = notes.describe(first, first, describe_gguf)
        if found is None:
            continue
        owners, name, eyes = single.get(first, ([], "", None))
        if name:
            found.name = name
        if eyes is not None and (size := file_size(eyes)):
            found.eyes, found.eyes_size = str(eyes), size
        if match := _SHARD_RE.search(first.name):
            there = [f for f in sorted(files) if file_size(f)]
            found.files = [str(f) for f in there]
            found.size = sum(file_size(f) for f in there)
            found.missing = max(0, int(match.group(2)) - len(there))
            if found.missing and found.job == CHAT:
                found.why = "incomplete"
        found.publisher = _publisher_of(first, places)
        keep(found, first, owners)
    for path, owner in parts:
        whole = path.with_name(_PART_RE.match(path.name).group(1))  # type: ignore[union-attr]
        if whole not in single and (size := file_size(path)):
            stem = _SHARD_RE.sub("", whole.name).removesuffix(".gguf")
            found = Found(
                path=str(whole), form="gguf", why="incomplete", name=stem, quant=quant_of(stem),
                params=params_of(stem), size=size, missing=1, publisher=_publisher_of(path, places),
            )
            if not other_job(stem):
                keep(found, path, [owner] if owner else [])
    for folder, owners in folders.items():
        probe = folder / "config.json"
        found = notes.describe(folder, probe, describe_folder)
        if found is None:
            continue
        if found.missing:
            # Files may have arrived since, which the description does not show.
            notes.known.pop(str(folder), None)
            found = notes.describe(folder, probe, describe_folder) or found
        found.publisher = _publisher_of(folder, places)
        keep(found, Path(found.files[0]) if found.files else probe, owners)

    # What only Spotlight knew and can't be used is some other program's file.
    listed = [
        m for m in models.values()
        if m.owners or not m.why or (m.why == "incomplete" and m.family)
        or any(Path(m.path).is_relative_to(p.folder) for p in places)
    ]
    _give_eyes(listed)
    for place in places:
        place.left_out = sum(
            1 for m in listed
            if m.job != CHAT and Path(m.path).is_relative_to(place.folder)
        )
    return sorted(listed, key=lambda m: (m.name.lower(), m.path))


def goes_by_name(part: Found, model: Found, *, unnamed: bool = True) -> bool:
    """Whether a part was made for this model, told by its name. Makers call it like the model, with
    a word in front. `unnamed` is the answer for one that is only called "mmproj-F16"."""
    stem = Path(part.path).name.lower().removesuffix(".gguf").replace(part.quant.lower(), "")
    wanted = {w for w in _WORDS_RE.findall(stem) if not _NO_NAME_RE.fullmatch(w)}
    if not wanted:
        return unnamed
    names = f"{Path(model.path).name} {model.name} {model.made_from} {model.family}".lower()
    return wanted <= set(_WORDS_RE.findall(names))


def _give_eyes(models: list[Found]) -> None:
    """The part of a GGUF model that sees pictures is a file of its own, next to the model."""
    beside: dict[Path, list[Found]] = {}
    kinds: dict[Path, set[tuple[Any, ...]]] = {}
    for model in models:
        if model.form == "gguf" and model.job == HELPER and model.family == "clip":
            beside.setdefault(Path(model.path).parent, []).append(model)
        elif model.form == "gguf" and model.job == CHAT:
            kind = (model.family, model.shape.get("width"), model.params)
            kinds.setdefault(Path(model.path).parent, set()).add(kind)
    for model in models:
        if model.form != "gguf" or model.job != CHAT:
            continue
        if not model.eyes:
            width = model.shape.get("width")
            is_mixed = len(kinds.get(Path(model.path).parent, ())) > 1
            fitting = [
                e for e in beside.get(Path(model.path).parent, [])
                if e.shape.get("for_width") in (None, 0, width)
                and (not is_mixed or goes_by_name(e, model, unnamed=bool(e.shape.get("for_width"))))
            ]
            # In a folder with many models, the names have to go together as well.
            crowded = len(beside.get(Path(model.path).parent, [])) > 1
            fitting.sort(key=lambda e: (
                -len(os.path.commonprefix([Path(e.path).name.lower(), Path(model.path).name.lower()]))
                if crowded else 0,
                {"F16": 0, "BF16": 1}.get(e.quant, 2),
            ))
            if fitting:
                model.eyes, model.eyes_size = fitting[0].path, fitting[0].size
        model.sees_pictures = bool(model.eyes)
