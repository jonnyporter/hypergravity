"""LM Studio CLI and OpenAI-compatible streaming client with load/inference coordination."""

from __future__ import annotations

import asyncio
import codecs
import inspect
import json
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar

import httpx

from .platform.tls import trusted
from . import words as app_words
from .config import get_total_memory_bytes, is_local_lm_studio_url
from .hardware import get_discrete_gpu_memory_bytes
from .hyg.words import span
from .localmodels import words
from .localmodels.find import CHAT, Notes, describe_folder, describe_gguf, read_json
from .models import ModelInfo

PREFERRED_MODEL_ORDER = {
    "muse-glimmer-1.5-30b-mlx": 0,
    "muse-glimmer-1.5-30b-abliterated-qad-mlx": 1,
}

T = TypeVar("T")

# For a session that leaves the length of its conversation open, when nothing better is known.
DEFAULT_CONTEXT = 32768

# How often it is checked that LM Studio is still there while nothing comes from it.
CHECK_EVERY_SECONDS = 15.0

ProgressCallback = Callable[[float, str], Awaitable[None] | None]
Messages = list[dict[str, Any]]

class LMStudioError(RuntimeError):
    """Something went wrong with LM Studio, already written in plain words for the person."""


_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PARAMS_FALLBACK_RE = re.compile(
    r"\b(\d+(?:\.\d+)?[bBmM](?:[-_][aA]\d+(?:\.\d+)?[bBmM])?)\b"
)


@dataclass
class AccumulatedToolCall:
    id: str
    name: str
    arguments_json: str


@dataclass
class StreamEvent:
    kind: Literal[
        "reasoning_delta", "content_delta", "tool_draft", "tool_calls", "done",
        # Only from our own engines: what happens before the first word, and how fast it went.
        "waiting", "loading", "remembering", "reading", "speed",
    ]
    # For a `tool_draft`, its arguments as far as they are written.
    text: str = ""
    tool_name: str = ""
    tool_calls: list[AccumulatedToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    # For `loading`: progress. For `reading`: progress, tokens, total, seconds_left. For `speed`:
    # kept, read, read_seconds, written, write_seconds, guessed.
    figures: dict[str, Any] = field(default_factory=dict)


@dataclass
class LoadedModelInstance:
    model_id: str
    identifier: str
    context_length: int | None = None


def find_lms_binary() -> str | None:
    """Locate the current user's LM Studio CLI without hardcoded user paths.

    HYPERGRAVITY_LMS_BIN names another program, or turns the CLI off with "none".
    """
    override = os.environ.get("HYPERGRAVITY_LMS_BIN", "").strip()
    if override:
        return override if Path(override).is_file() else None
    candidates: list[str | None] = [
        shutil.which("lms"),
        str(Path.home() / ".lmstudio" / "bin" / "lms"),
    ]
    if os.name == "nt":
        candidates = [
            shutil.which("lms.exe"),
            shutil.which("lms.cmd"),
            *candidates,
            str(Path.home() / ".lmstudio" / "bin" / "lms.exe"),
            str(Path.home() / ".lmstudio" / "bin" / "lms.cmd"),
        ]
        if local_appdata := os.environ.get("LOCALAPPDATA"):
            candidates.append(str(Path(local_appdata) / "LM-Studio" / "bin" / "lms.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def start_local_server(
    lm_studio_url: str,
) -> Literal["running", "started", "remote", "missing", "failed"]:
    """Start LM Studio's server through its command line tool, if it runs on this Mac."""
    if not is_local_lm_studio_url(lm_studio_url):
        return "remote"
    try:
        if httpx.get(f"{lm_studio_url}/v1/models", timeout=2.0).status_code == 200:
            return "running"
    except httpx.HTTPError:
        pass
    lms_bin = find_lms_binary()
    if not lms_bin:
        return "missing"
    try:
        proc = subprocess.run(
            [lms_bin, "server", "start"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=20.0,
        )
    except (OSError, subprocess.SubprocessError):
        return "failed"
    return "started" if proc.returncode == 0 else "failed"


def is_abliterated(model_id: str, display_name: str) -> bool:
    haystack = f"{model_id} {display_name}".lower()
    return any(
        kw in haystack
        for kw in ("abliterat", "uncensored", "heretic", "obliterat")
    )


def _detect_quant_format(
    fmt: str | None, model_id: str, path: str | None, display_name: str
) -> str:
    fmt_l = (fmt or "").lower()
    haystack = f"{model_id} {path or ''} {display_name}".lower()
    if fmt_l == "gguf" or ".gguf" in haystack or "gguf" in haystack:
        return "GGUF"
    if fmt_l in ("safetensors", "mlx") or "mlx" in haystack:
        return "MLX"
    return "GGUF"


def _extract_params_label(
    raw_params: Any, display_name: str, model_id: str
) -> str:
    if isinstance(raw_params, str) and raw_params.strip():
        return raw_params.strip()
    for text in (display_name, model_id):
        m = _PARAMS_FALLBACK_RE.search(text)
        if m:
            return m.group(1).upper().replace("_", "-")
    return ""


def _fits_in_memory(
    size_bytes: int, total_mem_bytes: int, gpu_mem_bytes: int = 0
) -> bool:
    if size_bytes <= 0:
        return True
    # ~78% of unified/system memory, or 90% of dedicated GPU VRAM when larger.
    budget = max(int(total_mem_bytes * 0.78), int(gpu_mem_bytes * 0.90))
    return size_bytes <= budget


def _model_sort_key(model: ModelInfo) -> tuple[int, int, str]:
    loaded_rank = 0 if model.loaded else 1
    mid = model.id.lower()
    if mid in PREFERRED_MODEL_ORDER:
        priority = PREFERRED_MODEL_ORDER[mid]
    elif "muse-glimmer" in mid or "muse_glimmer" in model.architecture.lower():
        priority = 2
    else:
        priority = 3
    return (loaded_rank, priority, model.display_name.lower())


def parse_load_progress_line(line: str) -> tuple[float | None, str]:
    """Strip terminal escapes and secrets from an `lms load` line and extract progress (0..1)."""
    clean = app_words.clean_said(line)
    if not clean:
        return None, ""
    match = _PERCENT_RE.search(clean)
    if match:
        pct = float(match.group(1))
        progress = min(1.0, max(0.0, pct / 100.0))
        return progress, clean
    return None, clean


def _extract_context_length(item: dict[str, Any]) -> int | None:
    """Extract an instance's effective loaded context length from LM Studio metadata."""
    for key in (
        "contextLength",
        "context_length",
        "loadedContextLength",
        "loaded_context_length",
    ):
        val = item.get(key)
        if isinstance(val, int) and val > 0:
            return val
    for nested_key in ("config", "loadConfig", "load_config"):
        nested = item.get(nested_key)
        if isinstance(nested, dict):
            for key in ("contextLength", "context_length"):
                val = nested.get(key)
                if isinstance(val, int) and val > 0:
                    return val
    return None


def _items_from_rest(payload: Any) -> list[dict[str, Any]]:
    """LM Studio's own web list (`/api/v1/models`), written the way `lms ls --json` does."""
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return []
    items: list[dict[str, Any]] = []
    for model in models:
        if not isinstance(model, dict) or not model.get("key"):
            continue
        capabilities = model.get("capabilities")
        instances = model.get("loaded_instances")
        items.append(
            {
                "modelKey": str(model["key"]),
                "type": model.get("type"),
                "displayName": model.get("display_name"),
                "architecture": model.get("architecture"),
                "sizeBytes": model.get("size_bytes"),
                "paramsString": model.get("params_string"),
                "format": model.get("format"),
                "vision": bool(
                    isinstance(capabilities, dict) and capabilities.get("vision")
                ),
                "maxContextLength": model.get("max_context_length"),
                "instances": instances if isinstance(instances, list) else [],
            }
        )
    return items


def _lm_studio_roots(home: Path) -> list[Path]:
    chosen = read_json(home / ".lmstudio/settings.json").get("downloadsFolder")
    candidates: list[str | Path] = [
        chosen if isinstance(chosen, str) else "",
        home / ".lmstudio/models",
        home / ".cache/lm-studio/models",
    ]
    roots: list[Path] = []
    for folder in candidates:
        if not str(folder):
            continue
        path = Path(folder).expanduser()
        try:
            if path not in roots and path.is_dir():
                roots.append(path)
        except OSError:
            continue
    return roots


def _lm_studio_index_paths(home: Path) -> dict[str, Path]:
    """Maps LM Studio identifiers to the local file or folder in its own cache."""
    index = read_json(home / ".lmstudio/.internal/model-index-cache.json").get("models")
    paths: dict[str, Path] = {}
    for model in index if isinstance(index, list) else []:
        if not isinstance(model, dict):
            continue
        default_id = model.get("defaultIdentifier")
        if not isinstance(default_id, str) or not default_id:
            continue
        also = model.get("autoIdentifiers")
        names = [default_id, *(n for n in also if isinstance(n, str))] if isinstance(also, list) else [default_id]
        target: Path | None = None
        if str(model.get("format", "")).lower() == "gguf":
            files = sorted(
                (
                    Path(f["absPath"])
                    for f in (model.get("selfFiles") or [])
                    if isinstance(f, dict) and isinstance(f.get("absPath"), str) and f["absPath"]
                ),
                key=lambda p: ("mmproj" in p.name.lower(), p),
            )
            target = files[0] if files else None
        elif isinstance(folder := model.get("concreteModelDirAbsolutePath"), str) and folder:
            target = Path(folder.rstrip("/\\"))
        if target is not None:
            for name in names:
                paths.setdefault(name, target)
    return paths


def _resolve_lm_studio_path(
    item: dict[str, Any], roots: list[Path], indexed: dict[str, Path]
) -> Path | None:
    model_id = str(item.get("modelKey") or item.get("id") or "")
    if model_id and (cached := indexed.get(model_id)) is not None:
        try:
            if cached.exists():
                return cached
        except OSError:
            pass
    raw_path = item.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        try:
            return candidate if candidate.exists() else None
        except OSError:
            return None
    if ".." in candidate.parts:
        return None
    for root in roots:
        try:
            full = root / candidate
            if full.exists():
                return full
        except OSError:
            continue
    return None


def _efforts_at(path: Path | None, notes: Notes) -> list[str]:
    if path is None:
        return []
    try:
        if path.is_file():
            found = notes.describe(path, path, describe_gguf) if path.suffix.lower() == ".gguf" else None
            return list(found.efforts) if found is not None and found.job == CHAT else []
        if path.is_dir():
            config = path / "config.json"
            if config.is_file():
                found = notes.describe(path, config, describe_folder)
                return list(found.efforts) if found is not None and found.job == CHAT else []
            for candidate in sorted(f for f in path.iterdir() if f.is_file() and f.suffix.lower() == ".gguf"):
                found = notes.describe(candidate, candidate, describe_gguf)
                if found is not None and found.job == CHAT:
                    return list(found.efforts)
    except OSError:
        return []
    return []


def _model_from_item(
    item: dict[str, Any],
    loaded: set[str],
    total_mem_bytes: int,
    efforts: list[str] | None = None,
    gpu_mem_bytes: int = 0,
) -> ModelInfo | None:
    """One entry of `lms ls --json`. `None` for something that can't hold a conversation."""
    if item.get("type") in ("embedding", "embeddings"):
        return None
    model_id = str(item.get("modelKey") or item.get("id") or item.get("path") or "")
    if not model_id:
        return None
    display_name = str(item.get("displayName") or model_id)
    size_bytes = int(item.get("sizeBytes") or 0)
    is_loaded = any(lm == model_id or lm.startswith(f"{model_id}:") for lm in loaded)
    fits = _fits_in_memory(size_bytes, total_mem_bytes, gpu_mem_bytes)
    raw_max = item.get("maxContextLength")
    context_max = (
        raw_max
        if isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max > 0
        else None
    )
    return ModelInfo(
        id=model_id,
        display_name=display_name,
        architecture=str(item.get("architecture") or "unknown"),
        params_label=_extract_params_label(
            item.get("paramsString"), display_name, model_id
        ),
        quant_format=_detect_quant_format(
            item.get("format"), model_id, item.get("path"), display_name
        ),
        size_bytes=size_bytes,
        loaded=is_loaded,
        is_abliterated=is_abliterated(model_id, display_name),
        is_vision=bool(item.get("vision", False)),
        fits_in_memory=fits,
        state="loaded" if is_loaded else "ready" if fits else "too_large",
        line=words.LOADED if is_loaded else words.READY if fits else words.TOO_LARGE,
        engine="lmstudio",
        efforts=list(efforts) if efforts else [],
        context_max=context_max,
        fit="yes" if fits else "no",
    )


def _instance_matches_model(inst: LoadedModelInstance, model_id: str) -> bool:
    return (
        inst.model_id == model_id
        or inst.identifier == model_id
        or inst.identifier.startswith(f"{model_id}:")
        or inst.model_id.startswith(f"{model_id}:")
    )


async def invoke_progress(
    cb: ProgressCallback | None, progress: float, detail: str
) -> None:
    if cb is None:
        return
    res = cb(progress, detail)
    if inspect.isawaitable(res):
        await res


# How a stream says that it is complete.
_DONE = "[DONE]"


def _records(data_lines: list[str]) -> list[Any]:
    """What a block of `data:` lines holds. By the rules of such streams all of its lines are one
    record. A server that leaves out the empty lines between its records is understood too."""

    def read(text: str) -> Any:
        return _DONE if text.strip() == _DONE else json.loads(text)

    try:
        return [read("\n".join(data_lines))]
    except ValueError:
        pass
    try:
        return [read(line) for line in data_lines if line.strip()]
    except ValueError:
        raise RuntimeError(f"Malformed SSE JSON payload: {data_lines[0][:200]}") from None


class AnswerReader:
    """Puts an answer together from what a server with OpenAI's interface sends."""

    def __init__(self, source: str = "LM Studio") -> None:
        self.source = source
        self.finish_reason: str | None = None
        self.saw_done = False
        self._tools: dict[int, dict[str, str]] = {}
        self._data_lines: list[str] = []
        self._saw_reasoning = False

    def line(self, raw_line: str) -> list[StreamEvent]:
        """One line of the stream. `saw_done` tells when nothing more will come."""
        if raw_line == "":
            return self._dispatch()
        if raw_line.startswith("data:"):
            payload_part = raw_line[len("data:") :]
            self._data_lines.append(payload_part.removeprefix(" "))
        return []

    def _dispatch(self) -> list[StreamEvent]:
        data_lines, self._data_lines = self._data_lines, []
        events: list[StreamEvent] = []
        for record in _records(data_lines) if data_lines else []:
            events += self._record(record)
            if self.saw_done:
                break
        return events

    def _record(self, chunk: Any) -> list[StreamEvent]:
        if chunk == _DONE:
            self.saw_done = True
            return []
        if not isinstance(chunk, dict):
            raise RuntimeError("Malformed SSE JSON record: expected object")
        if "error" in chunk and chunk["error"] is not None:
            err_obj = chunk["error"]
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj)
            else:
                err_msg = str(err_obj)
            raise RuntimeError(f"{self.source} stream error: {err_msg}")

        emitted = self.extra(chunk)
        choices = chunk.get("choices") or []
        choice = choices[0] if choices else None
        if not isinstance(choice, dict):
            return emitted
        if choice.get("finish_reason") is not None:
            self.finish_reason = str(choice["finish_reason"])
        delta = choice.get("delta") or {}
        if not isinstance(delta, dict):
            return emitted

        reasoning = delta.get("reasoning_content")
        if reasoning is None:
            reasoning = delta.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            if not self._saw_reasoning:
                reasoning = reasoning.lstrip()
            if reasoning:
                self._saw_reasoning = True
                emitted.append(StreamEvent(kind="reasoning_delta", text=reasoning))
        content = delta.get("content")
        if isinstance(content, str) and content:
            emitted.append(StreamEvent(kind="content_delta", text=content))
        raw_tool_calls = delta.get("tool_calls")
        for tc_delta in raw_tool_calls if isinstance(raw_tool_calls, list) else []:
            if isinstance(tc_delta, dict):
                emitted.append(self._tool_piece(tc_delta))
        return emitted

    def extra(self, chunk: dict[str, Any]) -> list[StreamEvent]:
        """What a certain server says beside the answer."""
        return []

    def _tool_piece(self, tc_delta: dict[str, Any]) -> StreamEvent:
        raw_idx = tc_delta.get("index")
        idx = int(raw_idx) if raw_idx is not None else max(self._tools, default=0)
        buf = self._tools.setdefault(idx, {"id": "", "name": "", "arguments": ""})
        if tc_delta.get("id"):
            new_id = str(tc_delta["id"])
            if buf["id"] and buf["id"] != new_id:
                raise RuntimeError(
                    f"Conflicting tool call IDs for index {idx}: {buf['id']} vs {new_id}"
                )
            buf["id"] = new_id
        fn = tc_delta.get("function")
        if isinstance(fn, dict):
            if fn.get("name"):
                buf["name"] += str(fn["name"])
            if fn.get("arguments") is not None:
                buf["arguments"] += str(fn["arguments"])
        return StreamEvent(kind="tool_draft", tool_name=buf["name"], text=buf["arguments"])

    def flush(self) -> list[StreamEvent]:
        """A last record without an empty line after it, to notice an error or the end."""
        return [] if self.saw_done else self._dispatch()

    def finish(self) -> list[StreamEvent]:
        """The tool calls as a whole, and the end. Refuses an answer that broke off."""
        if not self.saw_done and self.finish_reason is None:
            raise RuntimeError(
                f"{self.source} stream ended prematurely without completion marker or finish_reason."
            )
        assembled = assemble_tool_calls(
            [self._tools[idx] for idx in sorted(self._tools)], self.finish_reason
        )
        events = [StreamEvent(kind="tool_calls", tool_calls=assembled)] if assembled else []
        return [*events, StreamEvent(kind="done", finish_reason=self.finish_reason)]


def assemble_tool_calls(
    pieces: list[dict[str, str]], finish_reason: str | None
) -> list[AccumulatedToolCall]:
    """Tool calls that are whole and make sense. One that broke off is never carried out."""
    if not pieces:
        return []
    if finish_reason not in ("tool_calls", "stop"):
        raise RuntimeError(
            f"Incomplete tool call stream (finish_reason={finish_reason!r}); "
            "refusing to dispatch partial tool calls."
        )
    assembled: list[AccumulatedToolCall] = []
    seen_ids: set[str] = set()
    for idx, buf in enumerate(pieces):
        if not buf["name"].strip():
            raise RuntimeError(f"Incomplete tool call at index {idx}: missing function name.")
        raw_args = buf["arguments"].strip() or "{}"
        try:
            parsed_args = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Malformed tool call JSON for '{buf['name']}': {exc}") from exc
        if not isinstance(parsed_args, dict):
            raise RuntimeError(f"Tool call arguments for '{buf['name']}' must be a JSON object.")
        tc_id = buf["id"] or f"call_{uuid.uuid4().hex[:12]}"
        if tc_id in seen_ids:
            tc_id = f"{tc_id}_{uuid.uuid4().hex[:6]}"
        seen_ids.add(tc_id)
        # To the letter as it was written. What reads differently later has to be read again.
        assembled.append(
            AccumulatedToolCall(id=tc_id, name=buf["name"].strip(), arguments_json=raw_args)
        )
    return assembled


class LMStudioClient:
    def __init__(self, base_url: str = "http://127.0.0.1:1234") -> None:
        self.base_url = base_url.rstrip("/")
        self.check_every = CHECK_EVERY_SECONDS
        self._op_lock = asyncio.Lock()
        self._lease_cond = asyncio.Condition()
        self._active_inferences = 0
        self._pending_model_change = False
        self._tracked_contexts: dict[str, int] = {}
        self._load_process: asyncio.subprocess.Process | None = None
        self._load_cancelled = False
        self.loading: dict[str, object] | None = None
        # The last full entry of each model, for when only a list without sizes can be had.
        self._known_items: dict[str, dict[str, Any]] = {}
        self._notes = Notes()

    # What only a helper with its own engines can answer, see localmodels/service.py.

    async def start(self) -> None:
        return

    async def close(self) -> None:
        return

    async def look_for(self, model_id: str) -> None:
        """Makes sure that it is known which engine runs this model."""

    def is_ours(self, model_id: str) -> bool:
        """Whether one of our own engines runs this model."""
        return False

    def context_in_use(self, wished: int) -> int:
        """The length of a conversation that there is room for. `wished` is 0 for automatic."""
        return wished or DEFAULT_CONTEXT

    async def session_window(self, model_id: str, wished: int) -> int:
        return self.context_in_use(wished)

    async def about_loaded(self) -> dict[str, Any] | None:
        """The model in memory, for `/api/status`."""
        return None

    @property
    def went(self) -> dict[str, str] | None:
        """The model that was in memory before, and why it is not any more."""
        return None

    def prepare(
        self, *, model_id: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str,
    ) -> None:
        """Reads a conversation in advance."""

    def hint(self, conversation: str, path: str, text: str) -> None:
        """The model is about to rewrite this file."""

    def prepare_project(self, conversation: str, workspace: str) -> None:
        """Collects project files in the background for speculative lookup."""

    async def forget(self, conversation: str) -> None:
        """A session was deleted."""

    @property
    def is_busy(self) -> bool:
        """Whether somebody is waiting for a model of this Mac right now."""
        return self._active_inferences > 0 or self._pending_model_change

    def cancel_load(self) -> bool:
        """Stop the model that is being loaded. Returns whether there was one to stop."""
        process = self._load_process
        if process is None or process.returncode is not None:
            return False
        self._load_cancelled = True
        process.kill()
        return True

    @asynccontextmanager
    async def inference_lease(self) -> AsyncIterator[None]:
        """Hold a shared lease while streaming inference so model loads cannot unload mid-turn."""
        async with self._lease_cond:
            while self._pending_model_change:
                await self._lease_cond.wait()
            self._active_inferences += 1
        try:
            yield
        finally:
            async with self._lease_cond:
                self._active_inferences = max(0, self._active_inferences - 1)
                if self._active_inferences == 0:
                    self._lease_cond.notify_all()

    @asynccontextmanager
    async def _exclusive_model_op(self) -> AsyncIterator[None]:
        """Serialize model loads/unloads and wait for active inference streams to complete."""
        async with self._op_lock:
            async with self._lease_cond:
                self._pending_model_change = True
                try:
                    while self._active_inferences > 0:
                        await self._lease_cond.wait()
                except BaseException:
                    self._pending_model_change = False
                    self._lease_cond.notify_all()
                    raise
            try:
                yield
            finally:
                async with self._lease_cond:
                    self._pending_model_change = False
                    self._lease_cond.notify_all()

    def _require_local_cli(self) -> str:
        if not is_local_lm_studio_url(self.base_url):
            raise LMStudioError(
                f"Can’t manage models on remote LM Studio at {app_words.clean_said(self.base_url)}."
            )
        lms_bin = find_lms_binary()
        if not lms_bin:
            raise FileNotFoundError("LM Studio `lms` command not found.")
        return lms_bin

    async def _run_lms(
        self, args: list[str], timeout: float = 180.0
    ) -> tuple[int, str, str]:
        lms_bin = self._require_local_cli()
        proc = await asyncio.create_subprocess_exec(
            lms_bin,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"`lms {' '.join(args)}` timed out after {span(timeout)}.")
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise

        return (
            proc.returncode or 0,
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
        )

    def tell_everyone(self, tell: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        """How to reach every open session. LM Studio has nothing to tell them all."""

    async def default_model(self, wished: str) -> str:
        """What a new session uses when nobody chose. `wished` is from the configuration."""
        return wished

    async def is_online(self) -> bool:
        try:
            async with httpx.AsyncClient(verify=trusted(), timeout=2.5) as client:
                resp = await client.get(f"{self.base_url}/v1/models")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def get_loaded_instances(self) -> list[LoadedModelInstance]:
        """Return currently loaded model instances with verified effective context lengths."""
        if is_local_lm_studio_url(self.base_url):
            try:
                rc, out, _ = await self._run_lms(["ps", "--json"], timeout=5.0)
                if rc == 0 and out.strip():
                    items = json.loads(out)
                    if isinstance(items, list):
                        instances: list[LoadedModelInstance] = []
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            identifier = str(
                                item.get("identifier")
                                or item.get("modelKey")
                                or item.get("id")
                                or ""
                            )
                            model_id = str(
                                item.get("modelKey")
                                or item.get("id")
                                or identifier
                            )
                            if not identifier:
                                continue
                            ctx = _extract_context_length(item)
                            if ctx is None:
                                ctx = self._tracked_contexts.get(model_id) or self._tracked_contexts.get(identifier)
                            instances.append(
                                LoadedModelInstance(
                                    model_id=model_id,
                                    identifier=identifier,
                                    context_length=ctx,
                                )
                            )
                        return instances
            except (OSError, TimeoutError, ValueError, RuntimeError):
                pass

        rest_items = await self._fetch_rest_items()
        if rest_items is not None:
            return [
                LoadedModelInstance(
                    model_id=item["modelKey"],
                    identifier=str(inst["id"]),
                    context_length=_extract_context_length(inst)
                    or self._tracked_contexts.get(item["modelKey"]),
                )
                for item in rest_items
                for inst in item["instances"]
                if isinstance(inst, dict) and inst.get("id")
            ]

        try:
            async with httpx.AsyncClient(verify=trusted(), timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/v0/models")
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data", []) if isinstance(payload, dict) else []
                    instances = []
                    for item in data:
                        if (
                            isinstance(item, dict)
                            and item.get("state") == "loaded"
                            and item.get("id")
                        ):
                            mid = str(item["id"])
                            ctx = _extract_context_length(item)
                            if ctx is None:
                                ctx = self._tracked_contexts.get(mid)
                            instances.append(
                                LoadedModelInstance(
                                    model_id=mid,
                                    identifier=mid,
                                    context_length=ctx,
                                )
                            )
                    return instances
        except (httpx.HTTPError, ValueError):
            pass

        return []

    async def _fetch_rest_items(self) -> list[dict[str, Any]] | None:
        """The list over HTTP, with names and sizes. `None` where LM Studio is too old for it."""
        try:
            async with httpx.AsyncClient(verify=trusted(), timeout=4.0) as client:
                resp = await client.get(f"{self.base_url}/api/v1/models")
                if resp.status_code != 200:
                    return None
                return _items_from_rest(resp.json()) or None
        except (httpx.HTTPError, ValueError):
            return None

    async def _fetch_plain_items(self) -> list[dict[str, Any]]:
        """The oldest lists. They have no sizes and no names, so what is known fills them in."""
        items: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(verify=trusted(), timeout=4.0) as client:
                resp = await client.get(f"{self.base_url}/api/v0/models")
                if resp.status_code != 200:
                    resp = await client.get(f"{self.base_url}/v1/models")
                if resp.status_code != 200:
                    return []
                payload = resp.json()
        except (httpx.HTTPError, ValueError):
            return []
        data = payload.get("data", []) if isinstance(payload, dict) else []
        for raw in data:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            model_id = str(raw["id"])
            if "embedding" in model_id.lower() or raw.get("type") == "embeddings":
                continue
            items.append(
                {
                    "modelKey": model_id,
                    "architecture": raw.get("architecture") or raw.get("arch"),
                    "sizeBytes": raw.get("size_bytes"),
                    "format": raw.get("compatibility_type"),
                    "vision": bool(raw.get("vision"))
                    or raw.get("type") == "vlm"
                    or "vision" in model_id.lower()
                    or "glimmer" in model_id.lower(),
                    "maxContextLength": raw.get("max_context_length"),
                    "isLoaded": raw.get("state") == "loaded",
                    **self._known_items.get(model_id, {}),
                }
            )
        return items

    async def get_loaded_models(self) -> list[str]:
        instances = await self.get_loaded_instances()
        seen: list[str] = []
        for inst in instances:
            key = inst.identifier or inst.model_id
            if key and key not in seen:
                seen.append(key)
        return seen

    async def is_model_loaded(
        self, model_id: str, context_length: int | None = None
    ) -> bool:
        instances = await self.get_loaded_instances()
        if len(instances) != 1:
            return False
        inst = instances[0]
        if not _instance_matches_model(inst, model_id):
            return False
        return not context_length or inst.context_length == context_length

    async def _fetch_cli_items(self) -> list[dict[str, Any]] | None:
        if not is_local_lm_studio_url(self.base_url):
            return None
        try:
            rc, out, _ = await self._run_lms(["ls", "--json"], timeout=6.0)
            raw = json.loads(out) if rc == 0 and out.strip() else None
        except (OSError, TimeoutError, ValueError, RuntimeError):
            return None
        if not isinstance(raw, list):
            return None
        return [item for item in raw if isinstance(item, dict)]

    def _read_local_efforts(self, items: list[dict[str, Any]]) -> dict[str, list[str]]:
        home = Path.home()
        roots = _lm_studio_roots(home)
        indexed = _lm_studio_index_paths(home)
        efforts: dict[str, list[str]] = {}
        for item in items:
            if item.get("type") in ("embedding", "embeddings"):
                continue
            model_id = str(item.get("modelKey") or item.get("id") or item.get("path") or "")
            if not model_id:
                continue
            path = _resolve_lm_studio_path(item, roots, indexed)
            efforts[model_id] = _efforts_at(path, self._notes)
        return efforts

    async def list_models(self) -> list[ModelInfo]:
        loaded = set(await self.get_loaded_models())
        total_mem_bytes = get_total_memory_bytes()
        gpu_mem_bytes = await asyncio.to_thread(get_discrete_gpu_memory_bytes)

        items = await self._fetch_cli_items()
        if items is None:
            items = await self._fetch_rest_items()
        if items is None:
            items = await self._fetch_plain_items()
            loaded |= {str(item["modelKey"]) for item in items if item.get("isLoaded")}

        efforts_by_id = (
            await asyncio.to_thread(self._read_local_efforts, items)
            if is_local_lm_studio_url(self.base_url) and items
            else {}
        )

        models: list[ModelInfo] = []
        for item in items:
            model_id = str(item.get("modelKey") or item.get("id") or item.get("path") or "")
            model = _model_from_item(
                item, loaded, total_mem_bytes, efforts_by_id.get(model_id), gpu_mem_bytes
            )
            if model is None:
                continue
            models.append(model)
            if model.size_bytes > 0:
                known = {
                    k: v
                    for k, v in item.items()
                    if v is not None and k not in ("instances", "isLoaded")
                }
                self._known_items[model.id] = known

        models.sort(key=_model_sort_key)
        return models

    async def _unload_all_unlocked(self) -> None:
        rc, out, err = await self._run_lms(["unload", "--all"], timeout=60.0)
        if rc != 0:
            detail = (err or out).strip()
            if "no models" not in detail.lower():
                raise RuntimeError(f"Failed to unload models: {detail}")
        self._tracked_contexts.clear()

    async def unload_all(self) -> None:
        async with self._exclusive_model_op():
            await self._unload_all_unlocked()

    async def load_model_streaming(
        self,
        model_id: str,
        context_length: int = DEFAULT_CONTEXT,
        progress_cb: ProgressCallback | None = None,
    ) -> None:
        async def report(progress: float, detail: str) -> None:
            self.loading = {
                "model_id": model_id,
                "context_length": context_length,
                "progress": progress,
            }
            await invoke_progress(progress_cb, progress, detail)

        async with self._exclusive_model_op():
            try:
                await self._load_unlocked(model_id, context_length, report)
            finally:
                self.loading = None
                self._load_process = None

    async def _load_unlocked(
        self, model_id: str, context_length: int, progress_cb: ProgressCallback
    ) -> None:
        context_length = context_length or DEFAULT_CONTEXT
        instances = await self.get_loaded_instances()
        exact_match = (
            len(instances) == 1
            and _instance_matches_model(instances[0], model_id)
            and instances[0].context_length == context_length
        )
        if exact_match:
            await invoke_progress(progress_cb, 1.0, f"{model_id} is ready")
            return

        if instances:
            await invoke_progress(progress_cb, 0.02, "Unloading previous model")
            # Do NOT swallow unload errors: abort instead of loading a second model.
            await self._unload_all_unlocked()

        lms_bin = self._require_local_cli()
        await invoke_progress(progress_cb, 0.05, f"Loading {model_id}")

        proc = await asyncio.create_subprocess_exec(
            lms_bin,
            "load",
            model_id,
            "--context-length",
            str(context_length),
            "-y",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._load_cancelled = False
        self._load_process = proc

        collected_lines: list[str] = []
        last_progress = 0.05

        async def _consume(stream: asyncio.StreamReader | None) -> None:
            nonlocal last_progress
            if stream is None:
                return
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            buf = ""
            while True:
                chunk = await stream.read(512)
                if not chunk:
                    break
                buf += decoder.decode(chunk)
                while "\r" in buf or "\n" in buf:
                    idx_r = buf.find("\r")
                    idx_n = buf.find("\n")
                    candidates = [i for i in (idx_r, idx_n) if i != -1]
                    split_at = min(candidates)
                    raw_line = buf[:split_at]
                    buf = buf[split_at + 1 :]
                    progress, clean = parse_load_progress_line(raw_line)
                    if clean:
                        collected_lines.append(clean)
                    if progress is not None:
                        last_progress = max(last_progress, progress)
                        await invoke_progress(progress_cb, last_progress, clean)
            rem = buf + decoder.decode(b"", final=True)
            if rem.strip():
                progress, clean = parse_load_progress_line(rem)
                if clean:
                    collected_lines.append(clean)
                if progress is not None:
                    last_progress = max(last_progress, progress)
                    await invoke_progress(progress_cb, last_progress, clean)

        try:
            await asyncio.wait_for(
                asyncio.gather(
                    _consume(proc.stdout),
                    _consume(proc.stderr),
                    proc.wait(),
                ),
                timeout=240.0,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"Loading {model_id} timed out after 4 min.")
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise

        if self._load_cancelled:
            raise LMStudioError("Loading was stopped.")
        if (proc.returncode or 0) != 0:
            detail = " ".join(collected_lines[-5:]).strip()
            raise LMStudioError(
                app_words.program_failed(
                    f"LM Studio couldn’t load {model_id}.",  # words: draft
                    detail,
                    empty=f"LM Studio couldn’t load {model_id} and gave no details.",  # words: draft
                )
            )

        self._tracked_contexts = {model_id: int(context_length)}
        await invoke_progress(progress_cb, 1.0, f"Loaded {model_id}")

    async def load_model(self, model_id: str, context_length: int = DEFAULT_CONTEXT) -> None:
        await self.load_model_streaming(model_id, context_length=context_length)

    async def _patiently(self, work: Awaitable[T]) -> T:
        """Waits as long as the model needs, but not for a LM Studio that is gone."""
        task = asyncio.ensure_future(work)
        missed = 0
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=self.check_every)
                if done:
                    return task.result()
                # Not whether our own engines are there, which is what `LocalModels` says.
                missed = 0 if await LMStudioClient.is_online(self) else missed + 1
                if missed >= 3:
                    raise LMStudioError("LM Studio stopped responding.")
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    @asynccontextmanager
    async def _answer_to(
        self, client: httpx.AsyncClient, request: httpx.Request
    ) -> AsyncIterator[httpx.Response]:
        response = await self._patiently(client.send(request, stream=True))
        try:
            yield response
        finally:
            await response.aclose()

    async def _lines_of(self, response: httpx.Response) -> AsyncIterator[str]:
        lines = response.aiter_lines()
        while (line := await self._patiently(anext(lines, None))) is not None:
            yield line

    async def stream_chat_completion(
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
        """The last three are for our own engines. LM Studio can't be told them.

        `messages` can be a function that writes them out. It is asked when the model is loaded.
        """
        body: dict[str, Any] = {
            "model": model_id,
            "messages": messages() if callable(messages) else messages,
            "stream": True,
            "temperature": temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        # No limit for reading: a long conversation can take many minutes before the first word.
        # `_patiently` makes sure meanwhile that LM Studio is still there.
        timeout = httpx.Timeout(connect=10.0, read=None, write=60.0, pool=10.0)
        reader = AnswerReader()
        async with self.inference_lease():
            async with httpx.AsyncClient(verify=trusted(), timeout=timeout) as client:
                async with self._answer_to(
                    client,
                    client.build_request(
                        "POST",
                        f"{self.base_url}/v1/chat/completions",
                        json=body,
                        headers={"Accept": "text/event-stream"},
                    ),
                ) as response:
                    if response.status_code >= 400:
                        err_text = (await response.aread()).decode("utf-8", errors="replace")
                        raise RuntimeError(
                            f"LM Studio returned HTTP {response.status_code}: {err_text[:500]}"
                        )
                    async for raw_line in self._lines_of(response):
                        for event in reader.line(raw_line):
                            yield event
                        if reader.saw_done:
                            break
                    for event in reader.flush():
                        yield event
        for event in reader.finish():
            yield event
