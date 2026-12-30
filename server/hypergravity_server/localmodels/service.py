"""The models of this Mac, behind the calls that the helper has for LM Studio.

`LocalModels` runs a model with our own engines wherever they can. It hands a model to LM Studio
only where that alone can run it, or where a person wants it so.

One model is in memory at a time, and it writes one answer at a time. Two would take each other's
memory, and both would be slow.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
import shutil
import sys
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import GIB, ServerConfig, get_config_path, is_local_lm_studio_url
from ..conversation import beginnings, estimate
from ..lmstudio import (
    DEFAULT_CONTEXT,
    LMStudioClient,
    LoadedModelInstance,
    Messages,
    ProgressCallback,
    StreamEvent,
    find_lms_binary,
    invoke_progress,
    start_local_server,
)
from ..model_memory import ModelMemory
from ..models import ModelInfo
from . import drives, families, fit, project_files, words
from .getting import Getting
from .kept import Kept
from .find import Found, file_size, read_json
from .finish import finish
from .library import Engines, Entry, Library
from .listing import describe
from .llama import LlamaEngine
from .mlx import MlxEngine
from .perigee_hip import (
    DEFAULT_RUNTIME_DIR,
    PerigeeHipEngine,
    automatic_length as perigee_automatic_length,
    local_perigee,
    planning_helper as perigee_planning_helper,
    planning_model as perigee_planning_model,
    possible_context as perigee_possible_context,
    supports_model as perigee_supports_model,
    use_host_fallback as perigee_use_host_fallback,
)
from .process import (
    ConversationTooLong,
    Engine,
    EngineError,
    EngineStopped,
    Helper,
    LoadCancelled,
    left_behind,
    tokens_about,
)
from .turns import Turn, Turns

logger = logging.getLogger(__name__)

# A model of 20 GB on a slow drive takes three minutes.
LONGEST_LOAD = 600.0
# When loading gets no further for so long, the drive is asked whether it still answers.
STUCK = 60.0
# How often it is looked whether the loaded model is still used, and still there.
CHECK_EVERY = 15.0
# Another app may need memory for a moment. After so many checks in a row an answer ends.
TIMES_PUSHED_OUT = 3
_A_LITTLE = 0.02
# A list that is older is read again in the background when somebody asks for it.
LOOK_AGAIN_AFTER = 30.0
# Seconds that others wait for a session whose tool runs. After that it loses its turn.
# A model that was used this short ago stays, while somebody only types to another one.
ALONE_BEFORE = 120.0
# So long nothing comes back early, after a person stopped a model or took it out of memory.
LEFT_ALONE = 600.0
PATIENCE = 4.0
PATIENCE_WHEN_DEAR = 45.0
# What a model has read is kept on the disk when reading it again would take longer than this.
WORTH_SECONDS = 12.0
# The same for the beginning that all sessions share, which is needed much more often.
WORTH_SECONDS_FOR_ALL = 3.0
# A file of so many bytes takes about a second to come back.
A_MOMENT = 1e9
# Seconds that LM Studio gets to give memory back.
GIVING_BACK = 6.0
# What only our engines lack. LM Studio may be able to run such a model.
_PERHAPS_LM_STUDIO = ("no_engine", "needs_macos", "unknown")
# Reasons that can be over by now: the drive was plugged in, the download has ended.
_MAY_PASS = ("drive_missing", "drive_silent", "no_access", "incomplete")
# After one of these a person has seen a part of the answer.
_WORDS_OF_IT = ("reasoning_delta", "content_delta", "tool_draft", "tool_calls")


@dataclass(frozen=True)
class Installed:
    """The engines that came with this copy of the helper."""

    llama: Path | None = None
    mlx: Path | None = None
    perigee_hip: Path | None = None

    @property
    def any(self) -> bool:
        return self.llama is not None or self.mlx is not None or self.perigee_hip is not None

    def about(self) -> dict[str, dict[str, Any]]:
        """For the clients: which engines are there, and why one is not."""
        lacks = self.for_library()
        lines = {"": None, "needs_macos": words.needs_newer_macos(lacks.mlx_macos)}
        rows: list[tuple[str, str]] = [("llama", lacks.llama)]
        if sys.platform != "win32" or self.mlx is not None:
            rows.append(("mlx", lacks.mlx))
        if sys.platform == "win32" or self.perigee_hip is not None:
            rows.append(("perigee_hip", lacks.perigee_hip))
        return {
            name: {"there": not why, "line": lines.get(why, words.ENGINE_MISSING)}
            for name, why in rows
        }

    def for_library(self) -> Engines:
        macos = _needs_macos(self.mlx)
        is_apple_silicon = sys.platform == "darwin" and platform.machine().lower() == "arm64"
        return Engines(
            llama="" if self.llama else "no_engine",
            mlx=(
                "no_engine" if not self.mlx or not is_apple_silicon
                else "needs_macos" if _numbers(platform.mac_ver()[0]) < _numbers(macos)
                else ""
            ),
            mlx_families=families.mlx_families(self.mlx) if self.mlx and is_apple_silicon else frozenset(),
            mlx_macos=macos,
            perigee_hip="" if self.perigee_hip else "no_engine",
        )


def _needs_macos(mlx: Path | None) -> str:
    """The oldest macOS that this copy of MLX was built for. `mac/engines/pick-mlx.py` notes it."""
    about = read_json(mlx / "about.json") if mlx else {}
    return str(about.get("needs_macos") or "15.0")


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def _discover_windows_llama() -> Path | None:
    """Locate `llama-server.exe` on Windows (ROCm preferred, then Vulkan, then PATH)."""
    runtime = Path(os.environ.get("HYPERGRAVITY_RUNTIME") or DEFAULT_RUNTIME_DIR)
    candidates: list[Path] = []
    if override := os.environ.get("HYPERGRAVITY_LLAMA", "").strip():
        candidates.append(Path(override))
    candidates.extend([
        Path(sys.prefix) / "engines" / "llama-server.exe",
        runtime / "rocm-10.0" / "llama-server.exe",
        runtime / "vulkan" / "llama-server.exe",
    ])
    if on_path := shutil.which("llama-server"):
        candidates.append(Path(on_path))
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return path
        except OSError:
            continue
    return None


def installed() -> Installed:
    """Looks beside the helper's own Python, or where HYPERGRAVITY_ENGINES says."""
    env_folder = os.environ.get("HYPERGRAVITY_ENGINES")
    if sys.platform == "win32":
        if env_folder:
            folder = Path(env_folder)
            llama_bin = folder / "llama-server.exe"
            if not llama_bin.is_file():
                llama_bin = folder / "llama-server"
            mlx_dir = folder / "mlx"
            perigee_override = os.environ.get("HYPERGRAVITY_PERIGEE", "").strip()
            perigee_bin = (
                Path(perigee_override) if perigee_override and Path(perigee_override).is_file()
                else folder / "perigee.exe"
            )
            return Installed(
                llama_bin if llama_bin.is_file() else None,
                mlx_dir if mlx_dir.is_dir() else None,
                perigee_bin if perigee_bin.is_file() else None,
            )
        return Installed(
            llama=_discover_windows_llama(),
            mlx=None,
            perigee_hip=local_perigee(),
        )
    folder = Path(env_folder or Path(sys.prefix) / "engines")
    llama, mlx = folder / "llama-server", folder / "mlx"
    has_llama = llama.is_file() and os.access(llama, os.X_OK)
    has_mlx = sys.platform == "darwin" and platform.machine().lower() == "arm64" and mlx.is_dir()
    return Installed(llama if has_llama else None, mlx if has_mlx else None)


def models_for(config: ServerConfig) -> LMStudioClient:
    """Our own engines, or LM Studio alone where the helper came without any."""
    engines = installed()
    if not engines.any:
        return LMStudioClient(base_url=config.lm_studio_url)
    folder = get_config_path().parent
    return LocalModels(
        Library(folder, engines=engines.for_library()), engines, base_url=config.lm_studio_url
    )


@dataclass
class Read:
    """What the loaded model knows of a conversation, in tokens, and how much of it is on the disk."""

    tokens: int = 0
    kept: int = 0


# What a model reads before the next message: which conversation, its words, the tools and how hard to think.
Coming = Callable[[], Awaitable[tuple[str, list[dict[str, Any]], list[dict[str, Any]] | None, str]]]


@dataclass
class Loaded:
    """The model that is in memory, and what it does right now."""

    entry: Entry
    engine: Engine
    # The default may have been shortened to fit. Asking again would give the same length.
    wished: int
    used_at: float = field(default_factory=lambda: _now())
    doing: str | None = None
    session: str | None = None
    context_used: int | None = None
    read_per_second: float | None = None
    write_per_second: float | None = None
    # By conversation, the last one at the end.
    read: dict[str, Read] = field(default_factory=dict)
    # So many times in a row macOS had taken a part of it out of memory.
    pushed_out: int = 0

    def note(self, event: StreamEvent) -> None:
        if event.kind == "reading":
            self.doing = "reading"
        elif event.kind == "speed":
            seen = event.figures
            self.context_used = seen["kept"] + seen["read"] + seen["written"]
            if self.session:
                before = self.read.pop(self.session, Read())
                self.read[self.session] = Read(self.context_used, before.kept)
            # A few words say nothing about the speed.
            if seen["read"] >= 200 and seen["read_seconds"]:
                self.read_per_second = round(seen["read"] / seen["read_seconds"], 1)
            if seen["written"] >= 10 and seen["write_seconds"]:
                self.write_per_second = round(seen["written"] / seen["write_seconds"], 1)
        elif event.kind != "done":
            self.doing = "writing"


@dataclass
class ReadFirst:
    """What was read for an answer before the engine was asked for it: what all sessions begin with,
    and those of a project. For a person all of that is one reading."""

    tokens: int = 0
    seconds: float = 0.0
    share: float = 0.0

    def add(self, event: StreamEvent, later: int = 0) -> StreamEvent:
        """The event with all that was read before it. `later` is about how many tokens follow."""
        seen = event.figures
        if event.kind == "speed":
            return replace(event, figures=seen | {
                "kept": max(0, seen["kept"] - self.tokens), "read": seen["read"] + self.tokens,
                "read_seconds": seen["read_seconds"] + self.seconds,
            })
        if event.kind != "reading":
            return event
        done, total = self.tokens + seen["tokens"], self.tokens + seen["total"] + later
        here, left = seen["total"] - seen["tokens"], seen["seconds_left"]
        # What follows is only an estimate, and nobody wants to see less than a moment ago.
        self.share = max(self.share, min(1.0, done / max(1, total)))
        return replace(event, figures={
            "progress": self.share, "tokens": done, "total": total,
            "seconds_left": left * (here + later) / here if left and here > 0 else None if later else left,
        })


class LocalModels(LMStudioClient):
    def __init__(
        self, library: Library, engines: Installed, *, base_url: str = "http://127.0.0.1:1234"
    ) -> None:
        super().__init__(base_url=base_url)
        self.library = library
        self.engines = engines
        self.getting = Getting(library, library.engines, self.look)
        self.getting.helper_arrived = self._on_helper_arrived
        self._closed = False
        # What goes on after a person has been answered.
        self._later: set[asyncio.Task[None]] = set()
        self._loaded: Loaded | None = None
        self._starting: Engine | None = None
        # Models that did not start with this helper. That costs a whole start each time.
        self._refused: set[tuple[str, str]] = set()
        self._start_task: asyncio.Task[None] | None = None
        self._turns = Turns(self._patience)
        self._reading_ahead: asyncio.Task[None] | None = None
        # The model somebody types to, on its way into memory before the message is sent.
        self._early: asyncio.Task[None] | None = None
        self._loads_early = ""
        self._not_early_until = 0.0
        self.kept = Kept(library.folder / "read")
        # Which model went out of memory last, and why. Until the next one comes.
        self._went: dict[str, str] | None = None
        self._short_of_memory = 0
        self._measuring = asyncio.Lock()
        self._looking: asyncio.Task[Any] | None = None
        self._watching: asyncio.Task[None] | None = None
        self._lm_studio_memory = ModelMemory()
        self._asking_lm_studio: asyncio.Task[list[LoadedModelInstance]] | None = None
        # Project file snapshots cached by workspace path: (monotonic_time, files).
        self._project_cache: dict[str, tuple[float, list[tuple[str, str]]]] = {}
        self._project_tasks: dict[str, asyncio.Task[None]] = {}
        self._conversation_workspace: dict[str, str] = {}

    @property
    def _room_for_reading(self) -> int:
        """Bytes on the disk for what models have read."""
        return int(self.library.settings["keep_read_gb"]) * 10**9

    @property
    def default_context_length(self) -> int:
        return self.library.settings.get("default_context_length", 0)

    @property
    def use_helper_models(self) -> bool:
        """Whether helper models are opted in to speed up local replies."""
        return bool(self.library.settings.get("use_helper_models", False))

    async def start(self) -> None:
        self._closed = False
        await asyncio.to_thread(self._tidy_up)
        self.look_in_the_background()
        await self.getting.start()
        self._watching = asyncio.create_task(self._watch())

    async def close(self) -> None:
        self._closed = True
        self.cancel_load()
        await finish(self._close())

    async def _close(self) -> None:
        await self._turns.stop()
        for task in (self._early, self._watching, self._looking, self._asking_lm_studio, *self._project_tasks.values()):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await self._lm_studio_memory.close()
        await self.getting.close()
        await asyncio.gather(*self._later, return_exceptions=True)
        async with self._exclusive_model_op():
            await self._end_engine()

    @property
    def _run_folder(self) -> Path:
        return self.library.folder / "run"

    def _tidy_up(self) -> None:
        """Removes what a helper left behind that crashed, and what is too old."""
        self.kept.clean(self._room_for_reading, restarting=True)
        for folder in left_behind(self._run_folder):
            shutil.rmtree(folder, ignore_errors=True)

    # --- What there is ---

    def look_in_the_background(self) -> asyncio.Task[Any]:
        if self._looking is None or self._looking.done():
            self._looking = asyncio.create_task(asyncio.to_thread(self.library.look))
            self._looking.add_done_callback(_log_trouble)
        return self._looking

    @property
    def is_looking(self) -> bool:
        return self._looking is not None and not self._looking.done()

    async def look(self) -> None:
        await asyncio.shield(self.look_in_the_background())

    async def _find(self, name: str) -> Entry | None:
        """The model with this name. Looks once more when it is not known, or could not be used."""
        entry = self.library.get(name)
        if (entry is None or entry.why in _MAY_PASS) and self._age() > 5.0:
            await self.look()
            entry = self.library.get(name)
        return entry

    def _age(self) -> float:
        at = self.library.looked_at
        return float("inf") if at is None else time.monotonic() - at

    @property
    def _lm_studio_is_here(self) -> bool:
        return is_local_lm_studio_url(self.base_url) and find_lms_binary() is not None

    def _use_perigee_hip(self, found: Found) -> bool:
        if self.engines.perigee_hip is None:
            return False
        backend = os.environ.get("HYPERGRAVITY_BACKEND", "").strip().lower()
        if backend == "llama":
            return False
        if backend in ("perigee", "perigee_hip", "perigee-hip"):
            return perigee_supports_model(found)
        return (sys.platform == "win32" or self.engines.llama is None) and perigee_supports_model(found)

    def engine_for(self, entry: Entry) -> str:
        """`perigee_hip`, `llama`, `mlx`, `lmstudio`, or nothing where no engine can run it."""
        theirs = "LM Studio" in entry.found.owners and bool(entry.names) and self._lm_studio_is_here
        if theirs and self.library.settings["run_with"] == "lmstudio" and not entry.why:
            return "lmstudio"
        # What is in memory goes on when its drive is gone, or does not answer.
        if not entry.why or (entry.why in _MAY_PASS and self._has(entry, None)):
            if entry.found.form == "gguf":
                if self._use_perigee_hip(entry.found):
                    return "perigee_hip"
                if self.engines.llama is not None:
                    return "llama"
                return "lmstudio" if theirs else ""
            return "mlx"
        return "lmstudio" if theirs and entry.why in _PERHAPS_LM_STUDIO else ""

    async def look_for(self, model_id: str) -> None:
        await self._find(model_id)

    def is_ours(self, model_id: str) -> bool:
        entry = self.library.get(model_id)
        return entry is not None and self.engine_for(entry) in ("llama", "mlx", "perigee_hip")

    def _asks_lm_studio(self) -> bool:
        """Whether a model can be loaded there on our behalf. Asking takes half a second."""
        return not is_local_lm_studio_url(self.base_url) or any(
            self.engine_for(entry) == "lmstudio" for entry in self.library.entries()
        )

    async def list_models(self) -> list[ModelInfo]:
        """What is known already. When it is old, a new look begins in the background."""
        if self.library.looked_at is None and (not self.library.entries() or self.library.is_stale):
            await self.look()
        elif self._age() > LOOK_AGAIN_AFTER:
            self.look_in_the_background()
        there = await self.get_loaded_models()
        room = await self._room()

        def read() -> list[ModelInfo]:
            rows = []
            helper_enabled = self.use_helper_models
            default_length = self.default_context_length
            for entry in self.library.entries():
                is_loaded, loaded = entry.id in there, self._loaded
                helps = loaded.engine.helper is not None if is_loaded and loaded else None
                rows.append(describe(
                    entry, self.engine_for(entry), room, loaded=is_loaded, helps=helps,
                    helper=self._available_helper_for(entry.found),
                    helper_enabled=helper_enabled, default_context_length=default_length,
                ))
            return rows

        models = await asyncio.to_thread(read)
        self._add_what_happens(models)
        self.getting.add_downloads(models)
        if not is_local_lm_studio_url(self.base_url):
            ours = {model.id for model in models}
            models += [m for m in await super().list_models() if m.id not in ours]
        order = {"loaded": 0, "loading": 0, "downloading": 1, "ready": 2}
        return sorted(models, key=lambda m: (order.get(m.state, 3), m.display_name.lower()))

    def _add_what_happens(self, models: list[ModelInfo]) -> None:
        coming = self.library.get(str(self.loading["model_id"])) if self.loading else None
        for model in models:
            if coming is not None and model.id == coming.id and self.loading:
                share = float(str(self.loading["progress"]))
                model.state, model.progress = "loading", share
                model.line = words.loading(share)
            elif self._loaded is not None and model.id == self._loaded.entry.id:
                model.context_length = self._loaded.engine.context_length
                model.memory_bytes = self._loaded.engine.memory_bytes() or model.memory_bytes

    async def is_online(self) -> bool:
        return self.engines.any or await super().is_online()

    async def default_model(self, wished: str) -> str:
        """What a new session uses when nobody chose. The one from the configuration may not be on
        this Mac: then the loaded one, or the strongest that works well here."""
        if await self._find(wished):
            return wished
        if self._loaded is not None:
            return self._loaded.entry.id
        ready = [m for m in await self.list_models() if m.state == "ready" and m.fit == "yes"]
        able = [m for m in ready if m.uses_tools] or ready
        return max(able, key=lambda m: m.size_bytes).id if able else wished

    # --- What is loaded ---

    async def get_loaded_instances(self) -> list[LoadedModelInstance]:
        loaded = self._loaded
        if loaded is not None and loaded.engine.alive:
            return [LoadedModelInstance(loaded.entry.id, loaded.entry.id, loaded.engine.context_length)]
        if not self._asks_lm_studio():
            return []
        # Several callers at once get one answer.
        if self._asking_lm_studio is None or self._asking_lm_studio.done():
            self._asking_lm_studio = asyncio.create_task(self._loaded_in_lm_studio())
        return await asyncio.shield(self._asking_lm_studio)

    async def _loaded_in_lm_studio(self) -> list[LoadedModelInstance]:
        # Its command line tool may start it. Nobody wants that only for a look.
        return await super().get_loaded_instances() if await super().is_online() else []

    async def is_model_loaded(self, model_id: str, context_length: int | None = None) -> bool:
        entry = await self._find(model_id)
        if entry is None or self.engine_for(entry) == "lmstudio":
            return await super().is_model_loaded(_their_name(entry, model_id), context_length)
        return self._has(entry, context_length)

    def _has(self, entry: Entry, wished: int | None) -> bool:
        """Whether it is loaded, with room for a conversation of the wished length. 0 is automatic,
        and `None` takes any."""
        loaded = self._loaded
        if loaded is None or not loaded.engine.alive or loaded.entry.id != entry.id:
            return False
        if wished is None or wished == loaded.wished:
            return True
        if not wished:
            return loaded.engine.context_length >= fit.USEFUL
        return loaded.engine.context_length >= min(wished, entry.found.context or wished)

    async def session_window(self, model_id: str, wished: int) -> int:
        """A different session may have loaded a model with a very different limit."""
        loaded = self._loaded
        if loaded and loaded.entry.id == model_id and loaded.engine.alive:
            return self.context_in_use(wished)
        entry = self.library.get(model_id)
        if not entry:
            return 0
        try:
            return _length_for(entry, wished, await self._room(), preferred=self.default_context_length)
        except EngineError:
            return 0

    def context_in_use(self, wished: int) -> int:
        there = self._loaded.engine.context_length if self._loaded else 0
        return min(there, wished) if there and wished else there or super().context_in_use(wished)

    @property
    def went(self) -> dict[str, str] | None:
        is_there = self.loading or self._loaded is not None
        return self._went if self._went and self._went["line"] and not is_there else None

    async def about_loaded(self) -> dict[str, Any] | None:
        if self.loading:
            coming = self.library.get(str(self.loading["model_id"]))
            share = float(str(self.loading["progress"]))
            return {
                "model_id": coming.id if coming else self.loading["model_id"],
                "display_name": coming.title if coming else self.loading["model_id"],
                "engine": self.engine_for(coming) if coming else "lmstudio",
                "state": "loading", "progress": share, "line": words.loading(share),
            }
        loaded = self._loaded
        if loaded is None or not loaded.engine.alive:
            return await self._about_lm_studio()
        rest = self._rest_of(loaded)
        return {
            "model_id": loaded.entry.id, "display_name": loaded.entry.title,
            "engine": loaded.engine.kind, "state": "loaded", "line": words.LOADED,
            "memory_bytes": loaded.engine.memory_bytes(), "memory_note": words.MEMORY_NOTE,
            "context_length": loaded.engine.context_length, "context_used": loaded.context_used,
            "doing": loaded.doing, "session_id": loaded.session,
            "read_per_second": loaded.read_per_second, "write_per_second": loaded.write_per_second,
            "unloads_at": None if rest is None else _in_seconds(rest),
        }

    async def _about_lm_studio(self) -> dict[str, Any] | None:
        there = await self.get_loaded_instances()
        if not there:
            return None
        entry = self.library.get(there[0].model_id)
        memory = await self._lm_studio_memory.read(self.base_url)
        used = memory["model_memory_gb"]
        return {
            "model_id": entry.id if entry else there[0].model_id,
            "display_name": entry.title if entry else there[0].model_id,
            "engine": "lmstudio", "state": "loaded", "line": words.LOADED,
            "memory_bytes": int(used * 1024**3) if used else None,
            "context_length": there[0].context_length,
        }

    # --- Loading and unloading ---

    async def clear_kept(self) -> None:
        async with self._exclusive_model_op():
            await finish(asyncio.to_thread(self.kept.clean, 0))

    async def change_settings(self, changes: dict[str, Any]) -> None:
        """A model that is loaded stays, unless another app is to run it or its helper status changes."""
        before_run = self.library.settings["run_with"]
        before_helper = self.use_helper_models
        run_changed = changes.get("run_with", before_run) != before_run
        helper_changed = (
            "use_helper_models" in changes and bool(changes["use_helper_models"]) != before_helper
        )
        if run_changed:
            async with self._exclusive_model_op():
                # First, while it is still known which app has loaded it.
                await self._unload_all_unlocked()
                await finish(asyncio.to_thread(self.library.change_settings, changes))
        elif helper_changed:
            want_helper = bool(changes["use_helper_models"])
            async with self._exclusive_model_op():
                await finish(asyncio.to_thread(self.library.change_settings, changes))
                loaded = self._loaded
                if loaded is not None:
                    has_helper = loaded.engine.helper is not None
                    can_pair = await asyncio.to_thread(self._available_helper_for, loaded.entry.found) is not None
                    if (not want_helper and has_helper) or (want_helper and not has_helper and can_pair):
                        await self._end_engine()
        else:
            await asyncio.to_thread(self.library.change_settings, changes)
        if "keep_read_gb" in changes:
            async with self._exclusive_model_op():
                await finish(asyncio.to_thread(self.kept.clean, self._room_for_reading))

    async def _on_helper_arrived(self, model_id: str) -> None:
        """When a downloaded helper finishes for an idle loaded model, unload so the next use pairs them."""
        if not self.use_helper_models or self._is_wanted():
            return
        loaded = self._loaded
        if loaded is None or loaded.entry.id != model_id or loaded.engine.helper is not None:
            return
        async with self._exclusive_model_op():
            loaded = self._loaded
            if (
                self.use_helper_models
                and not self._closed
                and not self._turns.is_taken
                and not self._turns.others_wait
                and loaded is not None
                and not loaded.doing
                and loaded.entry.id == model_id
                and loaded.engine.helper is None
                and await asyncio.to_thread(self._available_helper_for, loaded.entry.found) is not None
            ):
                await self._end_engine()

    async def _room(self) -> fit.Room:
        """What a model could have if the one that is loaded now went away."""
        async with self._measuring:
            given_back = 0
            if self._loaded is not None:
                given_back = self._loaded.engine.memory_bytes()
                if given_back <= 0:
                    given_back = fit.needed(self._loaded.entry.found, self._loaded.engine.context_length)
            return await finish(asyncio.to_thread(fit.room_now, given_back))

    async def _load_unlocked(
        self, model_id: str, context_length: int, progress_cb: ProgressCallback
    ) -> None:
        if self._closed:
            raise LoadCancelled(words.LOAD_CANCELLED)
        entry = await self._find(model_id)
        if entry is None and is_local_lm_studio_url(self.base_url):
            raise EngineError(words.not_found(model_id))
        kind = self.engine_for(entry) if entry else "lmstudio"
        if entry is not None and self._has(entry, context_length):
            await invoke_progress(progress_cb, 1.0, words.LOADED)
        elif entry is None or kind == "lmstudio":
            await self._load_with_lm_studio(entry, model_id, context_length, progress_cb)
        elif not kind:
            raise EngineError(words.not_usable(entry.title, entry.line))
        else:
            await self._load_ourselves(entry, context_length, progress_cb)

    async def _load_with_lm_studio(
        self, entry: Entry | None, model_id: str, wished: int, progress_cb: ProgressCallback
    ) -> None:
        length = wished
        if entry is not None and not wished:
            room = await self._room()
            length = _length_for(entry, wished, room, preferred=self.default_context_length)
            await _require_room(entry, length)
        await self._end_engine()
        if not await super().is_online() and not self._closed:
            await asyncio.to_thread(start_local_server, self.base_url)
        if self._closed:
            raise LoadCancelled(words.LOAD_CANCELLED)
        await super()._load_unlocked(
            _their_name(entry, model_id), length or DEFAULT_CONTEXT, progress_cb
        )
        self._lm_studio_memory.forget()

    def _load_plan(self, entry: Entry, wished: int, room: fit.Room) -> tuple[Entry, int]:
        if self.engine_for(entry) != "perigee_hip":
            return entry, _length_for(entry, wished, room, preferred=self.default_context_length)
        capacity = wished or perigee_automatic_length(entry.found, None, room, preferred=self.default_context_length)
        found = perigee_planning_model(entry.found, capacity or fit.LEAST)
        planning = replace(entry, found=found)
        return planning, _length_for(planning, capacity, room, original=entry)

    async def _load_ourselves(
        self, entry: Entry, wished: int, progress_cb: ProgressCallback
    ) -> None:
        if not await asyncio.to_thread(_can_be_read, entry.found):
            await self.look()
            again = self.library.get(entry.id)
            if again is None or again.why:
                line = again.line if again else words.INCOMPLETE
                raise EngineError(words.not_usable(entry.title, line))
            entry = again
        room = await self._room()
        planning, length = self._load_plan(entry, wished, room)
        helper = await asyncio.to_thread(self._helper_for, entry.found)
        if fit.fits(planning.found, length, room) != "yes":
            held = await self._lm_studio_gives_way(progress_cb)
            room = await self._room()
            planning, length = self._load_plan(entry, wished, room)
            # Other apps can move their memory to the disk. What a model holds stays.
            if held and fit.fits(planning.found, length, room) != "yes":
                raise EngineError(words.other_app_holds(entry.title, held * GIB))
        await _require_room(entry, length)
        # Only now, when it is sure that the new one can come.
        await self._end_engine()
        if self._closed:
            raise LoadCancelled(words.LOAD_CANCELLED)
        counted = planning.found
        host_embeddings = False
        if helper is not None:
            fixed = wished or self.default_context_length
            if planning is entry:
                profile, draft = entry.found, helper.found
                longest = fit.length_with_helper(profile, draft, length if fixed else 0, room)
            else:
                wanted = length if fixed else perigee_automatic_length(entry.found, helper.found, room)
                host_embeddings = perigee_use_host_fallback(entry.found, helper.found, wanted, room)
                draft = perigee_planning_helper(helper.found, wanted, host_embeddings=host_embeddings)
                profile = perigee_planning_model(entry.found, wanted, host_embeddings=host_embeddings)
                longest = fit.length_with_helper(profile, draft, wanted, room) if wanted else 0
            if longest:
                length = longest
                counted = fit.together(profile, draft)
            else:
                helper = None
                host_embeddings = False
        spare = room.free - fit.needed(counted, length)
        try:
            engine = await asyncio.to_thread(
                drives.ask, entry.found.path, self._make, entry, length, spare, helper, host_embeddings,
            )
        except drives.DriveSilent as exc:
            raise EngineError(words.not_usable(entry.title, str(exc))) from exc
        await self._start(engine, entry.title, progress_cb)
        self._loaded, self._went = Loaded(entry, engine, wished), None

    def _available_helper_for(self, found: Found) -> Helper | None:
        helper = self.library.helper_for(found)
        return None if helper and (found.path, helper.path) in self._refused else helper

    def _helper_for(self, found: Found) -> Helper | None:
        if not self.use_helper_models:
            return None
        return self._available_helper_for(found)

    def _make(
        self, entry: Entry, length: int, spare: int, helper: Helper | None, host_embeddings: bool = False,
    ) -> Engine:
        """`spare` is the memory that is free beside all that the model needs."""
        kind = self.engine_for(entry)
        if kind == "perigee_hip":
            assert self.engines.perigee_hip
            return PerigeeHipEngine(
                self.engines.perigee_hip, entry.found, length, base=self._run_folder, spare=spare,
                helper=helper, host_embeddings=host_embeddings,
            )
        if entry.found.form == "gguf":
            assert self.engines.llama
            return LlamaEngine(
                self.engines.llama, entry.found, length, base=self._run_folder, spare=spare,
                helper=helper,
            )
        assert self.engines.mlx
        return MlxEngine(
            self.engines.mlx, entry.found, length, base=self._run_folder, spare=spare, helper=helper
        )

    async def _start(self, engine: Engine, title: str, progress_cb: ProgressCallback) -> None:
        so_far, before = 0.0, -1.0

        async def progress(share: float) -> None:
            nonlocal so_far
            so_far = share
            await invoke_progress(progress_cb, share, words.loading_into_memory(share))

        self._starting, self._load_cancelled = engine, False
        helper = engine.helper
        try:
            async with asyncio.timeout(LONGEST_LOAD):
                self._start_task = asyncio.create_task(engine.start(progress))
                while not (await asyncio.wait({self._start_task}, timeout=STUCK))[0]:
                    # Is it busy, or does it wait for a drive that hangs? Only the drive can tell.
                    if so_far == before and engine.found.files:
                        await asyncio.to_thread(_ask_drive, engine.found.files[0])
                    before = so_far
                await self._start_task
                if helper is not None and engine.helper is None:
                    self._refused.add((engine.found.path, helper.path))
                if self._load_cancelled:
                    raise LoadCancelled(words.LOAD_CANCELLED)
        except BaseException as exc:
            engine.cancel()
            if self._start_task is not None:
                self._start_task.cancel()
            await finish(engine.stop())
            if self._load_cancelled:
                raise LoadCancelled(words.LOAD_CANCELLED) from None
            if isinstance(exc, TimeoutError):
                raise EngineError(words.ENGINE_SILENT) from exc
            if isinstance(exc, drives.DriveSilent):
                raise EngineError(words.drive_stopped(title, exc.drive)) from exc
            if isinstance(exc, OSError):
                raise EngineError(words.ENGINE_MISSING) from exc
            raise
        finally:
            self._starting = None
            self._start_task = None

    async def _lm_studio_gives_way(self, progress_cb: ProgressCallback) -> float:
        """LM Studio may hold a model that nobody uses. It goes when its room is needed. The answer
        is what LM Studio holds after that, in GB."""
        if not self._lm_studio_is_here or not await self._held_by_lm_studio():
            return 0.0
        if idle := await self._idle_in_lm_studio():
            await invoke_progress(progress_cb, 0.0, words.MAKING_ROOM)
            for name in idle:
                # Another app may have begun to use it in the meantime.
                if name in await self._idle_in_lm_studio():
                    await self._run_lms(["unload", name], timeout=60.0)
                    self._tracked_contexts.pop(name, None)
        # What it gave back, now or just before, takes a moment to arrive.
        end = time.monotonic() + GIVING_BACK
        while (held := await self._held_by_lm_studio()) and time.monotonic() < end:
            await asyncio.sleep(GIVING_BACK / 20)
        return held

    async def _held_by_lm_studio(self) -> float:
        self._lm_studio_memory.forget()
        held = (await self._lm_studio_memory.read(self.base_url, wait=8.0))["model_memory_gb"] or 0.0
        return held if held >= 0.5 else 0.0

    async def _idle_in_lm_studio(self) -> list[str]:
        """Its models that nobody uses. One that it says nothing about stays where it is."""
        try:
            code, out, _ = await self._run_lms(["ps", "--json"], timeout=8.0)
            there = json.loads(out) if code == 0 else None
        except (OSError, TimeoutError, ValueError, RuntimeError):
            return []
        idle = []
        for model in there if isinstance(there, list) else ():
            if not isinstance(model, dict):
                continue
            name, status = model.get("identifier"), str(model.get("status") or "").lower()
            if model.get("queued") or status not in ("", "idle"):
                raise EngineError(words.OTHER_APP_BUSY)
            if status and isinstance(name, str) and name and not name.startswith("-"):
                idle.append(name)
        return idle

    def cancel_load(self) -> bool:
        self._not_early_until = _now() + LEFT_ALONE
        if self._starting is None:
            return super().cancel_load()
        if not self._load_cancelled:
            self._load_cancelled = True
            if self._start_task is not None:
                self._start_task.cancel()
            self._starting.cancel()
        return True

    async def _unload_all_unlocked(self) -> None:
        self._not_early_until = _now() + LEFT_ALONE
        if self._loaded is not None:
            await self._end_engine(words.UNLOADED)
        elif self._asks_lm_studio():
            await super()._unload_all_unlocked()
            self._lm_studio_memory.forget()

    async def _end_engine(self, why: str = "") -> None:
        """`why` is said to a person. Without it the model goes because another one comes."""
        await self._stop_reading_ahead()
        # A list in progress may still be adding this model's memory to the free bytes.
        async with self._measuring:
            loaded, self._loaded = self._loaded, None
        if loaded is None:
            return
        self._went = {"model_id": loaded.entry.id, "display_name": loaded.entry.title, "line": why}
        try:
            for conversation in list(loaded.read):
                await self._keep(loaded, conversation)
        finally:
            await finish(loaded.engine.stop())

    def _rest_of(self, loaded: Loaded) -> float | None:
        """Seconds until it is unloaded, when nobody uses it. `None` for never, or not now."""
        minutes = float(self.library.settings["idle_minutes"] or 0)
        if not minutes or loaded.doing:
            return None
        return loaded.used_at + minutes * 60 - _now()

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(CHECK_EVERY)
            try:
                await self.unload_if_unused()
                await self.look_after_memory()
            except Exception:
                logger.exception("The loaded model could not be looked after")

    async def unload_if_unused(self) -> None:
        """Also when the OS is about to run out of memory and nobody works with the model."""
        is_critical = await asyncio.to_thread(fit.is_memory_critical)
        self._short_of_memory = self._short_of_memory + 1 if is_critical else 0

        def why() -> str:
            loaded = self._loaded
            if loaded is None or loaded.doing:
                return ""
            if not loaded.engine.alive:
                return words.ENGINE_STOPPED
            rest = self._rest_of(loaded)
            if rest is not None and rest <= 0:
                return words.unloaded_after(self.library.settings["idle_minutes"])
            is_short = max(self._short_of_memory, loaded.pushed_out) > 1
            return words.UNLOADED_FOR_MEMORY if is_short and _now() - loaded.used_at > 60 else ""

        if why():
            async with self._exclusive_model_op():
                if line := why():
                    await self._end_engine(line)

    async def look_after_memory(self) -> None:
        """A model that has no room beside everything else that runs is read from its drive again and
        again. It is a hundred times slower then, and slows down the whole Mac. macOS does not call that
        short memory, because it can take a file out of it at any time. So the answer ends, and says why."""
        loaded = self._loaded
        if loaded is None:
            return
        await asyncio.to_thread(loaded.engine.look)
        is_locked = loaded.engine.pushed_out < loaded.entry.found.size * _A_LITTLE
        loaded.pushed_out = 0 if is_locked else loaded.pushed_out + 1
        if loaded.pushed_out >= TIMES_PUSHED_OUT and loaded.doing:
            loaded.engine.give_up(words.OUT_OF_MEMORY)

    # --- Answers ---

    def _patience(self, last: Turn, coming: Turn) -> float:
        """How long the others wait for a session that only runs a tool. Going back and forth
        between two models, or two conversations of which one has to go to the disk, takes longer
        than most tools."""
        loaded = self._loaded
        is_dear = last.model != coming.model or (
            loaded is not None and bool(loaded.engine.gives_up_for(coming.who))
        )
        return PATIENCE_WHEN_DEAR if is_dear else PATIENCE

    def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: Messages | Callable[[], Messages],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        conversation: str = "",
        effort: str = "",
        context_length: int = 0,
    ) -> AsyncIterator[StreamEvent]:
        who = conversation or uuid.uuid4().hex
        events = self._chat(model_id, messages, tools, temperature, who, effort, context_length)
        return self._turns.follow(who, events)

    async def _chat(
        self, model_id: str, messages: Messages | Callable[[], Messages],
        tools: list[dict[str, Any]] | None, temperature: float, who: str, effort: str,
        context_length: int,
    ) -> AsyncGenerator[StreamEvent, None]:
        if self._closed:
            raise LoadCancelled(words.LOAD_CANCELLED)
        entry, is_done = await self._find(model_id), False
        if entry is not None and self.engine_for(entry) != "lmstudio":
            ours = self._with_our_engines(entry, messages, tools, temperature, who, effort, context_length)
            async with aclosing(ours) as events:  # type: ignore[type-var]
                async for event in events:
                    is_done = event.kind == "done"
                    yield event
        if is_done:
            return
        # It runs there, maybe only since this session waited for its turn.
        theirs = super().stream_chat_completion(
            model_id=_their_name(entry, model_id), messages=messages, tools=tools, temperature=temperature
        )
        async with aclosing(theirs) as events:  # type: ignore[type-var]
            async for event in events:
                yield event

    async def _with_our_engines(
        self, entry: Entry, messages: Messages | Callable[[], Messages],
        tools: list[dict[str, Any]] | None, temperature: float, who: str, effort: str,
        context_length: int,
    ) -> AsyncGenerator[StreamEvent, None]:
        if self._loads_early and self._loads_early != entry.id:
            # Somebody only typed to that one, and this message is real.
            until = self._not_early_until
            self.cancel_load()
            self._not_early_until = until
        # It is on its way since the message was being typed.
        while self._loads_early == entry.id:
            yield StreamEvent(kind="loading", figures={"progress": (self.loading or {}).get("progress") or 0.0})
            await asyncio.sleep(0.2)
        if self._turns.must_wait(who, entry.id) or self._pending_model_change:
            yield StreamEvent(kind="waiting")
        async with self._turns.take(who, entry.id) as turn:
            await self._stop_reading_ahead()
            tries = 2
            while self.engine_for(entry) != "lmstudio":
                async with self.inference_lease():
                    loaded = self._loaded
                    if loaded is not None and self._has(entry, context_length):
                        # Only now it is known how long the conversation can be.
                        written = messages() if callable(messages) else messages
                        answer = self._answer(loaded, written, tools, temperature, who, effort)
                        has_begun, tries = False, tries - 1
                        try:
                            async with aclosing(answer) as events:  # type: ignore[type-var]
                                async for event in events:
                                    has_begun = has_begun or event.kind in _WORDS_OF_IT
                                    turn.comes_back = event.finish_reason == "tool_calls"
                                    yield event
                            return
                        except ConversationTooLong as exc:
                            room = await self._room()
                            most = (perigee_possible_context(entry.found, None, room)
                                    if self.engine_for(entry) == "perigee_hip"
                                    else fit.most_possible(entry.found, room))
                            raise ConversationTooLong(
                                exc.used, exc.length, can_be_longer=most > exc.length
                            ) from exc
                        except EngineError as exc:
                            # It happens after a Mac was asleep. Nobody has seen anything yet, so
                            # it is loaded again and asked once more.
                            if not isinstance(exc, EngineStopped) or has_begun or not tries:
                                raise
                # It was unloaded since, or another session has loaded another model.
                async with aclosing(self._load_as_events(entry.id, context_length)) as steps:  # type: ignore[type-var]
                    async for event in steps:
                        yield event

    async def _answer(
        self, loaded: Loaded, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        temperature: float, conversation: str, effort: str,
    ) -> AsyncIterator[StreamEvent]:
        loaded.doing, loaded.session, first = "reading", conversation, ReadFirst()
        try:
            turning = self._turn_to(loaded, conversation, messages, tools, effort, first)
            async with aclosing(turning) as steps:  # type: ignore[type-var]
                async for event in steps:
                    yield event
            if workspace := self._conversation_workspace.get(conversation):
                if cached := self._project_cache.get(workspace):
                    loaded.engine.set_project(conversation, workspace, cached[1])
            answer = loaded.engine.answer(messages, tools, temperature, conversation, effort)
            async with aclosing(answer) as events:  # type: ignore[type-var]
                async for event in events:
                    event = first.add(event)
                    loaded.note(event)
                    yield event
        finally:
            loaded.doing = loaded.session = None
            loaded.used_at = _now()
            if not loaded.engine.alive:
                await self._end_engine(str(loaded.engine.why_ended()))

    # --- What was read already ---

    async def _turn_to(
        self, loaded: Loaded, conversation: str, messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None, effort: str, first: ReadFirst,
    ) -> AsyncIterator[StreamEvent]:
        """Brings back what was read for this conversation, and keeps what would get lost."""
        engine = loaded.engine
        for going in engine.gives_up_for(conversation, estimate(messages) * 5 // 4):
            await self._keep(loaded, going)
            engine.let_go(going)
        if engine.holds(conversation):
            return
        if file := await asyncio.to_thread(self.kept.find, engine.identity, conversation):
            if await asyncio.to_thread(self.kept.bytes_of, file) > A_MOMENT:
                yield StreamEvent(kind="remembering")
            if await engine.restore(conversation, file):
                loaded.read[conversation] = Read()
                return
            await asyncio.to_thread(self.kept.discard, file)
        if messages[0]["role"] == "system" and not engine.knows_beginning(conversation):
            async with aclosing(self._read_beginnings(engine, messages, tools, effort, first)) as steps:
                async for event in steps:
                    yield event

    async def _read_beginnings(
        self, engine: Engine, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        effort: str, first: ReadFirst,
    ) -> AsyncGenerator[StreamEvent, None]:
        """Every session begins with the same words, and every session of a project with some more.
        They are read once for each model and kept."""
        missing = []
        for beginning in reversed(beginnings(messages)):
            same = json.dumps([beginning, tools, effort], sort_keys=True).encode()
            name = "beginning-" + hashlib.sha256(same).hexdigest()[:16]
            file = await asyncio.to_thread(self.kept.find, engine.identity, name)
            if file is not None:
                if await engine.restore(name, file):
                    engine.let_go(name)
                    break
                await asyncio.to_thread(self.kept.discard, file)
            missing.append((name, beginning))
        if missing:
            yield StreamEvent(kind="reading", figures={
                "progress": 0.0, "tokens": 0, "seconds_left": None,
                "total": estimate([*messages, {"content": json.dumps(tools or [])}]),
            })
        for name, beginning in reversed(missing):
            begun, new, later = time.monotonic(), 0, max(0, estimate(messages) - estimate(beginning))
            async with aclosing(engine.read_ahead(beginning, tools, name, effort)) as steps:
                async for event in steps:
                    new = event.figures["total"]
                    yield first.add(event, later)
            took = time.monotonic() - begun
            first.tokens, first.seconds = first.tokens + new, first.seconds + took
            if took > WORTH_SECONDS_FOR_ALL:
                size = fit.file_bytes(engine.found, tokens_about(beginning, tools))
                await self._write_down(engine, name, size)
            engine.let_go(name)

    async def _keep(self, loaded: Loaded, conversation: str) -> None:
        """Writes down what was read for a conversation, when that is worth it."""
        read = loaded.read.get(conversation)
        if read is None or read.tokens == read.kept or not loaded.engine.holds(conversation):
            return
        if read.tokens / (loaded.read_per_second or 200.0) < WORTH_SECONDS:
            return
        if await self._write_down(loaded.engine, conversation, fit.file_bytes(loaded.entry.found, read.tokens)):
            read.kept = read.tokens

    async def _write_down(self, engine: Engine, conversation: str, size: int) -> bool:
        """`size` is about how large the file will be. Without room for it nothing is written."""
        limit = self._room_for_reading
        if not engine.alive:
            return False
        already = await asyncio.to_thread(self.kept.kept_parts_bytes, engine.identity, conversation)
        if already:
            writing = max(min(size, 1), size - already)
            fits = await asyncio.to_thread(self.kept.has_room, size, limit, new=writing)
        else:
            fits = await asyncio.to_thread(self.kept.has_room, size, limit)
        if not fits:
            return False
        pinned: set[str] = set()
        try:
            if isinstance(engine, MlxEngine):
                pinned = await asyncio.to_thread(self.kept.pin_parts, engine.identity)
                file = await engine.save(conversation, have=pinned)
            else:
                file = await engine.save(conversation)
            if file is None:
                return False
            return await finish(asyncio.to_thread(
                self.kept.take, file, engine.identity, conversation, limit
            ))
        except EngineError:
            return False
        finally:
            if pinned:
                await finish(asyncio.to_thread(self.kept.unpin_parts, engine.identity, pinned))

    def prepare(
        self, *, model_id: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str,
    ) -> None:
        """Reads a conversation in advance, as it will be when the next message comes. Many models
        forget their old thoughts then, and would have to read their last work again. The battery
        is not used for that."""
        loaded, entry = self._loaded, self.library.get(model_id)
        if (
            loaded is None or entry is None or loaded.entry.id != entry.id or loaded.doing
            or self._turns.is_taken or self._turns.others_wait or self._pending_model_change
            or not loaded.engine.holds(conversation) or not fit.is_plugged_in()
        ):
            return

        self._read_in_advance(loaded, conversation, lambda: loaded.engine.read_ahead(messages, tools, conversation, effort))

    def _read_in_advance(
        self, loaded: Loaded, conversation: str, begin: Callable[[], AsyncGenerator[StreamEvent, None]]
    ) -> None:
        entry = loaded.entry

        async def read() -> None:
            why = words.ENGINE_STOPPED
            try:
                async with aclosing(begin()) as steps:
                    async for _ in steps:
                        pass
            except EngineError as exc:
                why = str(exc)
            if not loaded.engine.alive:
                await finish(loaded.engine.stop())
                async with self._measuring:
                    if self._loaded is loaded:
                        self._loaded = None
                        self._went = {"model_id": entry.id, "display_name": entry.title, "line": why}

        def end(task: asyncio.Task[None]) -> None:
            loaded.doing = loaded.session = None
            _log_trouble(task)

        loaded.doing, loaded.session = "preparing", conversation
        self._reading_ahead = asyncio.create_task(read())
        self._reading_ahead.add_done_callback(end)

    async def get_ready(self, model_id: str, context_length: int, coming: Coming) -> str:
        """Somebody types a message to this model. It goes into memory and reads what will certainly stand
        before that message, so that the answer begins sooner. `coming` writes that out, once it is
        known how long it can be. Answers "loading", "reading", or "" when nothing is to be done, or when
        it would take something away from others. A message that comes in the meantime goes on with it."""
        entry = await self._find(model_id)
        if entry is None or self.engine_for(entry) in ("", "lmstudio"):
            return ""
        if self._early is not None and not self._early.done():
            return "loading" if self._loads_early == entry.id else ""
        if self._is_wanted():
            return ""
        if is_there := self._has(entry, context_length):
            pass
        elif not await self._may_come_early(entry, context_length) or self._is_wanted() or self._loads_early:
            return ""
        else:
            self._loads_early = entry.id
        self._early = asyncio.create_task(self._come_early(entry, context_length, coming))
        self._early.add_done_callback(_log_trouble)
        return "reading" if is_there else "loading"

    def _is_wanted(self) -> bool:
        """Whether there is real work, or it is just being changed."""
        return bool(
            self._closed or self._pending_model_change or self._turns.is_taken or self._turns.others_wait
            or (self._loaded is not None and self._loaded.doing)
        )

    async def _may_come_early(self, entry: Entry, context_length: int) -> bool:
        """Other apps may have to give back memory, as they will for the message. What LM Studio holds stays:
        nobody has sent anything yet."""
        loaded = self._loaded
        if _now() < self._not_early_until or (loaded is not None and _now() - loaded.used_at < ALONE_BEFORE):
            return False
        if await asyncio.to_thread(fit.is_memory_critical):
            return False
        room = await self._room()
        try:
            planning, length = self._load_plan(entry, context_length, room)
        except EngineError:
            return False
        room_there = fit.fits(planning.found, length, room)
        if room_there == "tight" and self._lm_studio_is_here:
            return not await self._held_by_lm_studio()
        return room_there != "no"

    async def _come_early(self, entry: Entry, context_length: int, coming: Coming) -> None:
        try:
            if self._loads_early:
                await self.load_model_streaming(entry.id, context_length)
        except (LoadCancelled, EngineError) as exc:
            # The message says it, when it comes and meets the same trouble.
            logger.info("A model did not come early: %s", type(exc).__name__)
            return
        finally:
            self._loads_early = ""
        conversation, messages, tools, effort = await coming()
        loaded = self._loaded
        if loaded is None or loaded.entry.id != entry.id or self._is_wanted():
            return

        async def read() -> AsyncGenerator[StreamEvent, None]:
            name = conversation or "early"
            turning = self._turn_to(loaded, name, messages, tools, effort, ReadFirst())
            async with aclosing(turning) as steps:  # type: ignore[type-var]
                async for event in steps:
                    yield event
            # Of a new session only its beginning is known.
            if conversation:
                async with aclosing(loaded.engine.read_ahead(messages, tools, conversation, effort)) as steps:
                    async for event in steps:
                        yield event

        self._read_in_advance(loaded, conversation or "", read)

    async def _stop_reading_ahead(self) -> None:
        task, self._reading_ahead = self._reading_ahead, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def hint(self, conversation: str, path: str, text: str) -> None:
        if self._loaded is not None and self._loaded.session == conversation:
            self._loaded.engine.hint(conversation, path, text)

    def prepare_project(self, conversation: str, workspace: str) -> None:
        if not workspace or self._closed:
            return
        self._conversation_workspace[conversation] = workspace
        cached = self._project_cache.get(workspace)
        now = time.monotonic()
        if cached is not None and now - cached[0] < 60.0:
            if self._loaded is not None and self._loaded.engine.alive:
                self._loaded.engine.set_project(conversation, workspace, cached[1])
            return
        existing = self._project_tasks.get(workspace)
        if existing is not None and not existing.done():
            return

        async def load_and_send() -> None:
            files = await project_files.collect(workspace)
            if self._closed:
                return
            self._project_cache[workspace] = (time.monotonic(), files)
            while len(self._project_cache) > 4:
                self._project_cache.pop(next(iter(self._project_cache)))
            loaded = self._loaded
            if loaded is not None and loaded.engine.alive and files:
                for conv, ws in list(self._conversation_workspace.items()):
                    if ws == workspace:
                        loaded.engine.set_project(conv, workspace, files)

        task = asyncio.create_task(load_and_send())
        self._project_tasks[workspace] = task
        task.add_done_callback(lambda t: self._project_tasks.pop(workspace, None) if self._project_tasks.get(workspace) is t else None)
        task.add_done_callback(_log_trouble)

    def tell_everyone(self, tell: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        async def changed(download: dict[str, Any]) -> None:
            await tell({"type": "download_updated", "download": download})

        self.getting.downloads.tell = changed

    async def trash(self, name: str, *, confirmed: bool) -> None:
        """Moves a model to the Trash, but never the one that is loaded."""
        async with self._exclusive_model_op():
            entry = await self._find(name)
            if entry is None:
                raise FileNotFoundError(words.not_found(name))
            if self._loaded is not None and self._loaded.entry.id == entry.id:
                raise PermissionError(words.TRASH_IN_USE)
            await self.getting.trash(entry, confirmed=confirmed)

    async def forget(self, conversation: str) -> None:
        """Its session was deleted. That is done at once, also while a model is loading. The engine
        lets go of it as soon as it can."""
        self._conversation_workspace.pop(conversation, None)
        await asyncio.to_thread(self.kept.forget, conversation)
        task = asyncio.create_task(self._let_go_for_good(conversation))
        self._later.add(task)
        task.add_done_callback(self._later.discard)
        task.add_done_callback(_log_trouble)

    async def _let_go_for_good(self, conversation: str) -> None:
        await self._turns.stop(conversation)
        # A switch may still be saving what the old model has read.
        async with self._exclusive_model_op():
            if (loaded := self._loaded) is not None:
                await self._stop_reading_ahead()
                loaded.read.pop(conversation, None)
                await loaded.engine.erase(conversation)
            await finish(asyncio.to_thread(self.kept.forgotten, conversation))

    async def _load_as_events(self, model_id: str, context_length: int) -> AsyncIterator[StreamEvent]:
        steps: asyncio.Queue[float | None] = asyncio.Queue()

        def tell(share: float, _: str) -> None:
            steps.put_nowait(share)

        loading = asyncio.create_task(self.load_model_streaming(model_id, context_length, tell))
        loading.add_done_callback(lambda _: steps.put_nowait(None))
        try:
            while (share := await steps.get()) is not None:
                yield StreamEvent(kind="loading", figures={"progress": share})
            await loading
        finally:
            if not loading.done():
                loading.cancel()
            await finish(asyncio.gather(loading, return_exceptions=True))


def _now() -> float:
    """Monotonic seconds, preferring CLOCK_MONOTONIC where available."""
    if hasattr(time, "clock_gettime") and hasattr(time, "CLOCK_MONOTONIC"):
        return time.clock_gettime(time.CLOCK_MONOTONIC)
    return time.monotonic()


def _their_name(entry: Entry | None, name: str) -> str:
    """How LM Studio calls a model."""
    return entry.names[0] if entry and entry.names else name


def _can_be_read(found: Found) -> bool:
    """Whether its files are there, on a drive that answers."""
    try:
        there = drives.ask(found.path, lambda: all(map(os.path.exists, found.files)))
        if there and found.files:
            drives.read_a_little(found.files[0])
    except OSError:
        return False
    return bool(there)


def _ask_drive(file: str) -> None:
    """Raises `DriveSilent` when the drive hangs. Other trouble the engine finds out itself."""
    try:
        drives.read_a_little(file)
    except drives.DriveSilent:
        raise
    except OSError:
        return


async def _require_room(entry: Entry, length: int) -> None:
    # What other apps can give is a guess, and macOS often finds more. Its own warning is a fact.
    if await asyncio.to_thread(fit.is_memory_critical):
        raise EngineError(words.need_room(entry.title, length))


def _length_for(entry: Entry, wished: int, room: fit.Room, *, original: Entry | None = None, preferred: int = 0) -> int:
    found = entry.found
    if wished:
        length = min(wished, found.context or wished)
        if fit.fits(found, length, room) != "no":
            return length
        # The length every session had before there was a choice. Nobody wished for it.
        if wished != DEFAULT_CONTEXT:
            if original:
                fitting = perigee_possible_context(original.found, None, room, ceiling=wished)
            else:
                fitting = fit.most_possible(found, room)
            if fitting >= fit.LEAST:
                raise EngineError(words.length_does_not_fit(entry.title, wished, fitting))
            if original:
                raise EngineError(words.does_not_fit(entry.title, fit.needed(perigee_planning_model(original.found, fit.LEAST), fit.LEAST), room.limit))
    if length := fit.longest(found, room, preferred=preferred):
        return length
    raise EngineError(words.does_not_fit(entry.title, fit.needed(found, fit.LEAST), room.limit))


def _in_seconds(seconds: float) -> str:
    at = datetime.now(UTC) + timedelta(seconds=max(0.0, seconds))
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def _log_trouble(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and (problem := task.exception()):
        logger.error("Something in the background failed", exc_info=problem)
